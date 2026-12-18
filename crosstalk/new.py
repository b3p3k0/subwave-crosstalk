# SPDX-License-Identifier: GPL-3.0-or-later
"""Make an episode folder.

  python3 -m crosstalk new 2026-12-21 [--root episodes] [--from-example]

Creates ROOT/DATE/ with plans/, writing/, script/, review/, audio/ and air/, and a PLAN.md for your lineup notes.
--from-example copies the example plan and script in, to try the steps end to end.
"""
import argparse
import datetime as dt
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent


def main(argv=None):
    ap = argparse.ArgumentParser(prog="crosstalk new")
    ap.add_argument("date", help="the air date, YYYY-MM-DD")
    ap.add_argument("--root", default="episodes")
    ap.add_argument("--from-example", action="store_true")
    a = ap.parse_args(argv)
    try:
        day = dt.date.fromisoformat(a.date).isoformat()
    except ValueError:
        raise SystemExit("the date is YYYY-MM-DD")
    ep = Path(a.root) / day
    if ep.exists():
        raise SystemExit(f"{ep} exists")
    for sub in ("plans", "writing", "script", "review", "audio", "air"):
        (ep / sub).mkdir(parents=True)
    (ep / "PLAN.md").write_text(f"# Episode {day}\n\nLineup, part jobs and lengths, and anything that may change before air.\n")
    if a.from_example:
        ex = HERE / "examples" / "episode"
        shutil.copy(ex / "plans" / "part1.json", ep / "plans" / "part1.json")
        shutil.copy(ex / "script" / "part1.txt", ep / "script" / "part1.txt")
    print(f"made {ep}/ (plans, writing, script, review, audio, air, PLAN.md)")
    return 0
