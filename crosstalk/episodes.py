# SPDX-License-Identifier: GPL-3.0-or-later
"""Episode folders as the web page sees them: which one airs next, how far each has come, and the notes
left for the producer.

Folders are named for their air date (YYYY-MM-DD), as `crosstalk new` makes them."""
import contextlib
import contextvars
import datetime as dt
import fnmatch
import json
import os
import re
import stat
from pathlib import Path

from . import config

DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
HEADING = re.compile(r"## (\S+) · from the web page")
FENCE = re.compile(r"(~{3,})text")


def _date(name):
    if not isinstance(name, str) or not DATE.fullmatch(name):
        return None
    try:
        return dt.date.fromisoformat(name)
    except ValueError:
        return None


def root_of(cfg, given=None):
    """The folder that holds the date folders: --episodes, else [ui] episodes (relative to the config file)."""
    if given:
        return Path(given).expanduser().resolve()
    return config.path_of(cfg, (cfg.get("ui") or {}).get("episodes", "episodes")).resolve()


def dated(root):
    """(date, folder) for every date-named folder under root, oldest first. Links are skipped."""
    out = []
    if not root.is_dir():
        return out
    for p in root.iterdir():
        day = _date(p.name)
        if day and p.is_dir() and not p.is_symlink():
            out.append((day, p))
    return sorted(out)


def next_to_air(root, today):
    """Today's folder, or else the soonest one after today; None when nothing is coming up."""
    for day, p in dated(root):
        if day >= today:
            return p
    return None


def by_name(root, name):
    """The date folder called NAME under root, or None. NAME comes from the page, so it is checked strictly."""
    if not _date(name):
        return None
    p = root / name
    return p if p.is_dir() and not p.is_symlink() else None


def _walk(ep, pattern):
    """Paths under EP matching PATTERN (one fnmatch pattern per folder level), never entering a linked folder."""
    level = [Path(ep)]
    parts = pattern.split("/")
    for i, part in enumerate(parts):
        nxt = []
        for d in level:
            if d.is_symlink() or not d.is_dir():
                continue
            try:
                names = sorted(n for n in os.listdir(d) if fnmatch.fnmatchcase(n, part))[:1000]   # match, then cap
            except OSError:
                continue
            nxt.extend(d / n for n in names)
        level = nxt
    return level


def _files(ep, pattern, n_parts, rx):
    """Parts 1..n_parts that have a regular file matching pattern; rx picks the part number from the path."""
    found = set()
    for f in _walk(ep, pattern):
        m = rx.fullmatch(f.relative_to(ep).as_posix())
        if m and inside(ep, f) and 1 <= int(m.group(1)) <= n_parts:       # no link anywhere on the way
            found.add(int(m.group(1)))
    return len(found)


def topics_chosen(ep):
    """Topic selection has no file of its own: count it done once PLAN.md says more than `crosstalk new`'s
    template, or once any part has a plan."""
    got = read_text(ep, "PLAN.md", 16 * 1024)
    text = got[0] if got else ""
    body = [l for l in text.splitlines() if l.strip() and not l.startswith("# Episode ")
            and not l.startswith("Lineup, part jobs and lengths")]
    return bool(body)


def sources_stage(ep):
    """Which stage the last `crosstalk sources` showed: before air, after air, all parts, did not air; or None."""
    got = read_text(ep, "air/sources.json")
    if got is None:
        return None
    if got[1]:
        return "unreadable"
    try:
        return str(json.loads(got[0]).get("stage") or "after air")    # older markers had no stage
    except (ValueError, AttributeError):
        return "unreadable"


def pipeline(ep, n_parts, rows, status):
    """The steps the kit can see in the folder, in the order a show is made, each with how many parts have
    reached it. The sources page comes before air, so listeners can check the facts while the show plays.
    The upload count comes from the same status read as the parts table."""
    ep = Path(ep)
    st = status or {}
    uploaded = len((st.get("uploaded") or st.get("archived") or {}).get("parts") or [])
    review = ep / "review"
    planned = _files(ep, "plans/part*.json", n_parts, re.compile(r"plans/part([1-9]\d*)\.json"))
    counts = [
        ("topics", "Topic selection", None),
        ("plan", "Plan", planned),
        ("write", "Write", _files(ep, "writing/part*-s*.txt", n_parts, re.compile(r"writing/part([1-9]\d*)-s-?\d+\.txt"))),
        ("edit", "Edit", _files(ep, "script/part*.txt", n_parts, re.compile(r"script/part([1-9]\d*)\.txt"))),
        ("factcheck", "Fact check", None),
        ("record", "Record", _files(ep, "audio/part*/upload.*", n_parts, re.compile(r"audio/part([1-9]\d*)/upload\.(flac|mp3)"))),
        ("sources", "Sources page", None),
        ("upload", "Upload", min(uploaded, n_parts)),
        ("air", "On air", sum(1 for r in rows if r["state"] == "finished")),
    ]
    topics = planned > 0 or topics_chosen(ep)
    reviewed = review.is_dir() and not review.is_symlink() and any(inside(ep, f) for f in review.iterdir())
    stage = sources_stage(ep)
    ran = any(e.get("step") == "run start" for e in st.get("events") or [])
    if stage is None:
        src = (False, "not yet")
    elif stage == "did not air":
        src = (False, "nothing aired: take the page down")
    elif stage == "unreadable":
        src = (False, "air/sources.json can't be read: run sources again")
    elif stage == "before air" and ran:
        src = (True, "before air: run sources again after the show")
    else:
        src = (True, stage)
    flags = {"topics": (topics, "lineup written" if topics else "not yet"),
             "factcheck": (reviewed, "a review is on file" if reviewed else "not yet"),
             "sources": src}
    out = []
    for key, label, count in counts:
        if count is None:
            done, note = flags[key]
            out.append({"key": key, "label": label, "count": None, "of": None, "done": done, "note": note})
        else:
            out.append({"key": key, "label": label, "count": count, "of": n_parts,
                        "done": bool(n_parts) and count >= n_parts})
    if st.get("undo_failed"):
        for step in out:
            if step["key"] == "upload":
                step.update(done=False, count=0, note="a cancelled upload left parts on the station: run Clean up, "
                                                      "then upload again")
    return out


# ---- reading an episode's files for the Episodes page. Read only. Names come from fixed patterns, never from
# the page; every file is opened without following links, must be a plain file inside the folder, and is cut
# off at a size limit.

MAX_TEXT = 256 * 1024
MAX_FILES = 40
MAX_TAB_BYTES = 4 * 1024 * 1024     # all the files one tab reads, together
MAX_NOTES_FILE = 16 * 1024 * 1024   # NOTES.md is read whole (about 8,000 page notes) or not at all
MAX_NOTE_SHOWN = 4000
_budget = contextvars.ContextVar("tab_budget", default=None)


def charge(n):
    """Count N bytes read elsewhere against the current budget. False when it is already spent (don't read)."""
    left = _budget.get()
    if left is None:
        return True
    if left[0] <= 0:
        left[1] = True
        return False
    left[0] -= n
    return True


@contextlib.contextmanager
def budget(n):
    """Reads inside share N bytes; the yielded [left, cut] says afterwards whether anything was cut off."""
    left = [n, False]
    token = _budget.set(left)
    try:
        yield left
    finally:
        _budget.reset(token)
TAB_NAMES = ("plan", "facts", "drafts", "script", "review", "audio", "air", "sources")
PLAN_NAME = re.compile(r"part([1-9]\d?)\.json", re.ASCII)
SCRIPT_NAME = re.compile(r"part([1-9]\d?)\.txt", re.ASCII)
DRAFT_NAME = re.compile(r"part([1-9]\d?)-s(-?\d{1,10})\.txt", re.ASCII)
REVIEW_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.(md|txt)", re.ASCII)
FACT_LINE = re.compile(r"\s*([A-Z]+\d*-[0-9A-Z]+[a-z]?)\b[\s:.)-]*(.*)")
TAG = re.compile(r"\[([^\]\n]{1,60})\]")
FACT_ID = re.compile(r"[A-Z]+\d*(?:-[0-9A-Z]+[a-z]?)?")


def inside(ep, f):
    """F is a plain file inside the episode folder, reached without links."""
    try:
        real, root = Path(f).resolve(strict=True), Path(ep).resolve(strict=True)
    except OSError:
        return False
    return root in real.parents and real == Path(f).absolute() and Path(f).is_file()


def read_text(ep, rel, limit=None):
    """(text, truncated) for EP/REL, or None when it is missing, a link, or not a plain file. Inside a tab's
    read, every file also draws on the tab's byte budget; once it is spent, files come back empty and cut off,
    and the tab says so. Any file cut off inside a tab is reported too: a cut script can hide a tag."""
    limit = limit or MAX_TEXT
    left = _budget.get()
    if left is not None:
        if left[0] <= 0:
            if not inside(ep, Path(ep) / rel):
                return None
            left[1] = True
            return "", True
        limit = min(limit, left[0])
    f = Path(ep) / rel
    if not inside(ep, f):
        return None
    try:
        fd = os.open(f, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            return None
        raw = fh.read(limit + 1)
    if left is not None:
        left[0] -= len(raw[:limit])
        if len(raw) > limit:
            left[1] = True
    return raw[:limit].decode("utf-8", errors="replace"), len(raw) > limit


def read_json(ep, rel):
    got = read_text(ep, rel)
    if got is None:
        return None
    if got[1]:
        raise ValueError(f"{rel} is too big to read here")
    return json.loads(got[0])


def listing(ep, sub, rx):
    """Plain files in EP/SUB whose whole name matches RX, as (match, name), sorted; at most MAX_FILES."""
    d = Path(ep) / sub
    if d.is_symlink() or not d.is_dir():
        return []
    out = []
    for f in d.iterdir():
        m = rx.fullmatch(f.name)
        if m and inside(ep, f):
            out.append((m, f.name))
    return sorted(out, key=lambda x: [int(g) if g and g.lstrip("-").isdigit() else (g or "") for g in x[0].groups()]
                  or [x[1]])[:MAX_FILES]


def headline(ep):
    """The first line of PLAN.md after `crosstalk new`'s template, as a title for lists; None if there is none."""
    token = _budget.set(None)           # read on its own: 16 KB is enough for a title, and a cut there is no fault
    try:
        got = read_text(ep, "PLAN.md", 16 * 1024)
    finally:
        _budget.reset(token)
    for line in (got[0] if got else "").splitlines():
        line = re.sub(r"^(\d+[.)]\s+)", "", line.strip().lstrip("#*->").strip())
        if line and not line.startswith("Episode ") and not line.startswith("Lineup, part jobs and lengths"):
            return line[:90] + ("…" if len(line) > 90 else "")
    return None


def plan_facts(plan):
    """The facts field of a plan as [(id, text)], in order."""
    field = plan.get("facts", "") if isinstance(plan, dict) else ""
    if isinstance(field, list):
        field = "\n".join(str(x) for x in field)
    out = []
    for line in str(field).splitlines():
        m = FACT_LINE.fullmatch(line)
        if m:
            out.append((m.group(1), m.group(2).strip()))
    return out


def tags_in(text):
    """Fact IDs carried in [brackets], in order of first use. Lines starting with # are notes, not said (as in
    `crosstalk sources` and the renderer), so their tags don't count."""
    seen = []
    said = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
    for tag in TAG.findall(said):
        for fid in FACT_ID.findall(tag):
            if "-" in fid and fid not in seen:
                seen.append(fid)
    return seen


def _plans(ep):
    out = {}
    for m, name in listing(ep, "plans", PLAN_NAME):
        n = int(m.group(1))
        try:
            plan = read_json(ep, f"plans/{name}")
            out[n] = {"plan": plan if isinstance(plan, dict) else {}, "error": None if isinstance(plan, dict)
                      else "not a JSON object"}
        except ValueError as e:
            out[n] = {"plan": {}, "error": f"can't read {name}: {e}"}
    return out


def _scripts(ep):
    out = {}
    for m, name in listing(ep, "script", SCRIPT_NAME):
        got = read_text(ep, f"script/{name}")
        if got:
            out[int(m.group(1))] = got
    return out


def _doc(ep, rel):
    got = read_text(ep, rel)
    return {"name": rel, "text": got[0], "truncated": got[1]} if got else None


def tab(ep, name):
    """What one tab of an episode shows, read from its folder, within one byte budget for the whole tab.
    Air is read by the server (it needs the config)."""
    left = [MAX_TAB_BYTES, False]
    token = _budget.set(left)
    try:
        out = _tab(Path(ep), name)
    finally:
        _budget.reset(token)
    if left[1]:
        out["error"] = (f"Some of this episode's files are bigger than the page reads ({MAX_TEXT // 1024} KB a file, "
                        f"{MAX_TAB_BYTES // (1024 * 1024)} MB a tab), so what's shown here is incomplete: counts, "
                        "'not said' and missing tags can be wrong.")
    return out


def _tab(ep, name):
    if name == "plan":
        parts = []
        for n, p in sorted(_plans(ep).items()):
            plan = p["plan"]
            sides = plan.get("sides") if isinstance(plan.get("sides"), dict) else {}
            panel = plan.get("panel") if isinstance(plan.get("panel"), list) else []
            minutes = plan.get("minutes")
            parts.append({"part": n, "error": p["error"],
                          "minutes": minutes if isinstance(minutes, (int, float, str)) and not isinstance(minutes, bool) else None,
                          "panel": [str(x) for x in panel], "brief": str(plan.get("brief") or ""),
                          "sides": {str(k): str(v) for k, v in sides.items()}, "heard": str(plan.get("heard") or ""),
                          "facts": [{"id": i, "text": t} for i, t in plan_facts(plan)]})
        return {"planMd": _doc(ep, "PLAN.md"), "parts": parts, "notes": read_notes(ep)}
    if name == "facts":
        plans, scripts = _plans(ep), _scripts(ep)
        used = {n: tags_in(t[0]) for n, t in scripts.items()}
        facts, seen = [], {}
        for n, p in sorted(plans.items()):
            for fid, text in plan_facts(p["plan"]):
                if fid not in seen:
                    seen[fid] = {"id": fid, "text": text, "plannedIn": [], "usedIn": []}
                    facts.append(seen[fid])
                seen[fid]["plannedIn"].append(n)
        stray = []
        for n, ids in sorted(used.items()):
            own = {fid for fid, _ in plan_facts(plans.get(n, {}).get("plan", {}))}
            for fid in ids:
                if fid in seen and n not in seen[fid]["usedIn"]:
                    seen[fid]["usedIn"].append(n)
                if fid not in own:                  # each part's tags must be in that part's own plan
                    stray.append({"part": n, "id": fid})
        return {"factsMd": _doc(ep, "FACTS.md"), "facts": facts, "notInPlan": stray}
    if name == "drafts":
        drafts = []
        for m, fname in listing(ep, "writing", DRAFT_NAME)[:MAX_FILES // 2]:   # each draft also reads its request
            n, seed = int(m.group(1)), int(m.group(2))
            got = read_text(ep, f"writing/{fname}")
            req = None
            try:
                r = read_json(ep, f"writing/request-part{n}-s{seed}.json")
                if isinstance(r, dict):
                    req = {k: r.get(k) for k in ("model", "seed", "temperature", "top_p", "max_tokens")
                           if isinstance(r.get(k), (str, int, float))}
            except ValueError:
                req = None
            drafts.append({"part": n, "seed": seed, "name": fname, "text": got[0] if got else "",
                           "truncated": bool(got and got[1]), "request": req})
        return {"drafts": drafts}
    if name == "script":
        plans = _plans(ep)
        parts = []
        for n, (text, cut) in sorted(_scripts(ep).items()):
            known = dict(plan_facts(plans.get(n, {}).get("plan", {})))
            ids = tags_in(text)
            parts.append({"part": n, "text": text, "truncated": cut,
                          "facts": {i: known[i] for i in ids if i in known}, "missing": [i for i in ids if i not in known]})
        return {"parts": parts, "editNotes": _doc(ep, "EDIT-NOTES.md")}
    if name == "review":
        return {"files": [d for d in (_doc(ep, f"review/{fname}") for _, fname in listing(ep, "review", REVIEW_NAME)) if d]}
    if name == "audio":
        parts = []
        for n in sorted(_audio_parts(ep)):
            item = {"part": n, "summary": None, "flagged": [], "error": None}
            try:
                rep = read_json(ep, f"audio/part{n}/report.json")
            except ValueError as e:
                rep, item["error"] = None, f"can't read report.json: {e}"
            try:
                _audio_report(rep, item)
            except (TypeError, AttributeError, ValueError) as e:      # one odd report must not hide the others
                item["summary"], item["flagged"] = None, []
                item["error"] = f"report.json isn't in the shape the page expects: {e}"
            parts.append(item)
        return {"parts": parts}
    if name == "sources":
        marker = None
        try:
            m = read_json(ep, "air/sources.json")
            if isinstance(m, dict):
                marker = {"stage": str(m.get("stage") or "after air"), "at": str(m.get("at") or ""),
                          "folder": Path(str(m.get("out") or "")).name}
        except ValueError:
            marker = {"stage": "unreadable", "at": "", "folder": ""}
        plans, parts = _plans(ep), []
        for n, (text, _) in sorted(_scripts(ep).items()):
            known = dict(plan_facts(plans.get(n, {}).get("plan", {})))
            parts.append({"part": n, "facts": [{"id": i, "text": known.get(i), "missing": i not in known}
                                               for i in tags_in(text)]})
        site = [d for d in (_doc(ep, f"site/{f}") for f in ("facts-used.md", "transcript.txt")) if d]
        return {"marker": marker, "parts": parts, "site": site}
    raise KeyError(name)


def _audio_report(rep, item):
    """Fill ITEM from a part's report.json, checking each field's type."""
    if not isinstance(rep, dict):
        return
    summ = rep.get("summary") if isinstance(rep.get("summary"), dict) else {}
    item["summary"] = {k: summ.get(k) for k in ("sentences", "flags", "duration_s", "I_LUFS", "peak_dBFS", "LRA")
                       if isinstance(summ.get(k), (int, float)) and not isinstance(summ.get(k), bool)}
    sentences = rep.get("sentences")
    for s in sentences if isinstance(sentences, list) else []:
        if isinstance(s, dict) and s.get("flag"):
            takes = s.get("takes") if isinstance(s.get("takes"), list) else []
            pick = s.get("chosen") if isinstance(s.get("chosen"), int) else 0
            take = takes[pick] if 0 <= pick < len(takes) and isinstance(takes[pick], dict) else {}
            sim = take.get("sim")
            item["flagged"].append({"n": s.get("n") if isinstance(s.get("n"), int) else None,
                                    "who": str(s.get("who") or ""), "text": str(s.get("text") or ""),
                                    "heard": str(take.get("heard") or ""), "sim": sim if isinstance(sim, (int, float)) else None})
            if len(item["flagged"]) >= 200:
                break


def _audio_parts(ep):
    """Parts with an audio/partN folder (not a link)."""
    d = Path(ep) / "audio"
    if d.is_symlink() or not d.is_dir():
        return set()
    out = set()
    for f in d.iterdir():
        m = re.fullmatch(r"part([1-9]\d?)", f.name, re.ASCII)
        if m and f.is_dir() and not f.is_symlink():
            out.add(int(m.group(1)))
    return set(sorted(out)[:MAX_FILES])


# ---- notes: each entry is a heading the page owns and a fenced block, so nothing in a note is read as
# Markdown (no headings, links or images) and the block's edges are unambiguous.

def note_entry(stamp, text):
    longest = max((len(m.group(0)) for m in re.finditer(r"~+", text)), default=0)
    fence = "~" * max(3, longest + 1)
    return f"\n## {stamp} · from the web page\n\n{fence}text\n{text}\n{fence}\n"


def append_note(ep, entry):
    """Append to NOTES.md, never through a link, and never past the size the page can read back."""
    fd = os.open(Path(ep) / "NOTES.md", os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644)
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        raise OSError("NOTES.md is not a plain file")
    if st.st_size + len(entry.encode("utf-8")) > MAX_NOTES_FILE:
        os.close(fd)
        raise OSError(f"NOTES.md is full ({MAX_NOTES_FILE // (1024 * 1024)} MB): move the old notes out of it first")
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(entry)


def read_notes(ep, limit=20):
    """The notes this page left in NOTES.md, newest first, with their text exactly as written."""
    token = _budget.set(None)           # notes have their own cap; a tab's budget would cut the newest off
    try:
        got = read_text(ep, "NOTES.md", MAX_NOTES_FILE)
    finally:
        _budget.reset(token)
    if got is None:
        return []
    if got[1]:                          # read whole or not at all: a cut could split a note's block
        return [{"at": "", "text": f"NOTES.md is bigger than {MAX_NOTES_FILE // (1024 * 1024)} MB, so its notes "
                 "can't be shown here. Move the old ones out of it."}]
    lines = got[0].splitlines()
    notes, i = [], 0
    while i < len(lines):
        h = HEADING.fullmatch(lines[i])
        if not h:
            i += 1
            continue
        j = i + 1
        while j < len(lines) and not lines[j].strip():
            j += 1
        fm = FENCE.fullmatch(lines[j]) if j < len(lines) else None
        if not fm:
            i = j
            continue
        body, k = [], j + 1
        while k < len(lines) and lines[k] != fm.group(1):
            body.append(lines[k])
            k += 1
        if k < len(lines):               # a closed block only
            text = "\n".join(body)
            notes.append({"at": h.group(1), "text": text[:MAX_NOTE_SHOWN] + ("…" if len(text) > MAX_NOTE_SHOWN else "")})
        i = k + 1
    return list(reversed(notes))[:limit]
