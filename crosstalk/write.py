# SPDX-License-Identifier: GPL-3.0-or-later
"""Draft one part of the show as a multi-voice script, in one model call.

  python3 -m crosstalk write PLAN.json OUTDIR [--seed N] [--temperature T]

The system prompt carries the anchor's and the guests' character notes, the station's house
rules and the ear rules. Request and response are saved next to the text, so the edit that
follows can be checked against what the model was given.
"""
import argparse
import json
import os
import random
import re
import time
from pathlib import Path

from . import config, http

FORMAT = """You are writing one part of {show}, {description} on {station}. It is pre-recorded and airs {airs}.
{count} people are at the table. Write their words as a radio script: every paragraph starts with the speaker's
name in capitals and a colon ({tags}), then only what that person says out loud. No stage directions, no sound
cues, no laughter marks, no music cues, no headings. Write nothing but the script.

The voices, in their own character notes:

{anchor} (the anchor):
{anchor_soul}

{guests}

How the show sounds: an informative listen. Some stories are told straight; some get a real back-and-forth. In a
discussion the guests disagree because they see it differently, they answer each other rather than taking turns at
speeches, and nobody runs long: most turns are one to four sentences. Each guest holds their side to the end and
defends its hardest part too, not only its easy part: when pushed on their weakest point, a guest finds an angle on
it rather than giving it up. At most one small concession per guest per part, and never the other side's central
claim; "I agree with", "you're right" and similar surrenders are out. Reach for everyday comparisons listeners have
lived, not only legal or policy language. Every exchange moves the argument: a new reason, a new fact, or a direct
answer. A point already made is never made again in other words; when the sides have said their piece, {anchor_name}
wraps. A technical term (a chemical, a law, an acronym) gets one plain sentence of what it is and why it matters the
first time it's named. A guest's signature line or story is used at most once in the whole show. {anchor_name} sets
things up in plain words, hands off, keeps it moving and pulls it back; the anchor does not take sides. Guests sound
like opinions when they give opinions. Never say a guest was assigned a side.

Facts: use only the facts given to you for this part. Each fact has an ID. After any sentence that states a fact,
put its ID in square brackets exactly as it is written in the facts, like [{id1}]; several IDs are fine, like
[{id1}, {id2}]. Opinions, questions and
reactions get no tag. Never invent a detail, a number, a name, a quote or a date that is not in the facts. If
something is unknown, the hosts can say it's unknown. You don't have to use every fact. Name a source out loud only
for a quote, a disputed claim or a contested number ("the Associated Press reported...").

Ear rules: one idea per sentence; subject close to its verb; say who is speaking before a quote, never after; few
numbers, rounded where honest, and never make the listener do math; numbers, dates and units in words; acronyms with
spaces for the voice ("E P A"); no phrase or image twice; tell it, don't list it. Talk the way people talk on the
radio: contractions almost always (it's, don't, they're, that's, we've), full forms only for weight. Every word in
the script is spoken aloud: never write who is about to speak ("{anchor_name} asks:"), never mention a fact list,
notes, sources sheet or brief, and never describe what anyone is doing. Each guest sounds like their own character
note, in rhythm as well as opinion.
{rules}"""


def soul(cfg, tag):
    host = cfg["cast"][tag]
    if "soul_file" not in host:
        raise SystemExit(f"cast.{tag}: set soul_file (the host's character note)")
    text = config.path_of(cfg, host["soul_file"]).read_text()
    return re.sub(r"<!--.*?-->\s*", "", text, flags=re.S).strip()   # template comments never reach the model


def facts_text(plan):
    f = plan.get("facts")
    if isinstance(f, list):
        f = "\n".join(str(x) for x in f)
    if not f or not str(f).strip():
        raise SystemExit("the plan has no facts: a part with nothing to stand on invents")
    return str(f)


def build_prompt(cfg, plan):
    show = cfg["show"]
    anchor = show["anchor"]
    panel = plan.get("panel") or show.get("default_panel") or []
    if not panel:
        raise SystemExit("plan has no panel and show.default_panel is empty: name the guests")
    for tag in panel:
        if tag not in cfg["cast"] or tag == anchor:
            raise SystemExit(f"panel guest {tag!r} is not a [cast.*] guest")
    guests = "\n".join(f"{tag} (guest):\n{soul(cfg, tag)}\n" for tag in panel)
    ids = re.findall(r"^\s*([A-Z]+\d*-[0-9A-Z]+[a-z]?)\b", facts_text(plan), re.M) or ["A-1", "A-2"]
    ids = (ids + ids)[:2] if len(ids) < 2 else ids[:2]
    tags = ", ".join(f"{t}:" for t in [anchor, *panel])
    rules = ""
    if show.get("house_rules_file"):
        rules = "\nStation house rules for every host:\n" + config.path_of(cfg, show["house_rules_file"]).read_text().strip()
    system = FORMAT.format(
        show=show.get("name", "the show"), description=show.get("description", "a talk segment"),
        station=cfg["station"].get("name", "the station"), airs=show.get("airs", "at a set time"),
        count=len(panel) + 1, tags=tags, anchor=anchor, anchor_name=anchor.title(),
        anchor_soul=soul(cfg, anchor), guests=guests, rules=rules, id1=ids[0], id2=ids[1])
    words = int(plan["minutes"] * cfg.get("writer", {}).get("words_per_minute", 150))
    sides = plan.get("sides") or {}
    side_txt = "".join(f"\n- {k.title()} argues: {v}" for k, v in sides.items())
    user = (f"Write {plan['part']} of today's show, about {words} words (about {plan['minutes']} minutes spoken).\n\n"
            f"What this part does:\n{plan['brief']}\n\n"
            + (f"Where the guests stand in this part (they argue it as their own view; never announce it):{side_txt}\n\n"
               if sides else "")
            + "What listeners already heard earlier in the show (a summary, not to be repeated):\n"
            + f"{plan.get('heard') or 'Nothing yet: this is the top of the show.'}\n\n"
            + "Facts for this part:\n" + facts_text(plan))
    return system, user, words


def main(argv=None):
    ap = argparse.ArgumentParser(prog="crosstalk write")
    ap.add_argument("plan")
    ap.add_argument("outdir")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--temperature", type=float, default=None)
    ap.add_argument("--config", default=None)
    a = ap.parse_args(argv)
    cfg = config.load(a.config)
    w = cfg.get("writer") or {}
    if not w.get("url") or not w.get("model"):
        raise SystemExit("config [writer] needs url and model")
    plan = json.loads(Path(a.plan).read_text())
    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    system, user, words = build_prompt(cfg, plan)
    seed = a.seed if a.seed is not None else random.randrange(2**31)
    body = {"model": w["model"], "seed": seed,
            "temperature": a.temperature if a.temperature is not None else w.get("temperature", 0.8),
            "max_tokens": max(2500, words * 3),
            **(w.get("extra") or {}),
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    stem = f"{plan['part']}-s{seed}"
    (out / f"request-{stem}.json").write_text(json.dumps(body, indent=1))
    headers = {"Content-Type": "application/json"}
    if w.get("api_key_env"):
        key = os.environ.get(w["api_key_env"])
        if not key:
            raise SystemExit("writer.api_key_env names a variable that isn't set (it takes the variable's name, "
                             "not the key)")
        headers["Authorization"] = f"Bearer {key}"
    t0 = time.time()
    if "Authorization" in headers:
        http.register_secret(headers["Authorization"].split(" ", 1)[1])
    payload, _ = http.call("POST", w["url"], json.dumps(body).encode(), headers, w.get("timeout", 1800))
    res = json.loads(payload)
    (out / f"response-{stem}.json").write_text(json.dumps(res, indent=1))
    text = (res["choices"][0]["message"].get("content") or "").strip()
    (out / f"{stem}.txt").write_text(text + "\n")
    print(f"{stem}: {len(text.split())} words, {round(time.time() - t0)} s -> {out / (stem + '.txt')}")
