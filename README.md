# subwave-crosstalk

A produced news round table for [Subwave](https://github.com/perminder-klair/subwave) stations.
An anchor and two guests talk through the day's stories in your station's own voices. The script is
written ahead of time from facts your producer has checked against more than one source, and the parts
air at set times, with the station's DJ picking a track between them.

It's the show we run on our own station every weekday at noon: four parts of five to ten minutes. We
built it in flight, on air, and it runs daily on our production station. This repository is the kit,
made generic: your hosts, your shows, your sources.

Set it up once and it runs. With an agent producing each episode the day before and a cron line putting
it on air, the daily work for a person is listening and giving notes. See [Running it every day](#running-it-every-day).

## Contents

- [How a show gets made](#how-a-show-gets-made)
- [What you need](#what-you-need)
- [Setup](#setup)
- [Make an episode](#make-an-episode)
- [Put it on air](#put-it-on-air)
- [After the show](#after-the-show)
- [Before your first show](#before-your-first-show)
- [Running it every day](#running-it-every-day)
- [Security](#security)
- [Undo](#undo)
- [Agents](#agents)
- [How it's tested](#how-its-tested)
- [Contributing](#contributing)
- [Credits](#credits)
- [More](#more)

## How a show gets made

| Step | Who | What comes out |
|---|---|---|
| 1. Pick the stories | you or your agent | a lineup: the stories, and which parts debate and which only report |
| 2. Research | you or your agent | numbered facts, each with its source, at least two for anything contested |
| 3. Plan each part | you or your agent | `plans/partN.json`: what the part does, the guests' sides, the facts |
| 4. Write | `crosstalk write` | a draft script, every factual sentence tagged with its fact ID |
| 5. Edit and check | you or your agent | `script/partN.txt`: tightened for the ear, every tag checked against its fact |
| 6. Second opinion | another model | a list of problems to check, not corrections to apply |
| 7. Record | `crosstalk render` | each part in your hosts' voices, mastered for air, with a report of any line that came out wrong |
| 8. Air | `crosstalk air` | the parts uploaded to the station and played at their times |
| 9. Publish | `crosstalk sources` | a transcript and the facts each part used, for your website |

The kit runs steps 4, 7, 8 and 9. The rest is editorial work, and that's where the show gets good or
bad. [`docs/PLAYBOOK.md`](docs/PLAYBOOK.md) is the method we use for it.

## What you need

- **A Subwave station** you administer, with:
  - an anchor persona and one persona per guest, each with a voice you like;
  - a show for the segment (ours is an hour, with the host's own talk turned off: see [Station setup](#station-setup));
  - jingle rotation turned off. The kit refuses to upload while it's on (see [Before your first show](#before-your-first-show)).
- **A writer model**: any OpenAI-compatible chat endpoint. A local llama.cpp server works well.
  The model writes a whole part in one call, so give it a context of at least 16k tokens.
- **Python 3.11 or newer**, with `numpy`, and **ffmpeg**.
- **Optional: "ears"**, a Whisper server with an OpenAI-style `/v1/audio/transcriptions` endpoint. With
  it, each line is recorded up to three times and the take that best matches the script wins. Without
  it, every line is recorded once and you listen for the misreads yourself.

The kit uses the voices already configured on your station. It asks the station to render each line
with that persona's engine and voice, so nothing is set up twice.

### Our rig, for reference

| Job | What we use | How it does |
|---|---|---|
| The station and its DJ model | machine A: a small AI workstation (AMD Strix Halo, 128 GB unified memory) | the station's own load; the kit adds nothing here |
| Writer | machine B: a desktop with a 16 GB NVIDIA card and 128 GB RAM, running Qwen3.6-35B-A3B (a mixture-of-experts model, about 3B active) on llama.cpp | about five minutes for a 1,500-word part |
| Voices | machine B: Chatterbox (voice cloning) on the same 16 GB card, which also voices the live station | about real time: a 7-minute part records in 6 to 7 minutes |
| Ears | machine B: Whisper large-v3 | adds about a second per take |
| Second opinion | a large hosted model, reading the script and the facts | a few minutes per part |

A smaller writer works: the format holds; you'll do more editing. Smaller voice engines (Kokoro, Piper)
record much faster and sound less like people. Recording shares the voice engine with your live station,
so do it when the station's hosts aren't talking much, or accept a slower render.

## Setup

```bash
git clone https://github.com/b3p3k0/subwave-crosstalk.git
cd subwave-crosstalk
sudo apt install python3-numpy ffmpeg     # Debian and Ubuntu; elsewhere, numpy and ffmpeg however your system packages them
cp crosstalk.example.toml crosstalk.toml
```

Edit `crosstalk.toml`. Every key has a comment. The ones that matter first are below. The show and persona
ids come from your station: do [Station setup](#station-setup) first, then run `python3 -m crosstalk air ids`
to list them.

| Key | What to put |
|---|---|
| `station.api` | your controller's API base, e.g. `http://127.0.0.1:7700/api` (a bring-your-own deployment may serve it on another port without `/api`) |
| `station.token_file`, `station.air_token_file` | two operator tokens (below) |
| `show.show_id`, `show.anchor` | the show the segment airs in, and the anchor's speaker tag |
| `[cast.TAG]` | one table per host: their persona id, character note and name |
| `writer.url`, `writer.model` | your writer model |
| `air.timezone`, `air.part_times`, `air.latest_start` | when each part plays, and the latest it may start |

### Logins

The kit uses two operator tokens:

- a **prep** token with the `admin` scope, for uploading, deleting and checks;
- an **air** token with the `read` and `air` scopes. It's the only login the on-air run holds. It can
  do what a board operator does (play jingles, skip, fade, queue) and read the admin pages, but it can't
  change settings, upload or delete.

Subwave never shows a token in the web admin. It gives you a pairing code, and the kit trades the code
for the token and saves it:

1. Set `station.token_file` and `station.air_token_file` in `crosstalk.toml` (e.g. `secrets/prep.token`,
   `secrets/air.token`; git ignores both).
2. In the web admin, open **Connect › Access › Pair a device**. The card starts with `read` and `air`
   ticked: untick both, tick `admin`, and press **Make a pairing code**. It's six digits, works once, for five minutes.
3. Run `python3 -m crosstalk pair prep` and type the code. The token goes straight into the file, mode
   600, and is never printed.
4. Make a second code with only `read` and `air` ticked (the card's default), and run
   `python3 -m crosstalk pair air`.

You can also set `SUBWAVE_TOKEN` and `SUBWAVE_AIR_TOKEN` instead of files. The kit refuses a token file
others can read, and refuses to send any login over plain `http` to another machine unless you say the
link is private.

The admin user and password also work for the prep steps. Tokens are better: you can revoke one, and a
mistyped token can't lock you out of the web console.

### Hosts

Each host needs a character note: who they are, how they sound, and what they never do. The writer
model gets it word for word.

- `cast/hosts/TEMPLATE-anchor.md` is a template for the anchor, with a comment on every part saying
  what it's for. It's based on the anchor of our own show; every line is there because of something we
  heard on air.
- `cast/hosts/anchor.md`, `guest-bea.md` and `guest-wes.md` are filled-in examples.
- `cast/house-rules.md` is a short list of rules every host follows (numbers in words, no repeated
  phrases, sentences under forty words).

Guests change from day to day: list every possible guest under `[cast.*]`, and name the day's two in
each plan's `panel`.

### Station setup

In Subwave's web admin:

1. **Jingles**: set the jingle ratio to 0 (off), under Imaging, automatic jingles. Then press **Restart mixer**
   in Settings › Broadcast & mixer: the mixer reads the ratio only when it starts. Uploaded parts
   are stored as jingles, and with rotation on they could play on their own at any hour. This turns
   automatic jingles off for the whole station, not only this show.
2. **The show**: create the show the segment airs in, give it music that sits well under talk, and put it
   on the schedule at the hour your parts play. The runner checks that this show is on air before every
   part. In the show's settings, turn banter and talk pauses off, and any requests or segments the show
   takes, so the only talk in the hour is your parts.
3. **The show's host**: a persona's frequency applies on every show it hosts, so give this show a
   persona of its own (ours is a copy of the anchor, used only here) and set that one silent. The kit
   checks the show and persona exist; it never changes your settings.
4. **Max track length**: if your longest tracks run long, cap them for this show (we use seven minutes).
   A part plays at the next track boundary, so a twelve-minute track would push it twelve minutes late.

### Check

```bash
python3 -m crosstalk check
python3 -m crosstalk check --say "Good afternoon, and welcome to the table."   # renders the line in every voice
python3 -m crosstalk air check
```

`check` reads the config and reaches every service. `air check` confirms jingle rotation is off, the
show and persona exist, and this machine's clock agrees with the station's. Fix every `FAIL` and
`PROBLEM` before going on.

## Make an episode

One folder per episode, named for its air date. `crosstalk new` makes it:

```bash
python3 -m crosstalk new 2026-12-18                  # add --from-example to start from the example plan and script
```

```
episodes/2026-12-18/
  plans/part1.json ...      what each part does, the sides, the facts
  writing/                  the writer's drafts, with the exact request and response
  script/part1.txt ...      the edited scripts that get recorded
  audio/part1/ ...          recordings and reports
  air/                      upload records and the on-air log
```

`examples/episode/` holds a worked plan. The plan format is in [`docs/REFERENCE.md`](docs/REFERENCE.md#plans).

```bash
python3 -m crosstalk write episodes/2026-12-18/plans/part1.json episodes/2026-12-18/writing --seed 11
```

The draft lands in `writing/part1-s11.txt`. Run two or three seeds and keep the best lines from each.
Edit the result into `script/part1.txt`:

- keep the speaker tags (`HARRIET:`) at the start of each paragraph;
- keep a fact tag (`[D-3]`) after every sentence that states a fact, and check that each one says what
  its fact says;
- cut anything the model invented, anything said twice, and anything that reads like a stage direction.

Then record it:

```bash
python3 -m crosstalk render episodes/2026-12-18/script/part1.txt episodes/2026-12-18/audio/part1
```

You get `final.mp3` to listen to, `upload.flac` for air, and `report.json`. With ears on, the run prints
`FLAG` beside any line that came out unlike the script. Listen to those. A bad line usually means a word
the voice can't say: add a respelling to `crosstalk.toml` (see [`docs/REFERENCE.md`](docs/REFERENCE.md#respelling))
and render again. Only the changed lines are recorded again.

## Put it on air

```bash
python3 -m crosstalk air upload episodes/2026-12-18      # prep token: sends the parts to the station
python3 -m crosstalk air run episodes/2026-12-18 --dry-run   # walks the show without playing anything
```

The real run is one process for the whole show. Start it from cron a few minutes before the show,
on a machine whose clock is right. `--today` picks the episode folder named for today's date in the
station's time zone (`air.timezone`), so the machine's own zone doesn't matter for that part:

```
# m  h  dom mon dow    (in the machine's time zone)
50 11 *   *   1-5  cd /path/to/subwave-crosstalk && python3 -m crosstalk air run --today episodes >> air-cron.log 2>&1
```

The runner also refuses an episode uploaded for another date.

At each part's time the runner checks it's still safe, asks the station to play the part at the next
track boundary, and watches until the part has played. **Anything wrong stops the run, and it presses
nothing more.** The hour carries on with the show's music. (A part it already pressed may still play:
see below.) Before each part it checks:

- there is no `STOP` file in the episode's `air/` folder;
- no schedule override is on;
- the show on air is your show;
- the part's latest start time hasn't passed;
- the previous part was heard on air and has finished.

To stop a show in progress:

```bash
python3 -m crosstalk air stop episodes/2026-12-18
```

A part the station has already queued still plays: Subwave has no way to take a queued clip back.
That's why every part has a latest start time. If the log says a pressed part was never heard on air,
run `air cleanup` straight away and check the station: only a mixer restart clears the queue.

Every press is recorded in the episode's `air/pressed.json` before it's made, and a run refuses to start
if anything is recorded there. A restarted runner can't play a part twice. Uploading again is refused
while a run holds the episode.

```bash
python3 -m crosstalk air status episodes/2026-12-18    # what was uploaded, whether the runner is going, the log
```

## After the show

```bash
python3 -m crosstalk air cleanup episodes/2026-12-18     # removes the parts from the station
python3 -m crosstalk sources episodes/2026-12-18 site/2026-12-18 --title "Crosstalk, Friday 18 December"
```

`sources` writes a transcript with the fact tags removed, a joined recording, and `facts-used.md`:
every fact that made it to air, with its source line from the plan. We publish a sources page for every
episode, and say on air where to find it. It's the cheapest trust a news show can buy.

## Before your first show

- **Jingle rotation must be off, and the mixer restarted since.** Subwave adds uploaded audio to its
  jingle rotation. With rotation on, part three could play by itself at 9:40 in the morning. `air upload`
  refuses while the setting is above 0, but it can't see whether the mixer has been restarted since.
- **A queued part can't be taken back.** Set `latest_start` for each part so that, if it starts at the
  latest moment, it still ends before the show does.
- **Run a dry run** after uploading (`air run --dry-run`). It makes every check the real run makes, once,
  right away, and plays nothing. Run it during the show's hour on an earlier day to see the "right show
  on air" check pass; outside the hour it tells you which show it saw instead.
- **Loudness**: the station re-levels every upload (to about -16 LUFS), so set `[master]` to match and
  treat it as the level of your preview and archive copies.
- **Run the clock check.** The runner uses this machine's clock for part times and the station's clock
  to tell when a part has finished. `air check` warns when they're more than five seconds apart.

## Running it every day

Once it's set up, the show runs on a loop. This is ours:

| When | Who | What |
|---|---|---|
| The afternoon before | the producing agent | lineup, research, plans, drafts, edit, fact check, second opinion, recording, upload |
| Show morning | the producing agent | re-checks the facts that could move overnight; edits, records and uploads a part again if one did |
| A few minutes before the show | cron | `air run --today episodes` |
| After the show | the producing agent | `air cleanup`, `sources`, the sources page |
| Whenever | a person | listens, and gives notes the agent works into the next show |

The agent needs the writer model, the voices, a web search tool, and the prep token. It doesn't need to be
awake at air time: cron and the air token handle that. [`AGENTS.md`](AGENTS.md) is what it reads.

## Security

Plainly: what can go wrong, what the kit does about it, and what's still on you.

| Risk | What the kit does | What's left |
|---|---|---|
| **Something false goes on air** | every factual sentence carries a fact tag; the method asks for two independent sources, a second model's review and a person's ear | models invent, and a tired editor misses things. The edit and the listen are the real guard. Have a corrections routine ([PLAYBOOK](docs/PLAYBOOK.md#corrections)) |
| **A part plays at the wrong time, or twice** | before every press: no STOP file, no override, the right show on air, inside the part's latest start, previous part finished, today's date. Every press is recorded first; a part is never pressed twice | a part the station has queued can't be taken back (only a mixer restart clears it), so a late part plays late. `latest_start` is your limit |
| **A part plays on its own, outside the show** | upload refuses while the jingle ratio is above 0 | the kit can't see whether the mixer was restarted after you changed the ratio. Parts sit in the jingle library until `air cleanup`; run it after every show |
| **A login leaks** | scoped operator tokens, in files only you can read (600); never printed or logged; no redirects followed; no login sent over plain http to another machine unless you allow it | anyone with your shell has your token files. The air token can still do what a board operator does (skip, fade, play any jingle). Revoke tokens in the web admin when a machine or an agent no longer needs them |
| **The prep token is powerful** | used only for upload, cleanup and checks | it's an admin token: it can change settings through the API. Keep it on the producing machine only. If you'd rather an agent never holds it, run `air upload` yourself |
| **An agent goes off script** | `AGENTS.md` says what needs a person's yes; the kit never changes station settings | that's policy, not enforcement. An agent with the prep token and a shell can call the API directly. Give agents the least they need |
| **Your text leaves your network** | the kit sends scripts and facts only to the writer and review models you configure, and lines to your station's voices | a hosted writer or reviewer sees your scripts and facts. Use local models if that matters |
| **Supply chain** | Python standard library, numpy and ffmpeg; nothing installed at run time; no listening ports | keep those up to date |

## Undo

| What | Undo |
|---|---|
| Parts uploaded | `crosstalk air cleanup EPISODE` |
| A show running | `crosstalk air stop EPISODE` (a queued part still plays) |
| The cron line | delete it |
| Tokens | revoke them in the web admin |
| Show and persona settings | change them back in the web admin. The kit never changes them |

## Agents

Subwave is run by models, so this kit is written to be run by one too. [`AGENTS.md`](AGENTS.md) is the
same manual from the producer's chair: the loop step by step, which commands are safe to run, which
ones change the station, and what to ask the human first.

## How it's tested

- **On air.** We built this in flight, on our own station, and it runs our weekday show.
- **Unit tests.** `python3 -m pytest tests/` (install `python3-pytest` or `pip install pytest`) runs the air runner against a fake Subwave station: each part
  plays once and in order, a STOP file or the wrong show or an override stops it, a second run refuses, the
  wrong date refuses, uploads refuse while rotation is on, and no token reaches the log.
- **A clean install, followed literally.** Before each release, a tester (a person or an agent) installs
  Subwave on a fresh virtual machine and follows this README word for word. Anywhere the instructions don't
  work as written counts as a failure of the instructions, and is reported rather than worked around. The
  results are in [`docs/TESTING.md`](docs/TESTING.md).

## Contributing

People and models are both welcome. The same rules apply to both.

**Issues.** Say what you ran, what you expected and what happened, and paste the relevant lines from
`air/air.log` or the command's output. The kit never writes a token there, but read it before you paste:
remove hostnames or anything else you'd rather not publish. Problems with the docs are bugs too: if you
had to guess, tell us where.

**Pull requests.**

- Keep them small and about one thing. Run `python3 -m pytest tests/` first.
- No station-specific details in code, docs or examples: hostnames, addresses, paths, logins, listener data.
- A change to the writer's prompt or the playbook should say what you heard on air that prompted it.
- Anything that can reach listeners (the air runner, upload, cleanup) needs a test against the fake station
  in `tests/`.

**Agents.** If a model wrote the change, say which one in the pull request, and have a person read it before
asking for review. Follow `AGENTS.md`: never include credentials, logs with listener data, or a station's
details. A pull request from an agent gets the same review as anyone's.

## Credits

Made by a person and several models, credited for what each did.

| Who | What |
|---|---|
| [b3p3k0](https://github.com/b3p3k0) (a person) | the idea, direction, editorial calls, and the final ear |
| Claude (Anthropic) | code, docs, research, production of the daily show this came from |
| GPT via Codex (OpenAI) | code review, and the second opinion on every episode |
| Qwen3.6-35B-A3B (Alibaba Qwen) | the writer: every draft, including the one in `examples/` |
| Whisper large-v3 (OpenAI) | the ears that score each recorded take |
| Chatterbox (Resemble AI), Kokoro | the voices we record with and test with |
| [Subwave](https://github.com/perminder-klair/subwave) and its contributors | the station this runs on |

## More

- [`docs/PLAYBOOK.md`](docs/PLAYBOOK.md): the editorial method: two sources, sides argued fairly,
  writing for the ear, the second opinion, corrections.
- [`docs/REFERENCE.md`](docs/REFERENCE.md): plan and script formats, every config key, how the recorder
  scores takes and masters, how the air runner decides, and what we learned the hard way.
- [`docs/TOPIC-POOL.md`](docs/TOPIC-POOL.md): a template for keeping a daily show varied.

## License

MIT. See [LICENSE](LICENSE).
