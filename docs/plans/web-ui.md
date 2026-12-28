# Plan: a web UI for the kit

Status: exploratory. Not a decision. Not a requirement. Waiting on the maintainer's review.

## Why

The kit runs from the command line, and an agent can produce a whole show that way. The person who runs
the station still needs a window on that work: what is on air, what will be pressed next, what went wrong,
and a stop button. Subwave has a full web admin, and the kit should feel like a page of it.

## Decided

| Question | Answer |
|---|---|
| Who it is for | A person watching and steering a show that an agent (or a producer at the command line) makes. It is not a second way to produce a show from start to finish |
| First slice | The air board |
| Look | As close to Subwave's admin as we can get: its tokens, components and wording |
| Where it listens | `127.0.0.1` by default. A tailnet or plain LAN address by flag |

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

- **Local by default.** On `127.0.0.1` there is no login: anyone with a shell there can already read the
  token files.
- **Any other address needs a login.** The first run makes a random password, stores a hash in a file
  only the user can read (600), and prints it once. Sessions use an HttpOnly cookie.
- **Plain LAN warns.** On a LAN address without TLS, the password and the page cross the network in the
  clear. The UI says so at start-up and on the page. We recommend a tailnet (encrypted), or a reverse
  proxy with TLS. We don't refuse to run, because many stations live on a plain LAN.
- **Requests are checked.** The `Host` header must match the listen address, which blocks DNS rebinding
  against the local port. The `Origin` header must match on every POST, which blocks cross-site requests.
  Actions also need a per-session token.
- **Tokens never reach the browser.** The server holds them and makes the station calls itself.
- **No new powers.** The board uses the air token for reads. The prep token is only used by `upload` and
  `clean up`, through the same commands as today.

## Cards (one at a time, reviewed before the next)

| Card | What | Done when |
|---|---|---|
| U1 | Server skeleton: `crosstalk ui`, static files, CSS tokens, the empty shell in Subwave's style, the Host and Origin checks, the login for non-local addresses | Tests for the checks and the login pass; the page loads on 127.0.0.1 and on a LAN address with a login |
| U2 | Shared status function (CLI `air status` uses it too) and the read-only board: station strip, parts, runner, log | Tests on recorded episode folders cover every part state; `air status` output is unchanged |
| U3 | Actions with confirm dialogs and output panels | Each action runs its CLI command; a test station shows the result; nothing is pressed |
| U4 | Docs: README (UI, security row, credits), REFERENCE, `NOTICE`, TESTING | A second model's review finds no Blocker or Required |

Review: each card is reviewed by a model from a different vendor before the next card starts.

## Later slices (not planned yet)

Episodes list · listen and flag (each sentence's audio, what the transcriber heard, a retake mark) ·
script view with fact tags · cast and voices · config check · pairing through the UI.

## Open

1. A name for the page in the nav. Subwave calls its console "Dash". Candidates: "On Air", "Board",
   "Crosstalk".
2. Whether the station's theme can be read with the air token (checked in U1).
