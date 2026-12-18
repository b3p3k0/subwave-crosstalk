# subwave-crosstalk

We run a news round table on our [Subwave](https://github.com/perminder-klair/subwave) station every weekday at noon. An anchor and two guests talk through the day's stories in four parts of five to ten minutes each. The parts air at set times, and the station's DJ picks a track to play between them.

We write the script ahead of time, working from facts the producer has checked against more than one source. We built the tools as we went, with the show on the air. We still use them daily on our production station.

This kit lets you do the same with your own shows and sources. It uses the voices you've already set up for your hosts in Subwave.

Once you've set it up, you can have an agent produce each episode the day before and let cron put it on air. That leaves you the daily job of listening and giving notes. See [Running it every day](#running-it-every-day).

## Contents

[How a show gets made](#how-a-show-gets-made) · [What you need](#what-you-need) · [Setup](#setup)  
[Make an episode](#make-an-episode) · [Put it on air](#put-it-on-air) · [After the show](#after-the-show)  
[Before your first show](#before-your-first-show) · [Running it every day](#running-it-every-day) · [Security](#security) · [Undo](#undo)  
[Agents](#agents) · [How it's tested](#how-its-tested) · [Contributing](#contributing) · [Credits](#credits) · [More](#more)

## How a show gets made

You or your producing agent do the editorial work. The kit handles steps 4, 7, 8 and 9. We use the method in [`docs/PLAYBOOK.md`](docs/PLAYBOOK.md).

1. Pick the day's stories and decide which parts will have a debate and which will stick to reporting.
2. Research the stories. Give each fact a number and write down its source. Get at least two independent sources for anything contested.
3. Write a plan for each part in `plans/partN.json`. Say what you want the part to do and which side each guest will argue. Include the facts they'll draw on.
4. Run `crosstalk write` to get a draft. The writer tags every factual sentence with the ID of the fact it used.
5. Edit the draft for the ear and save it in `script/partN.txt`. Check each tagged sentence against the original fact.
6. Give another model the script and the facts for a second opinion. Check the problems it flags before you change anything.
7. Run `crosstalk render` to record each part in your hosts' voices. It masters the audio for air and gives you a report of any lines that came out wrong.
8. Use `crosstalk air` to upload the parts to the station and play them at their scheduled times.
9. Run `crosstalk sources` to get a transcript and the facts each part used for publication on your website.

## What you need

You'll need a Subwave station you administer. Give the anchor and each guest a persona with a voice you like. When the kit records a line, it asks the station to use that persona's engine and voice, so you only have to set them up once.

You'll also need a show on the schedule for the segment. Ours runs for an hour with the show's own host set to silent. See [Station setup](#station-setup) for the show settings and the change you'll need to make to jingle rotation across the station.

The writer can use any OpenAI-compatible chat endpoint. A local llama.cpp server works well. Give the model at least 16k tokens of context because it writes a whole part in one call.

The kit needs Python 3.11 or newer with `numpy`, plus `ffmpeg`.

Optionally, you can give the recorder "ears" by running a Whisper server with an OpenAI-style `/v1/audio/transcriptions` endpoint. The recorder will try each line up to three times and keep the take that best matches the script. If you leave ears off, you get one take of each line and you'll need to listen for misreads yourself.

### Our rig, for reference

| Job | What we use | How it does |
|---|---|---|
| Station and DJ model | Machine A, a small AI workstation (AMD Strix Halo, 128 GB unified memory) | The kit adds nothing to the station's own load here |
| Writer | Machine B, a desktop with a 16 GB NVIDIA card and 128 GB RAM, running Qwen3.6-35B-A3B (a mixture-of-experts model, about 3B active) on llama.cpp | About five minutes for a 1,500-word part |
| Voices | Chatterbox (voice cloning) on machine B's 16 GB card, which also voices the live station | About real time. A 7-minute part records in 6 to 7 minutes |
| Ears | Whisper large-v3 on machine B | Adds about a second per take |
| Second opinion | A large hosted model that reads the script and the facts | A few minutes per part |

A smaller writer will still follow the format, though you'll have more editing to do. Smaller voice engines like Kokoro and Piper record much faster and sound less like people.

The recorder shares the voice engine with the live station. We try to record when the station's hosts aren't talking much. Otherwise the render takes longer.

## Setup

```bash
git clone https://github.com/b3p3k0/subwave-crosstalk.git
cd subwave-crosstalk
sudo apt install python3-numpy ffmpeg     # Debian and Ubuntu; elsewhere, numpy and ffmpeg however your system packages them
cp crosstalk.example.toml crosstalk.toml
```

Edit `crosstalk.toml`. Every key has a comment. Start with the ones below. For the show and persona IDs, work through [Station setup](#station-setup) first, then run `python3 -m crosstalk air ids` to list them.

| Key | What to put |
|---|---|
| `station.api` | Your controller's API base, e.g. `http://127.0.0.1:7700/api`. A bring-your-own deployment may serve it on another port without `/api` |
| `station.token_file`, `station.air_token_file` | Paths to the two operator token files you'll set up below |
| `show.show_id`, `show.anchor` | The show the segment airs in and the anchor's speaker tag |
| `[cast.TAG]` | One table per host with their persona ID, character note and name |
| `writer.url`, `writer.model` | Your writer model |
| `air.timezone`, `air.part_times`, `air.latest_start` | When each part plays and how late it may start |

### Logins

The kit uses two operator tokens. The prep token has the `admin` scope and handles uploads, deletions and checks.

The air token is the only login the runner holds during the show. Its `read` and `air` scopes let it read the admin pages and do what a board operator does (play jingles, skip, fade, queue). It can't change settings, upload or delete.

Subwave never shows you a token in the web admin. It gives you a pairing code that the kit trades for a token and saves to disk.

1. Set `station.token_file` and `station.air_token_file` in `crosstalk.toml` to paths such as `secrets/prep.token` and `secrets/air.token`. Git ignores both.
2. In the web admin, open Connect › Access › Pair a device. The card starts with `read` and `air` ticked. Untick both, tick `admin` and press Make a pairing code. The six-digit code works once and expires in five minutes.
3. Run `python3 -m crosstalk pair prep` and type the code. The kit writes the token straight to the file with mode 600 and never prints it.
4. Make a second code with only `read` and `air` ticked (the card's default), then run `python3 -m crosstalk pair air`.

You can also use `SUBWAVE_TOKEN` and `SUBWAVE_AIR_TOKEN` in place of the files. The kit refuses to use a token file other people can read. To send a login over plain `http` to another machine, you have to tell the kit the link is private.

The admin user and password work for prep too. We prefer tokens because you can revoke one and a typo can't lock you out of the web console.

### Hosts

Write a character note for each host. Describe the person and how they sound, including anything they'd never do. The writer gets the note word for word.

We based `cast/hosts/TEMPLATE-anchor.md` on our own anchor. Each line came from something we heard on air, and there's a comment explaining what each part of the template does. For filled-in examples, see `cast/hosts/anchor.md`, `guest-bea.md` and `guest-wes.md`.

The rules that apply to everybody go in `cast/house-rules.md`. Ours call for numbers in words, no repeated phrases and sentences under forty words.

If you rotate guests from day to day, list everyone who might appear under `[cast.*]`. Name the day's two guests in each plan's `panel`.

### Station setup

In Subwave's web admin, go to Imaging, automatic jingles and set the jingle ratio to 0 (off). Then go to Settings › Broadcast & mixer and press Restart mixer. The mixer only reads the ratio when it starts.

This turns off automatic jingles for the whole station. Subwave stores uploaded parts as jingles, so if you leave rotation on, part three could play by itself at 9:40 in the morning. `air upload` refuses to upload while the ratio is above 0, but it can't tell whether you've restarted the mixer since you changed it.

Create the show the segment will air in and schedule it for the hour your parts play. Pick music that sits well under talk. Turn off banter and talk pauses in the show's settings, along with any requests or segments the show takes. That leaves your parts as the only talk in the hour.

Give the show a host persona of its own and set that persona to silent. We use a copy of the anchor just for this show because a persona's frequency applies to every show it hosts. The kit checks that the show and persona exist and leaves your settings alone.

If you have some long tracks, set a maximum track length for this show. We use seven minutes. A part plays at the next track boundary, so a twelve-minute track could push it twelve minutes late.

### Check

```bash
python3 -m crosstalk check
python3 -m crosstalk check --say "Good afternoon, and welcome to the table."   # renders the line in every voice
python3 -m crosstalk air check
```

`check` reads the config and contacts every service. `air check` checks the jingle ratio, looks up the show and persona, and compares this machine's clock with the station's. Fix every `FAIL` and `PROBLEM` before going on.

## Make an episode

`crosstalk new` makes a folder for each episode, named for its air date.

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

There's a worked plan in `examples/episode/`. See [`docs/REFERENCE.md`](docs/REFERENCE.md#plans) for the plan format.

```bash
python3 -m crosstalk write episodes/2026-12-18/plans/part1.json episodes/2026-12-18/writing --seed 11
```

That puts the draft in `writing/part1-s11.txt`. We run two or three seeds and take the best lines from each.

Edit those lines into `script/part1.txt`. Keep the speaker tag (`HARRIET:`) at the start of each paragraph and a fact tag (`[D-3]`) after every sentence that states a fact. Read each sentence against the fact it cites. Cut anything the model made up or said twice, along with anything that reads like a stage direction.

When you're happy with the script, record it.

```bash
python3 -m crosstalk render episodes/2026-12-18/script/part1.txt episodes/2026-12-18/audio/part1
```

Listen to `final.mp3`. The file for air is `upload.flac`, and the recording report is `report.json`.

With ears on, the recorder prints `FLAG` beside any line that came out sounding different from the script. Listen to those lines. Usually there's a word the voice can't say. Add a respelling to `crosstalk.toml` (see [`docs/REFERENCE.md`](docs/REFERENCE.md#respelling)) and render again. The recorder only redoes the lines you changed.

## Put it on air

```bash
python3 -m crosstalk air upload episodes/2026-12-18      # prep token: sends the parts to the station
python3 -m crosstalk air run episodes/2026-12-18 --dry-run   # walks the show without playing anything
```

For the first dry run, see [Before your first show](#before-your-first-show).

One process runs the whole show. Start it from cron a few minutes before air on a machine with an accurate clock. Schedule cron in the machine's own time zone. The runner uses the station's time zone (`air.timezone`) to work out which episode folder `--today` should pick, even if the machine is in a different zone.

```
# m  h  dom mon dow    (in the machine's time zone)
50 11 *   *   1-5  cd /path/to/subwave-crosstalk && python3 -m crosstalk air run --today episodes >> air-cron.log 2>&1
```

The runner refuses an episode uploaded for another date. When it's time for each part, it checks that all of the following hold.

- There's no `STOP` file in the episode's `air/` folder.
- No schedule override is in effect.
- Your show is on air.
- The part's latest start time hasn't passed.
- The runner heard the previous part on air and it has finished.

The runner then asks the station to play the part at the next track boundary and watches until it has played. If anything goes wrong, the runner stops pressing buttons and the show's music carries on.

To stop a show in progress, run

```bash
python3 -m crosstalk air stop episodes/2026-12-18
```

A part the station has already queued will still play. Subwave has no way to take back a queued clip. If the log says the runner pressed a part but never heard it on air, run `air cleanup` straight away and check the station. Only a mixer restart clears the queue.

The runner records each press in the episode's `air/pressed.json` before it makes the press. If there's already anything in that file, the runner refuses to start, so restarting it can't play a part twice. You can't upload again while a run holds the episode.

```bash
python3 -m crosstalk air status episodes/2026-12-18    # what was uploaded, whether the runner is going, the log
```

## After the show

```bash
python3 -m crosstalk air cleanup episodes/2026-12-18     # removes the parts from the station
python3 -m crosstalk sources episodes/2026-12-18 site/2026-12-18 --title "Crosstalk, Friday 18 December"
```

Run `air cleanup` after every show. Until you do, the parts sit in the station's jingle library.

`sources` joins the recordings and writes a transcript with the fact tags stripped out. It also writes `facts-used.md`, which lists every fact that made it to air alongside its source line from the plan. We publish a sources page for every episode and tell listeners on air where to find it.

## Before your first show

Check that you restarted the mixer after turning off jingle rotation in [Station setup](#station-setup). That's the step the kit can't verify.

Work out how late each part can start and still finish before the show ends. Use that time for the part's `latest_start`.

Run `air check` on the machine that will run the show. The runner uses that machine's clock to start parts and the station's clock to tell when a part has finished. You'll get a warning if the clocks are more than five seconds apart.

Subwave re-levels every upload to about -16 LUFS. Set `[master]` to match. The level you set there is the one you'll hear on your preview and archive copies.

After uploading, try `air run --dry-run` during the show's hour on an earlier day. It runs every check the real run makes, once, right away, without playing anything. During that hour you can see the "right show on air" check pass. Outside the hour it'll tell you which show it found instead.

## Running it every day

Our producing agent starts the afternoon before air. It picks the lineup and researches the stories, then makes a plan for each part. Once the drafts are in, it edits and checks the facts, gets a second opinion and records the parts for upload.

On the morning of the show the agent checks anything that could have changed overnight. If a fact has moved, it edits the affected part, records it again and uploads it again.

A few minutes before the show, cron starts `air run --today episodes`. The runner has the air token, so the agent doesn't need to be awake for the broadcast.

Afterwards the agent runs `air cleanup` and `sources` and puts up the sources page. A person listens when they can and gives the agent notes to work into the next show.

The agent needs access to the writer model and the station's voices, along with a web search tool and the prep token. Give it [`AGENTS.md`](AGENTS.md) to read.

## Security

| Risk | What the kit does | What's left to you |
|---|---|---|
| Something false goes on air | Every factual sentence carries a fact tag. The editorial method calls for two independent sources, a second model's review and a person's ear. | Models invent things and tired editors miss them. Edit the script, listen to the recording and have a [corrections routine](docs/PLAYBOOK.md#corrections). |
| A part plays at the wrong time or twice | The runner checks the date, the `STOP` file and any schedule override. It verifies the show on air, the latest start time and that the previous part finished. It records every press in advance and never presses a part twice. | Set `latest_start` to allow for a late start. Once the station queues a part, only a mixer restart clears it. |
| A part plays on its own outside the show | The kit refuses uploads while the jingle ratio is above 0. | Restart the mixer after changing the ratio. The kit can't check that step. Run `air cleanup` after every show to remove the parts from the jingle library. |
| A login leaks | The kit uses scoped operator tokens in files only you can read (600). It never prints or logs them, follows no redirects and requires your permission to send a login over plain `http` to another machine. | Anyone with your shell has your token files. Even the air token lets someone skip, fade or play any jingle. Revoke tokens in the web admin when a machine or agent no longer needs them. |
| The prep token is powerful | The kit uses it only for upload, cleanup and checks. | Its `admin` scope lets it change settings through the API. Keep it on the producing machine only. You can run `air upload` yourself if you want to keep the token out of the agent's hands. |
| An agent goes off script | `AGENTS.md` tells the agent when to ask a person for permission. The kit never changes station settings. | The kit can't enforce those instructions. An agent with the prep token and a shell can call the API directly. Give agents only the access they need. |
| Your text leaves your network | The kit sends scripts and facts only to the writer and review models you configure. It sends lines to your station's voices. | A hosted writer or reviewer sees your scripts and facts. Use local models if that matters. |
| Supply chain | The kit uses the Python standard library, numpy and ffmpeg. It installs nothing at run time and opens no listening ports. | Keep those dependencies up to date. |

## Undo

To stop a running show, use `crosstalk air stop EPISODE`. To remove uploaded parts from the station, use `crosstalk air cleanup EPISODE`. The queue limits described in [Put it on air](#put-it-on-air) still apply.

Delete the cron line to stop future runs. In the web admin, revoke the tokens and change back any show and persona settings you made during setup.

## Agents

Models run Subwave, and we wrote the kit so a model could produce the show too. [`AGENTS.md`](AGENTS.md) walks the producer through an episode and spells out which commands it can run on its own, which ones change the station and when it needs to ask a person first.

## How it's tested

We use the kit on air for our own weekday show.

To run the unit tests, install `python3-pytest` or use `pip install pytest`, then run `python3 -m pytest tests/`.

The tests run the air runner against a fake Subwave station. They check that each part plays once and in order, and that a STOP file, the wrong show or a schedule override stops the run. They also check that the runner refuses a second run or the wrong date, that uploads fail while rotation is on and that no token reaches the log.

Before each release, a tester (a person or an agent) installs Subwave on a fresh virtual machine and follows this README word for word. If a step doesn't work as written, the tester reports where the instructions failed without working around it. Results go in [`docs/TESTING.md`](docs/TESTING.md).

## Contributing

People and models are welcome. We review their contributions the same way.

### Issues

Tell us what you ran and what you expected to happen. Describe what happened instead and paste the relevant lines from `air/air.log` or the command's output. The kit never writes a token there, but read through the lines first and remove hostnames or anything else you'd prefer to keep private.

If you had to guess how to follow the docs, tell us where. We count that as a bug.

### Pull requests

Keep each pull request small and about one thing. Run `python3 -m pytest tests/` first. Any change that can reach listeners, including changes to the air runner, upload or cleanup, needs a test against the fake station in `tests/`.

If you're changing the writer's prompt or the playbook, tell us what you heard on air that prompted the change.

Keep station-specific details out of the code, docs and examples. That includes hostnames, addresses, paths, logins and listener data. Follow `AGENTS.md` and leave out credentials and any logs containing listener data.

If a model wrote the change, name it in the pull request and have a person read the change before you ask for review.

## Credits

| Who | What |
|---|---|
| [b3p3k0](https://github.com/b3p3k0) (a person) | Came up with the idea, directed the work, made the editorial calls and gave the show its final listen |
| Claude (Anthropic) | Wrote code and docs, did research and produced the daily show this kit came from |
| GPT via Codex (OpenAI) | Reviewed the code, gave a second opinion on every episode, and rewrote these docs in a plainer voice |
| Qwen3.6-35B-A3B (Alibaba Qwen) | Wrote every draft, including the one in `examples/` |
| Whisper large-v3 (OpenAI) | Scores each recorded take |
| Chatterbox (Resemble AI), Kokoro | The voices we record and test with |
| [Subwave](https://github.com/perminder-klair/subwave) and its contributors | The station this runs on |

## More

[`docs/PLAYBOOK.md`](docs/PLAYBOOK.md) covers how we check a story against two sources, give each side a fair hearing and write for the ear. It also covers the second opinion and how we handle corrections.

[`docs/REFERENCE.md`](docs/REFERENCE.md) has the plan and script formats and every config key. It explains how the recorder scores takes and masters the audio, how the air runner makes its decisions and what we learned the hard way.

[`docs/TOPIC-POOL.md`](docs/TOPIC-POOL.md) is a template for keeping a daily show varied.

## License

MIT. See [LICENSE](LICENSE).