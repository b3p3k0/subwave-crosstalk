# Reference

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

`air upload` looks for `air/partN.flac` first, then `air/partN.mp3`. If neither is there, it uses `audio/partN/upload.flac` or `upload.mp3`. MP3 parts suit long music blocks that would pass the station's 25 MB upload cap as FLAC.
It works through N = 1, 2, ... and stops at the first part it can't find.

## Plans

Each part gets its own JSON file.

| Key | Required | What |
|---|---|---|
| `part` | yes | The part's name, used in file names, e.g. `"part1"` |
| `minutes` | yes | Target length. The writer aims for `minutes × words_per_minute` words |
| `brief` | yes | Walk the writer through the part. Who opens? What does the anchor set up? Give it the question that drives the discussion and tell it how the part ends. A concrete brief gets you a better draft |
| `facts` | yes | One string with one fact per line. Start each line with an ID, e.g. `D-3 In March 2022 the Senate ... (Congress.gov)`. A list of strings also works |
| `panel` | no | The guests' speaker tags for this part. Defaults to `show.default_panel` |
| `sides` | no | `{"TAG": "the position this guest argues"}`. The assignment is private. The hosts argue the position as their own and never announce it |
| `heard` | no | A short summary of what listeners heard earlier in the show. Never put the text itself here |

A fact ID starts with capital letters, optionally followed by digits. After the hyphen comes a number or
code, as in `D-3`, `F2-14`, `W-21`, `H3-R`, `O-1b`. We ask the writer to put a fact ID on every factual
sentence.

## Scripts

```
# Lines starting with # are comments: never recorded.

HARRIET: Good afternoon. I'm Harriet Vale, and this is Crosstalk.

WES: I would. That extra hour after work is when people get to the store [D-1].
```

Start each paragraph with a speaker tag from `[cast.*]` and a colon. Leave a blank line between paragraphs.
The kit strips fact tags like `[D-1]` and `[D-1, D-2]` before recording and leaves them out of the transcript.

The recorder splits sentences at `.`, `!` and `?`. It makes exceptions for abbreviations like `Dr.` and
`U.S.` and for single capital letters, so a middle initial won't break up a sentence. It records a one- or
two-word sentence with its neighbour because voice models turn "Yes!" into mush.

## Configuration

Put `crosstalk.toml` in the folder where you run the kit, or give the kit its location with `--config PATH`
or `$CROSSTALK_CONFIG`. Relative paths start at the folder that holds the config file.
`crosstalk.example.toml` has a comment for every key.

| Section | Key | Default | What |
|---|---|---|---|
| station | `name` | | Your station's name as the hosts say it |
| | `api` | | The controller API, e.g. `http://127.0.0.1:7700/api` |
| | `token_file` / env `SUBWAVE_TOKEN` | | Prep token (scope `admin`) |
| | `air_token_file` / env `SUBWAVE_AIR_TOKEN` | | Air token (scopes `read`, `air`) |
| | `admin_env_file` / env `SUBWAVE_ADMIN_USER`, `SUBWAVE_ADMIN_PASS` | | Fallback for prep steps only |
| | `allow_plain_http` | false | Allow a token to travel over `http://` to another machine on a private link |
| show | `name`, `description`, `airs` | | What the writer learns about the show |
| | `anchor` | | The anchor's speaker tag |
| | `default_panel` | | Guests to use when a plan names none |
| | `house_rules_file` | | Rules every host follows. The writer gets them with every request |
| | `show_id` | | The Subwave show the segment airs in |
| | `persona_id` | | The show's own host persona, if you have one. The kit checks that it exists |
| cast.TAG | `name` | TAG in title case | Full name for transcripts |
| | `persona` | | The persona whose voice this host uses (backend `subwave`) |
| | `voice` | | Voice ID (backends `remote`, `openai`) |
| | `soul_file` | | The character note |
| | `gain_db` | the persona's gain | This host's level in the mix |
| writer | `url`, `model` | | OpenAI-compatible chat completions |
| | `api_key_env` | | Name of the environment variable holding the key, if the server needs one |
| | `temperature` | 0.8 | |
| | `words_per_minute` | 150 | |
| | `timeout` | 1800 | Seconds |
| | `extra` | | Sampling options, template switches and anything else to pass into the request as-is |
| voice | `backend` | `subwave` | `subwave`, `remote` or `openai` |
| | `url`, `model` | | For `remote` and `openai` |
| ears | `url` | off | An OpenAI-style transcription endpoint |
| | `model`, `language` | | |
| | `takes` | 3 | Takes per sentence when ears are on |
| | `heard_as` | | `{pattern, as}` pairs for names the ears always write another way |
| master | `lufs`, `true_peak` | -16, -4.5 | Loudness target and ceiling |
| air | `timezone` | UTC | The time zone for `part_times` |
| | `part_times` | | When each part may start, `HH:MM[:SS]` |
| | `latest_start` | | The latest each part may start |
| | `max_wait_on_air_s` | 900 | How long to wait to hear a pressed part on air |
| respell | `pattern`, `say`, `voices` | | See [Respelling](#respelling) |

## The writer

`crosstalk write PLAN OUTDIR [--seed N] [--temperature T]` makes one request.

The system message gives the writer the show's format and rules, including the rules for the ear and for
fact tags. We include your house rules and copy the anchor's and guests' character notes in word for word.

The user message gives the writer the brief for this part and the side each guest will argue. It also
includes the facts and a summary of what listeners have already heard.

The writer saves the draft as `partN-sSEED.txt`. Beside it you'll find `request-*.json` and
`response-*.json`, so you can check any edit against exactly what the model got and what it sent back.
If your server honours the seed, you can repeat a draft.

We wrote the format rules after hearing guests concede the other side's case and an anchor summarise
every turn back to them. We also got catchphrases in every line and the same point made three times in
different words. You can change the rules in `crosstalk/write.py`. They're in plain English.

## The recorder

`crosstalk render SCRIPT OUTDIR [--takes N] [--good 0.92]`

The recorder splits the script into sentences and keeps track of who's speaking. Before it records a take,
it applies the respellings for that voice. It caches takes by voice and spoken text, so if you edit one
sentence, that's all it records again.

With ears on, the recorder transcribes each take and scores it against the script by comparing the sequence
of words. The ears will write "68" where the script says "sixty-eight", so the recorder drops numbers and
number words from both sides of the comparison.

It stops when a take scores 0.92 or it's recorded N takes. The highest score wins. If there's a tie, it
picks the take whose speaking rate comes closest to the median.

Listen to every sentence the recorder flags. A flag means the best take scored under 0.85. Most of the
time the audio is fine and the ears just didn't know a name.

We trim the silence off each take and put in our own pauses, 0.4 s within a turn and 0.6 s between turns.
Under the pauses we use room tone at -72 dBFS in place of digital silence.

An expressive voice model can have a 20 dB crest factor. If we just turned up the gain to hit the loudness
target, we'd clip. The recorder starts with a high-pass filter at 70 Hz and a gentle compressor (3:1 from
-26 dB), then applies gain to reach the target and runs a limiter at the ceiling. It measures the result
and repeats until it's within 0.3 LU.

You get `final.wav` (44.1 kHz stereo), `final.mp3` for listening, `upload.flac` (24 kHz mono) for air
and `report.json`. The station re-levels every upload to about -16 LUFS on import, so `[master]` mostly
sets the level of your preview and archive copies.

### Voice backends

The default backend, `subwave`, calls `POST /api/settings/tts/preview` with the persona's engine, voice,
speed, language and cloud provider. The station applies its own speech corrections, which helps the parts
sound like the rest of your station. You'll be sharing the voice engine with the live station while you
render.

The preview doesn't accept a cloud persona's style settings or a voice the persona inherits from the
station's default slot. Those hosts may sound a little different from how they sound on air. There's also
a limit of 200 characters per preview. For a longer sentence, the recorder splits it at the comma nearest
the middle and joins the pieces with a short gap.

The `remote` backend uses Subwave's remote-TTS contract. It sends `POST {url}/speak` with
`{"text", "voice"}` and gets a WAV back. If the response includes the header `X-TTS-Fell-Back`, the
engine substituted a voice and the render stops.

The `openai` backend sends `POST {url}/v1/audio/speech` with
`{"model", "voice", "input", "response_format": "wav"}`.

Whatever the engine sends, ffmpeg decodes the audio from every backend to 24 kHz mono.

## Respelling

If a voice keeps getting a word wrong, you can change the spelling it sees. The script keeps the real
word, so that's what goes into the transcript and what the recorder uses for scoring.

```toml
[[respell]]
pattern = '\bWorcester\b'     # a Python regular expression
say = "Wooster"
voices = ["WES"]              # optional: only these hosts
```

We try each spelling in three sentences that use the word. Record them with ears on and four takes, and
keep the spelling the ears hear the same way every time. Even a consistently wrong reading is better
than a different wrong word on every take.

Watch out for capitals. The voice may read them as letters. With voice cloning you'll need to try the
spelling on each host who uses the word, since what works for one can fail for another.

We respell "lead" the metal as "led". The rule skips the common forms of the verb. We've also had call
letters come out as a name and an acronym we wanted spoken as a word ("HEPA") come out letter by letter.
For our web address we put in commas to keep the whole thing from running together.

## The air runner

Subwave has no "play this file at 12:15". What it does have is a button you can press to play a jingle
at the next track boundary. The runner schedules the parts that way and runs its checks before each press.

| What | How |
|---|---|
| Upload | `POST /api/jingles/upload` records the server's file name in `air/jingles.json`. The kit refuses to upload while `jingleRatio` > 0 |
| Play | `POST /api/jingles/{file}/play` queues the part for the next boundary. A second press while the part is pending returns 409 and doesn't play it twice. The station forgets a pending press after 30 minutes |
| Heard on air | `GET /api/dj/seam` gives the file name, `startedAt` and `durationSec` in `markers.jingle`, along with `asOf` (the station's clock) |
| Finished | `asOf` ≥ `startedAt` + (`queuedSec` + length) seconds. For length, the runner uses whichever is longer, the marker's `durationSec` or the file's own length measured at upload |
| Override | `GET /api/schedule` → `override` |
| Right show | `GET /api/now-playing` → `context.activeShow.id` |
| Remove | `DELETE /api/jingles/{file}`. The runner counts "unknown jingle" (HTTP 400) as done |

Make both tokens with `crosstalk pair` (README, Logins). The runner holds only the air token (`read`,
`air`). That gives it the controls a board operator has over jingles, skip, fade, queue and the mode,
plus admin reads. It can't change settings, upload or delete.

Uploads, deletes, the checks and recording through the station's voices use the prep token (`admin`). It
has to be admin. In Subwave's scope rules, any write that isn't an on-air press, the schedule or the mixer needs
`admin`, and so does reading `/settings` and the voice preview. It can do nearly anything except manage tokens, so
keep it off machines that don't need it. A narrower scope for jingle uploads would be a good addition to Subwave.

Once you've pressed a part, the only way to clear the queue is to restart the mixer. The runner records
each press in `air/pressed.json` before it sends it, so it never has to rely on the station remembering
a pending press. It never presses a part twice, even after an error or a timeout. It watches the seam
instead.

For each `latest_start`, work back from the end of the show. Subtract the part's length and then the
length of your longest track. That leaves enough time for the track on air to finish and the whole part
to play inside the show, even if the runner presses it at the last possible moment.

The runner uses this machine's clock for part times and the station's clock to decide when a part is
"finished". `air check` warns if the clocks differ by more than five seconds.

As of this release, we haven't tested what happens to a press when the station is paused for lack of
listeners or when it's in manual mode. We also haven't tested whether a reverse proxy in front of the
API limits uploads below the station's 25 MB cap.

### Station settings the show needs

Set the jingle ratio to 0 to turn off rotation, then restart the mixer. `air check` can verify the saved
ratio, but it can't tell whether you've restarted the mixer since you set it. That's the only setting
here it checks. You'll need to set all of them by hand. The kit never changes them.

Turn off banter and talk pauses for the show so the parts are the only talk in the hour. The show's
own host needs to stay silent, too. Frequency is set per persona and applies to every show that persona
hosts, so give this show a persona of its own.

Set a maximum track length for the show. We use seven minutes because a part has to wait for the track
on air to end.

## Sources

`crosstalk sources EPISODE OUTDIR [--title T] [--no-audio] [--all-parts]` writes a transcript to
`transcript.txt`. It takes speaker names from `[cast.*].name` and strips the fact tags. Only `script/partN.txt`
files count (never `part1-draft.txt` or a backup).

Which parts it includes depends on the episode's air log:

| The log says | `sources` |
|---|---|
| No run yet | Every part, headed "before air". Publish it before the show, so listeners can check the facts while it plays |
| A run is under way (no end logged) | Refuses: run it after the show |
| The latest run ended | Only the parts that run heard on air. It stops, changing nothing, if a part aired without a script, if a pressed part was never heard (it may still play), or if the run's log has lines it can't read |
| The latest run put nothing on air | Replaces the files with a "did not air" notice and tells you to take down an earlier page |

`--all-parts` includes every part whatever the log says. Any sign of a run (a press, an uncertain press,
`air/pressed.json`, a line it can't read) counts as one.

For a web page, `episode.json` gives you the same transcript in structured form along with the fact IDs
each part used. We start our sources page with `facts-used.md`, which lists each fact with its line from the plan.

`episode.mp3` joins the parts with two seconds between them. With `--no-audio`, an older `episode.mp3` is
removed, so a page never keeps the sound of a fuller run. The files are built in a scratch folder, the joined
recording is checked, and the set is swapped in with the old files moved aside first; if a step fails, the
old set is put back. `air/sources.json` records where they went and
which stage they show.

## Lessons from air

Four links in ten announced when the vocals would start. The hosts were reading their stage directions
aloud. Now if we put anything in a prompt that we don't want spoken, we say plainly that it's never to
be said.

Once, with no facts to work from, the writer invented a whole local debate. We stick to facts in the
plan and check every untagged sentence. Even a tag needs checking. A guest once turned a fact upside
down to fit their side, so we check the tags in the edit and then get a second opinion.

We've had guests concede the other side's case in the second exchange. The prompt now forbids that,
and we watch for it in the edit. When a host used a catchphrase in every turn, we put a limit of once
a show in both the prompt and the house rules.

One part got stuck in a loop once everyone had made their point. We now ask for each exchange to move
the discussion along and have the anchor wrap up once the sides have spoken.

The middle initial in "Stanton A. Coblenz" split a sentence in two. That's where the exception for
single capitals came from. We started recording one-word sentences with their neighbours after hearing
them come out as mush. And when our web address came out as one long word, we added commas to the
spelling we send to the voice.

A special went out twenty minutes late because the timer couldn't start a script that had run fine
every time we tested it by hand. Now we do a dry run in the show's own hour, using the same path that
will run at air time.

The graphics driver on the voice machine updated underneath us once and the voices fell back. We check
the voice engine before a render and listen to the result.

We've also had a fact that was right at 22:00 go stale by noon. On the morning of the show we re-check
anything that could have changed. If it did, we record and upload again.

## Our numbers

These are rounded figures from a few weeks of doing a daily show. A typical hour for us has four parts
with 25 to 30 minutes of talk between them.

Our writer is a 35B mixture-of-experts model on a 16 GB card with system-memory offload. It takes two
to five minutes to write a draft, and we go through two or three drafts a part.

We spend the most time editing and checking. The second opinion usually comes back with ten to twenty
findings per part, of which we keep roughly two in three. On a long debate part, even after our own
edit, it's found a dozen or more sentences that said more or less than the facts they were based on.

Recording with voice cloning and ears takes about as long as the part runs. Most sentences pass on the
first take. We usually end up with zero to three flags per part, almost all of them names.

One error has reached air so far. We credited an outlet in the source line that the show never used.
We corrected the credit on the sources page.