"""Put an episode on air through the station's API: no root, no access to the station's files.

  python3 -m crosstalk air check
  python3 -m crosstalk air upload EPISODE_DIR          (prep token)
  python3 -m crosstalk air run EPISODE_DIR [--dry-run] (air token; start it from cron before the show)
  python3 -m crosstalk air stop EPISODE_DIR
  python3 -m crosstalk air status EPISODE_DIR
  python3 -m crosstalk air cleanup EPISODE_DIR         (prep token)

How it works. `upload` sends the parts (EPISODE_DIR/air/partN.flac, or audio/partN/upload.flac) to the
station as jingles and records their server names in EPISODE_DIR/air/jingles.json. `run` is one process
for the whole show: at each part's time it checks that it is still safe to play, asks the station to play
the part at the next track boundary, and watches the station until the part is on air and has finished.
Any doubt stops the run, and nothing more is played: the hour falls back to the show's music.

Before each part, all of these must hold:
  no STOP file in EPISODE_DIR/air/; no schedule override; the show on air is show.show_id;
  the part's latest start has not passed; the previous part was seen on air and has finished.
A press is never repeated after an error or a timeout: the station has no way to take a queued
part back, so a second press could play it twice.
"""
import argparse
import datetime as dt
import fcntl
import hashlib
import json
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from zoneinfo import ZoneInfo

from . import config
from .subwave import Subwave

UPLOAD_CAP = 25 * 1024 * 1024
POLL = 5


class Stop(Exception):
    """Stop the run: nothing more is played."""


def air_cfg(cfg):
    a = cfg.get("air") or {}
    times = a.get("part_times") or []
    latest = a.get("latest_start") or []
    if not times or len(latest) != len(times):
        raise SystemExit("[air] needs part_times and latest_start, one per part")
    return {"tz": ZoneInfo(a.get("timezone", "UTC")), "times": times, "latest": latest,
            "max_wait": int(a.get("max_wait_on_air_s", 900)), "show_id": cfg["show"].get("show_id", "")}


def air_dir(ep):
    d = Path(ep).resolve() / "air"
    d.mkdir(exist_ok=True)
    return d


def log(d, step, **kw):
    rec = {"t": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "step": step, **kw}
    line = json.dumps(rec)
    print(line, flush=True)
    with open(d / "air.log", "a") as f:
        f.write(line + "\n")


def parts_of(ep):
    ep = Path(ep).resolve()
    out, n = [], 1
    while True:
        for cand in (ep / "air" / f"part{n}.flac", ep / "audio" / f"part{n}" / "upload.flac"):
            if cand.exists():
                out.append(cand)
                break
        else:
            return out
        n += 1


def multipart(path, fields):
    b = "----xt" + uuid.uuid4().hex
    chunks = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items()]
    ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    chunks.append(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
                  f"Content-Type: {ctype}\r\n\r\n".encode() + path.read_bytes() + b"\r\n")
    chunks.append(f"--{b}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={b}"


def public(cfg, path):
    url = cfg["station"]["api"].rstrip("/") + path
    with urllib.request.urlopen(url, timeout=20) as r:
        return json.load(r)


def recorded(d):
    f = d / "jingles.json"
    return json.loads(f.read_text()) if f.exists() else []


# ---- checks ---------------------------------------------------------------

def check(cfg, station=None):
    """Station-side preconditions. Returns a list of problems (empty = fine)."""
    station = station or Subwave(cfg)
    problems = []
    s = station.settings()
    if int(s.get("jingleRatio") or 0) != 0:
        problems.append(f"jingleRatio is {s.get('jingleRatio')}: uploaded parts would join the jingle rotation and "
                        "could play on their own at any hour. Set Jingles > ratio to 0 (off) first.")
    show_id = cfg["show"].get("show_id")
    shows = {x.get("id"): x for x in s.get("shows") or []}
    if show_id not in shows:
        problems.append(f"show.show_id {show_id!r} is not a show on the station")
    pid = cfg["show"].get("persona_id")
    if pid and pid not in station.personas():
        problems.append(f"show.persona_id {pid!r} is not a persona on the station")
    return problems


# ---- commands -------------------------------------------------------------

def cmd_check(cfg, a):
    problems = check(cfg)
    try:
        seam = Subwave(cfg, "air").request("GET", "/dj/seam")
        skew = abs(seam.get("asOf", 0) / 1000 - time.time())
        if skew > 5:
            problems.append(f"this machine's clock is {skew:.0f} s off the station's: fix NTP before trusting the times")
    except SystemExit as e:
        problems.append(str(e))
    except Exception as e:
        problems.append(f"air token: cannot read the seam ({str(e)[:100]})")
    for p in problems:
        print("PROBLEM:", p)
    print("ok: safe to upload and run" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


def cmd_upload(cfg, a):
    d = air_dir(a.episode)
    problems = check(cfg)
    if problems:
        raise SystemExit("not uploading:\n  " + "\n  ".join(problems))
    parts = parts_of(a.episode)
    if not parts:
        raise SystemExit("no parts: render first (audio/partN/upload.flac) or put partN.flac in EPISODE/air/")
    if len(parts) > len(air_cfg(cfg)["times"]):
        raise SystemExit(f"{len(parts)} parts but only {len(air_cfg(cfg)['times'])} part_times")
    for p in parts:
        if p.stat().st_size > UPLOAD_CAP:
            raise SystemExit(f"{p} is over the station's 25 MB upload cap")
    station = Subwave(cfg)
    if recorded(d):
        print("replacing the parts uploaded before")
        cmd_cleanup(cfg, a, station)
    rec = []
    label = cfg["show"].get("name", "Crosstalk")
    for n, p in enumerate(parts, 1):
        body, ctype = multipart(p, {"label": f"{label} {Path(a.episode).name} part {n} (not for rotation)"})
        req = urllib.request.Request(station.api + "/jingles/upload", data=body, method="POST",
                                     headers={"Authorization": station._auth, "Content-Type": ctype})
        with urllib.request.urlopen(req, timeout=300) as r:
            res = json.load(r)
        fn = res.get("filename")
        if not fn:
            raise SystemExit(f"upload of part {n} returned no filename: {str(res)[:200]}")
        rec.append({"part": n, "filename": fn, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "source": p.name})
        (d / "jingles.json").write_text(json.dumps(rec, indent=1))
        log(d, "upload", part=n, filename=fn)
    listed = {j.get("filename") for j in station.request("GET", "/jingles").get("jingles", [])}
    missing = [r["filename"] for r in rec if r["filename"] not in listed]
    if missing:
        raise SystemExit(f"uploaded but not listed by the station: {missing}")
    print(f"uploaded {len(rec)} parts; recorded in {d / 'jingles.json'}")
    return 0


def cmd_cleanup(cfg, a, station=None):
    d = air_dir(a.episode)
    station = station or Subwave(cfg)
    for r in recorded(d):
        try:
            station.request("DELETE", f"/jingles/{urllib.request.quote(r['filename'])}")
            log(d, "deleted", part=r["part"], filename=r["filename"])
        except RuntimeError as e:
            if "HTTP 404" not in str(e):
                raise
    if (d / "jingles.json").exists():
        (d / "jingles.json").rename(d / f"jingles.{int(time.time())}.removed.json")
    return 0


def cmd_stop(cfg, a):
    d = air_dir(a.episode)
    (d / "STOP").write_text(dt.datetime.now().isoformat() + "\n")
    print(f"STOP written: the run presses nothing more. (A part already queued still plays.) Remove {d / 'STOP'} to re-arm.")
    return 0


def cmd_status(cfg, a):
    d = air_dir(a.episode)
    print("parts:", json.dumps(recorded(d)))
    print("STOP:", (d / "STOP").exists())
    lockf = d / "run.lock"
    running = False
    if lockf.exists():
        with open(lockf) as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(f, fcntl.LOCK_UN)
            except BlockingIOError:
                running = True
    print("runner:", "running" if running else "not running")
    if (d / "air.log").exists():
        print("log tail:")
        print("".join((d / "air.log").read_text().splitlines(keepends=True)[-8:]), end="")
    return 0


def at(day, hhmmss, tz):
    h, m, *s = (int(x) for x in hhmmss.split(":"))
    return dt.datetime.combine(day, dt.time(h, m, s[0] if s else 0), tz)


def cmd_run(cfg, a):
    d = air_dir(a.episode)
    ac = air_cfg(cfg)
    lock = open(d / "run.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("another run holds the lock for this episode")
    station = Subwave(cfg, "air")
    rec = recorded(d)
    if not rec:
        raise SystemExit("nothing uploaded for this episode")
    today = dt.datetime.now(ac["tz"]).date()
    log(d, "run start", parts=len(rec), dry_run=a.dry_run)

    def seam():
        return station.request("GET", "/dj/seam", timeout=20)

    def guard(n):
        if (d / "STOP").exists():
            raise Stop("STOP file")
        sched = public(cfg, "/schedule")
        if sched.get("override"):
            raise Stop("a schedule override is on")
        show = ((public(cfg, "/now-playing").get("context") or {}).get("activeShow") or {}).get("id")
        if show != ac["show_id"]:
            raise Stop(f"the show on air is {show!r}, not {ac['show_id']!r}")
        if dt.datetime.now(ac["tz"]) > at(today, ac["latest"][n - 1], ac["tz"]):
            raise Stop(f"part {n}: latest start {ac['latest'][n - 1]} has passed")

    def wait_on_air(fn, pressed_ms):
        deadline = time.time() + ac["max_wait"]
        while time.time() < deadline:
            j = (seam().get("markers") or {}).get("jingle") or {}
            if j.get("filename") == fn and (j.get("startedAt") or 0) >= pressed_ms - 2000:
                return j
            time.sleep(POLL)
        raise Stop(f"{fn} not seen on air within {ac['max_wait']} s")

    def wait_finished(j):
        end_ms = j["startedAt"] + ((j.get("queuedSec") or 0) + (j.get("durationSec") or 0)) * 1000
        while True:
            s = seam()
            if s.get("asOf", 0) >= end_ms:
                return
            if (d / "STOP").exists():
                raise Stop("STOP file")
            time.sleep(POLL)

    try:
        for r in rec:
            n, fn = r["part"], r["filename"]
            when = at(today, ac["times"][n - 1], ac["tz"])
            while dt.datetime.now(ac["tz"]) < when:
                if (d / "STOP").exists():
                    raise Stop("STOP file")
                time.sleep(min(30, max(1, (when - dt.datetime.now(ac["tz"])).total_seconds())))
            guard(n)
            if a.dry_run:
                log(d, "dry-run: would play", part=n, filename=fn)
                continue
            pressed_ms = int(time.time() * 1000)
            try:
                station.request("POST", f"/jingles/{urllib.request.quote(fn)}/play", body={}, timeout=30)
                log(d, "pressed", part=n, filename=fn)
            except RuntimeError as e:
                if "already-queued" in str(e):
                    log(d, "already queued", part=n, filename=fn)
                else:
                    raise Stop(f"part {n}: play refused: {str(e)[:160]}")
            except Exception as e:  # a timeout may have landed: never press again, watch instead
                log(d, "press uncertain", part=n, error=str(e)[:120])
            j = wait_on_air(fn, pressed_ms)
            log(d, "ON AIR", part=n, marker=j)
            wait_finished(j)
            log(d, "finished", part=n)
    except Stop as e:
        log(d, "STOPPED", reason=str(e))
        return 1
    log(d, "run done")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="crosstalk air")
    ap.add_argument("command", choices=["check", "upload", "run", "stop", "status", "cleanup"])
    ap.add_argument("episode", nargs="?")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--config", default=None)
    a = ap.parse_args(argv)
    cfg = config.load(a.config)
    if a.command != "check" and not a.episode:
        ap.error("EPISODE_DIR is required")
    fn = {"check": cmd_check, "upload": cmd_upload, "run": cmd_run, "stop": cmd_stop,
          "status": cmd_status, "cleanup": cmd_cleanup}[a.command]
    return fn(cfg, a)


if __name__ == "__main__":
    sys.exit(main())
