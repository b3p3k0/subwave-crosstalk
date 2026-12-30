# Plan: a web UI for the kit

Status: exploratory. Not a decision. Not a requirement. Waiting on the maintainer's review.

## Why

The kit runs from the command line, and an agent can produce a whole show that way. The person who runs
the station still needs a window on that work: what is on air, what will be pressed next, what went wrong,
and a stop button. Subwave has a full web admin, and the kit should feel like a page of it.

## Decided

| Question | Answer |
|---|---|
| Who it is for | Anyone running the kit on their own Subwave station: the public kit is the product. It makes the kit approachable for people who would rather not live in a terminal (maintainer, 2026-12-29) |
| Scope | The whole pipeline, with sections that follow what the user does in the README: setup, episodes (plan, facts and sources, drafts, script, second opinion, audio, air, sources page), topics, cast. Supersedes "not a second way to produce a show" (2026-12-29) |
| The human and the agent | When an agent produces, the UI is a monitor with overrides a person can use at any point (hold, take over, play next, stop), like Subwave's dash. A "human in the loop" approval gate exists and is off by default. With no agent, the same pages are the person's workbench (2026-12-29) |
| First slice | The air board (built as U1's shell; the cards below are re-cut after the mockup review) |
| Look | As close to Subwave's admin as we can get: its tokens, components and wording |
| Where it listens | A loopback address (`127.0.0.1`) by default. A tailnet or plain LAN address by flag |
| Name in the nav | "Crosstalk" |

## Shape

- `python3 -m crosstalk ui [--listen ADDR:PORT] [--config PATH]` serves one small web app from the
  standard library (`http.server`). No build step, no new dependency, no files from a CDN.
- Reads come from the episode's own files (`air/jingles.json`, `pressed.json`, `run.lock`, `STOP`,
  `air.log`) and from the station's API with the air token. The parsing that `air status` does today
  moves into a function the CLI and the UI share.
- Every action runs the same CLI command a producer would run, as a child process, and shows its output.
  That keeps one path to air, and it is the path we test.
- The page polls every 3 seconds and pauses while the tab is hidden (Subwave's Dash does the same).

## The air board (slice one)

One page, laid out like Subwave's Dash.

1. **Station strip.** Now playing ("title — artist"), the show on air, and an on-air lamp reading "Live"
   or "Off Air". The clocks: this machine's against the station's, flagged when they differ by more than five seconds.
2. **Parts.** One row per part, in Subwave's `track-row` style: part, length, press time, latest start,
   countdown, and a state pill. States: not uploaded · uploaded · pressed (waiting for the seam) · on air ·
   finished · missed. A wrong show on air or an override shows on the row that would be affected.
3. **Runner.** Whether a run holds the episode (pid, since when), the STOP flag, and the last lines of `air.log`.
4. **Actions:**
   - "check" (`air check`)
   - "rehearse" (`air run --dry-run`)
   - "upload" (`air upload`)
   - "stop" (`air stop`)
   - "clean up" (`air cleanup`)

   Upload, stop and clean up ask first, in Subwave's confirm dialog. Its words say what listeners will
   hear, as Subwave's do: "Stop pressing parts. A part already queued still plays."
5. **Episode picker.** Today's folder by default (`--today` logic), any date folder by choice.

Not in slice one: pressing a part by hand, starting or arming a run (arming stays with the producer's
timer or cron), editing anything.

## Look and wording

- Copy Subwave's design tokens into one plain CSS file: the light and dark `:root` variables, the admin
  scope, `.card`/`.card-head`, the buttons, badges, confirm dialog, toast, `track-row`, health strip and
  on-air lamp. Corners stay square, and the accent is Subwave's vermilion.
- Optional: follow the station's own theme by reading its token map through the API, if a token the
  board already holds can read it. To check during the build; if it can't, use the classic light and dark themes.
- Fonts: Plus Jakarta Sans, Fraunces and JetBrains Mono (SIL OFL 1.1), bundled as woff2 files with their
  licences so the page makes no outside requests. System fonts are the fallback.
- Icons: a handful of Lucide SVGs (ISC), inlined.
- Wording follows Subwave's voice: short, lowercase source text, uppercase through CSS, sentences that say
  what listeners will hear. We use its words where the meaning is the same ("Live", "Off Air", "on air
  now", "connecting…", "Can't reach the controller", "Retry") and new words only for what the kit adds.
- Credit: Subwave is MIT-licensed. A `NOTICE` file and a README credit name what we copied, with
  Subwave's licence text. Fonts and icons are credited the same way.

## Security

The kit's README promises it "opens no listening ports". The UI breaks that promise, so the README's
security table gets a row, and the UI is off unless started.

- **A password, always.** The first start makes a random password, stores only its hash in
  `~/.config/crosstalk/ui-password` (600), and prints it once. Sessions use an HttpOnly, SameSite=Strict
  cookie (Secure behind https). The plan first exempted loopback; review showed a reverse proxy on the
  same machine (nginx's default forwards neither the outside Host nor any forwarding header) could make a
  loopback page public without the server being able to tell. Subwave's own admin always asks, too.
- **Plain LAN warns.** On a LAN address without TLS, the password and the page cross the network in the
  clear. The UI says so at start-up and on the page. We recommend a tailnet (encrypted), or a reverse
  proxy with TLS. We don't refuse to run, because many stations live on a plain LAN.
- **Requests are checked.** One `Host` header, naming an IP literal with our port, `localhost` on a loopback
  listener, or a name given with `--allow-host` (any port, for a proxy). That blocks DNS rebinding. The `Origin` header must match on every POST, which blocks cross-site requests.
  Actions also need a per-session token.
- **Tokens never reach the browser.** The server holds them and makes the station calls itself.
- **No new powers.** The board uses the air token for reads. The prep token is only used by `upload` and
  `clean up`, through the same commands as today.

Known limits, accepted (U1 review): behind a proxy every user shares one sign-in throttle; two first
starts at the same moment could each print a password (the second wins); IPv6 dual-stack on a wildcard
listen follows the platform's default; a client that drips its request slowly holds one of 32 threads;
`--reset-password` replaces whatever is at the password path (by design: it is the way out of a bad file);
a name given with `--allow-host` passes on any port and either scheme (a proxy decides those); a Host with
no port counts as port 80; a proxy on
this machine that forwards no headers at all leaves the plain-http warning off. The page's JavaScript has
no automated tests; it is checked in a browser.

## Cards (one at a time, reviewed before the next)

Re-cut 2026-12-29 after the mockup review: pre-production and monitoring first. During a show a person sends notes
and can stop it; taking over from an agent comes later, if at all.

| Card | What | Done when |
|---|---|---|
| U1 | Server skeleton: `crosstalk ui`, static files, CSS tokens, the shell in Subwave's style, Host and Origin checks, the password | Built 2026-12-28 |
| U2 | **Today**: the next episode to air, its pipeline read from the folder, the air board, the runner, activity; Stop the show; a note for the producer. `air status` and the page share one status function | Tests on built episode folders cover every part state; `air status` output is unchanged for readable folders (one deliberate change: a live pid that doesn't hold the lock no longer counts as in progress); stop and note pass the request checks |
| U3 | **Episodes**, read-only: the list (next to air on top, then later ones; aired ones after, newest first) and each episode's tabs (plan, facts, drafts, script, second opinion, audio, air, sources page) | Every tab reads the example episode. Built 2026-12-30 |
| U4 | **Outlets**: preferred and banned lists in one file, a Preferred only switch, and a check that marks facts citing a banned outlet (or, with Preferred only, no preferred one). `AGENTS.md` tells the producer to read the file first. **Seen in research**: outlets cited lately that are on neither list, each expandable to the facts it supplied (episode, fact, what it said, other sources for it, whether it aired), with Prefer and Ban (maintainer, 2026-12-29) | The check works from the CLI and the page. Built 2026-12-30 |
| U5 | **Pre-production actions**: new episode, a plain text editor for plans and scripts, write, record, upload, dry run, clean up, sources page, each as its CLI command with its output; the Human in the loop gate | Each action runs its CLI command; a test station shows the result; nothing is pressed. Built 2026-12-30 |
| U6 | **Setup**: the station checklist in README order, pairing, cast | A new user can go from an empty config to a passing check in the page. Built 2026-12-30 |
| U7 | Docs (README, REFERENCE, TESTING, NOTICE), a second model's review of the whole, then the merge (the maintainer's call) | No Blocker or Required left |

Review: each card is reviewed by a model from a different vendor before the next card starts.

### U2 in detail

- **Which episode.** Episode folders are named for their air date (`crosstalk new`). Today's folder, in the station's
  time zone (`air.timezone`), or else the soonest one after today. The folder that holds them is `[ui] episodes` in
  the config (relative to the config file, default `episodes`) or `--episodes DIR`.
- **Status function** (`air.episode_status`): the upload record, `pressed.json`, `STOP`, who holds `run.lock`, and
  the air log since the last `run start`. `air status` prints from it, line for line as today.
- **Part states**, from the config's part times and that status: not uploaded · uploaded · pressed · on air ·
  finished · missed (its latest start passed on its air date with no press) · stopped (the run stopped before it).
- **Pipeline**, counted from the folder: plans (`plans/partN.json`), drafts (`writing/partN-s*.txt`), scripts
  (`script/partN.txt`), second opinion (anything in `review/`), recordings (`audio/partN/upload.*`), upload
  (`air/jingles.json`), on air (parts finished), sources page (`crosstalk sources` now leaves `air/sources.json`).
  Picking stories and research are the producer's work and have no file the kit knows; they count under plans.
- **Stop the show** writes `air/STOP` exactly as `air stop` does, after a confirm: "Stop pressing parts. A part
  already queued still plays."
- **Note for the producer** appends a dated entry to the episode's `NOTES.md` (at most 2,000 characters). The
  producer reads it; the kit does nothing else with it.
- **Station strip** gains the schedule override flag (public `/schedule`).
- Not in U2: who is producing (no file says so yet), Human in the loop, any button that presses or uploads.

**U2, first hands-on round** (maintainer, 2026-12-29): a To air countdown in the station strip; pipeline steps
Topic selection (PLAN.md says more than the template, or any plan) and Fact check (was "Second opinion");
the sources page moves before Upload, because listeners can check the facts while the show plays, and
`crosstalk sources` now includes every part until a run has started; the parts table spans the page with
Script and Listen per part (read-only `/api/ui/part`); the runner is its own row. "Parts" stays (Subwave
already uses "segments" for its own talk segments). Pages and scripts are never cached, and their links carry
a per-start tag, after a stale cached script left the Note button dead.

**U2 known limits** (from two outside review passes, 2026-12-29):

- The page trusts the episodes folder the way the CLI does: it belongs to the person running the kit. Writes
  (STOP, NOTES.md) refuse links and anything that isn't a plain file, but a process that can write in the folder
  can still race them, and reads follow links. Anyone who can write there can already change what goes on air.
- `air status` reads everything before it prints, so on an unreadable file it prints nothing before the error
  (it used to print the lines before it). Both end with the same error.
- Whether a run holds the episode comes from `/proc/locks` (Linux); elsewhere a live pid is taken at its word.
- The air log and NOTES.md are read whole on every poll. They are per episode and small.
- Activity text shortens absolute paths to their last part; a quoted path with spaces in it can still show folder names.
- No test drives Today, Note and Stop during a live run against a fake station; that comes with U5's test station.
- `crosstalk sources`, older behaviour kept for now (kit follow-ups, not U2): a fact a script cites that its plan
  doesn't list is published as "(not in the plan: check the script)"; recordings are not checked one by one
  before joining (the joined file is).

### U3 in detail

Built 2026-12-30. Read only: nothing on the page writes, and the reads never follow a link out of the folder.

- **List** (`/episodes`, `GET /api/ui/episodes`): every date folder. Upcoming ones first (today and later,
  soonest on top, the next to air marked), then aired ones, newest first; today's episode moves to Aired once
  its latest run logged an end or every part played. Each row: air date, a title (the first line of
  `PLAN.md` after the `crosstalk new` template), a status line, and the nine pipeline steps as squares.
  At most 100 aired rows; older ones are counted.
- **One episode** (`/episodes?ep=DATE&tab=…`, `GET /api/ui/episode?episode=DATE&tab=…`), one tab per read:
  - Plan: `PLAN.md`, each `plans/partN.json` (minutes, panel, brief, sides, facts), the producer notes.
  - Facts and sources: the facts in the plans, where each is planned and said; tags with no plan line; `FACTS.md`.
  - Drafts: `writing/partN-sSEED.txt` by part, with the request's model and settings.
  - Script: `script/partN.txt` by part, speakers and fact tags marked; a tag shows its line from the plan;
    `EDIT-NOTES.md` below.
  - Second opinion: the `.md` and `.txt` files in `review/`.
  - Audio: each part's `report.json` summary and the sentences the ears flagged; Listen.
  - Air: the part states, runner and STOP file, and the air log (read every 5 s on this tab).
  - Sources page: the last `crosstalk sources` marker (stage, time, the output folder's name only), the facts
    each script says, and `site/` files if the folder has them.
- **Safety**: file names come from fixed patterns; each file is opened without following links, must be a
  plain file inside the episode folder, and is cut off at 256 KB; at most 40 files of each kind (plans,
  scripts, drafts, review files, audio parts), and 4 MB across all of a tab's files, after which the tab says
  it is incomplete (also when any one file was cut off). The title line is read on its own (the first 16 KB of PLAN.md). The Air tab
  reads the air folder's few files, each without links or pipes and capped at 4 MB. NOTES.md is read whole, up
  to 16 MB, or not at all (a cut could split a note), and says so when it is bigger; a new note that would
  take it past 16 MB is refused. Each note shows at most 4,000 characters. Only plain
  values (text, numbers, true/false) from a file reach the page, and JSON never carries Infinity or NaN. Markdown is drawn
  by a small reader that makes headings, tables, lists and inline marks, never HTML or links. The sources
  marker's output path is never followed.
- The page's JavaScript is checked in a browser (headless Chromium screenshots), not by automated tests.

### U4 in detail

Built 2026-12-30.

- **One file**, `outlets.toml` beside the config (`[outlets] file` moves it): `preferred_only`, `[[preferred]]` and
  `[[banned]]` entries, each an `address` with an optional `name` and `why`. An address is a web address
  (`county.gov` matches it and `www.`; `*.example.com` matches it and every subdomain) or a name, matched as whole
  words in a source's text. An address sits on one list at a time. Edits rewrite the file under a lock, atomically;
  comments other than its header are not kept. A linked file is never read or written.
- **`crosstalk outlets`**: `list`, `check EPISODE` (exit 1 when a fact is marked), `prefer`, `ban`, `remove`,
  `only on|off`, `seen [--days 14]`. The page calls the same functions in-process (a local file, not the path to air).
- **The check** reads each fact's sources from FACTS.md's table (ID and Sources columns), else from the last bracket of
  the plan's fact line. A fact is marked when a source matches a banned entry, when Preferred only is on and no source
  matches a preferred one, or when it has no source.
- **The page** (`/outlets`): both lists with Add and ×, the Preferred only switch, and Seen in research: outlets cited
  in episodes from the last 14 days that are on neither list, most cited first, each expandable to its facts (episode,
  fact, how it was cited, the fact's other sources, and whether it aired), with Prefer and Ban.
- **Episodes**: the Facts tab has an Outlets column and the check's summary; the Script tab's tag panel shows the
  fact's sources, marked preferred or banned, and any marks.
- `AGENTS.md`: read the outlets before research; run `outlets check` before writing.

### U5 in detail

Planned 2026-12-30.

- **Actions run the CLI.** The page starts `python3 -m crosstalk …` as a child process (the same interpreter and
  config, in the config's folder, in its own process group), one action at a time for the whole page: writing and
  recording share the machine's GPU, and a station has one desk. Output goes to `ui-jobs/` beside the config, one
  log and one record (command, start, end, exit code) per action, so the history outlives a restart of the page.
  A strip above the tabs shows what runs, for how long, its output as it comes, and Cancel. Cancel sends Ctrl-C,
  so the command's own clean-up runs (an upload takes back what it sent), and kills it 20 s later if it hasn't stopped.

  | Action | Command | Where | Asks first |
  |---|---|---|---|
  | New episode | `new DATE --root EPISODES [--from-example]` | Episodes list | no |
  | Write part N | `write EP/plans/partN.json EP/writing [--seed S] [--temperature T]` | Plan tab, each part | no |
  | Record part N | `render EP/script/partN.txt EP/audio/partN` | Script and Audio tabs, each part | no |
  | Make the sources page | `sources EP EP/site [--title T] [--no-audio]` | Sources page tab | no |
  | Check the station | `air check` | Air tab | no |
  | Upload | `air upload EP` | Air tab | yes: what it sends, and that nothing plays until a run presses it |
  | Dry run | `air run --dry-run EP` | Air tab | no |
  | Clean up | `air cleanup EP` | Air tab | yes: "A part already queued still plays." |

  Nothing on the page presses a part or starts a run: arming stays with the producer's timer.
- **The editor.** A plain text box for `PLAN.md`, `FACTS.md`, `EDIT-NOTES.md`, `plans/partN.json` and
  `script/partN.txt`. New part (a plan from a template). Start the script from this draft (opens the editor with the
  draft in it; nothing is saved until Save). A save checks that the file hasn't changed since it was opened (the
  producer may be writing it too) and says so instead of overwriting. A plan must be JSON with `part`, `minutes` and
  `brief`. Writes are atomic, never through a link, at most 256 KB.
- **Human in the loop**, off by default (`[air] human_in_the_loop = true`). `air upload` refuses until a person has
  approved the episode's recordings. Approve, on the Air tab, lists each part (length, flagged sentences) and writes
  `air/approved.json` with each recording's checksum; a recording changed after approval needs approving again. From
  a terminal: `air approve EP` asks you to type `yes` and refuses without a terminal. `AGENTS.md` tells the producer
  never to approve. It is a step in the workflow, not a lock: anything that can edit the config or the folder can
  get past it.
- **Test station** (`tests/station.py`): a fake Subwave (settings, jingles, upload, delete, seam, schedule, now
  playing, a voice preview that returns a tone) and a fake writer. The tests run every action against it; the demo
  points at it, so nothing in U5 touches a real station. `python3 tests/station.py` runs it by hand.
- Not in U5: actions on Today (they come once the Air tab's are settled), a run button, the fact check (the
  second opinion is the producer's job; the page shows it).

**U5 review, round 1** (codex, 2026-12-30: 8 Blockers, 12 Required, all kept and fixed with tests). What changed:
upload reads each recording once and checks those bytes against the approval before sending them; Listen on Approve
plays the very file upload sends; Cancel on an upload is held until the part in flight is recorded, then every part is
taken back, and upload and clean up are never force-killed; the child runs with `python3 -P`; actions refuse linked
folders; the editor saves through folder handles that never follow a link, one page save per file at a time; Write
refuses a reused seed and a plan whose `part` doesn't match its file; job output has this machine's station and
writer secrets replaced by `[redacted]`.

Four review rounds in all (round 1 and three confirm passes); every finding was checked against the code and kept, and
each fix has a test (the ones for the upload Blockers fail on the code before them). Verdicts are kept with the
maintainer's notes. Closed 2026-12-30 with no Blocker open in a single-fault scenario.

**U5 known limits**: a producer writing a file in the milliseconds between a page save's check and its rename can be
replaced (the producer takes no lock); the folder checks before an action are a check, not a lock (the CLI trusts the
folder, as U2 says); job logs are scrubbed of this machine's secrets when a job ends and at start-up, but a secret
removed from the config while the page was down can't be known, so a log from that time can keep it (the folder is
its owner's); a job whose pid can't be recorded is watched from memory only, so a restart in the next seconds loses
it; if a cancelled upload's undo is refused by the station and the disk refuses every write, the log names the files
and STOP is the last resort; Human in the loop is a step in the workflow, not a lock; secrets shorter than six
characters are not redacted.

### U6 in detail (built and closed 2026-12-30; all five picks kept; eight review passes)

- **One page, `/setup`**, in the README's order: this machine, the config, logins, hosts, station setup, check. Each
  step says what it checks, how the page knows, and how to fix it; a count of steps ready shows in the nav.
- **This machine:** each tool with its path and version (ffmpeg, ffprobe, numpy, Python), not just "found".
- **No config yet:** `crosstalk ui` starts anyway and opens only Setup, with "Start from the example" (copies
  `crosstalk.example.toml` beside the kit, then opens it in the editor). Everything else waits until the config loads.
- **The config is edited as the file**, in the U5 editor: comments kept, version-checked saves. A save that isn't TOML is
  refused; one the kit can't load is saved, and the problem shows on the page.
- **Logins:** each token's state (paired, file mode). Pair takes the six-digit code in a dialog and runs
  `crosstalk pair prep|air` with the code on its standard input, never on a command line or in a log.
- **Hosts:** each `[cast.TAG]`: persona id, on the station (its own column), character note (edit), voice. Edit note and
  Listen sit in a fixed column; with no take yet, Listen is greyed out, not hidden. "Record a test line" runs
  `crosstalk check --say` and plays each take from `check-voices/`.
- **Station setup:** what `air check` can see (ratio, show, persona, clock) is checked; what it can't (mixer restarted,
  banter off, maximum track length) is listed as the person's step, with a link to the station admin. No ticks: the
  page doesn't pretend to know.
- **Check:** `crosstalk check` and `crosstalk air check` through the U5 action runner; `air ids` lists show and persona ids.

Built as drawn, with these rules from the first review:

- **The page never changes which files hold the logins**: `station.token_file`, `station.air_token_file`,
  `station.admin_env_file` and `ui.password_file` are edited in a text editor, before pairing as after. **Where logins
  go** (`station.api`, `station.allow_plain_http`, `writer.url`, `writer.api_key_env`) can be set on the page only while
  this machine holds no login the kit would send (none in the environment, no writer key, no token or admin file) and
  no pairing is running; a new user sets them up before pairing, and after that a person changes them in a text editor.
  The page pairs only into a `.token` file outside the episodes folder. `ui.episodes` and `outlets.file` are never moved
  from the page. A config holding a login (a `user:password@` URL, or a known secret, also behind TOML escapes, even in
  a config that doesn't parse) is neither shown nor saved. Notes and house rules are `.md` or `.txt` inside the config's
  folder, reached through no link, never the config itself or a login file or the page's password (by path, link or
  hard link), never under `ui-jobs/`, `check-voices/` or `secrets/`; a config save that names a new note path is held to
  the same rule, since the writer sends notes to the model. A save names the file it opened; a note remapped meanwhile
  is a conflict.
- **The config is read again when its file changes.** A config that doesn't load leaves the last good one in use, with
  the problem on Setup. A reload that names a different page password file stays a problem until the page restarts.
- **What only the station knows comes from reports.** `check --report` and `air check --report` write private JSON
  naming their run (`CROSSTALK_JOB`) and the config they ran on (a fingerprint). Setup believes a report only when it
  names the latest run, is complete, matches the config as it is now, and the run exited 0. The Episodes page's air
  check writes the same report.

Known limits, accepted:

- In Setup-only mode (no config has loaded yet) every key can be edited, the login settings included: there is no
  last good config to hold them to.
- The config is read again when edited elsewhere: a change made in a text editor while a Stop dialog is open applies
  to the Stop (the page itself never moves the episodes folder).
- Two reads of the page's state within one request can straddle a reload; the commands read the config file
  themselves, so what runs is always one version of it.
- Runs are ordered by the machine's clock: a clock set backwards can make an older run look newest.
- A note edited on the page can still be replaced by a write from elsewhere in the milliseconds between the version
  check and the rename (as for episode files).
- A secret typed straight into the config, into a key the kit doesn't expect, can reach the page's config editor. The
  editor refuses the shapes it can recognise (a login in a URL or its query, a known token, a key named like a secret,
  a pasted key where `writer.api_key_env` wants a variable's name, a token where a file name goes); it can't recognise
  every value someone might paste. Logins belong in their files and in the environment, as the README says.
- Service addresses are http or https only; what those services answer is trusted as much as before U6.

## Later slices (not planned yet)

Episodes list · listen and flag (each sentence's audio, what the transcriber heard, a retake mark) ·
script view with fact tags · cast and voices · config check · pairing through the UI.

## Open

1. Whether the station's theme can be read with the air token (moved to U2, which reads the station anyway).
