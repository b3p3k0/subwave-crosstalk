# SPDX-License-Identifier: GPL-3.0-or-later
"""Where research may look: preferred and banned outlets in one file, and a check that marks facts citing a
banned outlet (or, with "preferred only" on, no preferred one).

  python3 -m crosstalk outlets list
  python3 -m crosstalk outlets check EPISODE_DIR          exit 1 when a fact is marked or the check is incomplete
  python3 -m crosstalk outlets prefer ADDRESS [--name NAME] [--why WHY]
  python3 -m crosstalk outlets ban ADDRESS [--why WHY]
  python3 -m crosstalk outlets remove ADDRESS
  python3 -m crosstalk outlets only on|off
  python3 -m crosstalk outlets seen [--days 14] [--episodes DIR]

The file is outlets.toml beside the config ([outlets] file = ... to move it). An ADDRESS is a web address
(county.gov matches county.gov and www.county.gov; *.example.com matches it and every subdomain) or a name
(matched as whole words in the source's text, case ignored, for sources cited without an address).

The producer reads the file before research (AGENTS.md). The web page edits it with these same functions;
editing rewrites the file, so comments other than its header are not kept.
"""
import argparse
import datetime as dt
import fcntl
import functools
import os
import re
import stat
import sys
import tempfile
import tomllib
from pathlib import Path

from . import config, episodes

DOMAIN = re.compile(r"(\*\.)?(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}", re.ASCII)
# A run of letters, digits and hyphens with dots inside, starting at a token boundary (so each run is scanned once).
TOKEN = re.compile(r"(?<![A-Za-z0-9_@-])[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", re.ASCII)
SCHEME = re.compile(r"https?://", re.ASCII | re.IGNORECASE)
URLS = re.compile(r"https?://[^\s<>()\[\]]+", re.ASCII | re.IGNORECASE)
URL_HOST = re.compile(r"https?://(?:[^\s/@<>()\[\]]*@)?([A-Za-z0-9.-]+)", re.ASCII | re.IGNORECASE)
MAX_FIELD = 200
MAX_ENTRIES = 500
MAX_FILE = 1024 * 1024
MAX_SOURCES = 50
CHECK_BYTES = 8 * 1024 * 1024        # all the files one episode's check reads
SEEN_BYTES = 32 * 1024 * 1024        # all the files Seen in research reads
SEEN_AHEAD = 14                      # days after today that still count as recent research
HEADER = """# Where research may look (python3 -m crosstalk outlets --help).
# Preferred outlets come first; banned ones are never cited; anything else is allowed unless preferred_only is on.
# An address is a web address (county.gov, or *.example.com for every subdomain) or a name matched in the text.
"""


class OutletError(ValueError):
    pass


# ---------------------------------------------------------------- the file

def path_of(cfg):
    return config.path_of(cfg, (cfg.get("outlets") or {}).get("file", "outlets.toml"))


def empty():
    return {"preferred_only": False, "preferred": [], "banned": []}


def _clean(text, what, limit=MAX_FIELD, required=False):
    if text is None:
        text = ""
    if not isinstance(text, str):
        raise OutletError(f"{what} must be text")
    text = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    if required and not text:
        raise OutletError(f"{what} is empty")
    if len(text) > limit:
        raise OutletError(f"{what} is longer than {limit} characters")
    return text


def address_of(raw):
    """A web address in canonical form (lowercase, no scheme, path, query or port, no www.), or a name with its
    spaces collapsed."""
    a = _clean(raw, "the address", 120, required=True)
    low = a.lower()
    if " " not in low:
        low = SCHEME.sub("", low, count=1)
        low = re.split(r"[/?#]", low, maxsplit=1)[0].split(":")[0].rstrip(".")
        if low.startswith("www."):
            low = low[4:]
        if DOMAIN.fullmatch(low):
            return low
    if len(a) < 2:
        raise OutletError("an address or a name needs at least two characters")
    return a


def is_domain(address):
    return bool(DOMAIN.fullmatch(address))


def _read_file(p):
    """The file's text, opened without following a link or waiting on a pipe, within MAX_FILE."""
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise OutletError(f"{p.name} can't be opened: {'it is a link' if p.is_symlink() else e.strerror or e}")
    if not stat.S_ISREG(os.fstat(fd).st_mode):          # before fdopen: a folder there must not leak the descriptor
        os.close(fd)
        raise OutletError(f"{p.name} is not a plain file")
    with os.fdopen(fd, "rb") as fh:
        raw = fh.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE:
        raise OutletError(f"{p.name} is bigger than {MAX_FILE // 1024} KB")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise OutletError(f"{p.name} is not UTF-8 text")


def read(path):
    """The lists, checked strictly: a file the page would misread is an error, never a quiet guess."""
    p = Path(path)
    text = _read_file(p)
    if text is None:
        return empty()
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise OutletError(f"{p.name} can't be read: {e}")
    out = empty()
    only = raw.get("preferred_only", False)
    if not isinstance(only, bool):
        raise OutletError(f"{p.name}: preferred_only must be true or false")
    out["preferred_only"] = only
    owner = {}
    for kind in ("preferred", "banned"):
        items = raw.get(kind, [])
        if not isinstance(items, list):
            raise OutletError(f"{p.name}: {kind} must be a list of [[{kind}]] entries")
        if len(items) > MAX_ENTRIES:
            raise OutletError(f"{p.name}: {kind} has {len(items)} entries; at most {MAX_ENTRIES}")
        for item in items:
            if isinstance(item, str):
                item = {"address": item}
            if not isinstance(item, dict) or "address" not in item:
                raise OutletError(f"{p.name}: every {kind} entry needs an address")
            a = address_of(item["address"])
            entry = {"address": a, "name": _clean(item.get("name"), "the name"), "why": _clean(item.get("why"), "the reason")}
            key = a.lower()
            if key in owner:
                if owner[key] != kind:
                    raise OutletError(f"{p.name}: {a} is on both lists; keep it on one")
                continue
            owner[key] = kind
            out[kind].append(entry)
    return out


def _toml_str(s):
    out = []
    for c in s:
        if c == "\\":
            out.append("\\\\")
        elif c == '"':
            out.append('\\"')
        elif ord(c) < 0x20 or ord(c) == 0x7F:
            out.append(f"\\u{ord(c):04x}")
        else:
            out.append(c)
    return '"' + "".join(out) + '"'


def dumps(lists):
    lines = [HEADER, f"preferred_only = {'true' if lists['preferred_only'] else 'false'}", ""]
    for kind in ("preferred", "banned"):
        for e in lists[kind]:
            lines.append(f"[[{kind}]]")
            lines.append(f"address = {_toml_str(e['address'])}")
            if e.get("name"):
                lines.append(f"name = {_toml_str(e['name'])}")
            if e.get("why"):
                lines.append(f"why = {_toml_str(e['why'])}")
            lines.append("")
    return "\n".join(lines)


def change(path, fn):
    """Read, change and write the file under a lock, atomically (a temp file beside it, then a rename)."""
    p = Path(path)
    if p.is_symlink():
        raise OutletError(f"{p.name} is a link: not writing through it")
    p.parent.mkdir(parents=True, exist_ok=True)
    lockf = p.parent / f".{p.name}.lock"
    fd = os.open(lockf, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        lists = read(p)
        fn(lists)
        text = dumps(lists)
        if len(text.encode("utf-8")) > MAX_FILE:
            raise OutletError(f"the lists would be bigger than {MAX_FILE // 1024} KB: remove some first")
        tomllib.loads(text)                              # never write a file we couldn't read back
        tfd, tmp = tempfile.mkstemp(dir=p.parent, prefix=f".{p.name}.")
        try:
            with os.fdopen(tfd, "w", encoding="utf-8") as f:
                f.write(text)
            os.chmod(tmp, 0o644)
            os.replace(tmp, p)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return lists
    finally:
        os.close(fd)


def _drop(lists, address):
    key = address.lower()
    gone = 0
    for kind in ("preferred", "banned"):
        before = len(lists[kind])
        lists[kind] = [e for e in lists[kind] if e["address"].lower() != key]
        gone += before - len(lists[kind])
    return gone


def _add(kind, path, address, name, why):
    a = address_of(address)
    entry = {"address": a, "name": _clean(name, "the name"), "why": _clean(why, "the reason")}

    def fn(lists):
        _drop(lists, a)                                  # one list at a time: preferring un-bans
        if len(lists[kind]) >= MAX_ENTRIES:
            raise OutletError(f"the {kind} list is full ({MAX_ENTRIES})")
        lists[kind].append(entry)
    return change(path, fn)


def prefer(path, address, name="", why=""):
    return _add("preferred", path, address, name, why)


def ban(path, address, why=""):
    return _add("banned", path, address, "", why)


def remove(path, address):
    a = address_of(address)

    def fn(lists):
        if not _drop(lists, a):
            raise OutletError(f"{a} is on neither list")
    return change(path, fn)


def only(path, on):
    def fn(lists):
        lists["preferred_only"] = bool(on)
    return change(path, fn)


# ---------------------------------------------------------------- sources and matching

def split_sources(cell):
    """A sources cell, split at semicolons outside brackets, each piece trimmed."""
    pieces, depth, cur = [], 0, []
    for c in cell:
        if c in "([":
            depth += 1
        elif c in ")]" and depth:
            depth -= 1
        if c == ";" and depth == 0:
            pieces.append("".join(cur))
            cur = []
        else:
            cur.append(c)
    pieces.append("".join(cur))
    return [p.strip() for p in pieces if p.strip()]


def strip_brackets(text):
    """TEXT without its (bracketed) asides, in one pass; an unclosed bracket keeps the rest."""
    out, depth, held = [], 0, []
    for c in text:
        if c == "(":
            depth += 1
            held.append(c)
        elif c == ")" and depth:
            depth -= 1
            held.append(c)
            if depth == 0:
                held = []
                out.append(" ")
        elif depth:
            held.append(c)
        else:
            out.append(c)
    return "".join(out + held)


def _host(token):
    h = token.lower().strip(".-")
    labels = h.split(".")
    if len(labels) < 2 or not all(labels) or not re.fullmatch(r"[a-z]{2,24}", labels[-1]):
        return None
    return h[4:] if h.startswith("www.") else h


def hosts_in(piece):
    """Every web address a source names, in order: the host of each link first, then bare addresses in the text
    outside links (Congress.gov, (county.gov)). A link's path, query or fragment is never read as an address."""
    out, seen = [], set()
    found = [m.group(1) for m in URL_HOST.finditer(piece)]
    found += [m.group(0) for m in TOKEN.finditer(URLS.sub(" ", piece))]
    for token in found:
        h = _host(token)
        if h and h not in seen:
            seen.add(h)
            out.append(h)
    return out


def key_of(piece):
    """How a source is listed in Seen in research: its first web address, else its name as written."""
    hosts = hosts_in(piece)
    if hosts:
        return hosts[0]
    name = re.sub(r"\*\*|`", "", strip_brackets(piece)).split(",")[0].strip(" .:-")
    return " ".join(name.split())[:80] or piece[:80]


@functools.lru_cache(maxsize=2048)
def _name_pattern(name):
    return re.compile(r"(?<!\w)" + r"\s+".join(re.escape(w) for w in name.split()) + r"(?!\w)", re.IGNORECASE)


def _hit(address, hosts, text):
    a = address.lower()
    if is_domain(a):
        bare = a[2:] if a.startswith("*.") else a
        return bare in hosts or (a.startswith("*.") and any(h.endswith("." + bare) for h in hosts))
    return _name_pattern(address).search(text) is not None


def matches(entry_address, piece):
    return _hit(entry_address, set(hosts_in(piece)), URLS.sub(" ", piece))


def match_list(entries, piece):
    hosts, text = set(hosts_in(piece)), URLS.sub(" ", piece)      # read the source once, whatever the list's length
    return [e for e in entries if _hit(e["address"], hosts, text)]


# ---------------------------------------------------------------- facts and their sources

def _cells(line):
    """A Markdown table row's cells: split at pipes that aren't escaped, one edge pipe dropped on each side."""
    row = line.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|") and not row.endswith("\\|"):
        row = row[:-1]
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", row)]


def sheet_facts(text):
    """[(id, fact, sources)] from every table in FACTS.md that has ID and Sources columns."""
    lines = text.splitlines()
    out = []
    i = 0
    while i < len(lines) - 1:
        line = lines[i]
        if "|" not in line or not re.match(r"^\s*(?:\|\s*)?:?-{2,}:?\s*\|", lines[i + 1]):
            i += 1
            continue
        head = [re.sub(r"[*`]", "", c).strip().lower() for c in _cells(line)]
        i += 2
        try:
            ci = head.index("id")
            cs = next(k for k, h in enumerate(head) if h in ("sources", "source", "outlets", "outlet"))
        except (ValueError, StopIteration):
            continue
        cf = next((k for k, h in enumerate(head) if h in ("fact", "facts", "claim")), None)
        while i < len(lines) and "|" in lines[i] and lines[i].strip():
            cells = _cells(lines[i])
            i += 1
            fid = re.sub(r"[*`]", "", cells[ci]).strip() if ci < len(cells) else ""
            if re.fullmatch(r"[A-Z]+\d*-[0-9A-Z]+[a-z]?", fid):
                out.append((fid, cells[cf] if cf is not None and cf < len(cells) else "",
                            cells[cs] if cs < len(cells) else ""))
    return out


def last_bracket(text):
    """(fact, sources) when TEXT ends with a balanced (bracket), nested brackets allowed; else (text, None)."""
    t = text.rstrip()
    if not t.endswith(")"):
        return text, None
    depth = 0
    for k in range(len(t) - 1, -1, -1):
        if t[k] == ")":
            depth += 1
        elif t[k] == "(":
            depth -= 1
            if depth == 0:
                return t[:k].strip(), t[k + 1:-1]
    return text, None


def episode_facts(ep):
    """Every fact the episode has, with its sources, and what got in the way of reading them all.
    FACTS.md's tables first, then any fact a plan carries that the sheet lacks, with the plan line's last bracket
    as its sources. Returns ([{id, fact, sources, from}], [problem])."""
    ep = Path(ep)
    if ep.is_symlink() or not ep.is_dir():
        raise OutletError(f"{ep.name or ep}: no such episode folder")
    out, seen, problems = [], set(), []
    got = episodes.read_text(ep, "FACTS.md")
    if got is None and (os.path.lexists(ep / "FACTS.md")):
        problems.append("FACTS.md is there but can't be read (a link, not a plain file, or no permission)")
    if got and got[1]:
        problems.append("FACTS.md is too big to read whole")
    plans_dir = ep / "plans"
    try:
        plan_files = [n for n in os.listdir(plans_dir) if episodes.PLAN_NAME.fullmatch(n)] \
            if plans_dir.is_dir() and not plans_dir.is_symlink() else []
    except OSError as e:
        plan_files = []
        problems.append(f"plans/ can't be listed: {e.strerror or e}")
    if plans_dir.is_symlink():
        problems.append("plans/ is a link: not reading through it")
    if len(plan_files) > episodes.MAX_FILES:
        problems.append(f"more than {episodes.MAX_FILES} plans: only the first {episodes.MAX_FILES} were checked")
    for fid, fact, src in sheet_facts(got[0] if got else ""):
        if fid not in seen:
            seen.add(fid)
            out.append({"id": fid, "fact": fact, "sources": split_sources(src), "from": "FACTS.md"})
    listed = {name for _, name in episodes.listing(ep, "plans", episodes.PLAN_NAME)}
    if len(plan_files) <= episodes.MAX_FILES:
        for name in sorted(set(plan_files) - listed):              # there, but a link or not a plain file
            problems.append(f"plans/{name} can't be read (a link or not a plain file)")
    for m, name in episodes.listing(ep, "plans", episodes.PLAN_NAME):
        try:
            plan = episodes.read_json(ep, f"plans/{name}")
            if plan is None:
                problems.append(f"plans/{name} can't be read")
                continue
        except ValueError as e:
            problems.append(f"plans/{name} can't be read: {e}")
            continue
        if not isinstance(plan, dict):
            problems.append(f"plans/{name} is not a JSON object")
            continue
        for fid, text in episodes.plan_facts(plan):
            if fid in seen:
                continue
            seen.add(fid)
            fact, src = last_bracket(text)
            out.append({"id": fid, "fact": fact, "sources": split_sources(src) if src else [], "from": f"plans/{name}"})
    return out, problems


def check_facts(facts, lists):
    """Each fact with its sources marked against the lists, and why it is marked: [{..., marks, sources}]."""
    out = []
    for f in facts:
        srcs, marks = [], []
        for piece in f["sources"][:MAX_SOURCES]:
            b = match_list(lists["banned"], piece)
            p = match_list(lists["preferred"], piece)
            srcs.append({"text": piece, "key": key_of(piece), "banned": [e["address"] for e in b],
                         "preferred": [e["address"] for e in p]})
            for e in b:
                marks.append(f"cites a banned outlet: {e['address']}" + (f" ({e['why']})" if e["why"] else ""))
        if len(f["sources"]) > MAX_SOURCES:
            marks.append(f"more than {MAX_SOURCES} sources: only the first {MAX_SOURCES} were checked")
        if lists["preferred_only"] and not any(s["preferred"] for s in srcs):
            marks.append("no preferred outlet (preferred only is on)")
        if not srcs:
            marks.append("no source given")
        out.append(dict(f, sources=srcs, marks=marks))
    return out


def check(ep, lists):
    """The episode's facts, marked, and the problems that make the check incomplete (an incomplete check is not
    a pass). Reads within CHECK_BYTES."""
    with episodes.budget(CHECK_BYTES) as left:
        facts, problems = episode_facts(ep)
    if left[1]:
        problems.append(f"some of the episode's files were too big to read whole ({episodes.MAX_TEXT // 1024} KB a file, "
                        f"{CHECK_BYTES // (1024 * 1024)} MB in all)")
    return check_facts(facts, lists), problems


# ---------------------------------------------------------------- seen in research

def seen(root, lists, today, days=14, aired=None):
    """Outlets cited in episodes dated from DAYS ago to SEEN_AHEAD days ahead that are on neither list, most cited
    first. AIRED(ep) gives {part: state} for an episode, or None when that can't be read.
    Returns (rows, problems)."""
    since, until = today - dt.timedelta(days=days), today + dt.timedelta(days=SEEN_AHEAD)
    out, problems = {}, []
    with episodes.budget(SEEN_BYTES) as left:
        for day, ep in episodes.dated(root):
            if day < since or day > until:
                continue
            try:
                facts, probs = episode_facts(ep)
            except (OSError, ValueError) as e:
                problems.append(f"{ep.name}: {e}")
                continue
            problems.extend(f"{ep.name}: {p}" for p in probs)
            scripts = {}
            for m, name in episodes.listing(ep, "script", episodes.SCRIPT_NAME):
                got = episodes.read_text(ep, f"script/{name}")
                if got:
                    scripts[int(m.group(1))] = set(episodes.tags_in(got[0]))
            states = aired(ep) if aired else {}
            for f in facts:
                keys = [key_of(p) for p in f["sources"][:MAX_SOURCES]]
                used = sorted(n for n, ids in scripts.items() if f["id"] in ids)
                went = None if states is None else [n for n in used if states.get(n) in ("finished", "heard", "on air")]
                counted = set()
                for piece, key in zip(f["sources"], keys):
                    if key.lower() in counted:          # one fact counts once per outlet, however often it's cited
                        continue
                    if match_list(lists["banned"], piece) or match_list(lists["preferred"], piece):
                        continue
                    counted.add(key.lower())
                    row = out.setdefault(key.lower(), {"address": key, "facts": [], "last": ep.name, "count": 0})
                    row["last"] = max(row["last"], ep.name)
                    row["count"] += 1
                    if len(row["facts"]) < 50:
                        row["facts"].append({"episode": ep.name, "id": f["id"], "fact": f["fact"][:400], "cited": piece[:300],
                                             "others": sorted({k for k in keys if k.lower() != key.lower()})[:8],
                                             "usedIn": used, "aired": went})
    if left[1]:
        problems.append(f"some research files were too big to read whole ({episodes.MAX_TEXT // 1024} KB a file, "
                        f"{SEEN_BYTES // (1024 * 1024)} MB in all): some is left out")
    rows = sorted(out.values(), key=lambda r: (-r["count"], r["address"].lower()))
    return rows[:200], problems[:20]


# ---------------------------------------------------------------- command line

def main(argv=None):
    ap = argparse.ArgumentParser(prog="crosstalk outlets", description=__doc__.split("\n\n")[0])
    ap.add_argument("--config", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    c = sub.add_parser("check")
    c.add_argument("episode")
    p = sub.add_parser("prefer")
    p.add_argument("address")
    p.add_argument("--name", default="")
    p.add_argument("--why", default="")
    b = sub.add_parser("ban")
    b.add_argument("address")
    b.add_argument("--why", default="")
    r = sub.add_parser("remove")
    r.add_argument("address")
    o = sub.add_parser("only")
    o.add_argument("state", choices=("on", "off"))
    s = sub.add_parser("seen")
    s.add_argument("--days", type=int, default=14)
    s.add_argument("--episodes", default=None)
    a = ap.parse_args(argv)
    cfg = config.load(a.config)
    path = path_of(cfg)
    try:
        if a.cmd == "list":
            lists = read(path)
        elif a.cmd == "prefer":
            lists = prefer(path, a.address, a.name, a.why)
        elif a.cmd == "ban":
            lists = ban(path, a.address, a.why)
        elif a.cmd == "remove":
            lists = remove(path, a.address)
        elif a.cmd == "only":
            lists = only(path, a.state == "on")
        elif a.cmd == "check":
            facts, problems = check(Path(a.episode), read(path))
            marked = [f for f in facts if f["marks"]]
            for f in marked:
                for m in f["marks"]:
                    print(f"{f['id']}: {m}")
            for pr in problems:
                print(f"incomplete: {pr}")
            print(f"{len(facts)} facts, {len(marked)} marked" + (", check incomplete" if problems else ""))
            return 1 if marked or problems else 0
        elif a.cmd == "seen":
            from . import air
            today = dt.datetime.now(air.air_cfg(cfg)["tz"]).date()
            rows, problems = seen(episodes.root_of(cfg, a.episodes), read(path), today, a.days)
            for row in rows:
                print(f"{row['address']}\t{row['count']} facts\tlast {row['last']}")
            for pr in problems:
                print(f"incomplete: {pr}", file=sys.stderr)
            return 0
    except OutletError as e:
        print(f"outlets: {e}", file=sys.stderr)
        return 2
    print(f"{path.name}: preferred only {'on' if lists['preferred_only'] else 'off'}")
    for kind in ("preferred", "banned"):
        print(f"{kind} ({len(lists[kind])}):")
        for e in lists[kind]:
            print("  " + "  ".join(x for x in (e["address"], e["name"], e["why"]) if x))
    return 0


if __name__ == "__main__":
    sys.exit(main())
