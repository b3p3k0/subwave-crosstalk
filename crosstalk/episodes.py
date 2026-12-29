# SPDX-License-Identifier: GPL-3.0-or-later
"""Episode folders as the web page sees them: which one airs next, and how far each has come.

Folders are named for their air date (YYYY-MM-DD), as `crosstalk new` makes them. Everything here only reads."""
import datetime as dt
import json
import re
from pathlib import Path

from . import config

DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_PART = re.compile(r"part(\d+)")


def root_of(cfg, given=None):
    """The folder that holds the date folders: --episodes, else [ui] episodes (relative to the config file)."""
    if given:
        return Path(given).expanduser().resolve()
    return config.path_of(cfg, (cfg.get("ui") or {}).get("episodes", "episodes")).resolve()


def dated(root):
    """(date, folder) for every date-named folder under root, oldest first."""
    out = []
    if not root.is_dir():
        return out
    for p in root.iterdir():
        if p.is_dir() and not p.is_symlink() and DATE.fullmatch(p.name):
            try:
                out.append((dt.date.fromisoformat(p.name), p))
            except ValueError:
                continue
    return sorted(out)


def next_to_air(root, today):
    """Today's folder, or else the soonest one after today; None when nothing is coming up."""
    for day, p in dated(root):
        if day >= today:
            return p
    return None


def by_name(root, name):
    """The date folder called NAME under root, or None. NAME comes from the page, so it is checked strictly."""
    if not isinstance(name, str) or not DATE.fullmatch(name):
        return None
    p = root / name
    return p if p.is_dir() and not p.is_symlink() else None


def pipeline(ep, n_parts, rows):
    """The steps the kit can see in the folder, each with how many parts have reached it.
    Picking stories and research are the producer's own work: no file says when they are done."""
    ep = Path(ep)
    recorded = {int(m.group(1)) for f in ep.glob("audio/part*/upload.*") if (m := _PART.fullmatch(f.parent.name))}
    manifest = ep / "air" / "jingles.json"
    uploaded = 0
    if manifest.exists():
        try:
            uploaded = len(json.loads(manifest.read_text()).get("parts") or [])
        except (ValueError, AttributeError):
            uploaded = 0
    review = ep / "review"
    steps = [
        ("plan", "Plan", len({int(m.group(1)) for f in ep.glob("plans/part*.json") if (m := _PART.fullmatch(f.stem))})),
        ("write", "Write", len({int(m.group(1)) for f in ep.glob("writing/part*-s*.txt") if (m := _PART.match(f.name))})),
        ("edit", "Edit", len({int(m.group(1)) for f in ep.glob("script/part*.txt") if (m := _PART.fullmatch(f.stem))})),
        ("review", "Second opinion", None if not review.is_dir() else (1 if any(review.iterdir()) else 0)),
        ("record", "Record", len(recorded)),
        ("upload", "Upload", uploaded),
        ("air", "On air", sum(1 for r in rows if r["state"] == "finished")),
        ("sources", "Sources page", 1 if (ep / "air" / "sources.json").exists() else 0),
    ]
    out = []
    for key, label, count in steps:
        if key in ("review", "sources"):
            done = bool(count)
            out.append({"key": key, "label": label, "count": None, "of": None, "done": done})
        else:
            out.append({"key": key, "label": label, "count": count, "of": n_parts, "done": bool(n_parts) and count >= n_parts})
    return out


def read_notes(ep, limit=20):
    """The notes this page left in NOTES.md (its own entry format), newest first."""
    f = Path(ep) / "NOTES.md"
    if not f.exists():
        return []
    notes, cur = [], None
    for line in f.read_text().splitlines():
        m = re.fullmatch(r"## (\S+ \S+) · from the web page", line)
        if m:
            cur = {"at": m.group(1), "text": ""}
            notes.append(cur)
        elif line.startswith("## "):
            cur = None               # someone else's heading: not ours
        elif cur is not None:
            cur["text"] = (cur["text"] + "\n" + line).strip()
    return list(reversed(notes))[:limit]
