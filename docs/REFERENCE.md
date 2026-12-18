# Reference

The detail behind the README: formats, every config key, how each step decides, and what we learned the
hard way.

- [Episode folder](#episode-folder)
- [Plans](#plans)
- [Scripts](#scripts)
- [Configuration](#configuration)
- [The writer](#the-writer)
- [The recorder](#the-recorder)
- [Respelling](#respelling)
- [The air runner](#the-air-runner)
- [Sources](#sources)
- [Lessons from air](#lessons-from-air)
- [Our numbers](#our-numbers)

## Episode folder

```
EPISODE/
  plans/partN.json        input to `write`
  writing/                drafts: partN-sSEED.txt, plus request-*.json and response-*.json (the exact exchange)
  script/partN.txt        the edited script: input to `render` and `sources`
  audio/partN/            output of `render`: final.wav, final.mp3, upload.flac, report.json, takes/
  air/                    output of `air`: jingles.json, air.log, run.lock, STOP (when stopped)
```

`air upload` takes `air/partN.flac` if it exists, otherwise `audio/partN/upload.flac`, for N = 1, 2, ... until
one is missing.

## Plans

One JSON file per part:

| Key | Required | What |
|---|---|---|
| `part` | yes | the part's name, used in file names: `"part1"` |
| `minutes` | yes | target length; the writer aims at `minutes × words_per_minute` words |
| `brief` | yes | what this part does, step by step: who opens, what the anchor sets up, the driving question, how it ends. The more concrete, the better the draft |
| `facts` | yes | one string, one fact per line, each starting with an ID: `D-3 In March 2022 the Senate ... (Congress.gov)`. A list of strings also works |
| `panel` | no | the guests' speaker tags for this part; default `show.default_panel` |
| `sides` | no | `{"TAG": "the position this guest argues"}`. Private: the hosts argue it as their own and never announce it |
| `heard` | no | a short summary of what listeners already heard earlier in the show. A summary, never the text |

Fact IDs are capital letters, optional digits, a hyphen and a number or code: `D-3`, `F2-14`, `W-21`, `H3-R`,
`O-1b`. The writer is told to tag every factual sentence with them.

## Scripts

```
# Lines starting with # are comments: never recorded.

HARRIET: Good afternoon. I'm Harriet Vale, and this is Crosstalk.

WES: I would. That extra hour after work is when people get to the store [D-1].
```

- Paragraphs are separated by a blank line. Each starts with a speaker tag from `[cast.*]` and a colon.
- Fact tags (`[D-1]`, `[D-1, D-2]`) are removed before recording and from the transcript.
- Sentences are split at `.`, `!` and `?`, except after abbreviations (`Dr.`, `U.S.`) and single capital
  letters (a middle initial). A one- or two-word sentence is recorded with its neighbour, because voice
  models turn "Yes!" into mush.

## Configuration

`crosstalk.toml`, next to where you run the kit, or `--config PATH`, or `$CROSSTALK_CONFIG`. Relative paths
are read from the config file's folder. `crosstalk.example.toml` has every key with a comment.

| Section | Key | Default | What |
|---|---|---|---|
| station | `name` | | your station's name, as the hosts say it |
| | `api` | | the controller API, e.g. `http://127.0.0.1:7700/api` |
| | `token_file` / env `SUBWAVE_TOKEN` | | prep token (scope `admin`) |
| | `air_token_file` / env `SUBWAVE_AIR_TOKEN` | | air token (scopes `read`, `air`) |
| | `admin_env_file` / env `SUBWAVE_ADMIN_USER`, `SUBWAVE_ADMIN_PASS` | | fallback for prep steps only |
| | `allow_plain_http` | false | allow a token over `http://` to another machine (a private link) |
| show | `name`, `description`, `airs` | | what the writer is told the show is |
| | `anchor` | | the anchor's speaker tag |
| | `default_panel` | | guests when a plan names none |
| | `house_rules_file` | | rules every host follows, sent with every request |
| | `show_id` | | the Subwave show the segment airs in |
| | `persona_id` | | optional: the show's own host persona, checked to exist |
| cast.TAG | `name` | TAG in title case | full name, for transcripts |
| | `persona` | | the persona whose voice this host uses (backend `subwave`) |
| | `voice` | | voice id (backends `remote`, `openai`) |
| | `soul_file` | | the character note |
| | `gain_db` | the persona's gain | level for this host in the mix |
| writer | `url`, `model` | | OpenAI-compatible chat completions |
| | `api_key_env` | | name of an env var with a key, if the server needs one |
| | `temperature` | 0.8 | |
| | `words_per_minute` | 150 | |
| | `timeout` | 1800 | seconds |
| | `extra` | | passed into the request as-is (sampling options, template switches) |
| voice | `backend` | `subwave` | `subwave`, `remote` or `openai` |
| | `url`, `model` | | for `remote` and `openai` |
| ears | `url` | off | an OpenAI-style transcription endpoint |
| | `model`, `language` | | |
| | `takes` | 3 | takes per sentence when ears are on |
| | `heard_as` | | `{pattern, as}` pairs: names the ears always write another way |
| master | `lufs`, `true_peak` | -16, -4.5 | loudness target and ceiling |
| air | `timezone` | UTC | the zone `part_times` are in |
| | `part_times` | | when each part may start, `HH:MM[:SS]` |
| | `latest_start` | | the latest each part may start |
| | `max_wait_on_air_s` | 900 | how long to wait for a pressed part to be heard |
| respell | `pattern`, `say`, `voices` | | see [Respelling](#respelling) |

## The writer

`crosstalk write PLAN OUTDIR [--seed N] [--temperature T]` makes one request:

- **system**: the show's format and rules, the anchor's and guests' character notes word for word, the ear rules,
  the fact-tag rules, and your house rules;
- **user**: the part's brief, the guests' sides, what listeners already heard, and the facts.

It writes `partN-sSEED.txt`, and `request-*.json` and `response-*.json` beside it, so any edit can be checked
against exactly what the model was given. The seed makes a draft repeatable on servers that honour it.

The format rules in the prompt each come from something we heard on air: guests who conceded the other side's
case, an anchor who summarised every turn back, catchphrases in every line, a point made three times in new words.
They're in `crosstalk/write.py`, in plain English. Change them there.

## The recorder

`crosstalk render SCRIPT OUTDIR [--takes N] [--good 0.92]`

1. Split the script into sentences, each with its speaker.
2. For each sentence: apply the respellings for that voice; record a take; if ears are on, transcribe it and
   score it against the script (word-sequence similarity, with numbers and number words dropped on both sides,
   because the ears write "68" where the script says "sixty-eight"). Stop when a take scores 0.92 or after N takes.
   The best take wins; ties go to the take whose speaking rate is closest to the median.
3. Takes are cached by voice and spoken text. Edit one sentence and only that sentence is recorded again.
4. Trim each take's silence, set our own pauses (0.4 s within a turn, 0.6 s between turns) over room tone at
   -72 dBFS instead of digital silence.
5. Master: high-pass at 70 Hz, a gentle compressor (3:1 from -26 dB), gain to the loudness target, and a limiter
   at the ceiling, measured and repeated until it lands within 0.3 LU. Expressive voice models can have a 20 dB
   crest factor, so plain gain would clip.
6. Write `final.wav` (44.1 kHz stereo), `final.mp3` (for listening), `upload.flac` (24 kHz mono, for air) and
   `report.json`. The station re-levels every upload to about -16 LUFS on import, so `[master]` mostly sets the
   level of your preview and archive copies.

A sentence whose best take scores under 0.85 is flagged. Most flags are names the ears don't know, and the
audio is fine. Listen to every one anyway.

### Voice backends

- **subwave** (default): `POST /api/settings/tts/preview` with the persona's engine, voice, speed, language and
  cloud provider. The station applies its own speech corrections, so the parts sound like the rest of your
  station. Not passed (the preview doesn't take them): a cloud persona's style settings, and a voice a persona
  inherits from the station's default slot; such hosts may sound a little different from air. The preview takes at most 200
  characters, so a longer sentence is split at the comma nearest its middle and the pieces joined with a short gap.
  Rendering shares your voice engine with the live station.
- **remote**: Subwave's remote-TTS contract: `POST {url}/speak` with `{"text", "voice"}`, WAV back. A response
  header `X-TTS-Fell-Back` (a substituted voice) stops the render.
- **openai**: `POST {url}/v1/audio/speech` with `{"model", "voice", "input", "response_format": "wav"}`.

Every backend's audio is decoded by ffmpeg to 24 kHz mono, whatever the engine sends.

## Respelling

Some words come out wrong in some voices. A respelling changes what the voice is handed, never the script, so
the transcript and the scoring keep the real word.

```toml
[[respell]]
pattern = '\bWorcester\b'     # a Python regular expression
say = "Wooster"
voices = ["WES"]              # optional: only these hosts
```

Find a spelling by testing, not guessing: write three sentences that use the word, record each spelling with
ears on and four takes, and keep the spelling the ears hear the same way every time. A spelling that comes out
as a different wrong word each take is worse than one that is wrong the same way. A spelling in capitals can be
read as letters. Voice cloning makes this per voice: the same spelling can work for one host and fail for another.

Things we respell: "lead" the metal (said "led"; the rule skips the verb's common shapes); call letters that
read as a name; an acronym spelled out that should be a word ("HEPA"); our web address, given commas so it
doesn't run together.

## The air runner

Subwave has no "play this file at 12:15". It has jingles, and a press that plays one at the next track boundary.
The runner builds a schedule from those, and checks everything before each press.

| What | How |
|---|---|
| Upload | `POST /api/jingles/upload`; the server's file name is recorded in `air/jingles.json`. Refused while `jingleRatio` > 0 |
| Play | `POST /api/jingles/{file}/play`. Queued for the next boundary. A second press of a pending part answers 409 and doesn't play twice, but the station forgets a pending press after 30 minutes. The runner never relies on this: it records every press in `air/pressed.json` first and never presses a part twice |
| Heard on air | `GET /api/dj/seam`: `markers.jingle` has the file name, `startedAt` and `durationSec`, with `asOf` (the station's clock) |
| Finished | `asOf` ≥ `startedAt` + (`queuedSec` + length) seconds, where length is the larger of the marker's `durationSec` and the file's own length measured at upload |
| Override | `GET /api/schedule` → `override` |
| Right show | `GET /api/now-playing` → `context.activeShow.id` |
| Remove | `DELETE /api/jingles/{file}`; "unknown jingle" (HTTP 400) counts as done |

Token scopes: the runner holds only the air token (`read`, `air`). That's a board operator's reach (jingles,
skip, fade, queue, the mode) plus admin reads; it can't change settings, upload or delete. Upload, delete and
the checks take the prep token (`admin`), which can do nearly anything but manage tokens: keep it off any
machine that doesn't need it. Make both with `crosstalk pair` (README, Logins).

**Why the guards.** A pressed part can't be taken back: only a mixer restart clears the queue. So the runner never
presses again after an error or a timeout (it watches the seam instead), and every part has a latest start. Set
each `latest_start` to: show end − the part's length − your longest track. A part pressed at its latest start then
still ends inside the show.

**Clocks.** Part times use this machine's clock; "finished" uses the station's. `air check` warns past five seconds.

**Not yet tested** (as of this release): how a press behaves while the station is paused for no listeners or in
manual mode, and whether a reverse proxy in front of the API limits uploads below the station's 25 MB cap.

### Station settings the show needs

Set these by hand. The kit never changes them, and `air check` verifies only the first (and only the saved
setting, not whether the mixer was restarted since):

- jingle ratio 0 (no rotation), then a mixer restart;
- the show's banter and talk pauses off, so the only talk in the hour is the parts;
- the show's own host silent: frequency is per persona, on every show it hosts, so give this show a persona of
  its own;
- a maximum track length for the show (we use seven minutes): a part waits for the track on air to end.

## Sources

`crosstalk sources EPISODE OUTDIR [--title T] [--no-audio]` writes:

- `transcript.txt`: every part, speaker names from `[cast.*].name`, fact tags removed;
- `episode.json`: the same, structured, plus the fact IDs each part used, for a web page;
- `facts-used.md`: each fact that made it to air, with its line from the plan: the start of your sources page;
- `episode.mp3`: the parts joined, two seconds apart.

## Lessons from air

Each of these cost us a show, or nearly did.

| What happened | What we do now |
|---|---|
| Hosts read their stage directions aloud: four links in ten announced when the vocals would start | nothing goes in a prompt that isn't meant to be said, or the prompt says plainly it's never said |
| The writer invented a whole local debate when it had no facts to work from | facts in the plan or nothing; check every untagged sentence |
| A guest turned a fact upside down to fit their side | tag check in the edit, then the second opinion |
| Guests conceded the other side's case in the second exchange | the prompt forbids it; the edit watches for it |
| A host's catchphrase in every turn | capped at once a show, in the prompt and the house rules |
| A part looped once its point was made | every exchange must move; the anchor wraps when the sides have spoken |
| A middle initial ("Stanton A. Coblenz") split a sentence in two | single capitals don't end a sentence |
| One-word sentences came out as mush | recorded with their neighbour |
| Our web address ran together into one word | respelled with commas, for the voice only |
| A special aired twenty minutes late: the timer couldn't start a script every hand test had run fine | test the path that runs at air time: a dry run in the show's own hour |
| The voice machine's graphics driver updated underneath it and the voices fell back | check the voice engine before a render, and listen to the result |
| A fact was right at 22:00 and stale by noon | re-check the moving facts the morning of the show; record and upload again |

## Our numbers

Rounded, from a few weeks of a daily show, for setting expectations against your own setup.

- A typical episode: four parts, 25 to 30 minutes of talk in an hour.
- Writer (a 35B mixture-of-experts model on a 16 GB card with system-memory offload): two to five minutes a draft;
  two or three drafts a part.
- Editing and checking: the longest step, as it should be. The second opinion usually returns ten to twenty
  findings a part; we keep roughly two in three.
- Recording with voice cloning and ears: about real time. Most sentences pass on the first take; a typical part
  ends with zero to three flags, almost all names.
- The second opinion earns its keep: on a long debate part it has found a dozen or more sentences that said more
  or less than their facts, after our own edit. One error has reached air so far (an outlet credited in the
  source line that the show never used); it was corrected on the sources page.
