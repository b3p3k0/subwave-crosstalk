# subwave-crosstalk

We run a news round table on our [Subwave](https://github.com/perminder-klair/subwave) station every weekday at noon. An anchor and two guests talk through the day's stories in four parts of five to ten minutes each. The parts air at set times, and the station's DJ picks a track to play between them.

We write the script ahead of time. The producer checks each fact against more than one source and keeps a record so anyone can check the work and look up a source later.

We built these tools as we went, with the show on the air. We still use them daily on our production station. You can use them for your own shows, with your own sources and the voices you've already set up for your hosts in Subwave.

We designed this kit around a person who guides and an agent that does the work, rather than a person doing every step by hand. Subwave's hosts are models, and a model can produce the show too. [`AGENTS.md`](AGENTS.md) is the producing agent's manual. It lists what the agent may run on its own and when it has to ask you first. Every step is also written out below for anyone who wants to run it by hand.

Once you're set up, the agent produces each episode the day before and cron puts it on air. Your daily job is to listen and give notes. See [Running it every day](#running-it-every-day).

To hear it, there are two short recordings in the [samples release](https://github.com/b3p3k0/subwave-crosstalk/releases/tag/samples-2026-12): the example episode, a debate on daylight saving time, and a light closing story from one of our real episodes.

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
- [Troubleshooting](#troubleshooting)
- [Testing](#testing)
- [Contributing](#contributing)
- [Credits](#credits)
- [Further reading](#further-reading)
- [License](#license)

## How a show gets made

Your producing agent does the editorial work, with you guiding it. The kit handles steps 4, 7, 8 and 9. We follow [`docs/PLAYBOOK.md`](docs/PLAYBOOK.md). You can follow along with our [example episode](examples/episode/).

1. Pick the day's stories. Decide where you want a debate and where you'll stick to reporting. We keep a [topic pool](docs/TOPIC-POOL.md) to vary the mix.
2. Research each story. Give every fact an ID and record its sources and dates as in the [example fact sheet](examples/episode/FACTS.md). Get at least two independent sources for anything contested.
3. Write a plan for each part in `plans/partN.json`. Say what you want the part to do and which side each guest will argue. Include the facts they'll draw on. See the [example plan](examples/episode/plans/part1.json).
4. Run `crosstalk write`. The writer tags every factual sentence with the ID of the fact it used. Here's a [raw draft](examples/episode/writing/part1-s11.txt), mistakes and all.
5. Edit for the ear, checking each tagged sentence against the original fact. Save the result in `script/partN.txt`. Compare the [edited script](examples/episode/script/part1.txt) with the draft and see [what the edit changed and why](examples/episode/EDIT-NOTES.md).
6. Give another model the script and the facts for a second opinion. Check anything it flags before you change the script. Here's the [second opinion](examples/episode/review/second-opinion.md) we got on the example, with our verdict on each finding.
7. Run `crosstalk render` to record each part in your hosts' voices. It masters the audio for air and gives you a [report](examples/episode/audio/part1/report.json) on any lines that came out wrong.
8. Use `crosstalk air` to upload the parts to the station and play them at their scheduled times.
9. Run `crosstalk sources` to get a [transcript](examples/episode/site/transcript.txt) and the [facts each part used](examples/episode/site/facts-used.md), ready to publish on your website.

## What you need

- A [Subwave](https://github.com/perminder-klair/subwave) station you administer. Give the anchor and each guest a persona with a voice you like. The kit asks the station to record each line with that persona's engine and voice, so you only have to set them up once.
- A slot on the schedule for the segment. Ours is an hour-long show with its own host set to silent. See [Station setup](#station-setup) for the show settings and the change to jingle rotation that affects the whole station.
- A writer model with at least 16k tokens of context. It writes a whole part in one call. Any OpenAI-compatible chat endpoint will do. We've had good results with a local llama.cpp server.
- Python 3.11 or newer with `numpy`, plus `ffmpeg`.

By default you'll get one take of each line and you'll need to listen for misreads yourself. You can give the recorder "ears" by running a Whisper server with an OpenAI-style `/v1/audio/transcriptions` endpoint. It'll then try each line up to three times and keep the take that best matches the script.

### Our rig, for reference

| Job | What we use | How it does |
|---|---|---|
| Station and DJ model | Machine A, a small AI workstation (AMD Strix Halo, 128 GB unified memory) | The kit adds nothing to the station's own load here |
| Writer | Machine B, a desktop with a 16 GB NVIDIA card and 128 GB RAM, running Qwen3.6-35B-A3B (a mixture-of-experts model, about 3B active) on llama.cpp | About five minutes for a 1,500-word part |
| Voices | Chatterbox (voice cloning) on machine B's 16 GB card, which also voices the live station | About real time. A 7-minute part records in 6 to 7 minutes |
| Ears | Whisper large-v3 on machine B | Adds about a second per take |
| Second opinion | A large hosted model that reads the script and the facts | A few minutes per part |

Two machines are a luxury. Everything can run on one host. We wrote our first specials on the station's own machine.

For our install test we ran the station, its Kokoro voices and the kit together in a virtual machine with 4 CPU cores and 8 GB of memory. Only the writer and the ears ran elsewhere.

Our writer model is a 22 GB file at 4-bit. If you don't have a graphics card it'll run more slowly on the CPU and system memory. A smaller model or a hosted one needs much less. Smaller writers still follow the format, though you'll have more editing to do. You can leave the ears out altogether.

Kokoro and Piper record much faster than the larger voice engines but sound less like people. Whatever you use, the recorder shares the voice engine with the live station. We try to record when the station's hosts aren't talking much, or the render takes longer.

## Setup

Clone the kit.

```bash
git clone https://github.com/b3p3k0/subwave-crosstalk.git && cd subwave-crosstalk
```

On Debian and Ubuntu, install the two dependencies with apt. Elsewhere, use your system's packages for numpy and ffmpeg.

```bash
sudo apt install python3-numpy ffmpeg
```

Copy the example config.

```bash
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

The kit uses two operator tokens.

The prep token covers uploads, deletions, checks and recording with the station's voices. It needs `admin` scope. Subwave offers no narrower scope for uploading or deleting jingles, and only an admin can read station settings or use the voice preview.

During the show the runner holds only the air token. Its `read` and `air` scopes let it read the admin pages and do what a board operator does (play jingles, skip, fade, queue). It can't change settings, upload or delete.

You won't see either token in Subwave's web admin. You get a pairing code that the kit trades for a token and saves to disk.

1. Set `station.token_file` and `station.air_token_file` in `crosstalk.toml` to paths such as `secrets/prep.token` and `secrets/air.token`. Git ignores both.
2. In the web admin, open Connect › Access › Pair a device. The card starts with `read` and `air` ticked. Untick both, tick `admin` and press Make a pairing code. The six-digit code works once and expires in five minutes.
3. Run `python3 -m crosstalk pair prep` and type the code. The kit writes the token straight to the file with mode 600 and never prints it.
4. Make a second code with only `read` and `air` ticked (the card's default), then run `python3 -m crosstalk pair air`.

You can use `SUBWAVE_TOKEN` and `SUBWAVE_AIR_TOKEN` in place of the files. The kit refuses to use a token file other people can read. To send a login over plain `http` to another machine, you have to tell the kit the link is private.

The admin user and password work for prep too. We prefer tokens because you can revoke one and a typo can't lock you out of the web console.

### Hosts

Write a character note for each host. Give the writer a sense of the person and how they sound. If there's something they'd never do, put that in too. The writer gets the note word for word.

We based the [anchor template](cast/hosts/TEMPLATE-anchor.md) on our own anchor. Each line came from something we heard on air. Comments explain what each part of the template does. For filled-in examples, see the [anchor](cast/hosts/anchor.md) and two guests, [Bea](cast/hosts/guest-bea.md) and [Wes](cast/hosts/guest-wes.md).

Put rules for everybody in [`cast/house-rules.md`](cast/house-rules.md). We ask the writer to spell out numbers and keep sentences under forty words. We also ask it to avoid repeating phrases.

If you rotate guests, list everyone who might appear under `[cast.*]`. Name the day's two guests in each plan's `panel`.

### Station setup

In Subwave's web admin:

- Under Imaging, automatic jingles, set the jingle ratio to 0. Subwave stores uploaded parts as jingles, so leaving automatic jingles on would put the parts on air at random.
- Go to Settings › Broadcast & mixer and press Restart mixer. The mixer reads the ratio only when it starts. This turns off automatic jingles for the whole station.
- Schedule a show for the hour your parts play. The runner checks that this show is on air before every part.
- Turn off banter, talk pauses, requests and segments in that show so nobody else talks during the hour.
- Give the show a silent host persona of its own. We use a copy of the anchor. If you silence your real anchor, you'll silence them on every show they host because frequency is a per-persona setting.
- If you have long tracks, set a maximum track length for the show. Each part has to wait for the track on air to end. We use seven minutes.

`air upload` refuses while the ratio is above 0, but it can't tell whether you restarted the mixer. The kit checks that the show and persona exist and leaves your settings alone.

### Check

Read the config and contact every service.

```bash
python3 -m crosstalk check
```

Record one line in each host's voice. You'll find the files in `check-voices/`.

```bash
python3 -m crosstalk check --say "Good afternoon, and welcome to the table."
```

Check the jingle ratio and the show's settings and persona. This also compares the machine's clock with the station's.

```bash
python3 -m crosstalk air check
```

Fix every `FAIL` and `PROBLEM` before going on.

## Make an episode

`crosstalk new` makes a folder for the episode, named for its air date. Add `--from-example` if you want to start with the example plan and script.

```bash
python3 -m crosstalk new 2026-12-18
```

```
episodes/2026-12-18/
  plans/part1.json ...      what each part does, the sides, the facts
  writing/                  the writer's drafts, with the exact request and response
  script/part1.txt ...      the edited scripts that get recorded
  audio/part1/ ...          recordings and reports
  air/                      upload records and the on-air log
```

Write a plan for the first part. There's a [worked plan](examples/episode/plans/part1.json) in `examples/episode/`. See [`docs/REFERENCE.md`](docs/REFERENCE.md#plans) for the format.

```bash
python3 -m crosstalk write episodes/2026-12-18/plans/part1.json episodes/2026-12-18/writing --seed 11
```

That puts the draft in `writing/part1-s11.txt`. We run two or three seeds and take the best lines from each.

As you edit those lines into `script/part1.txt`:

- Keep the speaker tag (`HARRIET:`) at the start of each paragraph.
- Keep a fact tag (`[D-3]`) after every sentence that states a fact. Read the sentence against the fact it cites.
- Cut anything the model made up or said twice. Take out anything that reads like a stage direction.

When you're happy with the script, record it.

```bash
python3 -m crosstalk render episodes/2026-12-18/script/part1.txt episodes/2026-12-18/audio/part1
```

Listen to `final.mp3`. The file for air is `upload.flac`. You'll find the recording report in `report.json`.

With ears on, the recorder prints `FLAG` beside any line that sounded different from the script. Listen to those lines. Usually there's a word the voice can't say. Add a respelling to `crosstalk.toml` (see [`docs/REFERENCE.md`](docs/REFERENCE.md#respelling)) and render again. The recorder only redoes the lines you changed.

## Put it on air

Start with a dry run. It runs every check the real run makes, once, right away, without playing anything.

```bash
python3 -m crosstalk air run episodes/2026-12-18 --dry-run
```

Upload the parts to the station with the prep token.

```bash
python3 -m crosstalk air upload episodes/2026-12-18
```

Repeat the dry run. This time it also checks that the parts arrived. If this is your first time on air, work through [Before your first show](#before-your-first-show).

One process runs the whole show. Have cron start it a few minutes before air on a machine with an accurate clock.

Set the cron time in the machine's own time zone. Even if the station is in a different zone, `--today` picks the episode folder by the date at the station (`air.timezone`).

```
# m  h  dom mon dow    (in the machine's time zone)
50 11 *   *   1-5  cd /path/to/subwave-crosstalk && python3 -m crosstalk air run --today episodes >> air-cron.log 2>&1
```

The runner refuses an episode uploaded for another date. Before it plays each part it checks that:

- There's no `STOP` file in the episode's `air/` folder.
- No schedule override is in effect.
- Your show is on air.
- The part's latest start time hasn't passed.
- It heard the previous part on air and that part has finished.

The runner asks the station to play the part at the next track boundary and watches until it has played. If anything goes wrong, the runner stops pressing buttons and the show's music carries on.

To stop a show in progress:

```bash
python3 -m crosstalk air stop episodes/2026-12-18
```

Any part the station has already queued will still play. Subwave has no way to take back a queued clip. Only a mixer restart clears the queue. If the log says the runner pressed a part but never heard it on air, run `air cleanup` straight away and check the station.

The runner writes each press to the episode's `air/pressed.json` before it presses the button. If there's anything in that file when the runner starts, it refuses to go ahead. That way a restart can't play a part twice. You can't upload again while a run holds the episode.

For a list of uploads, the runner's status and the tail of its log, run:

```bash
python3 -m crosstalk air status episodes/2026-12-18
```

## After the show

Remove the parts from the station's jingle library. They'll stay there until you do.

```bash
python3 -m crosstalk air cleanup episodes/2026-12-18
```

Then run `sources` again. If you published before the show (we do), this brings the page in line with what aired: after a run it keeps only the parts that went on air, and if nothing aired it replaces the files with a "did not air" notice.

```bash
python3 -m crosstalk sources episodes/2026-12-18 site/2026-12-18 --title "Crosstalk, Friday 18 December"
```

`sources` joins the recordings and writes a transcript with the fact tags stripped out. It also writes `facts-used.md`, which lists every fact alongside its source line from the plan. Run before any show has started, it includes every part and says "before air"; see [`docs/REFERENCE.md`](docs/REFERENCE.md#sources).

We publish a sources page for every episode and tell listeners on air where to find it.

## Before your first show

- Check that you did the mixer restart in [Station setup](#station-setup).
- Work out how late each part can start and still finish before the show ends. Use that time for the part's `latest_start`.
- Run `air check` on the machine that will run the show. The runner uses that machine's clock to start parts and the station's clock to tell when a part has finished. You'll get a warning if the clocks are more than five seconds apart.
- Set `[master]` to about -16 LUFS to match the level Subwave brings every upload to. You'll hear the level you set in `[master]` on your preview and archive copies.
- Try `air run --dry-run` during the show's hour on an earlier day. That's when you can see the "right show on air" check pass. Outside the hour it'll tell you which show it found instead.

## Running it every day

Our producing agent has access to the writer model, the station's voices, a web search tool and the prep token. Give yours [`AGENTS.md`](AGENTS.md) to read.

1. The afternoon before air, the agent picks the lineup and researches the stories. It makes a plan for each part, then edits the drafts and checks the facts. Once it's had a second opinion, it records the parts for upload and publishes the sources page, so listeners can check the facts while the show plays.
2. The morning of the show, the agent checks anything that could have changed overnight. If a fact has moved, it edits the affected part, records and uploads it again, and runs `sources` again so the published page matches.
3. A few minutes before the show, cron starts `air run --today episodes`. The runner has the air token, so the agent doesn't need to be awake for the broadcast.
4. Afterwards the agent runs `air cleanup`, then `sources` again, and updates the sources page to match what aired.

A person listens when they can and gives the agent notes to work into the next show.

## Security

### What we assume, and what we recommend

The kit is a client. It opens no ports and runs no service. It talks only to your station's API and your model servers.

We assume you control the machine and run the kit under an ordinary user account. It never needs root. We also assume the station's API is on the same machine or that you reach it over a private network such as a VPN, or over https.

We recommend you:

- Keep the prep token on the machine that produces the show. Give the cron job only the air token, whether it runs on that machine or another.
- Make a separate pair of tokens for each machine or agent so you can revoke one without touching the rest.
- Run the models locally if you want your scripts and facts to stay on your network.
- Have a person listen to the show at least some of the time.

### What can still go wrong

This table covers who can reach your station and what leaves your network. Problems with what goes on air, such as a wrong fact or a late part, are in [Troubleshooting](#troubleshooting).

| Risk | What the kit does | What's left to you |
|---|---|---|
| A login leaks | The kit uses scoped operator tokens in files only you can read (600). It never prints or logs them, follows no redirects and requires your permission to send a login over plain `http` to another machine. | Anyone with your shell can read your token files. Even the air token lets someone skip, fade or play any jingle. Revoke tokens in the web admin when a machine or agent no longer needs them. |
| The prep token is powerful | The kit uses it only for upload, cleanup and checks. | Its `admin` scope lets it change settings through the API. Keep it on the producing machine. You can run `air upload` yourself if you want to keep the token out of the agent's hands. |
| An agent goes off script | `AGENTS.md` tells the agent when to ask a person for permission. The kit never changes station settings. | The kit can't enforce those instructions. An agent with the prep token and a shell can call the API directly. Give agents only the access they need. |
| Your text leaves your network | The kit sends scripts and facts only to the writer and review models you configure. It sends lines to your station's voices. | A hosted writer or reviewer sees your scripts and facts. Use local models if that matters. |
| Supply chain | The kit uses the Python standard library, numpy and ffmpeg. It installs nothing at run time and opens no listening ports. | Keep those dependencies up to date. |

### Reporting a security problem

Please don't open a public issue. Go to the repository's Security tab on GitHub and choose "Report a vulnerability". Tell us what you found and what it would let someone do. Include the steps to reproduce it. We'll reply there. See [`SECURITY.md`](SECURITY.md) for details.

## Troubleshooting

We've run into most of these ourselves.

| What you see | Why | What to do |
|---|---|---|
| Something false went on air | Models invent things, and a tired editor misses them, even with fact tags, two sources and a second opinion | Correct it at the top of the next show and on the episode's notes ([corrections](docs/PLAYBOOK.md#corrections)). Edit the script and listen to the recording before air |
| A part played late, after the show had moved on | The station had already queued it, and a queued part can't be recalled | Set `latest_start` so a part that starts at its latest still ends inside the show. Only a mixer restart clears the queue |
| A part played by itself, outside the show | Automatic jingles were on, the mixer wasn't restarted after the ratio changed, or the parts were left in the jingle library | Set the ratio to 0, press Restart mixer, and run `air cleanup` after every show |
| `air upload` refuses with "jingle ratio is 30, not 0" | Automatic jingles would play your parts at random | Set the ratio to 0 and press Restart mixer ([Station setup](#station-setup)) |
| The run stops with "the show on air is 's_other', not 's_crosstalk'" | Your show isn't on the schedule at that hour, or `show_id` is wrong | Check the schedule and use `air ids` to find the right ID. Schedule the show if it's missing |
| The run stops with "a schedule override is on" | Someone took over the station by hand | The runner stops here as it should. Nothing else plays. Make a new episode folder to try again |
| The run stops with "its latest start has passed" | A long track ran past the part's latest start | Cap the show's track length or allow more slack in `latest_start` |
| The log says a part was pressed but never heard on air | The station queued it but didn't play it in time | Run `air cleanup` now and check the station. Only a mixer restart clears its queue |
| "parts of this episode were already pressed" | The runner remembers which parts it pressed even after a restart | Finish by hand or make a new episode folder |
| "this episode is for 2026-12-17" | The folder's air date isn't today in the station's time zone | Check `air.timezone` and use `air run --today` from cron |
| "refusing to send a login over plain http" | The API is on another machine and the link isn't https | Use https, or set `station.allow_plain_http = true` if the link is private |
| "is readable by others: chmod 600 it first" | Other people can read a token file | Use `chmod 600` on the file |
| `pair` says the code is wrong or burned | You mistyped the six-digit code, it expired after five minutes or someone already used it | Make a new code in the web admin |
| Many `FLAG` lines in a render | Usually the ears don't recognize a name. Sometimes the voice can't say a word | Listen to each one and add a [respelling](docs/REFERENCE.md#respelling) for real misreads |
| Every take of a line is identical | Your voice engine is deterministic (Kokoro is), so retakes can't help | The recorder stops trying when this happens. Fix the line with a respelling |
| `write` times out or returns nothing | The model server is busy or still loading, or the model spent its budget thinking | Turn thinking off (`chat_template_kwargs`), raise `writer.timeout` and try again |
| The draft invents details or misses fact IDs | The writer got too many facts or a vague brief | Give it fewer facts and a more concrete brief. Start a fresh draft. Don't ask it to revise its own |
| The hosts read stage directions aloud | A note in a character sheet or brief reads like a line | Take the note out. Anything in a prompt can be said on air |
| `air check` reports "clock is 30 s off the station's" | One machine's clock is wrong | Fix NTP on whichever machine drifted |

### Undo

- Stop a running show with `crosstalk air stop EPISODE`. This leaves anything already queued to play.
- Remove the uploaded parts with `crosstalk air cleanup EPISODE`.
- Delete the cron line to stop future runs.
- In the web admin, revoke the tokens and put back any show and persona settings you changed during setup.

## Testing

We use the kit on air for our own weekday show.

To run the unit tests:

1. Install `python3-pytest` or use `pip install pytest`.
2. Run `python3 -m pytest tests/`.

The tests run the air runner against a fake Subwave station. They check that:

- Each part plays once, in order.
- A STOP file, the wrong show or a schedule override stops the run.
- The runner refuses a second run or an episode for the wrong date.
- Uploads fail while rotation is on.
- No token reaches the log.

Before each release, a tester (a person or an agent) installs Subwave on a fresh virtual machine and follows this README word for word. If a step fails, the tester reports where the instructions fell short without working around it. Results go in [`docs/TESTING.md`](docs/TESTING.md).

## Contributing

People and models are welcome. We review their contributions the same way.

### Issues

Tell us what you ran and what you expected to happen. Describe what happened instead and paste the relevant lines from `air/air.log` or the command's output. The kit never writes a token there, but read through the lines first and remove hostnames or anything else you'd prefer to keep private.

If you had to guess how to follow the docs, tell us where. We count that as a bug.

We aren't Subwave. Problems with Subwave itself, its web admin or its API, belong in [Subwave's issue tracker](https://github.com/perminder-klair/subwave/issues). If you can't tell which side a problem is on, report it here and we'll pass it along.

### Pull requests

- Keep each pull request small and about one thing.
- Run `python3 -m pytest tests/` first. Any change that can reach listeners needs a test against the fake station in `tests/`. That includes changes to the air runner, upload or cleanup.
- If you're changing the writer's prompt or the playbook, tell us what you heard on air that prompted the change.
- Keep station-specific details out of the code, docs and examples. That includes hostnames, addresses, paths, logins and listener data. Follow `AGENTS.md` and leave out credentials and any logs containing listener data.
- If a model wrote the change, name it in the pull request and have a person read the change before you ask for review.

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

## Further reading

- [`docs/PLAYBOOK.md`](docs/PLAYBOOK.md) covers how we check a story against two sources and give each side a fair hearing. It also covers writing for the ear, getting a second opinion and handling corrections.
- [`docs/REFERENCE.md`](docs/REFERENCE.md) has the plan and script formats and every config key. It explains how the recorder scores takes and masters the audio, how the air runner decides when to play a part and what we learned the hard way.
- [`docs/TESTING.md`](docs/TESTING.md) has the test results.
- [`docs/TOPIC-POOL.md`](docs/TOPIC-POOL.md) is a template for keeping a daily show varied.
- [`AGENTS.md`](AGENTS.md) gives a producing agent the instructions for running an episode.
- [`SECURITY.md`](SECURITY.md) says how to report a security problem.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).