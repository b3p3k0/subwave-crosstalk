# SPDX-License-Identifier: GPL-3.0-or-later
"""Where research may look: preferred and banned outlets in one file, and a check that marks facts citing a
banned outlet (or, with "preferred only" on, no preferred one).

  python3 -m crosstalk outlets list
  python3 -m crosstalk outlets check EPISODE_DIR          exit 1 when a fact is marked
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
import os
import re
import sys
import tempfile
import tomllib
from pathlib import Path

from . import config, episodes

DOMAIN = re.compile(r"(\*\.)?(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}", re.ASCII)
BARE_DOMAIN = re.compile(r"(?<![\w@/.-])((?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,24})(?![\w.-]*@)(?=$|[\s,;:)\]/])",
                         re.ASCII)
URL = re.compile(r"https?://([^/\s?#)\]]+)", re.ASCII | re.IGNORECASE)
MAX_FIELD = 200
MAX_ENTRIES = 500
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
    text = "" if text is None else str(text)
    text = "".join(c for c in text if c.isprintable()).strip()
    if required and not text:
        raise OutletError(f"{what} is empty")
    if len(text) > limit:
        raise OutletError(f"{what} is longer than {limit} characters")
    return text


def address_of(raw):
    """A web address in canonical form (lowercase, no scheme, no path, no www.), or a name as written."""
    a = _clean(raw, "the address", 120, required=True)
    low = a.lower()
    m = URL.match(low)
    if m:
        low = m.group(1)
    elif " " not in low and "/" in low:
        low = low.split("/")[0]
    low = low.split(":")[0] if " " not in low else low
    if low.startswith("www."):
        low = low[4:]
    if DOMAIN.fullmatch(low):
        return low
    if len(a) < 2:
        raise OutletError("an address or a name needs at least two characters")
    return a


def is_domain(address):
    return bool(DOMAIN.fullmatch(address))


def read(path):
    """The lists, checked. A missing file is empty lists."""
    p = Path(path)
    if p.is_symlink():
        raise OutletError(f"{p.name} is a link: not reading through it")
    if not p.exists():
        return empty()
    if not p.is_file():
        raise OutletError(f"{p.name} is not a plain file")
    if p.stat().st_size > 1024 * 1024:
        raise OutletError(f"{p.name} is bigger than 1 MB")
    try:
        raw = tomllib.loads(p.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise OutletError(f"{p.name} can't be read: {e}")
    out = empty()
    out["preferred_only"] = raw.get("preferred_only") is True
    for kind in ("preferred", "banned"):
        items = raw.get(kind) or []
        if not isinstance(items, list):
            raise OutletError(f"{p.name}: {kind} must be a list of [[{kind}]] entries")
        seen = set()
        for item in items[:MAX_ENTRIES]:
            if isinstance(item, str):
                item = {"address": item}
            if not isinstance(item, dict):
                raise OutletError(f"{p.name}: every {kind} entry needs an address")
            a = address_of(item.get("address"))
            if a.lower() in seen:
                continue
            seen.add(a.lower())
            out[kind].append({"address": a, "name": _clean(item.get("name"), "the name"),
                              "why": _clean(item.get("why"), "the reason")})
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


def prefer(path, address, name="", why=""):
    a = address_of(address)
    entry = {"address": a, "name": _clean(name, "the name"), "why": _clean(why, "the reason")}

    def fn(lists):
        _drop(lists, a)                                  # one list at a time: preferring un-bans
        if len(lists["preferred"]) >= MAX_ENTRIES:
            raise OutletError(f"the preferred list is full ({MAX_ENTRIES})")
        lists["preferred"].append(entry)
    return change(path, fn)


def ban(path, address, why=""):
    a = address_of(address)
    entry = {"address": a, "name": "", "why": _clean(why, "the reason")}

    def fn(lists):
        _drop(lists, a)
        if len(lists["banned"]) >= MAX_ENTRIES:
            raise OutletError(f"the banned list is full ({MAX_ENTRIES})")
        lists["banned"].append(entry)
    return change(path, fn)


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
    return [p.strip() for p in pieces if p.strip()][:20]


def hosts_in(piece):
    """Web addresses a source names: from its links, else a bare address in its text (Congress.gov)."""
    found = [h.lower().split(":")[0] for h in URL.findall(piece)]
    if not found:
        found = [m.lower() for m in BARE_DOMAIN.findall(re.sub(r"\([^)]*\)", " ", piece))]
    return [h[4:] if h.startswith("www.") else h for h in found]


def key_of(piece):
    """How a source is listed in Seen in research: its web address, else its name as written."""
    hosts = hosts_in(piece)
    if hosts:
        return hosts[0]
    name = re.sub(r"\([^)]*\)", "", piece)
    name = re.sub(r"\*\*|`", "", name).split(",")[0].strip(" .:-")
    return name[:80] or piece[:80]


def matches(entry_address, piece):
    a = entry_address.lower()
    if is_domain(a):
        bare = a[2:] if a.startswith("*.") else a
        for h in hosts_in(piece):
            if h == bare or (a.startswith("*.") and h.endswith("." + bare)):
                return True
        return False
    words = re.escape(a).replace(r"\ ", r"\s+")
    return re.search(rf"(?<!\w){words}(?!\w)", re.sub(r"https?://\S+", " ", piece), re.IGNORECASE) is not None


def match_list(entries, piece):
    return [e for e in entries if matches(e["address"], piece)]


# ---------------------------------------------------------------- facts and their sources

def _cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def sheet_facts(text):
    """[(id, fact, sources)] from the first table in FACTS.md with ID and Sources columns."""
    lines = text.splitlines()
    for i, line in enumerate(lines[:-1]):
        if not line.strip().startswith("|") or not re.match(r"^\s*\|?\s*:?-{2,}", lines[i + 1]):
            continue
        head = [re.sub(r"[*`]", "", c).strip().lower() for c in _cells(line)]
        try:
            ci = head.index("id")
            cs = next(k for k, h in enumerate(head) if h in ("sources", "source", "outlets", "outlet"))
        except (ValueError, StopIteration):
            continue
        cf = next((k for k, h in enumerate(head) if h in ("fact", "facts", "claim")), None)
        out = []
        for row in lines[i + 2:]:
            if not row.strip().startswith("|"):
                break
            cells = _cells(row)
            if len(cells) <= max(ci, cs):
                continue
            fid = re.sub(r"[*`]", "", cells[ci]).strip()
            if re.fullmatch(r"[A-Z]+\d*-[0-9A-Z]+[a-z]?", fid):
                out.append((fid, cells[cf] if cf is not None and cf < len(cells) else "", cells[cs]))
        return out
    return []


def episode_facts(ep):
    """Every fact the episode has, with its sources: FACTS.md's table first, then any fact a plan carries that
    the sheet lacks, with the plan line's last bracket as its sources. [{id, fact, sources, from}]"""
    out, seen = [], set()
    got = episodes.read_text(ep, "FACTS.md")
    for fid, fact, src in sheet_facts(got[0] if got else ""):
        if fid not in seen:
            seen.add(fid)
            out.append({"id": fid, "fact": fact, "sources": split_sources(src), "from": "FACTS.md"})
    for m, name in episodes.listing(ep, "plans", episodes.PLAN_NAME):
        try:
            plan = episodes.read_json(ep, f"plans/{name}")
        except ValueError:
            continue
        for fid, text in episodes.plan_facts(plan if isinstance(plan, dict) else {}):
            if fid in seen:
                continue
            seen.add(fid)
            br = re.search(r"\(([^()]*)\)\s*$", text)
            out.append({"id": fid, "fact": text[:br.start()].strip() if br else text,
                        "sources": split_sources(br.group(1)) if br else [], "from": f"plans/{name}"})
    return out


def check_facts(facts, lists):
    """Each fact with its sources marked, and the facts the lists mark: [{..., marks: [text], sources: [...]}]."""
    out = []
    for f in facts:
        srcs, marks = [], []
        for piece in f["sources"]:
            b = match_list(lists["banned"], piece)
            p = match_list(lists["preferred"], piece)
            srcs.append({"text": piece, "key": key_of(piece), "banned": [e["address"] for e in b],
                         "preferred": [e["address"] for e in p]})
            for e in b:
                marks.append(f"cites a banned outlet: {e['address']}" + (f" ({e['why']})" if e["why"] else ""))
        if lists["preferred_only"] and not any(s["preferred"] for s in srcs):
            marks.append("no preferred outlet (preferred only is on)")
        if not srcs:
            marks.append("no source given")
        out.append(dict(f, sources=srcs, marks=marks))
    return out


def check(ep, lists):
    return check_facts(episode_facts(ep), lists)


# ---------------------------------------------------------------- seen in research

def seen(root, lists, today, days=14, aired=None):
    """Outlets cited in episodes dated from DAYS ago onward that are on neither list, most cited first.
    AIRED(ep) gives {part: state} for an episode, to say whether a fact went out."""
    since = today - dt.timedelta(days=days)
    out = {}
    for day, ep in episodes.dated(root):
        if day < since:
            continue
        try:
            facts = episode_facts(ep)
        except (OSError, ValueError):
            continue
        scripts = {}
        for m, name in episodes.listing(ep, "script", episodes.SCRIPT_NAME):
            got = episodes.read_text(ep, f"script/{name}")
            if got:
                scripts[int(m.group(1))] = set(episodes.tags_in(got[0]))
        states = aired(ep) if aired else {}
        for f in facts:
            keys = [key_of(p) for p in f["sources"]]
            used = sorted(n for n, ids in scripts.items() if f["id"] in ids)
            went = [n for n in used if states.get(n) in ("finished", "heard")]
            for piece, key in zip(f["sources"], keys):
                if match_list(lists["banned"], piece) or match_list(lists["preferred"], piece):
                    continue
                row = out.setdefault(key.lower(), {"address": key, "facts": [], "last": ep.name})
                row["last"] = max(row["last"], ep.name)
                if len(row["facts"]) < 50:
                    row["facts"].append({"episode": ep.name, "id": f["id"], "fact": f["fact"][:400], "cited": piece[:300],
                                         "others": sorted({k for k in keys if k.lower() != key.lower()})[:8],
                                         "usedIn": used, "aired": went})
                row["count"] = row.get("count", 0) + 1
    rows = sorted(out.values(), key=lambda r: (-r["count"], r["address"].lower()))
    return rows[:200]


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
            facts = check(Path(a.episode), read(path))
            marked = [f for f in facts if f["marks"]]
            for f in marked:
                for m in f["marks"]:
                    print(f"{f['id']}: {m}")
            print(f"{len(facts)} facts, {len(marked)} marked")
            return 1 if marked else 0
        elif a.cmd == "seen":
            from . import air
            today = dt.datetime.now(air.air_cfg(cfg)["tz"]).date()
            for row in seen(episodes.root_of(cfg, a.episodes), read(path), today, a.days):
                print(f"{row['address']}\t{row['count']} facts\tlast {row['last']}")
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
