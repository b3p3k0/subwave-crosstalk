# SPDX-License-Identifier: GPL-3.0-or-later
"""The page's actions: each one runs a `python3 -m crosstalk ...` command as a child process, the same command a
producer would type, so there is one path to air and it is the one we test.

One action at a time for the whole page (writing and recording share the machine; a station has one desk). Each
action leaves two files in `ui-jobs/` beside the config: NAME.log (everything the command printed) and NAME.json
(the command, start, end, exit code). The history outlives a restart of the page, and a command still running
when the page restarts is picked up again.
"""
import datetime as dt
import json
import os
import re
import secrets
import signal
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent.parent     # the folder that holds the crosstalk package
KILL_AFTER = 20            # seconds from Ctrl-C to a kill, when the command hasn't stopped
NO_KILL = ("upload", "cleanup")   # these talk to the station and tidy up after a Ctrl-C: never cut short
TAIL = 64 * 1024           # bytes of output the page gets per read
MAX_SCRUB = 16 * 1024 * 1024   # a finished log bigger than this is left as it is (the page still redacts its reads)
MAX_HISTORY = 50
NAME = re.compile(r"\d{8}-\d{6}-\d{3}-[a-z]+")


class Busy(Exception):
    pass


def _start_ticks(pid):
    """The process's start time in clock ticks (Linux), so a reused pid is never taken for our child."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        return int(stat.rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def _alive(rec):
    """The recorded process is still the one we started: same pid and same start time. Without a recorded start
    time we can't tell a reused pid from ours, so it counts as gone."""
    pid, want = rec.get("pid"), rec.get("ticks")
    if not isinstance(pid, int) or pid <= 0 or want is None:
        return False
    return _start_ticks(pid) == want


class Jobs:
    def __init__(self, cfg, scrub=None):
        self.cfg = cfg
        self.scrub = scrub         # takes secrets out of a finished job's log, on disk
        self.root = Path(cfg["_root"])
        self.dir = self.root / "ui-jobs"
        self.lock = threading.Lock()
        self.current = None        # the record of the action running now
        self.proc = None
        self._adopt()

    # -- files

    def _folder(self):
        """ui-jobs/, made if missing, never a link."""
        if self.dir.is_symlink() or (self.dir.exists() and not self.dir.is_dir()):
            raise OSError(f"{self.dir.name}/ is a link or a file: not writing through it")
        self.dir.mkdir(exist_ok=True)
        return self.dir

    def _write(self, rec):
        d = self._folder()
        tmp = d / f".{rec['name']}.{secrets.token_hex(4)}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(rec) + "\n")
        os.replace(tmp, d / f"{rec['name']}.json")

    def _read(self, name):
        if not NAME.fullmatch(name or "") or self.dir.is_symlink():
            return None
        p = self.dir / f"{name}.json"
        if p.is_symlink() or not p.is_file():
            return None
        try:
            rec = json.loads(p.read_text())
        except (OSError, ValueError, UnicodeDecodeError):
            return None
        return rec if isinstance(rec, dict) and rec.get("name") == name else None

    def _adopt(self):
        """After a restart: a command still running is the current action again; one that ended while the page
        was away is recorded as ended, exit unknown."""
        if self.dir.is_symlink() or not self.dir.is_dir():
            return
        for p in sorted(self.dir.glob("*.json")):
            rec = self._read(p.stem)
            if rec and rec.get("ended"):
                self._scrub_log(rec["name"])     # finished while the page was away, or before scrubbing existed
            if not rec or rec.get("ended"):
                continue
            if _alive(rec) and self.current is None:
                self.current = rec
                threading.Thread(target=self._watch_orphan, args=(rec,), daemon=True).start()
            else:
                rec.update(ended=time.time(), code=None, note="ended while the page was away; exit unknown")
                self._write(rec)
                self._scrub_log(rec["name"])

    # -- running

    def start(self, action, label, args, episode="", config=True, stdin_text=None, env=None):
        """Run `python3 -m crosstalk ARGS [--config PATH]` in the config's folder. Raises Busy when an action
        is already running. STDIN_TEXT (a pairing code) goes to the command's standard input: never on its
        command line, in its record or in its log."""
        with self.lock:
            if self.current and not self.current.get("ended"):
                raise Busy(f"{self.current['label']} is still running: wait for it, or cancel it")
            now = dt.datetime.now()
            name = f"{now:%Y%m%d-%H%M%S}-{now.microsecond // 1000:03d}-{action}"
            argv = self._argv(args, config)
            env = dict(os.environ, PYTHONUNBUFFERED="1", CROSSTALK_JOB=name,     # a report names the run it belongs to
                       PYTHONPATH=os.pathsep.join(x for x in (str(KIT), os.environ.get("PYTHONPATH")) if x),
                       **(env or {}))
            rec = {"name": name, "action": action, "label": label, "episode": episode,
                   "command": self.shown(argv), "started": time.time(), "ended": None, "code": None,
                   "pid": None, "ticks": None, "cancelled": False}
            self._write(rec)                 # recorded before it starts: nothing runs that the page can't see
            try:
                fd = os.open(self.dir / f"{name}.log", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
                with os.fdopen(fd, "wb") as log:
                    proc = subprocess.Popen(argv, cwd=self.root,
                                            stdin=subprocess.DEVNULL if stdin_text is None else subprocess.PIPE,
                                            stdout=log, stderr=subprocess.STDOUT, env=env, start_new_session=True)
                if stdin_text is not None:
                    try:
                        proc.stdin.write(stdin_text.encode() + b"\n")
                    except OSError:
                        pass                 # it ended already: its log says why
                    finally:
                        try:
                            proc.stdin.close()
                        except OSError:
                            pass
            except OSError as e:
                rec.update(ended=time.time(), note=f"couldn't start: {e.strerror or e}")
                self._write(rec)
                raise
            rec.update(pid=proc.pid, ticks=_start_ticks(proc.pid))
            try:
                self._write(rec)
            except OSError as e:             # a run the record can't find after a restart is a run nobody sees
                if action in NO_KILL:
                    # Never killed: a Ctrl-C, so it takes back anything it sent. Watched from memory till it ends.
                    try:
                        os.killpg(proc.pid, signal.SIGINT)
                    except OSError:
                        pass
                    rec.update(cancelled=True, note=f"cancelled at once: couldn't record it ({e.strerror or e})")
                    self.current, self.proc = rec, proc
                    threading.Thread(target=self._wait, args=(rec, proc), daemon=True).start()
                    raise
                proc.kill()
                proc.wait()
                rec.update(ended=time.time(), code=None, note=f"stopped at once: couldn't record it ({e.strerror or e})")
                try:
                    self._write(rec)
                except OSError:
                    pass
                raise
            self.current, self.proc = rec, proc
        threading.Thread(target=self._wait, args=(rec, proc), daemon=True).start()
        return dict(rec)

    def _argv(self, args, config):
        # -P: the config's folder is never searched for modules, so a stray crosstalk/ there can't stand in
        argv = [sys.executable, "-P", "-m", "crosstalk", *[str(a) for a in args]]
        return argv + ["--config", str(self.cfg["_path"])] if config else argv

    def _scrub_log(self, name):
        """Rewrite a finished job's log with this machine's secrets taken out, so no later read (after a restart,
        with a different config) can show one."""
        if not self.scrub or self.dir.is_symlink():
            return
        p = self.dir / f"{name}.log"
        try:
            fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as f:
                if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                    return
                raw = f.read(MAX_SCRUB + 1)
            if len(raw) > MAX_SCRUB:
                return
            try:
                clean = self.scrub(raw.decode("utf-8", "replace")).encode()
            except Exception:            # a bad config must never keep a finished job from being recorded
                return
            if clean == raw:
                return
            tmp = self.dir / f".{name}.{secrets.token_hex(4)}.tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(clean)
            os.replace(tmp, p)
        except OSError:
            pass

    def _finish(self, rec, code):
        try:
            self._scrub_log(rec["name"])
        except Exception:
            pass
        with self.lock:
            rec.update(ended=time.time(), code=code)
            if rec is self.current:
                self.proc = None
            try:
                self._write(rec)
            except OSError:
                pass

    def _wait(self, rec, proc):
        self._finish(rec, proc.wait())

    def _watch_orphan(self, rec):
        while _alive(rec):
            time.sleep(2)
        rec["note"] = "ended while the page was away; exit unknown"
        self._finish(rec, None)

    def cancel(self, name, force=False):
        """Ctrl-C to the command's process group, so its own clean-up runs (an upload takes back what it sent);
        a kill KILL_AFTER seconds later if it hasn't ended."""
        with self.lock:
            rec = self.current
            if not rec or rec["name"] != name or rec.get("ended"):
                return False
            ours = self.proc is not None and self.proc.pid == rec.get("pid") and self.proc.poll() is None
            if not (ours or _alive(rec)):
                return False
            pgid = rec["pid"]
            if rec.get("cancelled"):
                # Stop, after a Cancel: upload and clean up are tidying up on the station and are left to finish;
                # anything else that hasn't stopped (or lost its kill timer to a restart of the page) is killed,
                # but only when the person asked for that (force), never as a second plain Cancel.
                if rec.get("action") in NO_KILL or not force:
                    return False
                try:
                    os.killpg(pgid, signal.SIGKILL)
                except OSError:
                    return False
                return True
            try:
                os.killpg(pgid, signal.SIGINT)
            except OSError:
                return False
            rec["cancelled"] = True
            try:
                self._write(rec)
            except OSError:
                pass
        if rec.get("action") in NO_KILL:
            return True

        def still_ours():
            return not rec.get("ended") and (ours and self.proc is not None and self.proc.poll() is None
                                             or not ours and _alive(rec))

        def later():
            deadline = time.time() + KILL_AFTER
            while time.time() < deadline:
                if not still_ours():
                    return
                time.sleep(0.5)
            if still_ours():
                try:
                    os.killpg(pgid, signal.SIGKILL)
                except OSError:
                    pass
        threading.Thread(target=later, daemon=True).start()
        return True

    # -- reading

    def shown(self, argv):
        """The command as the page shows it: paths under the config's folder relative to it."""
        root = str(self.root) + os.sep
        out = []
        for a in argv:
            a = str(a)
            if a == sys.executable:
                a = "python3"
            if a == "-P":
                continue                 # how it is started, not what it does
            out.append(a[len(root):] if a.startswith(root) else a)
        return " ".join(out)

    def output(self, name, tail=TAIL):
        """The end of an action's log: (text, cut), where cut says the start was left off."""
        p = self.dir / f"{name}.log"
        if not NAME.fullmatch(name or "") or self.dir.is_symlink():
            return "", False
        try:
            fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            return "", False
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return "", False
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - tail))
            data = f.read(tail)
        text = data.decode("utf-8", "replace")
        if size > tail:
            text = text.split("\n", 1)[-1]
        return text.replace(str(self.root) + os.sep, ""), size > tail

    def record(self, name):
        with self.lock:
            if self.current and self.current["name"] == name:
                return dict(self.current)
        return self._read(name)

    def running(self):
        with self.lock:
            return dict(self.current) if self.current and not self.current.get("ended") else None

    def latest(self, actions):
        """The newest record of any of ACTIONS, or None."""
        if self.dir.is_symlink() or not self.dir.is_dir():
            return None
        for n in sorted((p.stem for p in self.dir.glob("*.json") if NAME.fullmatch(p.stem)), reverse=True):
            if n.rsplit("-", 1)[-1] in actions:
                rec = self.record(n)
                if rec and rec.get("action") in actions:
                    return rec
                # the newest run of these can't be read: it is still the newest, never an older one in its place
                return {"name": n, "action": n.rsplit("-", 1)[-1], "label": "an unreadable run", "ended": True,
                        "code": None, "started": None}
        return None

    def history(self, episode=None, limit=MAX_HISTORY):
        if self.dir.is_symlink() or not self.dir.is_dir():
            return []
        names = sorted((p.stem for p in self.dir.glob("*.json") if NAME.fullmatch(p.stem)), reverse=True)
        out = []
        for n in names:
            rec = self.record(n)
            if rec and (episode is None or rec.get("episode") == episode):
                out.append(rec)
                if len(out) >= limit:
                    break
        return out
