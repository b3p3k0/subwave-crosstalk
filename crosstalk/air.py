# SPDX-License-Identifier: GPL-3.0-or-later
"""Put an episode on air through the station's API: no root, no access to the station's files.

  python3 -m crosstalk air check
  python3 -m crosstalk air ids                                      (lists show and persona ids)
  python3 -m crosstalk air approve EPISODE_DIR                      (a person, in a terminal: Human in the loop)
  python3 -m crosstalk air upload EPISODE_DIR [--date YYYY-MM-DD]   (prep token)
  python3 -m crosstalk air run EPISODE_DIR [--dry-run]              (air token; start it from cron before the show)
  python3 -m crosstalk air stop EPISODE_DIR
  python3 -m crosstalk air status EPISODE_DIR
  python3 -m crosstalk air cleanup EPISODE_DIR                      (prep token)

`upload` sends the parts (EPISODE_DIR/air/partN.flac or .mp3, or audio/partN/upload.flac or .mp3) to the station as jingles and
records them, with the air date, in EPISODE_DIR/air/jingles.json. With [air] human_in_the_loop = true it sends only
recordings a person approved (`approve`, or Approve on the web page), checksum for checksum. `run` is one process for the whole show: at
each part's time it checks that it is still safe to play, asks the station to play the part at the next track
boundary, and watches until the part has played. Any doubt stops the run, and nothing more is played.

Before each part, all of these must hold:
  today is the episode's air date; no STOP file in EPISODE_DIR/air/; no schedule override; the show on air is
  show.show_id; the part's latest start has not passed; the previous part was heard on air and has finished.

A part is pressed at most once, ever: every press is written to air/pressed.json before it is made, and a run
refuses to start if anything is recorded there. The station can't take a queued part back, so a second press
could play it twice.
"""
import argparse
import datetime as dt
import fcntl
import hashlib
import json
import mimetypes
import os
import re
import secrets
import signal
import stat
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from zoneinfo import ZoneInfo

from . import config, http
from .http import HTTPFailure, redact
from .subwave import Subwave

UPLOAD_CAP = 25 * 1024 * 1024
POLL = 5
_HHMM = re.compile(r"([01]\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?")


class Stop(Exception):
    """Stop the run: nothing more is played."""


def _secs(hhmm, where):
    m = _HHMM.fullmatch(str(hhmm))
    if not m:
        raise SystemExit(f"[air] {where}: {hhmm!r} is not HH:MM or HH:MM:SS")
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3) or 0)


def air_cfg(cfg):
    a = cfg.get("air") or {}
    times, latest = a.get("part_times") or [], a.get("latest_start") or []
    if not times or len(latest) != len(times):
        raise SystemExit("[air] needs part_times and latest_start, one per part")
    t = [_secs(x, f"part_times[{i}]") for i, x in enumerate(times)]
    l = [_secs(x, f"latest_start[{i}]") for i, x in enumerate(latest)]
    for i in range(len(t)):
        if i and t[i] <= t[i - 1]:
            raise SystemExit("[air] part_times must rise through one day (no show across midnight)")
        if l[i] < t[i]:
            raise SystemExit(f"[air] latest_start[{i}] is before part_times[{i}]")
    wait = int(a.get("max_wait_on_air_s", 900))
    if wait <= 0:
        raise SystemExit("[air] max_wait_on_air_s must be positive")
    show_id = cfg["show"].get("show_id", "")
    if not show_id:
        raise SystemExit("[show] show_id is required to air")
    try:
        tz = ZoneInfo(a.get("timezone", "UTC"))
    except Exception:
        raise SystemExit(f"[air] timezone {a.get('timezone')!r} is not a known zone (e.g. America/New_York)")
    return {"tz": tz, "times": times, "latest": latest, "max_wait": wait, "show_id": show_id}


def air_dir(ep):
    d = Path(ep).resolve() / "air"
    d.mkdir(parents=True, exist_ok=True)
    return d


def log(d, step, quiet=False, **kw):
    rec = {"t": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "step": step,
           **{k: redact(v) if isinstance(v, str) else v for k, v in kw.items()}}
    line = json.dumps(rec)
    if not quiet:
        print(line, flush=True)
    with open(d / "air.log", "a") as f:
        f.write(line + "\n")


def _disarm(d):
    """Take a cancelled upload's record out of play: set it aside, else delete it, else write STOP (a run checks
    for STOP before every press). Each step needs less of the disk than the one before."""
    try:
        (d / "jingles.json").rename(d / f"jingles.{int(time.time())}.undone.json")
        return
    except OSError:
        pass
    try:
        (d / "jingles.json").unlink()
        return
    except OSError:
        pass
    try:
        write_stop(d)
        _quiet_log(d, "upload undo: the record couldn't be set aside, so STOP was written")
    except OSError as e:
        _quiet_log(d, "upload undo FAILED to disarm: run `air stop`, then `air cleanup`", error=redact(e))


def leftover_warning(st):
    """What to tell a person when a cancelled upload left parts on the station, or None."""
    left = st.get("undo_failed")
    if not left:
        return None
    n = len(left.get("parts") or [])
    return (f"A cancelled upload left {n} part{'' if n == 1 else 's'} on the station, and nothing will play "
            f"{'it' if n == 1 else 'them'}: run Clean up, then upload again.")


def _quiet_log(d, step, **kw):
    """A log line during an undo: a log that can't be written must not stop the undo."""
    try:
        log(d, step, **kw)
    except OSError:
        pass


def write_json(path, obj, mode=0o644):
    tmp = path.with_name(f".{path.stem}.{secrets.token_hex(4)}.tmp")      # new each time, never through a link
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def parts_of(ep):
    ep = Path(ep).resolve()
    out, n = [], 1
    while True:
        for cand in (ep / "air" / f"part{n}.flac", ep / "air" / f"part{n}.mp3",
                     ep / "audio" / f"part{n}" / "upload.flac", ep / "audio" / f"part{n}" / "upload.mp3"):
            if cand.exists():
                out.append(cand)
                break
        else:
            return out
        n += 1


def read_part(path, check_only=False):
    """A recording's bytes, as upload sends them: a plain file (no link, no pipe), at most the upload cap.
    CHECK_ONLY opens and checks it without reading."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as e:
        raise SystemExit(f"{path}: can't read it ({e.strerror or e}; a link is never followed)")
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise SystemExit(f"{path}: not a plain file")
        if st.st_size > UPLOAD_CAP:
            raise SystemExit(f"{path} is over the station's 25 MB upload cap")
        if check_only:
            return b""
        data = fh.read(UPLOAD_CAP + 1)
    if len(data) > UPLOAD_CAP:
        raise SystemExit(f"{path} is over the station's 25 MB upload cap")
    return data


def seconds_of(path):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                           capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        raise SystemExit(f"{path}: ffprobe took over a minute to read its length")
    try:
        return float(r.stdout.strip())
    except ValueError:
        raise SystemExit(f"{path}: ffprobe can't read its length; is it audio?")


def multipart(path, fields, data=None):
    b = "----xt" + uuid.uuid4().hex
    chunks = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items()]
    ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    chunks.append(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
                  f"Content-Type: {ctype}\r\n\r\n".encode() + (path.read_bytes() if data is None else data) + b"\r\n")
    chunks.append(f"--{b}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={b}"


def public(cfg, path):
    return http.call_json("GET", cfg["station"]["api"].rstrip("/") + path, timeout=20)


MAX_AIR_FILE = 4 * 1024 * 1024


def read_plain(f, limit=MAX_AIR_FILE):
    """A file in the air folder, read without following a link or waiting on a pipe, and refused when it is
    bigger than LIMIT. The web page reads these files too, so a link or a FIFO left there must not leak or hang."""
    try:
        fd = os.open(f, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as e:
        raise SystemExit(f"{f}: can't read it ({e.strerror or e})")
    with os.fdopen(fd, "rb") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            raise SystemExit(f"{f}: not a plain file")
        raw = fh.read(limit + 1)
    if len(raw) > limit:
        raise SystemExit(f"{f}: bigger than {limit} bytes")
    try:
        text = raw.decode("utf-8")          # strict, as read_text was: a damaged file name must not pass as another
    except UnicodeDecodeError:
        raise SystemExit(f"{f}: not UTF-8 text")
    return text.replace("\r\n", "\n").replace("\r", "\n")     # newlines as text mode reads them


def manifest(d):
    """The upload record, checked: parts 1..N in order, no file twice."""
    f = d / "jingles.json"
    if not f.exists() and not f.is_symlink():
        return None
    m = json.loads(read_plain(f))
    parts = m.get("parts") or []
    nums = [p.get("part") for p in parts]
    if m.get("undo_failed") is True:     # what an undone upload left on the station: for `cleanup`, never for air
        if not all(isinstance(n, int) for n in nums) or nums != sorted(set(nums)):
            raise SystemExit(f"{f}: parts must be in order, each once")
    elif nums != list(range(1, len(parts) + 1)):
        raise SystemExit(f"{f}: parts must be 1..N in order")
    names = [p.get("filename") for p in parts]
    if not all(names) or len(set(names)) != len(names):
        raise SystemExit(f"{f}: every part needs its own file name")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", m.get("air_date") or ""):
        raise SystemExit(f"{f}: no air date")
    return m


# ---- human in the loop ----------------------------------------------------

def gate_on(cfg):
    """[air] human_in_the_loop: when true, `upload` sends only recordings a person has approved."""
    v = (cfg.get("air") or {}).get("human_in_the_loop", False)
    if not isinstance(v, bool):
        raise SystemExit("[air] human_in_the_loop is true or false")
    return v


def recordings(ep):
    """What `upload` would send, one row per part, each with its checksum."""
    ep = Path(ep).resolve()
    return [{"part": n, "source": p.relative_to(ep).as_posix(), "sha256": hashlib.sha256(read_part(p)).hexdigest()}
            for n, p in enumerate(parts_of(ep), 1)]


def approval(d):
    """air/approved.json: when, by what, and the recordings approved. None when there is none."""
    f = d / "approved.json"
    if not f.exists() and not f.is_symlink():
        return None
    try:
        a = json.loads(read_plain(f))
    except ValueError:
        raise SystemExit(f"{f}: not readable JSON")
    if not isinstance(a, dict) or not isinstance(a.get("parts"), list):
        raise SystemExit(f"{f}: not an approval record")
    return a


def approval_problem(ep, rows=None):
    """None when the recordings upload would send are the ones a person approved; else what is wrong."""
    rows = recordings(ep) if rows is None else rows
    if not rows:
        return "there are no recordings to approve yet"
    a = approval(Path(ep).resolve() / "air")
    if not a:
        return "nobody has approved the recordings yet"
    if a["parts"] != rows:
        had = {r.get("part"): r for r in a["parts"] if isinstance(r, dict)}
        changed = [r["part"] for r in rows if had.get(r["part"]) != r]
        gone = sorted(set(had) - {r["part"] for r in rows}, key=str)
        what = []
        if changed:
            what.append(f"part(s) {', '.join(map(str, changed))} changed or are new")
        if gone:
            what.append(f"part(s) {', '.join(map(str, gone))} are gone")
        return "the recordings changed since they were approved (" + "; ".join(what or ["their order"]) + ")"
    return None


def approve(ep, rows, by):
    """Record a person's approval of exactly ROWS, which must still be what upload would send."""
    if not rows:
        raise SystemExit("there are no recordings to approve yet: record the parts first")
    if rows != recordings(ep):
        raise SystemExit("the recordings changed while you were looking: look again before approving")
    if (Path(ep) / "air").is_symlink():
        raise SystemExit("the episode's air folder is a link: not writing through it")
    d = air_dir(ep)
    for name in ("approved.json", "air.log"):
        if (d / name).is_symlink():
            raise SystemExit(f"{d / name} is a link: not writing through it")
    at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    tmp = d / f".approved.{secrets.token_hex(4)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w") as f:
        json.dump({"at": at, "by": by, "parts": rows}, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, d / "approved.json")
    log(d, "approved", quiet=by != "a terminal", parts=len(rows), by=by)
    return at


class EpisodeLock:
    """One process at a time per episode: upload, cleanup and run all take it."""

    def __init__(self, d, what):
        # Opened without truncating: a refused attempt must not wipe the holder's record.
        self.f = os.fdopen(os.open(d / "run.lock", os.O_WRONLY | os.O_CREAT, 0o644), "w")
        try:
            fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.f.close()
            raise SystemExit(f"cannot {what}: another upload, cleanup or run holds this episode")
        self.f.seek(0)
        self.f.truncate()
        self.f.write(f"{os.getpid()} {what}\n")
        self.f.flush()


def episode_date(ep, given):
    if given:
        try:
            return dt.date.fromisoformat(given).isoformat()
        except ValueError:
            raise SystemExit(f"--date {given!r}: use YYYY-MM-DD")
    m = re.search(r"(\d{4})-?(\d{2})-?(\d{2})", Path(ep).resolve().name)
    if not m:
        raise SystemExit("can't tell the air date from the folder name: pass --date YYYY-MM-DD")
    return dt.date(*map(int, m.groups())).isoformat()


# ---- checks ---------------------------------------------------------------

def check(cfg, station=None):
    """Station-side preconditions. Returns a list of problems (empty = fine)."""
    return [p for _, p in check_rows(cfg, station) if p]


def check_rows(cfg, station=None):
    """check() as (key, problem or None) for every check made: public reads, jingle ratio, show, persona."""
    station = station or Subwave(cfg)
    rows = []
    for key, path in (("public_schedule", "/schedule"), ("public_now_playing", "/now-playing")):
        try:
            public(cfg, path)
            rows.append((key, None))
        except Exception as e:
            rows.append((key, f"the runner reads {path} without a login at air time, and it failed: {redact(e)}"))
    s = station.settings()
    ratio = s.get("jingleRatio")
    if not isinstance(ratio, (int, float)) or isinstance(ratio, bool) or ratio != 0:
        rows.append(("jingle_ratio", f"jingle ratio is {ratio!r}, not 0: uploaded parts would join the jingle rotation "
                                     "and could play on their own at any hour. Turn jingle rotation off (ratio 0) first."))
    else:
        rows.append(("jingle_ratio", None))
    show_id = cfg["show"].get("show_id")
    shows = {x.get("id"): x.get("name", "") for x in s.get("shows") or []}
    if show_id not in shows:
        listing = ", ".join(f"{k} ({v})" for k, v in sorted(shows.items()))
        rows.append(("show", f"show.show_id {show_id!r} is not a show on the station. Shows: {listing}"))
    else:
        rows.append(("show", None))
    pid = cfg["show"].get("persona_id")
    if pid and pid not in station.personas():
        listing = ", ".join(f"{k} ({v.get('name', '')})" for k, v in sorted(station.personas().items()))
        rows.append(("persona", f"show.persona_id {pid!r} is not a persona on the station. Personas: {listing}"))
    else:
        rows.append(("persona", None))
    return rows


# ---- commands -------------------------------------------------------------

def cmd_check(cfg, a):
    started = time.time()
    air_cfg(cfg)
    rows = check_rows(cfg)
    try:
        seam = Subwave(cfg, "air").request("GET", "/dj/seam", timeout=20)
        as_of = seam.get("asOf")
        if not isinstance(as_of, (int, float)):
            rows.append(("clock", "the station's seam read has no clock (asOf): is this Subwave 1.36 or newer?"))
        elif abs(as_of / 1000 - time.time()) > 5:
            rows.append(("clock", f"this machine's clock is {abs(as_of / 1000 - time.time()):.0f} s off the station's: "
                                  "fix NTP"))
        else:
            rows.append(("clock", None))
    except SystemExit as e:
        rows.append(("air_token", str(e)))
    except Exception as e:
        rows.append(("air_token", f"air token: cannot read the seam ({redact(e)})"))
    problems = [p for _, p in rows if p]
    for p in problems:
        print("PROBLEM:", redact(p))
    print("ok: safe to upload and run" if not problems else f"{len(problems)} problem(s)")
    if getattr(a, "report", None):
        write_json(Path(a.report), {"started": started, "at": time.time(), "failed": bool(problems), "complete": True,
                                    "job": os.environ.get("CROSSTALK_JOB"), "fingerprint": config.fingerprint(cfg),
                                    "rows": [{"key": k, "ok": p is None, "problem": redact(p) if p else None}
                                             for k, p in rows]}, 0o600)
    return 1 if problems else 0


def cmd_upload(cfg, a):
    d = air_dir(a.episode)
    ac = air_cfg(cfg)
    air_date = episode_date(a.episode, a.date)
    parts = parts_of(a.episode)
    if not parts:
        raise SystemExit("no parts: render first (audio/partN/upload.flac) or put partN.flac or partN.mp3 in EPISODE/air/")
    if len(parts) > len(ac["times"]):
        raise SystemExit(f"{len(parts)} parts but only {len(ac['times'])} part_times")
    for p in parts:
        read_part(p, check_only=True)      # before anything is removed from the station
    if (d / "pressed.json").exists():
        raise SystemExit(f"this episode has already been played ({d / 'pressed.json'}): make a new episode folder")
    approved = None            # part -> (source, sha256) a person approved, when Human in the loop is on
    if gate_on(cfg):
        problem = approval_problem(a.episode)
        if problem:
            raise SystemExit(f"not uploading: Human in the loop is on, and {problem}. A person approves them first: "
                             "Approve on the web page's Air tab, or `air approve EPISODE_DIR` in a terminal")
        approved = {r.get("part"): (r.get("source"), r.get("sha256")) for r in approval(d)["parts"]}
    lock = EpisodeLock(d, "upload")
    station = Subwave(cfg)
    problems = check(cfg, station)
    if problems:
        raise SystemExit("not uploading:\n  " + "\n  ".join(problems))
    if manifest(d):
        print("replacing the parts uploaded before")
        _remove(cfg, d, station)
    done = []
    wrote = False
    label = cfg["show"].get("name", "Crosstalk")
    ep_root = Path(a.episode).resolve()
    # Ctrl-C (the web page's Cancel) is held until the part in flight is recorded, so the undo below always
    # knows every part the station accepted.
    interrupted = []
    held = threading.current_thread() is threading.main_thread()
    old_handler = signal.signal(signal.SIGINT, lambda *_: interrupted.append(1)) if held else None
    try:
        for n, p in enumerate(parts, 1):
            if interrupted:
                raise KeyboardInterrupt
            data = read_part(p)            # read once: these bytes are checked, sent and recorded
            sha = hashlib.sha256(data).hexdigest()
            if approved is not None and approved.get(n) != (p.relative_to(ep_root).as_posix(), sha):
                raise SystemExit(f"part {n} changed since it was approved: not uploading it")
            seconds = round(seconds_of(p), 1)
            body, ctype = multipart(p, {"label": f"{label} {air_date} part {n} (not for rotation)"}, data)
            res = station.post_bytes("/jingles/upload", body, ctype)
            fn = (res or {}).get("filename")
            if not fn:
                raise SystemExit(f"upload of part {n}: the station returned no file name")
            done.append({"part": n, "filename": fn, "seconds": seconds, "sha256": sha, "source": p.name})
            log(d, "upload", part=n, filename=fn)
        if interrupted:
            raise KeyboardInterrupt
        listed = {j.get("filename") for j in (station.request("GET", "/jingles") or {}).get("jingles", [])}
        missing = [r["filename"] for r in done if r["filename"] not in listed]
        if missing:
            raise SystemExit(f"uploaded but not listed by the station: {missing}")
        if interrupted:
            raise KeyboardInterrupt
        write_json(d / "jingles.json", {"air_date": air_date, "parts": done})
        wrote = True
        if interrupted:                    # a cancel during the write: the record goes too, nothing stays armed
            raise KeyboardInterrupt
    except BaseException:
        left = []
        for r in done:  # never leave half an episode on the station
            try:
                station.request("DELETE", station.jingle_path(r["filename"]))
            except Exception as e:
                left.append(r)
                _quiet_log(d, "upload undo FAILED: remove it by hand", filename=r["filename"], error=redact(e))
            else:
                _quiet_log(d, "upload undone", part=r["part"], filename=r["filename"])
        if wrote:          # never leave a playable record of a cancelled upload, whatever else fails
            _disarm(d)
        if left:
            # Something stayed on the station: a record of exactly that, so `air cleanup` can remove it. If even
            # this can't be written, the log lines above name each file to remove by hand.
            try:
                write_json(d / "jingles.json", {"air_date": air_date, "parts": left, "undo_failed": True})
            except OSError as e:
                _quiet_log(d, "upload undo record FAILED: remove the files above by hand", error=redact(e))
        raise
    finally:
        if held:
            signal.signal(signal.SIGINT, old_handler)
    print(f"uploaded {len(done)} parts for {air_date}; recorded in {d / 'jingles.json'}")
    return 0


def _remove(cfg, d, station):
    m = manifest(d)
    for r in (m or {}).get("parts", []):
        try:
            station.request("DELETE", station.jingle_path(r["filename"]))
            log(d, "deleted", part=r["part"], filename=r["filename"])
        except HTTPFailure as e:
            gone = e.code == 404 or (e.code == 400 and "unknown jingle" in str(e).lower())
            if not gone:
                raise
            log(d, "already gone", part=r["part"], filename=r["filename"])
    if (d / "jingles.json").exists():
        (d / "jingles.json").rename(d / f"jingles.{int(time.time())}.removed.json")


def cmd_cleanup(cfg, a):
    d = air_dir(a.episode)
    lock = EpisodeLock(d, "cleanup")
    _remove(cfg, d, Subwave(cfg))
    return 0


def cmd_approve(cfg, a):
    """A person approves the recordings for upload, in a terminal (the web page has its own button)."""
    rows = recordings(a.episode)
    if not rows:
        raise SystemExit("there are no recordings to approve yet: record the parts first")
    if not sys.stdin.isatty():
        raise SystemExit("approve asks a person: run it in a terminal, or use Approve on the web page's Air tab")
    ep = Path(a.episode).resolve()
    for r in rows:
        flags = ""
        rep = ep / "audio" / f"part{r['part']}" / "report.json"
        if rep.exists() and not rep.is_symlink():
            try:
                n = (json.loads(read_plain(rep)).get("summary") or {}).get("flags")
                flags = f", {n} sentence(s) flagged by the ears" if isinstance(n, int) else ""
            except (SystemExit, ValueError, AttributeError):
                flags = ", report.json unreadable"
        print(f"part {r['part']}: {r['source']}, {seconds_of(ep / r['source']):.0f} s{flags}")
    if not gate_on(cfg):
        print("note: Human in the loop is off ([air] human_in_the_loop), so upload doesn't ask for this")
    if input(f"Type yes to approve these {len(rows)} recording(s) for air: ").strip().lower() != "yes":
        print("not approved")
        return 1
    approve(a.episode, rows, "a terminal")
    print("approved: upload will send exactly these recordings; a recording changed after this needs approving again")
    return 0


def cmd_ids(cfg, a):
    """The show and persona ids on the station, for the config."""
    station = Subwave(cfg)
    s = station.settings()
    print("shows:")
    for x in sorted(s.get("shows") or [], key=lambda x: str(x.get("name", ""))):
        print(redact(f"  {x.get('id')}  {x.get('name', '')}"))
    print("personas:")
    for pid, p in sorted(station.personas().items(), key=lambda kv: str(kv[1].get("name", ""))):
        print(redact(f"  {pid}  {p.get('name', '')}"))
    return 0


def write_stop(d):
    """The one way a run is stopped from outside: the runner checks for this file before every step.
    Never written through a link."""
    fd = os.open(d / "STOP", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError(f"{d / 'STOP'} is not a plain file")
    os.ftruncate(fd, 0)
    with os.fdopen(fd, "w") as f:
        f.write(dt.datetime.now().isoformat() + "\n")


def cmd_stop(cfg, a):
    d = air_dir(a.episode)
    write_stop(d)
    print(f"STOP written: nothing more will be pressed. A part already queued still plays. "
          f"To allow a run again, delete {d / 'STOP'}.")
    return 0


def _flock_held(path):
    """Whether some process holds a flock on PATH, read from /proc/locks without taking it.
    None when the system can't say (no /proc/locks)."""
    try:
        st = os.stat(path)
        table = Path("/proc/locks").read_text()
    except OSError:
        return None
    key = f"{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}:{st.st_ino}"
    return any("FLOCK" in f and key in f for f in (line.split() for line in table.splitlines()))


def _archived(d):
    """The newest upload record `air cleanup` set aside, or None."""
    best = None
    for f in d.glob("jingles.*.removed.json"):
        try:
            stamp = int(f.name.split(".")[1])
        except (IndexError, ValueError):
            continue
        if best is None or stamp > best[0]:
            best = (stamp, f)
    if not best:
        return None
    try:
        m = json.loads(read_plain(best[1]))
        if isinstance(m, dict) and m.get("undo_failed"):
            return None                  # leftovers of a cancelled upload, since cleaned up: nothing was uploaded
        return m if isinstance(m, dict) and isinstance(m.get("parts"), list) else None
    except (OSError, ValueError, SystemExit):
        return None


def _alive(pid):
    if Path("/proc").is_dir():
        return Path(f"/proc/{pid}").exists()
    try:                                          # no /proc (macOS, BSD): ask the kernel
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True
    except (OSError, ValueError, OverflowError):
        return False


def episode_status(ep):
    """What the episode's air/ folder says, read only (never takes the lock): the upload record, the presses,
    STOP, who holds run.lock, and the air log. `air status` and the web page both read this."""
    if (Path(ep) / "air").is_symlink():
        raise SystemExit(f"{Path(ep) / 'air'}: the air folder is a link; not reading through it")
    d = Path(ep).resolve() / "air"
    m = manifest(d) if d.is_dir() else None
    undo = m if m and m.get("undo_failed") else None    # what a cancelled upload left: nothing will play it
    out = {"uploaded": None if undo else m, "undo_failed": undo, "pressed_raw": None, "pressed": [], "stop": False,
           "holder": None, "log": False, "log_tail": [], "events": []}
    out["archived"] = _archived(d) if d.is_dir() and not m else None
    pressed = d / "pressed.json"
    if pressed.exists() or pressed.is_symlink():
        out["pressed_raw"] = read_plain(pressed).strip()
        try:
            got = json.loads(out["pressed_raw"] or "[]")
            out["pressed"] = [p for p in got if isinstance(p, dict)] if isinstance(got, list) else []
        except ValueError:
            pass
    out["stop"] = (d / "STOP").exists()
    lockf = d / "run.lock"
    if lockf.exists() and not lockf.is_symlink():
        parts = read_plain(lockf, 4096).split()
        # A live pid is not proof (pids are reused): ask the kernel whether the lock is held, when it can say.
        if parts and _alive(parts[0]) and _flock_held(lockf) is not False:
            out["holder"] = {"pid": parts[0], "what": " ".join(parts[1:2]), "since": lockf.stat().st_mtime}
    logf = d / "air.log"
    if logf.exists() or logf.is_symlink():
        out["log"] = True
        lines = read_plain(logf).splitlines(keepends=True)
        out["log_tail"] = lines[-8:]
        events = []
        for line in lines:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict):
                if rec.get("step") == "run start":
                    events = []          # only the latest run counts
                events.append(rec)
        out["events"] = events
    return out


def part_states(cfg, ep, st, now=None):
    """One row per part: planned and latest times, upload, press, on air, and a state:
    not uploaded, uploaded, removed (cleanup took it off the station), pressing (recorded, the press is on
    its way), pressed, uncertain (the press may or may not have landed), on air, finished,
    heard (it went on air, then the run stopped watching), not heard (pressed, never heard, may still be queued),
    missed (its latest start passed with no press), stopped (the run stopped before it), not in upload
    (the config has a slot the uploaded episode doesn't fill)."""
    ac = air_cfg(cfg)
    tz = ac["tz"]
    now = now if now is not None else time.time()
    m = st["uploaded"] or st.get("archived")
    removed = not st["uploaded"] and bool(m)       # `air cleanup` took the parts off the station
    up = {p.get("part"): p for p in (m or {}).get("parts", []) if isinstance(p, dict)}
    try:
        air_date = (m or {}).get("air_date") or episode_date(ep, None)
    except SystemExit:
        air_date = None
    recorded = {p.get("part"): p for p in st["pressed"]}
    on, done, pressed, uncertain, stopped = {}, set(), set(), set(), None
    for e in st["events"]:
        step, part = str(e.get("step") or ""), e.get("part")
        if step == "ON AIR":
            on[part] = e
        elif step == "finished":
            done.add(part)
        elif step in ("pressed", "already queued"):
            pressed.add(part)
        elif step.startswith("press uncertain"):
            uncertain.add(part)
        elif step == "STOPPED":
            stopped = str(e.get("reason") or "")
    late_part = re.match(r"part (\d+): its latest start", stopped or "")
    late_part = int(late_part.group(1)) if late_part else None
    rows = []
    for i in range(max(len(up), len(ac["times"]))):
        n = i + 1
        planned = ac["times"][i] if i < len(ac["times"]) else None
        latest = ac["latest"][i] if i < len(ac["latest"]) else None
        late = False
        if air_date and latest:
            h, mi, *sec = (int(x) for x in latest.split(":"))
            late = now > dt.datetime.combine(dt.date.fromisoformat(air_date), dt.time(h, mi, sec[0] if sec else 0),
                                             tz).timestamp()
        if m and n not in up:
            state = "not in upload"      # a slot this upload doesn't use: a run won't play anything here
        elif n in done:
            state = "finished"
        elif n in on:
            state = "heard" if stopped else "on air"
        elif n in pressed or n in uncertain or n in recorded:
            if stopped and (n in pressed or n in uncertain):
                state = "not heard"          # the run stopped after the press: it may still be queued
            elif n in uncertain:
                state = "uncertain"
            elif n in pressed:
                state = "pressed"
            else:                        # recorded before the press, no press logged (yet)
                running = (st["holder"] or {}).get("what") == "run"
                state = "stopped" if stopped else ("pressing" if running else "uncertain")
        elif stopped:
            state = "missed" if n == late_part else "stopped"
        elif late:
            state = "missed"
        elif n in up:
            state = "removed" if removed else "uploaded"
        else:
            state = "not uploaded"
        rows.append({"part": n, "planned": planned, "latest": latest, "filename": up.get(n, {}).get("filename"),
                     "seconds": up.get(n, {}).get("seconds"),
                     "pressedAt": recorded.get(n, {}).get("at") if (n in pressed or n in uncertain) else None,
                     "heardAt": on.get(n, {}).get("startedAt"), "state": state})
    return rows


def cmd_status(cfg, a):
    air_dir(a.episode)
    st = episode_status(a.episode)
    print("uploaded:", json.dumps(st["uploaded"]))
    if st.get("undo_failed"):
        print("WARNING:", leftover_warning(st), json.dumps(st["undo_failed"].get("parts")))
    print("pressed:", st["pressed_raw"] if st["pressed_raw"] is not None else "nothing")
    print("STOP:", st["stop"])
    h = st["holder"]
    print("in progress:", f"{h['what']} (pid {h['pid']})" if h else "none")
    if st["log"]:
        print("log tail:")
        print("".join(st["log_tail"]), end="")
    return 0


def resolve_today(cfg, a):
    """With --today, EPISODE is the folder holding one folder per air date; pick today's, in the station's zone."""
    if not a.today:
        return
    tz = air_cfg(cfg)["tz"]
    today = dt.datetime.now(tz).date().isoformat()
    cand = Path(a.episode).resolve() / today
    if not cand.is_dir():
        raise SystemExit(f"--today: no folder {cand}")
    a.episode = str(cand)


def cmd_dry_run(cfg, a):
    """Every check the run makes, once, now. No lock, no waiting, no press."""
    d = Path(a.episode).resolve() / "air"
    ac = air_cfg(cfg)
    tz = ac["tz"]
    issues, notes = [], []
    m = manifest(d) if d.exists() else None
    if not m:
        notes.append("nothing uploaded yet: run `air upload` next, then this dry run again to check the parts")
    else:
        today = dt.datetime.now(tz).date().isoformat()
        if m.get("undo_failed"):
            issues.append("the last upload was cancelled and not fully taken back: run `air cleanup`, then upload again")
        if m["air_date"] != today:
            notes.append(f"air date is {m['air_date']}; a run today ({today}) would refuse")
        if (d / "pressed.json").exists():
            issues.append("parts already pressed: a run would refuse")
    if (d / "STOP").exists():
        issues.append("a STOP file is present")
    if gate_on(cfg) and not m:
        problem = approval_problem(a.episode)
        if problem:
            notes.append(f"Human in the loop is on, and {problem}: upload will refuse until a person approves")
    try:
        if (public(cfg, "/schedule") or {}).get("override"):
            notes.append("a schedule override is on now (fine if it ends before the show)")
        show = (((public(cfg, "/now-playing") or {}).get("context") or {}).get("activeShow") or {}).get("id")
        if show != ac["show_id"]:
            notes.append(f"the show on air now is {show!r}; at air time it must be {ac['show_id']!r}")
    except Exception as e:
        issues.append(f"public reads failed: {redact(e)}")
    try:
        station = Subwave(cfg, "air")
        station.request("GET", "/dj/seam", timeout=20)
        if m:
            listed = {j.get("filename") for j in (station.request("GET", "/jingles") or {}).get("jingles", [])}
            gone = [p["filename"] for p in m["parts"] if p["filename"] not in listed]
            if gone:
                issues.append(f"uploaded parts missing from the station: {gone}")
    except SystemExit as e:
        issues.append(str(e))
    except Exception as e:
        issues.append(f"air token: {redact(e)}")
    for x in issues:
        print("PROBLEM:", x)
    for x in notes:
        print("note:", x)
    print("dry run: ok" if not issues else f"dry run: {len(issues)} problem(s)")
    return 1 if issues else 0


def cmd_run(cfg, a):
    if a.dry_run:
        return cmd_dry_run(cfg, a)
    d = air_dir(a.episode)
    ac = air_cfg(cfg)
    tz = ac["tz"]
    lock = EpisodeLock(d, "run")
    m = manifest(d)
    if not m:
        raise SystemExit("nothing uploaded for this episode")
    if m.get("undo_failed"):
        raise SystemExit("this upload was cancelled and couldn't be fully taken back: run `air cleanup`, then upload again")
    today = dt.datetime.now(tz).date()
    if m["air_date"] != today.isoformat():
        raise SystemExit(f"this episode is for {m['air_date']}; today is {today.isoformat()} ({tz.key})")
    pressed_file = d / "pressed.json"
    if pressed_file.exists():
        raise SystemExit(f"parts of this episode were already pressed ({pressed_file}). A run never presses a "
                         "part twice. Finish by hand, or make a new episode.")
    pressed = []
    station = Subwave(cfg, "air")

    def at(i, which):
        h, mi, *s = (int(x) for x in ac[which][i].split(":"))
        return dt.datetime.combine(today, dt.time(h, mi, s[0] if s else 0), tz).timestamp()

    def stop_file():
        if (d / "STOP").exists():
            raise Stop("STOP file")

    def seam():
        return station.request("GET", "/dj/seam", timeout=20) or {}

    def guard(i):
        stop_file()
        if (public(cfg, "/schedule") or {}).get("override"):
            raise Stop("a schedule override is on")
        show = (((public(cfg, "/now-playing") or {}).get("context") or {}).get("activeShow") or {}).get("id")
        if show != ac["show_id"]:
            raise Stop(f"the show on air is {show!r}, not {ac['show_id']!r}")
        if time.time() > at(i, "latest"):
            raise Stop(f"part {i + 1}: its latest start, {ac['latest'][i]}, has passed")
        stop_file()

    def wait_on_air(fn, pressed_ms):
        deadline = time.time() + ac["max_wait"]
        while time.time() < deadline:
            stop_file()
            j = (seam().get("markers") or {}).get("jingle") or {}
            if j.get("filename") == fn and (j.get("startedAt") or 0) >= pressed_ms - 2000:
                return j
            time.sleep(POLL)
        raise Stop(f"{fn} not heard on air within {ac['max_wait']} s")

    def wait_finished(j, known_seconds):
        length = max(float(j.get("durationSec") or 0), float(known_seconds or 0))
        if length <= 0:
            raise Stop("can't tell how long the part runs, so can't tell when it ends")
        end_ms = j["startedAt"] + (float(j.get("queuedSec") or 0) + length) * 1000
        give_up = end_ms / 1000 + ac["max_wait"]
        while True:
            s = seam()
            now_ms = s.get("asOf") if isinstance(s.get("asOf"), (int, float)) else time.time() * 1000
            if now_ms >= end_ms:
                return
            if time.time() > give_up:
                raise Stop("the part never reported finishing")
            stop_file()
            time.sleep(POLL)

    log(d, "run start", parts=len(m["parts"]), air_date=m["air_date"])
    try:
        for i, r in enumerate(m["parts"]):
            n, fn = r["part"], r["filename"]
            when = at(i, "times")
            while time.time() < when:
                stop_file()
                time.sleep(min(30, max(1, when - time.time())))
            guard(i)
            pressed.append({"part": n, "filename": fn, "at": time.time()})
            write_json(pressed_file, pressed)  # recorded before the press: a restart can never press it again
            stop_file()
            pressed_ms = int(time.time() * 1000)
            try:
                station.request("POST", station.jingle_path(fn) + "/play", body={}, timeout=30)
                log(d, "pressed", part=n, filename=fn)
            except HTTPFailure as e:
                if e.code == 409 and e.reason == "already-queued":
                    log(d, "already queued", part=n, filename=fn)
                elif e.code in (0, 502, 503, 504) or e.code >= 500:
                    log(d, "press uncertain: watching, not pressing again", part=n, error=str(e))
                else:
                    raise Stop(f"part {n}: the station refused to play it: {e}")
            except Exception as e:  # a timeout may have landed
                log(d, "press uncertain: watching, not pressing again", part=n, error=redact(e))
            j = wait_on_air(fn, pressed_ms)
            log(d, "ON AIR", part=n, startedAt=j.get("startedAt"), durationSec=j.get("durationSec"))
            wait_finished(j, r.get("seconds"))
            log(d, "finished", part=n)
    except Stop as e:
        log(d, "STOPPED", reason=str(e))
        if pressed and "not heard on air" in str(e):
            log(d, "WARNING", note="a pressed part was never heard: it may still be queued and could play late. "
                                   "Run `air cleanup` now, and tell the station's human; only a mixer restart "
                                   "clears the queue")
        return 1
    except BaseException as e:
        log(d, "STOPPED", reason=f"error: {redact(e)}")
        return 1
    log(d, "run done")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="crosstalk air")
    ap.add_argument("command", choices=["check", "ids", "approve", "upload", "run", "stop", "status", "cleanup"])
    ap.add_argument("episode", nargs="?")
    ap.add_argument("--dry-run", action="store_true", help="run only: every check once, now; no press, no waiting")
    ap.add_argument("--today", action="store_true",
                    help="run, status, stop: EPISODE is a folder of date folders (YYYY-MM-DD); use today's")
    ap.add_argument("--date", default=None, help="upload only: the air date, YYYY-MM-DD")
    ap.add_argument("--report", default=None, help="check only: also write each result to this file as JSON")
    ap.add_argument("--config", default=None)
    a = ap.parse_args(argv)
    if a.report and a.command != "check":
        ap.error("--report is for `check` only")
    if a.dry_run and a.command != "run":
        ap.error("--dry-run is for `run` only; nothing else has a dry run")
    if a.date and a.command != "upload":
        ap.error("--date is for `upload` only")
    cfg = config.load(a.config)
    if a.command not in ("check", "ids") and not a.episode:
        ap.error("EPISODE_DIR is required")
    if a.today:
        if a.command not in ("run", "status", "stop"):
            ap.error("--today is for run, status and stop")
        resolve_today(cfg, a)
    fn = {"check": cmd_check, "ids": cmd_ids, "approve": cmd_approve, "upload": cmd_upload, "run": cmd_run, "stop": cmd_stop,
          "status": cmd_status, "cleanup": cmd_cleanup}[a.command]
    return fn(cfg, a)


if __name__ == "__main__":
    sys.exit(main())
