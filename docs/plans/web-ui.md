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
| The human and the agent | When an agent produces, the UI is a monitor with overrides a person can use at any point (hold, take over, play next, stop), like Subwave's dash. A "read before air" approval gate exists and is off by default. With no agent, the same pages are the person's workbench (2026-12-29) |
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

1. Whether the station's theme can be read with the air token (moved to U2, which reads the station anyway).
