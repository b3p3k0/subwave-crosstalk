# SPDX-License-Identifier: GPL-3.0-or-later
"""Episode folders as the web page sees them: which one airs next, how far each has come, and the notes
left for the producer.

Folders are named for their air date (YYYY-MM-DD), as `crosstalk new` makes them."""
import datetime as dt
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


def _files(ep, pattern, n_parts, rx):
    """Parts 1..n_parts that have a regular file matching pattern; rx picks the part number from the path."""
    found = set()
    for f in ep.glob(pattern):
        m = rx.fullmatch(f.relative_to(ep).as_posix())
        if m and f.is_file() and not f.is_symlink() and 1 <= int(m.group(1)) <= n_parts:
            found.add(int(m.group(1)))
    return len(found)


def topics_chosen(ep):
    """Topic selection has no file of its own: count it done once PLAN.md says more than `crosstalk new`'s
    template, or once any part has a plan."""
    plan = Path(ep) / "PLAN.md"
    try:
        text = plan.read_text(encoding="utf-8", errors="replace") if plan.is_file() else ""
    except OSError:
        text = ""
    body = [l for l in text.splitlines() if l.strip() and not l.startswith("# Episode ")
            and not l.startswith("Lineup, part jobs and lengths")]
    return bool(body)


def sources_stage(ep):
    """Which stage the last `crosstalk sources` showed: before air, after air, all parts, did not air; or None."""
    f = Path(ep) / "air" / "sources.json"
    if not f.is_file():
        return None
    try:
        return str(json.loads(f.read_text()).get("stage") or "after air")    # older markers had no stage
    except (OSError, ValueError, AttributeError):
        return "after air"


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
    reviewed = review.is_dir() and any(f.is_file() for f in review.iterdir())
    stage = sources_stage(ep)
    ran = any(e.get("step") == "run start" for e in st.get("events") or [])
    if stage is None:
        src = (False, "not yet")
    elif stage == "did not air":
        src = (False, "nothing aired: take the page down")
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
    return out


# ---- notes: each entry is a heading the page owns and a fenced block, so nothing in a note is read as
# Markdown (no headings, links or images) and the block's edges are unambiguous.

def note_entry(stamp, text):
    longest = max((len(m.group(0)) for m in re.finditer(r"~+", text)), default=0)
    fence = "~" * max(3, longest + 1)
    return f"\n## {stamp} · from the web page\n\n{fence}text\n{text}\n{fence}\n"


def append_note(ep, entry):
    """Append to NOTES.md, never through a link."""
    fd = os.open(Path(ep) / "NOTES.md", os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError("NOTES.md is not a plain file")
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(entry)


def read_notes(ep, limit=20):
    """The notes this page left in NOTES.md, newest first, with their text exactly as written."""
    f = Path(ep) / "NOTES.md"
    if not f.is_file() or f.is_symlink():
        return []
    lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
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
            notes.append({"at": h.group(1), "text": "\n".join(body)})
        i = k + 1
    return list(reversed(notes))[:limit]
