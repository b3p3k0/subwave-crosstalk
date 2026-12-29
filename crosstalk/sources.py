# SPDX-License-Identifier: GPL-3.0-or-later
"""Before air or after: a transcript, a joined recording, and the list of facts each part used. Before any run
every part is included (publish it before the show, so listeners can check the facts as it plays); after a
run, only the parts the air log heard on air (--all-parts for every part).

  python3 -m crosstalk sources EPISODE_DIR OUTDIR [--title "Show, Friday 18 December"]

Reads EPISODE_DIR/script/partN.txt, EPISODE_DIR/plans/partN.json and EPISODE_DIR/audio/partN/final.wav.
Writes OUTDIR/transcript.txt (fact tags removed), OUTDIR/episode.json (parts and paragraphs, for a web
page), OUTDIR/facts-used.md (every fact ID that made it to air, with its line from the plan: the
starting point of a sources page), and OUTDIR/episode.mp3 (the parts joined, two seconds apart).
"""
import argparse
import datetime as dt
import json
import re
import subprocess
from pathlib import Path

from . import config
from .render import TAG

FACT_ID = re.compile(r"[A-Z]+\d*(?:-[0-9A-Z]+[a-z]?)?")


def part_no(p):
    return int(re.sub(r"\D", "", p.stem))


def paragraphs(script):
    for para in re.split(r"\n\s*\n", script.read_text()):
        para = "\n".join(l for l in para.splitlines() if not l.lstrip().startswith("#")).strip()
        m = re.match(r"([A-Z]+):\s*(.*)", para, re.S)
        if m:
            yield m.group(1), m.group(2)


def plan_facts(plan_path):
    if not plan_path.exists():
        return {}
    facts = {}
    facts_field = json.loads(plan_path.read_text()).get("facts", "")
    if isinstance(facts_field, list):
        facts_field = "\n".join(str(x) for x in facts_field)
    for line in facts_field.splitlines():
        m = re.match(r"\s*([A-Z]+\d*-[0-9A-Z]+[a-z]?)\b[\s:.)-]*(.*)", line)
        if m:
            facts[m.group(1)] = m.group(2).strip()
    return facts


RUN_STEPS = ("pressed", "already queued", "ON AIR", "finished", "STOPPED", "run done")


def mark(ep, out, stage):
    """air/sources.json: where the page went and which stage it shows (before air, after air, all parts, or
    did not air). The web page reads it for the pipeline."""
    (ep / "air").mkdir(exist_ok=True)
    (ep / "air" / "sources.json").write_text(json.dumps(
        {"out": str(out.resolve()), "stage": stage,
         "at": dt.datetime.now().astimezone().isoformat(timespec="seconds")}) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="crosstalk sources")
    ap.add_argument("episode")
    ap.add_argument("outdir")
    ap.add_argument("--title", default="")
    ap.add_argument("--no-audio", action="store_true")
    ap.add_argument("--all-parts", action="store_true", help="include parts the air log never heard on air")
    ap.add_argument("--config", default=None)
    a = ap.parse_args(argv)
    cfg = config.load(a.config)
    names = {tag: h.get("name", tag.title()) for tag, h in cfg["cast"].items()}
    ep, out = Path(a.episode), Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    scripts = sorted(ep.glob("script/part*.txt"), key=part_no)
    if not scripts:
        raise SystemExit(f"no script/partN.txt under {ep}")
    air_log = ep / "air" / "air.log"
    records = []
    if air_log.exists():
        for line in air_log.read_text().splitlines():
            try:
                rec = json.loads(line) if line.strip() else {}
            except ValueError:
                continue
            records.append(rec if isinstance(rec, dict) else {})
    # Only the latest run counts, as in `air status`. A log with play records but no "run start" (cut short,
    # or written by hand) still counts as a run: never treat evidence of air as "before air".
    starts = [i for i, r in enumerate(records) if r.get("step") == "run start"]
    latest = records[starts[-1]:] if starts else records
    ran = bool(starts) or any(r.get("step") in RUN_STEPS for r in records)
    stage = "all parts" if a.all_parts else ("after air" if ran else "before air")
    if stage == "before air":
        print("before air: every part is included, so listeners can check the facts while the show plays. "
              "Run this again after the show: it then keeps only what aired.")
    if stage == "after air":
        aired = {r.get("part") for r in latest if r.get("step") == "ON AIR"}
        skipped = [part_no(x) for x in scripts if part_no(x) not in aired]
        if skipped:
            print(f"left out parts {skipped}: the air log never heard them on air (--all-parts to include them)")
        scripts = [x for x in scripts if part_no(x) in aired]
        if not scripts:
            mark(ep, out, "did not air")
            raise SystemExit("the latest run put no part on air: nothing to publish. If a sources page went up "
                             "before air, take it down or mark it as not aired (--all-parts publishes every part anyway)")
    title = a.title or f"{cfg['show'].get('name', 'Show')}, {ep.name}"
    if stage == "before air":
        lines = [title, "Before air: the talk as written for the show. Fact tags are removed.", ""]
        used_md = [f"# Facts in this episode (before air): {title}", ""]
    else:
        lines = [title, "A transcript of the talk only. Fact tags are removed.", ""]
        used_md = [f"# Facts used on air: {title}" if stage == "after air" else f"# Facts in this episode: {title}", ""]
    data = {"title": title, "parts": []}
    wavs = []
    for s in scripts:
        n = part_no(s)
        lines += [f"PART {n}", ""]
        facts = plan_facts(ep / "plans" / f"part{n}.json")
        used, paras = [], []
        for who, said in paragraphs(s):
            for tag in TAG.findall(said):
                for fid in FACT_ID.findall(tag):
                    if fid not in used:
                        used.append(fid)
            clean = TAG.sub("", said).strip()
            lines += [f"{names.get(who, who.title())}: {clean}", ""]
            paras.append({"who": names.get(who, who.title()), "said": clean})
        used_md += [f"## Part {n}", ""]
        used_md += [f"- **{fid}**: {facts.get(fid, '(not in the plan: check the script)')}" for fid in used] or ["- none"]
        used_md.append("")
        wav = ep / "audio" / f"part{n}" / "final.wav"
        wavs.append(wav)
        data["parts"].append({"n": n, "paras": paras, "facts": used})
    (out / "transcript.txt").write_text("\n".join(lines))
    (out / "facts-used.md").write_text("\n".join(used_md))
    (out / "episode.json").write_text(json.dumps(data, ensure_ascii=False, indent=1))
    if not a.no_audio:
        missing = [str(w) for w in wavs if not w.exists()]
        if missing:
            raise SystemExit(f"missing recordings: {', '.join(missing)} (or pass --no-audio)")
        inputs = []
        for w in wavs:
            inputs += ["-i", str(w)]
        k = len(wavs)
        filt = [f"[{i}:a]aresample=24000,aformat=channel_layouts=mono[a{i}]" for i in range(k)]
        if k == 1:
            filt.append("[a0]anull[out]")
        else:
            inputs += ["-f", "lavfi", "-t", "2", "-i", "anullsrc=r=24000:cl=mono"]
            filt.append(f"[{k}:a]asplit={k - 1}" + "".join(f"[s{j}]" for j in range(k - 1)))
            chain = "".join(f"[a{i}][s{i}]" if i < k - 1 else f"[a{i}]" for i in range(k))
            filt.append(f"{chain}concat=n={2 * k - 1}:v=0:a=1[out]")
        subprocess.run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", ";".join(filt),
                        "-map", "[out]", "-ac", "1", "-b:a", "64k", str(out / "episode.mp3")], check=True)
    mark(ep, out, stage)
    print(f"wrote {out}/transcript.txt, facts-used.md, episode.json" + ("" if a.no_audio else ", episode.mp3"))
