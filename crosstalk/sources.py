# SPDX-License-Identifier: GPL-3.0-or-later
"""Before air or after: a transcript, a joined recording, and the list of facts each part used. Before any run
every part is included (publish it before the show, so listeners can check the facts as it plays); after a
run, only the parts the air log heard on air (--all-parts for every part).

  python3 -m crosstalk sources EPISODE_DIR OUTDIR [--title "Show, Friday 18 December"]

Reads EPISODE_DIR/script/partN.txt, EPISODE_DIR/plans/partN.json and EPISODE_DIR/audio/partN/final.wav.
Writes OUTDIR/transcript.txt (fact tags removed), OUTDIR/episode.json (parts and paragraphs, for a web
page), OUTDIR/facts-used.md (every fact ID that made it to air, with its line from the plan: the
starting point of a sources page), and OUTDIR/episode.mp3 (the parts joined, two seconds apart).
"""
import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import config
from .render import TAG

FACT_ID = re.compile(r"[A-Z]+\d*(?:-[0-9A-Z]+[a-z]?)?")


def part_no(p):
    return int(SCRIPT_NAME.fullmatch(p.name).group(1))


def paragraphs(script):
    for para in re.split(r"\n\s*\n", script.read_text()):
        para = "\n".join(l for l in para.splitlines() if not l.lstrip().startswith("#")).strip()
        m = re.match(r"([A-Z]+):\s*(.*)", para, re.S)
        if m:
            yield m.group(1), m.group(2)


def plan_facts(plan_path):
    if not plan_path.exists():
        return {}
    facts = {}
    facts_field = json.loads(plan_path.read_text()).get("facts", "")
    if isinstance(facts_field, list):
        facts_field = "\n".join(str(x) for x in facts_field)
    for line in facts_field.splitlines():
        m = re.match(r"\s*([A-Z]+\d*-[0-9A-Z]+[a-z]?)\b[\s:.)-]*(.*)", line)
        if m:
            facts[m.group(1)] = m.group(2).strip()
    return facts


RUN_STEPS = ("pressed", "already queued", "ON AIR", "finished", "STOPPED", "run done")
SCRIPT_NAME = re.compile(r"part([1-9][0-9]*)\.txt", re.ASCII)      # part1.txt, never part1-draft.txt or part1.txt.bak
OUTPUTS = ("transcript.txt", "facts-used.md", "episode.json", "episode.mp3")


def is_run_step(r):
    step = str(r.get("step") or "")
    return step in RUN_STEPS or step.startswith("press uncertain")


def read_log(ep):
    """The air log's records, and whether any line couldn't be read (which counts as a sign of a run)."""
    f = ep / "air" / "air.log"
    records, broken = [], False
    if f.exists():
        for line in f.read_text().splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                broken = True
                records.append({"step": "?unreadable"})
                continue
            if isinstance(rec, dict) and isinstance(rec.get("step"), str):
                records.append(rec)
            else:
                broken = True
                records.append({"step": "?unreadable"})       # kept in place, so a run's span shows it
    return records, broken


def join_audio(wavs, dest):
    inputs = []
    for w in wavs:
        inputs += ["-i", str(w)]
    k = len(wavs)
    filt = [f"[{i}:a]aresample=24000,aformat=channel_layouts=mono[a{i}]" for i in range(k)]
    if k == 1:
        filt.append("[a0]anull[out]")
    else:
        inputs += ["-f", "lavfi", "-t", "2", "-i", "anullsrc=r=24000:cl=mono"]
        filt.append(f"[{k}:a]asplit={k - 1}" + "".join(f"[s{j}]" for j in range(k - 1)))
        chain = "".join(f"[a{i}][s{i}]" if i < k - 1 else f"[a{i}]" for i in range(k))
        filt.append(f"{chain}concat=n={2 * k - 1}:v=0:a=1[out]")
    subprocess.run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", ";".join(filt),
                    "-map", "[out]", "-ac", "1", "-b:a", "64k", str(dest)], check=True)


def audio_ok(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip()) > 0
    except ValueError:
        return False


def publish(out, texts, audio):
    """Build every file in a scratch folder inside OUT, then swap the whole set in, moving the old files
    aside first: if any step fails, the old set is put back, so a page is never half old, half new. No audio
    (or --no-audio) takes an older episode.mp3 out with the rest, so a smaller page never keeps the sound of
    a bigger one."""
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".sources-", dir=out))
    old = tmp / "old"
    old.mkdir()
    moved = []
    try:
        for name, body in texts.items():
            (tmp / name).write_text(body)
        if audio:
            join_audio(audio, tmp / "episode.mp3")
            if not audio_ok(tmp / "episode.mp3"):
                raise SystemExit("the joined recording came out empty or unreadable: check the parts' final.wav; "
                                 "nothing published")
        try:
            for name in OUTPUTS:
                if (out / name).exists():
                    os.replace(out / name, old / name)
                    moved.append(name)
            for name in OUTPUTS:
                if (tmp / name).exists():
                    os.replace(tmp / name, out / name)
        except BaseException:
            for name in OUTPUTS:
                if (out / name).exists() and name not in moved:
                    (out / name).unlink()
            for name in moved:
                os.replace(old / name, out / name)
            raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def mark(ep, out, stage):
    """air/sources.json: where the page went and which stage it shows (before air, after air, all parts, or
    did not air). The web page reads it for the pipeline."""
    (ep / "air").mkdir(exist_ok=True)
    (ep / "air" / "sources.json").write_text(json.dumps(
        {"out": str(out.resolve()), "stage": stage,
         "at": dt.datetime.now().astimezone().isoformat(timespec="seconds")}) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="crosstalk sources")
    ap.add_argument("episode")
    ap.add_argument("outdir")
    ap.add_argument("--title", default="")
    ap.add_argument("--no-audio", action="store_true")
    ap.add_argument("--all-parts", action="store_true", help="include parts the air log never heard on air")
    ap.add_argument("--config", default=None)
    a = ap.parse_args(argv)
    cfg = config.load(a.config)
    names = {tag: h.get("name", tag.title()) for tag, h in cfg["cast"].items()}
    ep, out = Path(a.episode), Path(a.outdir)
    scripts = sorted((x for x in ep.glob("script/part*.txt") if SCRIPT_NAME.fullmatch(x.name)), key=part_no)
    if not scripts:
        raise SystemExit(f"no script/partN.txt under {ep}")
    title = a.title or f"{cfg['show'].get('name', 'Show')}, {ep.name}"
    records, broken = read_log(ep)
    # Only the latest run counts, as in `air status`. Anything that looks like a run happened (a play record,
    # an uncertain press, a recorded press, a line we can't read) counts as one: never call evidence of air
    # "before air".
    starts = [i for i, r in enumerate(records) if r.get("step") == "run start"]
    latest = records[starts[-1]:] if starts else records
    ran = bool(starts) or broken or (ep / "air" / "pressed.json").exists() or any(is_run_step(r) for r in records)
    stage = "all parts" if a.all_parts else ("after air" if ran else "before air")
    if stage == "before air":
        print("before air: every part is included, so listeners can check the facts while the show plays. "
              "Run this again after the show: it then keeps only what aired.")
    if stage == "after air":
        if not any(r.get("step") in ("run done", "STOPPED") for r in latest):
            raise SystemExit("a run is under way, or was cut off before it logged an end: run sources after the "
                             "show (--all-parts publishes every part anyway)")
        if any(r.get("step") == "?unreadable" for r in latest):
            raise SystemExit("the latest run's log has lines that can't be read, so what aired is unknown: fix "
                             "air/air.log or pass --all-parts; nothing published")
        aired = {r.get("part") for r in latest if r.get("step") == "ON AIR"}
        unresolved = sorted({r.get("part") for r in latest if r.get("step") in ("pressed", "already queued")
                             or str(r.get("step")).startswith("press uncertain")} - aired, key=str)
        if unresolved:
            raise SystemExit(f"part(s) {unresolved} were pressed but never heard on air: they may still play late. "
                             "Check the station (air cleanup, then listen), then run sources again with "
                             "--all-parts or once the log shows them; nothing published")
        have = {part_no(x) for x in scripts}
        missing = sorted(n for n in aired if n not in have)
        if missing:
            raise SystemExit(f"parts {missing} aired but have no script/partN.txt: nothing published")
        if not aired:
            publish(out, {"transcript.txt": f"{title}\nThis episode did not air.\n",
                          "facts-used.md": f"# {title}\n\nThis episode did not air, so there is nothing to source.\n",
                          "episode.json": json.dumps({"title": title, "aired": False, "parts": []}, indent=1)},
                    audio=None)
            mark(ep, out, "did not air")
            raise SystemExit(f"the latest run put no part on air. The files in {out} now say the episode did not "
                             "air; if a sources page went up before air, take it down or mark it the same way "
                             "(--all-parts publishes every part anyway)")
        skipped = [part_no(x) for x in scripts if part_no(x) not in aired]
        if skipped:
            print(f"left out parts {skipped}: the air log never heard them on air (--all-parts to include them)")
        scripts = [x for x in scripts if part_no(x) in aired]
    empty = [part_no(x) for x in scripts if not list(paragraphs(x))]
    if empty:
        raise SystemExit(f"script(s) for part(s) {empty} have no speaker lines: nothing published")
    wavs = [ep / "audio" / f"part{part_no(x)}" / "final.wav" for x in scripts]
    if not a.no_audio:
        gone = [str(w) for w in wavs if not w.exists()]
        if gone:
            raise SystemExit(f"missing recordings: {', '.join(gone)} (or pass --no-audio); nothing published")
    if stage == "before air":
        lines = [title, "Before air: the talk as written for the show. Fact tags are removed.", ""]
        used_md = [f"# Facts in this episode (before air): {title}", ""]
    else:
        lines = [title, "A transcript of the talk only. Fact tags are removed.", ""]
        used_md = [f"# Facts used on air: {title}" if stage == "after air" else f"# Facts in this episode: {title}", ""]
    data = {"title": title, "stage": stage, "parts": []}
    for sc in scripts:
        n = part_no(sc)
        lines += [f"PART {n}", ""]
        facts = plan_facts(ep / "plans" / f"part{n}.json")
        used, paras = [], []
        for who, said in paragraphs(sc):
            for tag in TAG.findall(said):
                for fid in FACT_ID.findall(tag):
                    if fid not in used:
                        used.append(fid)
            clean = TAG.sub("", said).strip()
            lines += [f"{names.get(who, who.title())}: {clean}", ""]
            paras.append({"who": names.get(who, who.title()), "said": clean})
        used_md += [f"## Part {n}", ""]
        used_md += [f"- **{fid}**: {facts.get(fid, '(not in the plan: check the script)')}" for fid in used] or ["- none"]
        used_md.append("")
        data["parts"].append({"n": n, "paras": paras, "facts": used})
    publish(out, {"transcript.txt": "\n".join(lines), "facts-used.md": "\n".join(used_md),
                  "episode.json": json.dumps(data, ensure_ascii=False, indent=1)},
            audio=None if a.no_audio else wavs)
    mark(ep, out, stage)
    print(f"wrote {out}/transcript.txt, facts-used.md, episode.json" + ("" if a.no_audio else ", episode.mp3"))
