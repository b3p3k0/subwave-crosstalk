# SPDX-License-Identifier: GPL-3.0-or-later
"""Read the config and reach every service it names. Changes nothing.

  python3 -m crosstalk check [--config PATH] [--say "A short test line."]

With --say, renders the line in every host's voice into ./check-voices/ for a listen.
"""
import argparse
import json
import os
import shutil
from pathlib import Path

from . import config, http


def reach(url, timeout=10, headers=None):
    try:
        http.call("GET", url, headers=headers, timeout=timeout)
        return "ok"
    except Exception as e:  # report, don't stop: this is a checklist
        return f"FAIL ({http.redact(e)[:100]})"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="crosstalk check")
    ap.add_argument("--config", default=None)
    ap.add_argument("--say", default=None)
    a = ap.parse_args(argv)
    cfg = config.load(a.config)
    rows = []
    rows.append(("ffmpeg", "ok" if shutil.which("ffmpeg") and shutil.which("ffprobe") else "FAIL: install ffmpeg"))
    for tag, host in cfg["cast"].items():
        f = host.get("soul_file")
        ok = f and config.path_of(cfg, f).exists()
        rows.append((f"character note {tag}", "ok" if ok else f"FAIL: soul_file {f!r} not found"))
    rules = cfg["show"].get("house_rules_file")
    if rules:
        rows.append(("house rules", "ok" if config.path_of(cfg, rules).exists() else f"FAIL: {rules} not found"))

    station = None
    backend = (cfg.get("voice") or {}).get("backend", "subwave")
    try:
        from .subwave import Subwave
        station = Subwave(cfg)
        h = station.health()
        rows.append(("station API", f"ok ({json.dumps(h)[:60]})"))
    except SystemExit as e:
        rows.append(("station login", f"FAIL: {e}"))
    except Exception as e:
        rows.append(("station API", f"FAIL: {str(e)[:100]}"))
        station = None

    from .voices import Voices
    voices = None
    try:
        voices = Voices(cfg, station)
        for tag in cfg["cast"]:
            try:
                engine, voice, gain = voices.voice_of(tag)
                rows.append((f"voice {tag}", f"ok ({engine} / {voice or 'engine default'} / {gain:+.1f} dB)"))
            except Exception as e:
                rows.append((f"voice {tag}", f"FAIL: {str(e)[:100]}"))
    except SystemExit as e:
        rows.append((f"voices ({backend})", f"FAIL: {e}"))

    w = cfg.get("writer") or {}
    if w.get("url"):
        base = w["url"].split("/v1/")[0]
        key = os.environ.get(w["api_key_env"]) if w.get("api_key_env") else None
        http.register_secret(key)
        rows.append(("writer model server", reach(base + "/v1/models",
                                                  headers={"Authorization": f"Bearer {key}"} if key else None)))
    else:
        rows.append(("writer", "FAIL: [writer] url not set"))
    e = cfg.get("ears") or {}
    rows.append(("ears (optional)", reach(e["url"].split("/v1/")[0] + "/v1/models") if e.get("url")
                 else "off: one take per sentence, no scoring"))

    width = max(len(r[0]) for r in rows)
    for name, res in rows:
        print(f"{name.ljust(width)}  {res}")

    if a.say and voices:
        from .render import write_wav
        d = Path("check-voices")
        d.mkdir(exist_ok=True)
        for tag in cfg["cast"]:
            write_wav(d / f"{tag.lower()}.wav", voices.render(a.say, tag))
            print(f"rendered {d / (tag.lower() + '.wav')}")
    return 1 if any(r[1].startswith("FAIL") for r in rows) else 0
