# SPDX-License-Identifier: GPL-3.0-or-later
"""The page's plain text editor: the few files a person edits by hand in an episode folder.

A file is read whole (strict UTF-8, at most MAX_EDIT bytes) with a version, its checksum. A save names the version it
started from and is refused when the file has changed since, because the producer may be writing it too. Writes are
atomic (a temporary file, then a rename), never through a link, and never outside the episode folder.
"""
import hashlib
import json
import os
import re
import secrets
import stat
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


def _folder(ep, rel):
    """The folder REL lives in: the episode folder or one of its own subfolders, never reached through a link."""
    ep = Path(ep)
    if ep.is_symlink() or not ep.is_dir():
        raise ValueError("the episode folder is missing or a link")
    parent = (ep / rel).parent
    if parent != ep and (parent.is_symlink() or (parent.exists() and not parent.is_dir())):
        raise ValueError(f"{parent.name}/ is a link or a file: not writing through it")
    return parent


def read(ep, rel):
    """(text, version) for EP/REL, or (None, None) when it doesn't exist yet."""
    check_name(rel)
    _folder(ep, rel)
    f = Path(ep) / rel
    try:
        fd = os.open(f, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        if f.is_symlink():
            raise ValueError(f"{rel} is a link: the page doesn't follow it")
        return None, None
    except OSError as e:
        if f.is_symlink():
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


def check_plan(text, n):
    try:
        plan = json.loads(text)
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
    if "facts" in plan and not isinstance(plan["facts"], (str, list)):
        raise ValueError('"facts" is text, one fact per line with its ID first')


def save(ep, rel, text, version):
    """Write TEXT to EP/REL if the file is still at VERSION (None: it must not exist yet). Returns the new version."""
    n = check_name(rel)
    if not isinstance(text, str):
        raise ValueError("nothing to save")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("the text has characters that can't be saved as UTF-8")
    if len(data) > MAX_EDIT:
        raise ValueError(f"at most {MAX_EDIT // 1024} KB")
    if rel.startswith("plans/"):
        check_plan(text, n)
    parent = _folder(ep, rel)
    _, have = read(ep, rel)
    if have != version:
        raise Conflict(f"{rel} changed since you opened it (the producer may be working on it): "
                       "copy your text somewhere, reload, and look again")
    parent.mkdir(exist_ok=True)
    f = Path(ep) / rel
    tmp = parent / f".{f.name}.{secrets.token_hex(4)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, f)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return version_of(data)


def plan_template(n, panel=()):
    return json.dumps({"part": f"part{n}", "minutes": 4, "panel": list(panel), "brief": "", "sides": {},
                       "heard": "", "facts": ""}, indent=1) + "\n"
