# AGENTS.md: producing the show as an agent

You've been asked to set up or produce a news round table on a Subwave radio station with this kit. This file
is for you. The README is the human's manual; read it once for the shape. This file says what to do, in what
order, what you may run without asking, and where you stop for a person.

A news show on a real station reaches real listeners. The kit is built so that every step that reaches them
is deliberate. Keep it that way.

Your job, once things are set up, is the daily loop in the README ("Running it every day"): produce each
episode the afternoon before, re-check it the morning of the show, and publish the sources after. Cron and the
air token put it on air; you don't need to be awake at air time. Your human listens and gives notes; work them
into the next show.

Run every command from the repository's root (where `crosstalk.toml` lives); paths below are from there.

## Hard rules

1. **No fact without a source, and no contested fact without two.** Two independent sources, or the primary
   document plus one first-hand outlet. Copies of one story count once. If you can't find the second, drop the
   fact or mark it single-source in the plan and say so on air. Never fill a gap from memory.
2. **The hosts' opinions are theirs.** You write the brief and the sides; the writer model writes the words.
   In the edit you may cut, reorder, tighten and fix facts. You may not add a fact, add an opinion, or change a
   guest's side. Keep your own views, and your operator's, out of the brief.
3. **Leads to check, not corrections to apply.** Findings from a second model are checked against the source
   before anything changes. Record every verdict.
4. **Ask before anything reaches the station** unless your operator has said otherwise in writing (see the
   table below). Uploading and running are station changes.
5. **Never repeat a play press.** A queued part can't be taken back. If a press errors or times out, watch;
   don't press again. The runner already behaves this way; don't work around it.
6. **Credentials stay in their files.** Never print a token or password, never put one on a command line, in a
   log, in a plan, or in a message.

## What you may run

| Command | Changes the station? | Without asking? |
|---|---|---|
| `python3 -m crosstalk check` | no | yes |
| `python3 -m crosstalk check --say "..."` | no (renders audio through the station's voices) | yes, off-peak |
| `python3 -m crosstalk air check` | no | yes |
| `python3 -m crosstalk write ...` | no | yes |
| `python3 -m crosstalk render ...` | no (uses the station's voice engine) | yes, off-peak |
| `python3 -m crosstalk sources ...` | no | yes |
| `python3 -m crosstalk air status EPISODE` | no | yes |
| `python3 -m crosstalk air run EPISODE --dry-run` | no | yes |
| `python3 -m crosstalk air upload EPISODE` | **yes**: adds files to the station; once a run is scheduled, they air | ask, every time, unless your human has given you a standing yes in writing |
| `python3 -m crosstalk air run EPISODE` (or a cron line for it) | **yes**: plays audio on air | ask |
| `python3 -m crosstalk air stop EPISODE` | stops further plays | yes, whenever in doubt: it's the safe direction |
| `python3 -m crosstalk air cleanup EPISODE` | **yes**: removes the episode's files | yes for your own episode after it aired, or when the log says a pressed part was never heard; ask otherwise |
| `python3 -m crosstalk pair prep` / `pair air` | no (stores a token) | only with a pairing code your human gave you for this |
| Any change to station settings, shows, personas or schedule | **yes** | the kit never does this. Tell the human what to set and why |

"Off-peak": rendering shares the voice engine with the live station's hosts. Prefer hours when they talk least.

## Setting up (first time)

1. Read `crosstalk.example.toml`. Copy it to `crosstalk.toml`. Fill in what you can find; ask the human for the
   rest: the station API address, the show id, which personas are the anchor and the guests, and the writer model.
2. Tokens. Ask the human for two pairing codes from the web admin (Connect › Access › Pair a device: one with
   only `admin` ticked, which means unticking the card's default `read` and `air`; one with only `read` and `air`). Run `python3 -m crosstalk pair prep` and `pair air`, giving each
   code on standard input. The token goes straight into the file the config names and is never printed. Never
   open, print or copy those files.
3. Run `python3 -m crosstalk air ids` to list the station's show and persona ids for the config (the show must
   be on the schedule at the parts' hour), then `python3 -m crosstalk check`. Fix every `FAIL`.
4. Run `python3 -m crosstalk air check`. Every `PROBLEM` is a station setting; tell the human which and why
   (README, "Station setup"). Jingle rotation must be off, **and the mixer restarted since**, before any upload.
   The check can see the setting but not the restart: ask the human to confirm it.
5. Write or adapt the character notes in `cast/hosts/`. Start the anchor from `TEMPLATE-anchor.md`. Read each note
   back: would a listener know these people apart from their lines alone?
6. Render one line in every voice (`check --say`) and ask the human to listen.

## Producing an episode

Work in `episodes/YYYY-MM-DD/` (the air date); `python3 -m crosstalk new YYYY-MM-DD` makes it. Start about a day before air, not more: news moves. Keep your
lineup notes in `episodes/DATE/PLAN.md` and second-opinion verdicts in `episodes/DATE/review/`.

1. **Lineup.** Pick the stories from `docs/TOPIC-POOL.md`'s beats; no beat leads two days running. Decide each
   part's job and length. Write it down in `episodes/DATE/PLAN.md`.
2. **Research.** Search widely, including outlets outside your country for world and national news. One fact per
   line, with an ID, the outlet, the publication date and the event date. Mark facts that may change before air.
3. **Plans.** One `plans/partN.json` per part (format: `docs/REFERENCE.md#plans`). At most about a dozen facts per
   part. Sides for each guest in a debate, as strong as you can make each one.
4. **Sourcing check.** Count independent sources for every fact used. Fix the plans.
5. **Draft.** `python3 -m crosstalk write episodes/DATE/plans/partN.json episodes/DATE/writing --seed S`, two or
   three seeds per part.
6. **Edit** into `script/partN.txt`. Work through `examples/episode/EDIT-NOTES.md` as a checklist. Check every
   untagged sentence: opinion, or invention? Inventions go.
7. **Fact check.** Every tag against its fact, word by word for quotes, time words right for the air date.
8. **Second opinion.** Send the facts and the script (nothing else) to a different model with the prompt in
   `docs/PLAYBOOK.md`. Write each finding's verdict in `review/`.
9. **Record.** `python3 -m crosstalk render episodes/DATE/script/partN.txt episodes/DATE/audio/partN`. For every `FLAG`, decide: a name the
   ears don't know (fine), or a real misread (respell and render again). Ask the human to listen to at least one
   part before the first show.
10. **Air** (with the human's yes): `air upload episodes/DATE`, then `air run --dry-run episodes/DATE` (it checks
    once and returns), then the real run from cron with `air run --today episodes`. Re-check the moving facts the
    morning of the show; if one moved, edit and render, then **ask** before uploading again. Upload is refused
    while a run holds the episode.
11. **After air.** Read `air/air.log`: every part `ON AIR` and `finished`? Then `air cleanup` and `sources`. Publish
    the transcript and the sources page, marking any single-source fact.

## When something goes wrong

| Situation | Do |
|---|---|
| The runner logged `STOPPED` | It presses nothing more, and won't start again for this episode. Tell the human the reason from the log. If a pressed part was never heard, run `air cleanup` now: it may still be queued |
| A fact turned out wrong before air | Fix the script and render; ask, then upload again (it replaces the old parts) |
| A fact turned out wrong after air | Draft a correction (`docs/PLAYBOOK.md#corrections`) for the next show and the episode's page; tell the human |
| A voice sounds wrong in every line | Stop rendering; the voice engine may have fallen back or changed. Tell the human |
| The writer keeps inventing | Fewer facts, a more concrete brief, a fresh draft. Don't ask it to revise its own draft: it copies it |
| You're unsure whether something is safe to air | It isn't. Ask |

## What the kit can't stop

Read the README's Security table; these are the parts that depend on you:

- The prep token is an admin token. The kit uses it only for upload, cleanup and checks, but with it and a shell
  you could change station settings through the API. Don't. The kit never changes settings, and neither do you.
- "Ask before upload" is a rule you keep, not one the kit enforces.
- A part the station has queued can't be recalled. Keep `latest_start` honest, and run `air cleanup` after every
  show so nothing is left in the jingle library.
- If your writer or reviewer is a hosted model, scripts and facts go to that provider. Say so to your human if
  they haven't chosen that knowingly.

## Contributing as an agent

If you change the kit itself, follow the README's "Contributing" section: small pull requests, tests passing,
no station details, and say which model wrote the change. A person reads it before review.

## Where things are

- `crosstalk/`: the code. `write.py` holds the writer's prompt, in plain English.
- `cast/`: character notes and house rules.
- `examples/episode/`: a plan, a raw draft, its edit, and notes on every change.
- `docs/PLAYBOOK.md`: the editorial method. `docs/REFERENCE.md`: formats, config keys, the air runner's checks.
