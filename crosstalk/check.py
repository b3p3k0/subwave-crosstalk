# SPDX-License-Identifier: GPL-3.0-or-later
"""Read the config and reach every service it names. Changes nothing.

  python3 -m crosstalk check [--config PATH] [--say "A short test line."] [--report FILE]

With --say, renders the line in every host's voice into ./check-voices/ for a listen.
With --report, also writes each result to FILE as JSON (the web page's Setup reads it).
"""
import argparse
import json
import os
import re
import secrets
import shutil
import time
from pathlib import Path

from . import config, http


def reach(url, timeout=10, headers=None):
    try:
        http.check_scheme(url)       # registers any login in the URL before an error could print it
        http.call("GET", url, headers=headers, timeout=timeout)
        return "ok"
    except Exception as e:  # report, don't stop: this is a checklist
        return f"FAIL ({http.redact(e)[:100]})"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="crosstalk check")
    ap.add_argument("--config", default=None)
    ap.add_argument("--say", default=None)
    ap.add_argument("--report", default=None)
    a = ap.parse_args(argv)
    cfg = config.load(a.config)
    started = time.time()
    rows = []
    hosts = {tag: {"persona": http.redact(h.get("persona") or ""), "on_station": None, "engine": None, "voice": None, "ok": None,
                   "detail": ""} for tag, h in cfg["cast"].items()}
    rows.append(("ffmpeg", "ok" if shutil.which("ffmpeg") and shutil.which("ffprobe") else "FAIL: install ffmpeg"))
    for tag, host in cfg["cast"].items():
        f = host.get("soul_file")
        ok = f and config.path_of(cfg, f).is_file()        # a folder isn't a note: the writer couldn't read it
        rows.append((f"character note {tag}", "ok" if ok else f"FAIL: soul_file {f!r} is not a file"))
    rules = cfg["show"].get("house_rules_file")
    if rules:
        rows.append(("house rules", "ok" if config.path_of(cfg, rules).is_file() else f"FAIL: {rules} is not a file"))

    station = None
    backend = (cfg.get("voice") or {}).get("backend", "subwave")
    try:
        from .subwave import Subwave
        station = Subwave(cfg)
        h = station.health()
        rows.append(("station API", f"ok ({json.dumps(_redacted(h, mask=True), ensure_ascii=False)[:60]})"))
    except SystemExit as e:
        rows.append(("station login", f"FAIL: {http.redact(e)}"))
    except Exception as e:
        rows.append(("station API", f"FAIL: {http.redact(e)[:100]}"))
        station = None

    from .voices import Voices
    voices = None
    try:
        voices = Voices(cfg, station)
        known = None
        if voices.backend == "subwave":
            try:
                known = set(station.personas())
            except Exception:
                pass
        for tag in cfg["cast"]:
            h = hosts[tag]
            if known is not None:
                h["on_station"] = cfg["cast"][tag].get("persona") in known
            try:
                engine, voice, gain = voices.voice_of(tag)
                engine, voice = http.redact(engine), http.redact(voice or "engine default")
                rows.append((f"voice {tag}", f"ok ({engine} / {voice} / {gain:+.1f} dB)"))
                h.update(ok=True, engine=engine, voice=voice)
            except Exception as e:
                detail = http.redact(e)[:100]
                rows.append((f"voice {tag}", f"FAIL: {detail}"))
                h.update(ok=False, detail=detail)
    except SystemExit as e:
        rows.append((f"voices ({backend})", f"FAIL: {http.redact(e)}"))

    w = cfg.get("writer") or {}
    if w.get("url"):
        base = w["url"].split("/v1/")[0]
        key = os.environ.get(w["api_key_env"]) if w.get("api_key_env") else None
        http.register_secret(key)
        if w.get("api_key_env") and not key:     # writing would refuse every draft: say so here
            # never echo the name: someone may have pasted the key itself there
            rows.append(("writer model server", "FAIL: writer.api_key_env names a variable that isn't set (it takes "
                                                "the variable's name, not the key)"))
        elif not str(w.get("model") or "").strip():
            rows.append(("writer model server", "FAIL: writer.model is not set"))
        else:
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
    failed = any(r[1].startswith("FAIL") for r in rows)
    report = {"started": started, "job": os.environ.get("CROSSTALK_JOB"), "fingerprint": config.fingerprint(cfg),
              "rows": [{"name": n, "ok": not r.startswith("FAIL"), "result": r} for n, r in rows],
              "hosts": hosts, "said": None, "failed": failed, "complete": not (a.say and voices)}
    if a.report:
        write_report(a.report, report)

    if a.say and voices:
        dfd = takes_folder()
        report["said"] = {"line": a.say, "files": {}}
        try:
            for tag in cfg["cast"]:
                report["said"]["files"][tag] = save_take(dfd, f"{tag.lower()}.wav", voices.render(a.say, tag))
                print(f"rendered check-voices/{tag.lower()}.wav")
        finally:
            os.close(dfd)
        report["complete"] = True        # every take made: only now does the report count
        if a.report:
            write_report(a.report, report)
    return 1 if failed else 0


DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def takes_folder():
    """check-voices/ in the current folder, made if missing, never a link."""
    try:
        os.mkdir("check-voices", 0o755)
    except FileExistsError:
        pass
    try:
        return os.open("check-voices", DIR_FLAGS)
    except OSError:
        raise SystemExit("check-voices/ is a link or a file: not writing through it")


def save_take(dfd, name, audio):
    """One take, through the folder handle: a temporary file of our own, then renamed over the last take."""
    from .render import write_wav
    tmp = f".{name}.{secrets.token_hex(4)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=dfd)
    try:
        with os.fdopen(fd, "wb") as fh:
            write_wav(fh, audio)
            fh.flush()
            s = os.fstat(fh.fileno())
        os.replace(tmp, name, src_dir_fd=dfd, dst_dir_fd=dfd)
        return {"name": name, "ino": s.st_ino, "size": s.st_size, "mtime_ns": s.st_mtime_ns}   # this take, exactly
    except BaseException:
        try:
            os.unlink(tmp, dir_fd=dfd)
        except OSError:
            pass
        raise


def write_report(path, report):
    from .air import write_json
    write_json(Path(path), _redacted(dict(report, at=time.time())), 0o600)


SECRET_KEYS = re.compile(r"(?i)password|passwd|token|secret|authorization|api[_-]?key|cookie")


def _redacted(v, mask=False):
    """Every string redacted on its own; the structure and the keys are left alone. MASK (for what the station
    sends, not the report's own fields such as host tags): any value under a secret-sounding key masked whole."""
    if isinstance(v, str):
        return http.redact(v)
    if isinstance(v, dict):
        return {k: "***" if mask and isinstance(k, str) and SECRET_KEYS.search(k) and not isinstance(x, bool)
                else _redacted(x, mask) for k, x in v.items()}
    if isinstance(v, list):
        return [_redacted(x, mask) for x in v]
    return v
