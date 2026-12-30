# SPDX-License-Identifier: GPL-3.0-or-later
"""Record a script in the hosts' voices, one sentence at a time, and master it for air.

  python3 -m crosstalk render SCRIPT.txt OUTDIR [--takes N] [--good 0.92]

Script: paragraphs separated by blank lines, each starting with a speaker tag from the cast
("ANCHOR: ..."). Lines starting with "#" are comments. Fact tags like [F1-2] are stripped.

Each sentence is rendered up to N times. With an ears server configured, every take is
transcribed and scored against the script, and the best take wins; without one, the first take
is used. Winners are stitched with our own pauses over a low room tone, then compressed,
set to the loudness target and limited. Output: final.wav, final.mp3, upload.flac (what goes on
air), report.json (every sentence, its takes, what the ears heard, and flags).
Takes are cached by voice and text, so editing one sentence re-records only that sentence.
"""
import argparse
import difflib
import hashlib
import json
import re
import sys
import subprocess
import urllib.request
import uuid
import wave
from pathlib import Path

import numpy as np

from . import config
from .voices import SR, Voices

SENTENCE_GAP = 0.40     # seconds between sentences in one turn
PARAGRAPH_GAP = 0.60    # seconds between turns: a conversation, not a lecture
EDGE_PAD = 0.04
FADE = 0.012
FLOOR_DBFS = -72.0      # room tone in the gaps, instead of digital silence
MIN_SIM = 0.85          # below this, the sentence is flagged for a listen

TAG = re.compile(r"\s*\[[A-Z]+\d*(?:-[0-9A-Z]+[a-z]?)?(?:\s*,\s*[A-Z]+\d*(?:-[0-9A-Z]+[a-z]?)?)*\]")
_SPLIT = re.compile(r"(?<=[.!?])[\"')\]]*\s+")
_ABBREV = re.compile(r"(?:\b[A-Z]\.){2,}$|\b(?:Mr|Mrs|Ms|Dr|St|Lt|Col|Gov|Sen|Rep|Jr|Sr)\.$|\b[A-Z]\.$")


def split_sentences(p):
    out, start = [], 0
    for m in _SPLIT.finditer(p):
        if _ABBREV.search(p[start:m.start()]):
            continue  # "U.S. Circuit", "Dr. Wells", a middle initial: not a sentence end
        out.append(p[start:m.start()].strip())
        start = m.end()
    out.append(p[start:].strip())
    out = [x for x in out if x]
    # A one- or two-word sentence ("Yes!") tends to come out as mush: record it with its neighbour.
    merged = []
    for x in out:
        if merged and len(merged[-1].split()) < 3:
            merged[-1] = merged[-1] + " " + x
        else:
            merged.append(x)
    if len(merged) > 1 and len(merged[-1].split()) < 3:
        last = merged.pop()
        merged[-1] = merged[-1] + " " + last
    return merged


def sentences(text, tags):
    text = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    out = []
    for pi, p in enumerate(paras):
        p = TAG.sub("", " ".join(p.split()))
        m = re.match(r"([A-Z]+):\s*(.*)$", p)
        if not m or m.group(1) not in tags:
            raise SystemExit(f"paragraph {pi + 1} has no known speaker tag ({', '.join(tags)}): {p[:60]!r}")
        who, body = m.groups()
        kept = []
        for s in split_sentences(body):
            # An editor's note in square brackets that is a whole sentence ("[fill in Tuesday]") would reach the
            # voice engine as empty text; leave it out and say so, rather than fail the render.
            if not re.sub(r"\[[^\]]*\]?", "", s).strip():  # the sentence splitter may eat the closing bracket
                print(f"render: skipping a bracket-only note in paragraph {pi + 1}: {s[:60]!r}", file=sys.stderr)
                continue
            kept.append(s)
        for si, s in enumerate(kept):
            out.append({"para": pi, "first_in_para": si == 0, "text": s, "who": who})
    return out


class Respeller:
    """Spellings handed to the voice only; the script, transcript and scoring keep the real words."""

    def __init__(self, cfg):
        self.rules = []
        for r in cfg.get("respell") or []:
            self.rules.append((re.compile(r["pattern"]), r["say"], set(r.get("voices") or [])))

    def __call__(self, text, who):
        for rx, say, voices in self.rules:
            if not voices or who in voices:
                text = rx.sub(say, text)
        return text


_NUMWORDS = set("""zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen
fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred
thousand million billion first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth
thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth thirtieth and""".split())


class Ears:
    """Optional: an OpenAI-style transcription endpoint scores each take against the script."""

    def __init__(self, cfg):
        e = cfg.get("ears") or {}
        self.url = e.get("url", "")
        self.model = e.get("model", "")
        self.language = e.get("language", "en")
        self.heard_as = [(re.compile(h["pattern"], re.I), h["as"]) for h in e.get("heard_as") or []]

    def __bool__(self):
        return bool(self.url)

    def transcribe(self, path):
        boundary = "----xt" + uuid.uuid4().hex
        parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                 for k, v in (("model", self.model), ("language", self.language), ("response_format", "json"))]
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
                     "Content-Type: audio/wav\r\n\r\n".encode() + path.read_bytes() + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        from .http import check_scheme
        check_scheme(self.url)
        req = urllib.request.Request(self.url, data=b"".join(parts),
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.load(r).get("text", "").strip()

    def words(self, s):
        # Transcripts write "68", "EPA", "U.S."; scripts say "sixty-eight", "E P A". Glue spaced capitals,
        # drop dots and every number on both sides, and map the names the ears always hear another way.
        for rx, rep in self.heard_as:
            s = rx.sub(rep, s)
        s = re.sub(r"\b(?:[A-Z] )+[A-Z]\b", lambda m: m.group(0).replace(" ", ""), s)
        s = s.lower().replace("’", "'").replace(".", "")
        return [w for w in re.findall(r"[a-z0-9']+", s) if not re.search(r"\d", w) and w not in _NUMWORDS]

    def similarity(self, a, b):
        return difflib.SequenceMatcher(None, self.words(a), self.words(b)).ratio()


def read_wav(path):
    with wave.open(str(path), "rb") as w:
        data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    return data.astype(np.float32) / 32768.0


def write_wav(path, x):
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    with wave.open(path if hasattr(path, "write") else str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def trim(x, thresh_dbfs=-45.0):
    frame = int(SR * 0.01)
    n = len(x) // frame
    if n == 0:
        return x
    rms = np.sqrt(np.mean(x[: n * frame].reshape(n, frame) ** 2, axis=1) + 1e-12)
    loud = np.where(20 * np.log10(rms) > thresh_dbfs)[0]
    if len(loud) == 0:
        return x
    pad = int(SR * EDGE_PAD)
    y = x[max(0, loud[0] * frame - pad): min(len(x), (loud[-1] + 1) * frame + pad)].copy()
    f = int(SR * FADE)
    if len(y) > 2 * f:
        ramp = np.linspace(0, 1, f, dtype=np.float32)
        y[:f] *= ramp
        y[-f:] *= ramp[::-1]
    return y


def room_tone(seconds, rng):
    return rng.standard_normal(int(SR * seconds)).astype(np.float32) * 10 ** (FLOOR_DBFS / 20)


def ff(*args):
    return subprocess.run(["ffmpeg", "-hide_banner", "-nostats", *args], check=True, capture_output=True, text=True)


def ebur(path, af=None):
    chain = f"{af},ebur128=peak=true" if af else "ebur128=peak=true"
    err = ff("-i", str(path), "-af", chain, "-f", "null", "-").stderr
    summ = err[err.rindex("Summary"):]
    get = lambda key: float(re.search(rf"{key}:\s+(-?[\d.]+)", summ).group(1))
    return {"I_LUFS": get("I"), "peak_dBFS": get("Peak"), "LRA": get("LRA")}


def master(raw, out, lufs, true_peak):
    # Expressive voice models can run a ~20 dB crest factor, so plain gain to the target would clip.
    # Compress gently, measure, set the gain, limit to the ceiling, and converge in a few passes.
    pre = "highpass=f=70,acompressor=threshold=-26dB:ratio=3:attack=5:release=120"
    gain = lufs - ebur(raw, pre)["I_LUFS"]
    ceiling = 10 ** ((true_peak - 0.5) / 20)
    wav = out / "final.wav"
    for _ in range(3):
        chain = f"{pre},volume={gain:.2f}dB,alimiter=limit={ceiling:.4f}:attack=2:release=50:level=false"
        ff("-y", "-i", str(raw), "-af", chain, "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(wav))
        miss = lufs - ebur(wav)["I_LUFS"]
        if abs(miss) < 0.3:
            break
        gain += miss
    ff("-y", "-i", str(wav), "-c:a", "libmp3lame", "-b:a", "192k", str(out / "final.mp3"))
    # The air copy: FLAC, mono, at the voice rate. Small enough for the station's jingle upload cap.
    ff("-y", "-i", str(wav), "-ac", "1", "-ar", str(SR), "-c:a", "flac", str(out / "upload.flac"))
    return ebur(wav)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="crosstalk render")
    ap.add_argument("script")
    ap.add_argument("outdir")
    ap.add_argument("--takes", type=int, default=None)
    ap.add_argument("--good", type=float, default=0.92,
                    help="stop taking once a take scores at least this; 1.01 = always all takes")
    ap.add_argument("--config", default=None)
    a = ap.parse_args(argv)
    cfg = config.load(a.config)
    station = None
    if (cfg.get("voice") or {}).get("backend", "subwave") == "subwave":
        from .subwave import Subwave
        station = Subwave(cfg)
    voices = Voices(cfg, station)
    respell = Respeller(cfg)
    ears = Ears(cfg)
    takes = a.takes if a.takes is not None else ((cfg.get("ears") or {}).get("takes", 3) if ears else 1)
    if not isinstance(takes, int) or takes < 1:
        raise SystemExit("takes must be a whole number, 1 or more")
    m = cfg.get("master") or {}
    lufs, true_peak = float(m.get("lufs", -16.0)), float(m.get("true_peak", -4.5))

    script = Path(a.script).resolve()
    out = Path(a.outdir).resolve()
    takes_dir = out / "takes"
    takes_dir.mkdir(parents=True, exist_ok=True)
    sents = sentences(script.read_text(), cfg["cast"])
    if not sents:
        raise SystemExit(f"{script} has no lines to record")
    rng = np.random.default_rng(7)
    report = []

    for i, s in enumerate(sents):
        spoken = respell(s["text"], s["who"])
        key = hashlib.sha1(f"{voices.key(s['who'])}|{spoken}".encode()).hexdigest()[:12]
        cands = []
        for k in range(takes):
            p = takes_dir / f"{key}-{k}.wav"
            meta = p.with_suffix(".json")
            if not p.exists():
                write_wav(p, voices.render(spoken, s["who"]))
                meta.unlink(missing_ok=True)
            digest = hashlib.sha1(p.read_bytes()).hexdigest()
            info = json.loads(meta.read_text()) if meta.exists() else None
            if info is None or info.get("wav_sha1") != digest:
                speech = trim(read_wav(p))
                secs = len(speech) / SR
                info = {"take": k, "file": p.name, "wav_sha1": digest, "heard": None, "sim": None,
                        "secs": round(secs, 2), "cps": round(len(s["text"]) / max(0.1, secs), 2),
                        "silent": secs < 0.15}
            if ears and info.get("heard") is None and not info["silent"]:
                info["heard"] = ears.transcribe(p)
            if ears:
                info["sim"] = 0.0 if info["silent"] else round(ears.similarity(s["text"], info["heard"]), 3)
            meta.write_text(json.dumps(info))
            if any(c.get("wav_sha1") == digest for c in cands):
                break  # the engine is deterministic: another take would be the same audio
            cands.append(info)
            if not info["silent"] and (not ears or info["sim"] >= a.good):
                break
        med = float(np.median([c["cps"] for c in cands]))
        best = max(cands, key=lambda c: (not c["silent"], round(c["sim"] or 0, 2), -abs(c["cps"] - med)))
        flag = best["silent"] or (bool(ears) and best["sim"] < MIN_SIM)
        report.append({"n": i + 1, "para": s["para"] + 1, "who": s["who"], "text": s["text"],
                       "chosen": best["take"], "flag": flag, "takes": cands})
        score = f"sim {best['sim']}" if ears else "unscored"
        print(f"[{i + 1}/{len(sents)}] {'FLAG' if flag else 'ok'} {s['who'][:3]} take {best['take']} {score} :: "
              f"{s['text'][:60]}", flush=True)

    pieces = [room_tone(0.3, rng)]
    for n, (r, s) in enumerate(zip(report, sents)):
        if n:
            pieces.append(room_tone(PARAGRAPH_GAP if s["first_in_para"] else SENTENCE_GAP, rng))
        gain = 10 ** (voices.gain_db(s["who"]) / 20)
        pieces.append(trim(read_wav(takes_dir / r["takes"][r["chosen"]]["file"])) * gain)
    pieces.append(room_tone(0.5, rng))
    raw = out / "stitched-raw.wav"
    write_wav(raw, np.concatenate(pieces))
    level = master(raw, out, lufs, true_peak)
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                str(out / "final.wav")], capture_output=True, text=True).stdout)
    summary = {"script": script.name, "sentences": len(sents), "flags": sum(r["flag"] for r in report),
               "scored": bool(ears), "duration_s": round(dur, 1), **level}
    (out / "report.json").write_text(json.dumps({"summary": summary, "sentences": report}, indent=1))
    print(json.dumps(summary))
