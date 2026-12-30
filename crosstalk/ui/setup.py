# SPDX-License-Identifier: GPL-3.0-or-later
"""The Setup page: the README's setup, in its order, read from this machine, the config and the last checks.

Nothing here talks to the station. What only the station can tell (personas, voices, the jingle ratio, the clock)
comes from the reports `check --report` and `air check --report` leave in ui-jobs/, and only from the report of the
latest run: a run that didn't finish shows as that, never as the older answer.
"""
import importlib.metadata
import importlib.util
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import tomllib
import urllib.parse
from pathlib import Path

from .. import config
from . import editor

KIT = Path(__file__).resolve().parent.parent.parent
EXAMPLE = KIT / "crosstalk.example.toml"
REPORTS = {"check": "setup-check.json", "aircheck": "setup-air-check.json"}
CHECK_ACTIONS = {"check": ("selfcheck", "say"), "aircheck": ("aircheck", "check")}   # "check": the Episodes page's air check
MAX_REPORT = 1024 * 1024
MAX_LINE = 200
TAKES = "check-voices"
MACHINE_SECONDS = 60
STEPS = 6

_machine = (0.0, None)
_machine_lock = threading.Lock()


def _version_of(path):
    try:
        out = subprocess.run([path, "-version"], capture_output=True, text=True, timeout=5,
                             stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"version\s+(\S+)", out)
    return m.group(1) if m else None


def machine():
    """ffmpeg, ffprobe, numpy and Python: where each is and its version. Looked up at most once a minute."""
    global _machine
    with _machine_lock:
        at, rows = _machine
        if rows is not None and time.monotonic() - at < MACHINE_SECONDS:
            return rows
        rows = []
        for tool in ("ffmpeg", "ffprobe"):
            path = shutil.which(tool)
            rows.append({"tool": tool, "path": path, "version": _version_of(path) if path else None, "ok": bool(path),
                         "fix": None if path else f"install ffmpeg (it brings {tool})"})
        spec = importlib.util.find_spec("numpy")
        try:
            ver = importlib.metadata.version("numpy") if spec else None
        except importlib.metadata.PackageNotFoundError:
            ver = None
        where = str(Path(spec.origin).parent) if spec and spec.origin else None
        rows.append({"tool": "numpy", "path": where, "version": ver, "ok": bool(spec),
                     "fix": None if spec else f"install numpy for {sys.executable}"})
        new_enough = sys.version_info >= (3, 11)
        rows.append({"tool": "Python", "path": sys.executable, "version": platform.python_version(), "ok": new_enough,
                     "fix": None if new_enough else "the kit needs Python 3.11 or newer"})
        _machine = (time.monotonic(), rows)
        return rows


def table(d, key):
    """D[KEY] when it is a table, else {}: a config of the wrong shape never trips the page."""
    v = d.get(key) if isinstance(d, dict) else None
    return v if isinstance(v, dict) else {}


def value_of(cfg, dotted):
    return _value(cfg, dotted)


def _value(cfg, dotted):
    v = cfg
    for k in dotted.split("."):
        v = v.get(k) if isinstance(v, dict) else None
    return v


def _no_login(url):
    """A URL without any user:password in it."""
    try:
        u = urllib.parse.urlsplit(url)
        host = f"[{u.hostname}]" if ":" in (u.hostname or "") else (u.hostname or "")
        # no user:password, and no query (a key can ride there): shown, never sent anywhere
        return urllib.parse.urlunsplit((u.scheme, host + (f":{u.port}" if u.port else ""), u.path, "", ""))
    except (ValueError, TypeError):
        return "(not a URL)"


def _secs(clock):
    """HH:MM or HH:MM:SS as seconds after midnight, or None."""
    m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", str(clock))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59 or int(m.group(3) or 0) > 59:
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3) or 0)


def config_rows(cfg):
    """The keys a first show needs, each with its value and whether it is set."""
    out = []
    for keys in (("station.api",), ("show.show_id", "show.anchor"), ("writer.url", "writer.model"),
                 ("air.timezone", "air.part_times")):
        vals = [_no_login(v) if k.endswith((".api", ".url")) and isinstance(v, str) else v
                for k, v in ((k, _value(cfg, k)) for k in keys)]
        shown = " · ".join(", ".join(map(str, v)) if isinstance(v, list) else str(v) for v in vals if v not in (None, ""))
        out.append({"key": " · ".join(keys), "value": shown,
                    "ok": all(v not in (None, "", []) and not (isinstance(v, str) and not v.strip()) for v in vals)})
    times, latest = _value(cfg, "air.part_times"), _value(cfg, "air.latest_start")
    starts = [_secs(x) for x in times] if isinstance(times, list) else []
    pairs_ok = isinstance(latest, list) and len(latest) == len(starts) > 0 and None not in starts and \
        starts == sorted(starts) and len(set(starts)) == len(starts) and \
        all(_secs(late) is not None and _secs(late) >= start for start, late in zip(starts, latest))
    out.append({"key": "air.latest_start", "value": ", ".join(map(str, latest)) if isinstance(latest, list) else "",
                "ok": pairs_ok})
    cast = cfg.get("cast") or {}
    out.insert(2, {"key": "[cast.*]", "value": ", ".join(cast), "ok": bool(cast)})
    return out


TOKEN_TEXT = re.compile(r"[\x21-\x7e]+")     # what a login can carry (config._clean)


def pair_key(cfg):
    """Names the station a pairing code is for: the Pair dialog carries it, and a dialog opened before the station
    address changed is refused."""
    import hashlib
    return hashlib.sha256(str(table(cfg, "station").get("api", "")).encode()).hexdigest()


def pair_problem(cfg, path, episodes):
    """Why the page won't pair into PATH (None when it will): only a .token file, never inside the episodes folder."""
    dest = os.path.realpath(path)
    eps = os.path.realpath(episodes) if episodes else None
    if not dest.endswith(".token") or (eps and os.path.commonpath([dest, eps]) == eps):
        return "the page pairs only into a .token file outside the episodes folder (the example's secrets/prep.token)"
    return None


def login(cfg, kind, episodes=None):
    """One operator token's state, from the environment or its file. The file is read only to see that it isn't
    blank; the token never leaves this function."""
    st = table(cfg, "station")
    env, key = ("SUBWAVE_AIR_TOKEN", "air_token_file") if kind == "air" else ("SUBWAVE_TOKEN", "token_file")
    row = {"kind": kind, "key": f"station.{key}", "file": st.get(key) if isinstance(st.get(key), str) else None,
           "ok": False, "canPair": False, "state": ""}
    f = row["file"]
    if f and len(f) >= 16 and "/" not in f and "." not in f:      # a token pasted where its file's name goes
        return dict(row, file="(hidden)", state=f"{row['key']} looks like a token, not a file name: put the token in "
                                                "a file and name the file")
    if os.environ.get(env):
        if not TOKEN_TEXT.fullmatch(os.environ[env]):
            return dict(row, state=f"{env} has spaces or other characters a login can't carry")
        return dict(row, ok=True, state=f"from {env} (environment)")
    if not row["file"]:
        fallback = None
        if kind == "prep":            # the kit falls back to the admin login only when no token file is named
            try:
                config.admin_login(cfg)
                fallback = "admin login (fallback)"
            except (SystemExit, OSError, ValueError, UnicodeDecodeError, RuntimeError):
                pass
        return dict(row, ok=bool(fallback), state=fallback or f"set {row['key']} in the config first")
    try:
        p = config.path_of(cfg, row["file"])
    except RuntimeError:
        return dict(row, state=f"can't find {row['file']}: no such home folder")
    try:
        s = os.lstat(p)
    except ValueError:
        return dict(row, state=f"{row['file']} is not a usable path")
    except FileNotFoundError:
        why = pair_problem(cfg, p, episodes)
        return dict(row, canPair=not why, state="not paired" + (f": {why}" if why else ""))
    except OSError as e:
        return dict(row, state=f"can't read it: {e.strerror or e}")
    if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid():
        return dict(row, state="not a plain file you own")
    if s.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        return dict(row, state=f"readable by others: chmod 600 {row['file']}")
    try:
        held = config.read_secret_file(p)       # read here only to see that it is usable; never sent on
    except (SystemExit, OSError, UnicodeDecodeError) as e:
        return dict(row, state=f"can't read it: {e}")
    if not held:
        return dict(row, state="empty: delete it, then pair again")
    if not TOKEN_TEXT.fullmatch(held):
        return dict(row, state="holds spaces or other characters a login can't carry (a 'Bearer ' prefix?)")
    return dict(row, ok=True, state=f"paired · mode {stat.S_IMODE(s.st_mode):o}")


def _open_in(root, folder, name):
    """A file in ROOT/FOLDER opened for reading with neither the folder nor the file followed if a link: (fd) or
    None. The folder is opened first and the file through it, so a swap after the check can't redirect the read."""
    try:
        dfd = os.open(Path(root) / folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
    except OSError:
        return None
    finally:
        os.close(dfd)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        return None
    return fd


def read_report(cfg, root, which, jobs):
    """The latest run of CHECK or AIRCHECK and its report: (report, run, why). The report counts only when it names
    that very run, is complete, and was made on the config as it is now; otherwise it is None and WHY says so."""
    run = jobs.latest(CHECK_ACTIONS[which])
    if not run:
        return None, None, "not run yet"
    if not run.get("ended"):
        return None, run, "running"
    fd = _open_in(root, "ui-jobs", REPORTS[which])
    if fd is None:
        return None, run, "didn't finish its report: see its output"
    with os.fdopen(fd, "rb") as fh:
        raw = fh.read(MAX_REPORT + 1)
    try:
        rep = json.loads(raw) if len(raw) <= MAX_REPORT else None
    except (ValueError, UnicodeDecodeError):
        rep = None
    if not _well_formed(rep, which, cfg) or rep.get("job") != run.get("name") or rep.get("complete") is not True:
        return None, run, "didn't finish its report: see its output"
    if rep.get("fingerprint") != config.fingerprint(cfg):
        return None, run, "the config changed since: run it again"
    rep = dict(rep, failed=bool(rep.get("failed")) or run.get("code") != 0)
    return rep, run, None


def _well_formed(rep, which, cfg=None):
    """A report the page can read without tripping: the fields it uses have the types it expects, and every row an
    air check always makes is there."""
    if not isinstance(rep, dict) or not isinstance(rep.get("rows"), list) or not rep["rows"]:
        return False
    if not all(isinstance(r, dict) and isinstance(r.get("ok"), bool) for r in rep["rows"]):
        return False
    if not isinstance(rep.get("failed"), bool):
        return False
    if which == "aircheck":
        keys = [r.get("key") for r in rep["rows"]]
        if not all(isinstance(k, str) for k in keys) or not {k for k, _, _ in STATION_ROWS[:5]} <= set(keys):
            return False
        if keys.count("clock") + keys.count("air_token") != 1:     # air check always says one or the other
            return False
    else:
        if not isinstance(rep.get("hosts"), dict) or set(rep["hosts"]) != set(table(cfg, "cast")):
            return False               # one entry per configured host
        names = [r.get("name") for r in rep["rows"]]
        if not all(isinstance(n, str) for n in names):
            return False
        if not all(isinstance(h, dict) and isinstance(h.get("ok"), bool) and isinstance(h.get("persona"), str)
                   for h in rep["hosts"].values()):
            return False
        if table(cfg, "show").get("house_rules_file") and "house rules" not in names:
            return False
        need = ["ffmpeg", "ears (optional)"] + [f"{w} {t}" for t in table(cfg, "cast") for w in ("character note", "voice")]
        if not set(need) <= set(names) or not any(n in ("station API", "station login") for n in names) \
                or not any(n in ("writer model server", "writer") for n in names):
            return False
    if rep.get("failed") is False and not all(r["ok"] for r in rep["rows"]):
        return False                     # says it passed while a row failed: not to be believed
    if "hosts" in rep and not (isinstance(rep["hosts"], dict) and all(isinstance(h, dict) for h in rep["hosts"].values())):
        return False
    said = rep.get("said")
    if said is not None and not (isinstance(said, dict) and isinstance(said.get("files"), dict)
                                 and all(isinstance(f, dict) for f in said["files"].values())):
        return False
    return isinstance(rep.get("started", 0), (int, float))


def report_path(root, which):
    return Path(root) / "ui-jobs" / REPORTS[which]


def open_take(root, tag):
    """check-voices/<tag>.wav for reading, or None."""
    return _open_in(root, TAKES, f"{tag.lower()}.wav")


def current_take(root, tag, check):
    """This host's take, open, if it is exactly the file the latest complete check recorded (same inode, size and
    time); else None. A take made or changed by anything else doesn't count and doesn't play."""
    said = (check or {}).get("said")
    want = (said or {}).get("files", {}).get(tag) if isinstance(said, dict) else None
    if not isinstance(want, dict):
        return None
    fd = open_take(root, tag)
    if fd is None:
        return None
    s = os.fstat(fd)
    if (s.st_ino, s.st_size, s.st_mtime_ns) != (want.get("ino"), want.get("size"), want.get("mtime_ns")):
        os.close(fd)
        return None
    return fd


def take_time(root, tag, check):
    fd = current_take(root, tag, check)
    if fd is None:
        return None
    try:
        return os.fstat(fd).st_mtime
    finally:
        os.close(fd)


EDITABLE_NOTES = (".md", ".txt")
NOT_NOTES = ("ui-jobs", "check-voices", "secrets")


def inside(cfg, rel, also=()):
    """REL from the config as a note or rules file the page may edit: inside the config's folder, a .md or .txt file,
    not in the kit's working folders and not one of the login files. Else None."""
    if not isinstance(rel, str) or not rel or ".." in Path(rel).parts:
        return None                      # a .. after a linked folder means something else to the writer
    root = os.path.normpath(str(cfg.get("_root") or ""))
    if not root:
        return None
    try:                                 # resolved exactly as the writer resolves it (./~/x is the home folder)
        target = os.path.normpath(str(config.path_of(cfg, rel)))
    except RuntimeError:
        return None                      # ~someone who doesn't exist
    if not Path(rel).parts or (Path(rel).parts[0].startswith("~") and not os.path.isabs(target)):
        return None                      # a home the writer can't expand either
    if os.path.commonpath([target, root]) != root or target == root:
        return None
    norm = os.path.relpath(target, root)
    try:
        editor.check_rel(norm)
    except ValueError:
        return None
    if not norm.lower().endswith(EDITABLE_NOTES) or Path(norm).parts[0] in NOT_NOTES:
        return None
    target = os.path.join(root, norm)
    real_root = os.path.realpath(root)
    if os.path.commonpath([os.path.realpath(target), real_root]) != real_root:
        return None                      # through a link to somewhere outside
    walked = root
    for part in Path(norm).parts:        # no linked folder (or file) on the way, wherever it points
        walked = os.path.join(walked, part)
        if os.path.islink(walked):
            return None
    for f in protected(cfg) + [str(x) for x in also if x]:
        if os.path.realpath(f) == os.path.realpath(target) or _same_file(f, target):
            return None
    return norm


def protected(cfg):
    """Files the page never opens as a note: the config itself and every login file it names."""
    st = table(cfg, "station")
    out = [str(cfg["_path"])] if cfg.get("_path") else []
    for f in [st.get(k) for k in ("token_file", "air_token_file", "admin_env_file")] + \
             [table(cfg, "ui").get("password_file")]:
        if isinstance(f, str) and f:
            try:
                out.append(str(config.path_of(cfg, f)))
            except RuntimeError:          # ~someone who doesn't exist
                pass
    return out


def _same_file(a, b):
    """True when A and B are one file (a hard link, or a path through a linked folder)."""
    try:
        return os.path.samefile(a, b)
    except (OSError, ValueError):
        return False


def hosts(cfg, root, check):
    rep = (check or {}).get("hosts") or {}
    out = []
    for tag, h in (cfg.get("cast") or {}).items():
        note = h.get("soul_file")
        try:
            note_ok = isinstance(note, str) and bool(note) and config.path_of(cfg, note).is_file()
        except (RuntimeError, OSError):        # ~someone who doesn't exist
            note_ok = False
        r = rep.get(tag) if isinstance(rep.get(tag), dict) else {}
        out.append({"tag": tag, "name": h.get("name") or "", "anchor": tag == (cfg.get("show") or {}).get("anchor"),
                    "persona": h.get("persona") or "", "onStation": r.get("on_station"),
                    "voiceOk": r.get("ok"), "engine": r.get("engine"), "voice": r.get("voice"),
                    "voiceProblem": r.get("detail") or "", "note": note if isinstance(note, str) else "",
                    "noteOk": note_ok, "noteEditable": bool(inside(cfg, note)),
                    "take": take_time(root, tag, check)})
    return out


STATION_ROWS = (
    ("jingle_ratio", "Automatic jingles off (jingle ratio 0)", "air check reads it"),
    ("show", "The show is on the station", "air check reads it"),
    ("persona", "Its silent host persona (show.persona_id), if set", "air check reads it"),
    ("public_schedule", "The schedule reads without a login", "air check reads it"),
    ("public_now_playing", "Now playing reads without a login", "air check reads it"),
    ("clock", "This machine's clock within 5 s of the station's", "air check compares them"),
)
YOURS = (
    "Mixer restarted after setting the ratio",
    "Banter, talk pauses, requests and segments off in the show",
    "A maximum track length for the show (we use 7 minutes)",
)


def station_rows(air):
    got = {r.get("key"): r for r in (air or {}).get("rows") or [] if isinstance(r, dict)}
    rows = []
    for key, what, how in STATION_ROWS:
        r = got.get(key)
        rows.append({"what": what, "how": how, "state": None if not air else ("ok" if r and r.get("ok") else
                                                                              "unknown" if not r else "problem"),
                     "problem": (r or {}).get("problem") or ""})
    if air and got.get("air_token"):
        rows.append({"what": "The air token reads the station", "how": "air check uses it",
                     "state": "problem", "problem": got["air_token"].get("problem") or ""})
    rows += [{"what": w, "how": "can't tell: your step", "state": "yours", "problem": ""} for w in YOURS]
    return rows


def logins_exist(cfg):
    """Whether this machine holds any login the kit would send: a token or admin login in the environment, the
    writer's key, or a token or admin login file the config names. While none does, the page may still say where
    logins go; once one does, a person changes that in a text editor."""
    names = ["SUBWAVE_TOKEN", "SUBWAVE_AIR_TOKEN", "SUBWAVE_ADMIN_PASS"]
    key_env = table(cfg, "writer").get("api_key_env")
    if isinstance(key_env, str) and key_env:
        names.append(key_env)
    if any(os.environ.get(n) for n in names):
        return True
    st = table(cfg, "station")
    for k in ("token_file", "air_token_file", "admin_env_file"):
        f = st.get(k)
        if isinstance(f, str) and f:
            try:
                if os.path.lexists(config.path_of(cfg, f)):
                    return True
            except RuntimeError:
                return True              # can't tell: treat it as held
    return False


def gather(cfg, root, jobs, problem=None, setup_only=False, episodes=None):
    """Everything the Setup page shows, and the count of steps ready."""
    mach = machine()
    out = {"setupOnly": setup_only, "configFile": str(cfg.get("_path") or ""), "configProblem": problem,
           "configExists": bool(cfg.get("_path")) and Path(cfg["_path"]).is_file(),
           "example": EXAMPLE.is_file(), "machine": mach}
    ready = [all(r["ok"] for r in mach)]
    if setup_only:
        out.update(steps=[ready[0]] + [False] * (STEPS - 1), ready=int(ready[0]), of=STEPS)
        return out
    check, check_run, check_why = read_report(cfg, root, "check", jobs)
    air, air_run, air_why = read_report(cfg, root, "aircheck", jobs)
    out["config"] = config_rows(cfg)
    ready.append(problem is None and all(r["ok"] for r in out["config"]))
    out["logins"] = [login(cfg, "prep", episodes), login(cfg, "air", episodes)]
    if problem:                          # the page won't pair while the config on disk is refused
        out["logins"] = [dict(r, canPair=False) for r in out["logins"]]
    out["pairKey"] = pair_key(cfg)
    ready.append(all(r["ok"] for r in out["logins"]))
    out["hosts"] = hosts(cfg, root, check)
    out["said"] = (check or {}).get("said") if isinstance((check or {}).get("said"), dict) else None
    ready.append(bool(out["hosts"]) and bool(check) and not check.get("failed")
                 and all(h["noteOk"] and h["voiceOk"] for h in out["hosts"]))
    out["station"] = station_rows(air)
    ready.append(bool(air) and not air.get("failed"))
    out["checks"] = {"check": _run_out(check_run, check, check_why), "aircheck": _run_out(air_run, air, air_why)}
    ready.append(bool(check) and not check.get("failed") and bool(air) and not air.get("failed"))
    rules = (cfg.get("show") or {}).get("house_rules_file")
    out["rules"] = {"file": rules if isinstance(rules, str) else "", "editable": bool(inside(cfg, rules))}
    out.update(steps=ready, ready=sum(ready), of=STEPS)
    return out


def summary(cfg, root, jobs, problem=None, setup_only=False, episodes=None):
    g = gather(cfg, root, jobs, problem, setup_only, episodes)
    return {"ready": g["ready"], "of": g["of"], "setupOnly": setup_only}


def _run_out(run, rep, why):
    if not run:
        return None
    return {"name": run.get("name"), "label": run.get("label"), "started": run.get("started"),
            "ended": run.get("ended"), "code": run.get("code"), "reported": rep is not None,
            "failed": (rep or {}).get("failed"), "why": why}


def check_toml(text):
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"not saved: this isn't TOML ({e})")


def load_problem(path):
    """Why the config at PATH doesn't load, or None."""
    try:
        config.load(path)
        return None
    except (SystemExit, OSError, ValueError, TypeError, AttributeError) as e:
        return str(e) or type(e).__name__


def check_line(text):
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_LINE or not text.isprintable():
        raise ValueError(f"a test line is one line of text, at most {MAX_LINE} characters")
    return text.strip()
