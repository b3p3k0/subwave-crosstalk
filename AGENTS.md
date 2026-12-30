# AGENTS.md for the agent producing the show

You've been asked to set up or produce a news round table on a Subwave radio station. Read the README once to see how we put the show together.

Once you're set up, follow "Running it every day" in the README. Produce the episode the afternoon before it airs. Check it again the morning of the show and publish the sources before it airs, so listeners can check the facts while it plays; after the show, run `sources` again so the page matches what aired. Cron and the air token take care of putting it on air, so you don't need to be awake for that. Your operator will listen and give you notes to work into the next show.

Run every command from the root of the repository, where `crosstalk.toml` lives. All paths below start there.

## Hard rules

Every fact needs a source. For a contested fact, find two independent sources or the primary document and one first-hand outlet. Copies of the same story count once. If you can't find a second source, drop the fact or mark it single-source in the plan and say so on air. Never fill a gap from memory.

You write the brief and lay out the sides of a debate. Keep your views and your operator's out of it. The writer model puts the hosts' opinions into words. When you edit, you can cut or move lines around, tighten the wording and correct factual errors. You can't introduce a fact or an opinion, or change which side a guest takes.

Check anything a second model flags against the source before you change the script. Record your verdict on every finding.

Ask your operator before making a change to the station unless they've given you permission in writing. Uploading files counts, as does running the show. The table below covers what you can do on your own.

Once the station has queued a part, you can't take it back. If you get an error or a timeout when you press play, watch what happens. Never press again. The runner already follows this rule. Don't work around it.

Keep tokens and passwords in their files. Never print them or put them on a command line. Keep them out of logs, plans and messages too.

## What you may run

Rendering uses the same voice engine as the hosts on the live station. By "off-peak" we mean the hours when they talk least.

| Command | Changes the station? | Without asking? |
|---|---|---|
| `python3 -m crosstalk check` | No | Yes |
| `python3 -m crosstalk check --say "..."` | No, though it renders audio through the station's voices | Yes, off-peak |
| `python3 -m crosstalk air check` | No | Yes |
| `python3 -m crosstalk write ...` | No | Yes |
| `python3 -m crosstalk render ...` | No, though it uses the station's voice engine | Yes, off-peak |
| `python3 -m crosstalk sources ...` | No | Yes |
| `python3 -m crosstalk outlets list` / `outlets check EPISODE` / `outlets seen` | No | Yes |
| `python3 -m crosstalk outlets prefer` / `ban` / `remove` / `only` | No, but it changes your operator's lists | Ask: the lists are your operator's call |
| `python3 -m crosstalk air status EPISODE` | No | Yes |
| `python3 -m crosstalk air run EPISODE --dry-run` | No | Yes |
| `python3 -m crosstalk air upload EPISODE` | Yes. It adds files to the station. Once a run is scheduled, they'll air. | Ask every time unless your operator has given you standing permission in writing |
| `python3 -m crosstalk air run EPISODE` (or a cron line for it) | Yes. It plays audio on air. | Ask |
| `python3 -m crosstalk air stop EPISODE` | Stops further plays | Yes, whenever you're in doubt |
| `python3 -m crosstalk air cleanup EPISODE` | Yes. It removes the episode's files. | Yes for your own episode after it aired, or when the log says a part you pressed play on was never heard. Otherwise ask. |
| `python3 -m crosstalk pair prep` / `pair air` | No. It stores a token. | Only with a pairing code your operator gave you for this purpose |
| Any change to station settings, shows, personas or schedule | Yes | The kit never makes these changes. Tell your operator what to set and why. |

## Setting up (first time)

1. Read `crosstalk.example.toml` and copy it to `crosstalk.toml`. You'll need the station API address and show id, which personas will anchor the show and appear as guests, and which writer model to use. Fill in what you can find and ask your operator for the rest.

2. Ask your operator for two pairing codes from Connect › Access › Pair a device in the web admin. For the first code, tick only `admin`. That means unticking `read` and `air`, which the card selects by default. For the second, tick only `read` and `air`. Run `python3 -m crosstalk pair prep` and `pair air`, giving each its code on standard input. Each command writes the token straight to the file named in the config without printing it. Never open, print or copy those files.

3. Run `python3 -m crosstalk air ids` to get the station's show and persona ids for the config. The show must be on the schedule at the hour the parts will play. Run `python3 -m crosstalk check` and fix every `FAIL`.

4. Run `python3 -m crosstalk air check`. Each `PROBLEM` points to a station setting. Use "Station setup" in the README to explain to your operator what needs changing and why. Before you upload anything, jingle rotation must be off and the mixer must have been restarted since it was turned off. The check can see the setting, but you'll have to ask your operator to confirm the restart.

5. Write or adapt the character notes in `cast/hosts/`. Start with `TEMPLATE-anchor.md` for the anchor. As you read the notes back, ask yourself whether a listener could tell the hosts apart from their lines alone.

6. Render one line in every voice with `check --say` and ask your operator to listen.

## Producing an episode

Start about a day before air. Any earlier and the news has too much time to change. Run `python3 -m crosstalk new YYYY-MM-DD` to make `episodes/YYYY-MM-DD/`, using the date the show will air.

1. Pick stories from the beats in `docs/TOPIC-POOL.md`. Don't lead with the same beat two days running. In `episodes/DATE/PLAN.md`, write down the lineup, what each part should do and how long it should run.

2. Read your operator's outlets first: `python3 -m crosstalk outlets list` (the file is `outlets.toml` beside the config). Look at preferred outlets first, and never cite a banned one. If Preferred only is on, every fact needs at least one preferred outlet among its sources. Otherwise, search widely. For world and national news, include outlets outside your country. Give each fact a line of its own with an ID, the outlet, the publication date and the date the event happened. Mark anything that might change before air. `examples/episode/FACTS.md` shows the shape.

3. Make a `plans/partN.json` for each part using the format in `docs/REFERENCE.md#plans` (example: `examples/episode/plans/part1.json`). Keep each part to about a dozen facts at most. If there's a debate, give each guest the strongest case you can make for their side.

4. Count the independent sources for every fact you've used and fix the plans where the sourcing falls short. Then run `python3 -m crosstalk outlets check episodes/DATE` and fix every fact it marks (a banned outlet, no source at all, more sources than it checks, or no preferred one when Preferred only is on) before you write. An incomplete check (a plan it can't read, a sheet too big) is not a pass: fix that too.

5. Draft each part with `python3 -m crosstalk write episodes/DATE/plans/partN.json episodes/DATE/writing --seed S`. Try two or three seeds per part.

6. Edit the draft into `script/partN.txt`, using `examples/episode/EDIT-NOTES.md` as a checklist. For every sentence without a tag, decide whether it's an opinion or something the writer made up. Cut anything it made up.

7. Check each tagged passage against the fact its tag points to. Compare quotes word for word and make sure the time words will be right on the air date.

8. Use the prompt in `docs/PLAYBOOK.md` to get a second opinion from a different model. Send it only the facts and the script. Write your verdict on each finding in `episodes/DATE/review/`, as in `examples/episode/review/second-opinion.md`.

9. Record each part with `python3 -m crosstalk render episodes/DATE/script/partN.txt episodes/DATE/audio/partN`. Listen for what tripped each `FLAG`. Sometimes the ears just don't know a name. That's fine. If the voice actually misread it, respell it and render again. Before the first show, ask your operator to listen to at least one part.

10. Run `air run --dry-run episodes/DATE` first; it checks once and returns, and plays nothing. Once your operator gives the go-ahead, run `air upload episodes/DATE`, then the dry run again to confirm the parts arrived. Cron runs the show with `air run --today episodes`. On the morning of the show, re-check the facts you marked as likely to change. If one changed or you found an error, fix the script and render again. Ask before uploading the replacement parts. The upload replaces the old parts, and the kit refuses it while a run holds the episode.

11. Before the show, once the parts are recorded, run `sources` and publish the transcript and the sources page, marking any single-source fact. Before any run it includes every part and says so.

12. After the show, read `air/air.log`. Did every part go `ON AIR` and say `finished`? Run `air cleanup` after every show so nothing stays in the jingle library. Then run `sources` again: after a run it keeps only the parts that aired. Republish, and if nothing aired, take the page down or mark it as not aired.

## When something goes wrong

If the runner logs `STOPPED`, it won't press play again or start another run for this episode. Tell your operator why it stopped, using the reason in the log. If the runner pressed play on a part and nobody heard it, run `air cleanup` right away. The part may still be queued.

If you discover a factual error after air, tell your operator and draft a correction for the next show and the episode's page. See `docs/PLAYBOOK.md#corrections`.

For specific error messages, the README's Troubleshooting table gives the cause and the fix for each one we've met.

If a voice sounds wrong on every line, stop rendering and tell your operator. The voice engine may have changed or fallen back.

If the writer keeps making things up, give it fewer facts and make the brief more concrete. Start a fresh draft. When we ask it to revise its own draft, it copies it.

If you're unsure whether something is safe to air, hold it and ask your operator.

## What the kit can't stop

Read "Security" in the README, including what it assumes about the machine and network, and "Troubleshooting" for what can go wrong on air. The prep token has admin privileges because Subwave has no narrower scope for uploading or deleting jingles, and reading settings and the voice preview are admin-only. The kit uses it only for uploads, cleanup, checks and recording, but with that token and a shell you could change station settings through the API. Leave those changes to your operator.

The kit has no way to check whether you got permission to upload. You're also responsible for setting a realistic `latest_start` for each part.

If you use a hosted model to write or review the show, the provider gets the scripts and facts. Tell your operator if they haven't knowingly chosen to share that material.

## Contributing as an agent

Follow "Contributing" in the README if you change the kit itself. Keep pull requests small and make sure the tests pass. Leave out station details and say which model wrote the change. A person reads it before review.

## Where things are

The code lives in `crosstalk/`. You can read the writer's prompt in plain English in `write.py`. The character notes and house rules are in `cast/`.

In `examples/episode/` you can follow one part from the fact sheet and the plan, through the raw draft, the edit and the second opinion, to the recording report and the published sources, with notes on every change. `docs/PLAYBOOK.md` covers how we edit the show. For file formats, config keys and the checks the air runner makes, see `docs/REFERENCE.md`.