# SPDX-License-Identifier: GPL-3.0-or-later
"""The page's plain text editor: the few files a person edits by hand in an episode folder.

A file is read whole (strict UTF-8, at most MAX_EDIT bytes) with a version, its checksum. A save names the version it
started from and is refused when the file has changed since, because the producer may be writing it too. Saves from
the page take a lock per file; the producer takes none, so a write of theirs landing between our check and our rename
can still be replaced (a window of milliseconds). Writes are atomic (a temporary file, then a rename), made through
folder handles opened without following links, so never through a link and never outside the episode folder.
"""
import errno
import hashlib
import json
import os
import re
import secrets
import stat
import threading
from pathlib import Path

MAX_EDIT = 256 * 1024
EDITABLE = re.compile(r"PLAN\.md|FACTS\.md|EDIT-NOTES\.md|plans/part([1-9]\d?)\.json|script/part([1-9]\d?)\.txt",
                      re.ASCII)
MAX_PART = 40


class Conflict(Exception):
    pass


def version_of(data):
    return hashlib.sha256(data).hexdigest()


def check_name(rel):
    m = EDITABLE.fullmatch(rel or "")
    if not m:
        raise ValueError("the page edits PLAN.md, FACTS.md, EDIT-NOTES.md, plans/partN.json and script/partN.txt only")
    n = int(m.group(1) or m.group(2) or 0)
    if n > MAX_PART:
        raise ValueError(f"at most {MAX_PART} parts")
    return n


DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_locks = {}
_locks_lock = threading.Lock()


def _lock_for(key):
    with _locks_lock:
        return _locks.setdefault(key, threading.Lock())


def _open_dir(ep, rel, create=False):
    """A handle on the folder REL lives in, opened one step at a time without following a link, so a folder
    swapped for a link while we work is never written through. None when it doesn't exist and CREATE is off."""
    try:
        fd = os.open(ep, DIR_FLAGS)
    except OSError:
        raise ValueError("the episode folder is missing or a link")
    for name in Path(rel).parts[:-1]:
        try:
            nfd = os.open(name, DIR_FLAGS, dir_fd=fd)
        except FileNotFoundError:
            if not create:
                os.close(fd)
                return None
            try:
                os.mkdir(name, 0o755, dir_fd=fd)
                nfd = os.open(name, DIR_FLAGS, dir_fd=fd)
            except OSError:
                os.close(fd)
                raise ValueError(f"{name}/ is a link or a file: not writing through it")
        except OSError:
            os.close(fd)
            raise ValueError(f"{name}/ is a link or a file: not writing through it")
        os.close(fd)
        fd = nfd
    return fd


def _read_at(dfd, rel):
    name = Path(rel).name
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
    except FileNotFoundError:
        return None, None
    except OSError as e:
        if e.errno == errno.ELOOP:
            raise ValueError(f"{rel} is a link: the page doesn't follow it")
        raise ValueError(f"{rel}: can't read it ({e.strerror or e})")
    with os.fdopen(fd, "rb") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            raise ValueError(f"{rel} is not a plain file")
        raw = fh.read(MAX_EDIT + 1)
    if len(raw) > MAX_EDIT:
        raise ValueError(f"{rel} is bigger than {MAX_EDIT // 1024} KB: edit it outside the page")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{rel} is not UTF-8 text: edit it outside the page")
    return text, version_of(raw)


def check_rel(rel):
    """A path inside a folder, as the config names a character note: relative, no .. and no hidden parts."""
    if not isinstance(rel, str) or not rel or "\\" in rel or "\0" in rel:
        raise ValueError("not a file the page edits")
    parts = Path(rel).parts
    if Path(rel).is_absolute() or any(x in ("", ".", "..") or x.startswith(".") for x in parts):
        raise ValueError(f"{rel}: the page edits files inside the config's folder only")
    return rel


def read(ep, rel):
    """(text, version) for EP/REL, or (None, None) when it doesn't exist yet."""
    check_name(rel)
    return read_in(ep, rel)


def read_in(ep, rel):
    """(text, version) for any file REL inside the folder EP, checked with check_rel."""
    check_rel(rel)
    dfd = _open_dir(ep, rel)
    if dfd is None:
        return None, None
    try:
        return _read_at(dfd, rel)
    finally:
        os.close(dfd)


def _no_constant(name):
    raise ValueError(f"{name} is not JSON")


def check_plan(text, n):
    try:
        plan = json.loads(text, parse_constant=_no_constant)
    except ValueError as e:
        raise ValueError(f"the plan isn't valid JSON: {e}")
    if not isinstance(plan, dict):
        raise ValueError("a plan is a JSON object, { ... }")
    if plan.get("part") != f"part{n}":
        raise ValueError(f'"part" must be "part{n}", to match the file name')
    m = plan.get("minutes")
    if isinstance(m, bool) or not isinstance(m, (int, float)) or not 0 < m <= 120:
        raise ValueError('"minutes" is a number of minutes, more than 0')
    if not isinstance(plan.get("brief"), str) or not plan["brief"].strip():
        raise ValueError('"brief" says what the part does: it can\'t be empty')
    for key in ("panel",):
        if key in plan and not (isinstance(plan[key], list) and all(isinstance(x, str) for x in plan[key])):
            raise ValueError(f'"{key}" is a list of speaker tags, like ["BEA", "WES"]')
    if "sides" in plan and not isinstance(plan["sides"], dict):
        raise ValueError('"sides" is an object: each guest tag and the side they argue')
    facts = plan.get("facts", "")
    if not (isinstance(facts, str) or isinstance(facts, list) and all(isinstance(x, str) for x in facts)):
        raise ValueError('"facts" is text, one fact per line with its ID first')


def save(ep, rel, text, version):
    """Write TEXT to EP/REL if the file is still at VERSION (None: it must not exist yet). Returns the new version."""
    n = check_name(rel)
    return save_in(ep, rel, text, version, (lambda t: check_plan(t, n)) if rel.startswith("plans/") else None)


def save_in(ep, rel, text, version, check=None, mode=0o644, create_dirs=True):
    """save() for any file REL inside the folder EP. CHECK(text) raises ValueError to refuse the text."""
    check_rel(rel)
    if not isinstance(text, str):
        raise ValueError("nothing to save")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("the text has characters that can't be saved as UTF-8")
    if len(data) > MAX_EDIT:
        raise ValueError(f"at most {MAX_EDIT // 1024} KB")
    if check:
        check(text)
    with _lock_for(str(Path(ep).resolve() / rel)):        # two saves from the page never both win
        dfd = _open_dir(ep, rel, create=create_dirs)
        if dfd is None:
            raise ValueError(f"{Path(rel).parent}/ doesn't exist")
        try:
            _, have = _read_at(dfd, rel)
            if have != version:
                raise Conflict(f"{rel} changed since you opened it (the producer may be working on it): "
                               "copy your text somewhere, reload, and look again")
            name = Path(rel).name
            keep = None               # a file keeps its mode: a config someone made private stays private
            try:
                keep = stat.S_IMODE(os.stat(name, dir_fd=dfd, follow_symlinks=False).st_mode)
            except FileNotFoundError:
                pass                  # a new file: the person's umask applies
            tmp = f".{name}.{secrets.token_hex(4)}.tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=dfd)
            try:
                with os.fdopen(fd, "wb") as fh:
                    if keep is not None:
                        os.fchmod(fh.fileno(), keep)
                    fh.write(data)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, name, src_dir_fd=dfd, dst_dir_fd=dfd)
            except BaseException:
                try:
                    os.unlink(tmp, dir_fd=dfd)
                except OSError:
                    pass
                raise
        finally:
            os.close(dfd)
    return version_of(data)


def plan_template(n, panel=()):
    return json.dumps({"part": f"part{n}", "minutes": 4, "panel": list(panel), "brief": "", "sides": {},
                       "heard": "", "facts": ""}, indent=1) + "\n"
