# SPDX-License-Identifier: GPL-3.0-or-later
"""python3 -m crosstalk {check|write|render} ..."""
import sys

USAGE = """usage: python3 -m crosstalk COMMAND ...

  new DATE                      make an episode folder: episodes/DATE/ with plans/, script/ and the rest
  check                         read the config, reach the station, list each host's voice
  pair prep|air                 trade a pairing code from the web admin for a token file
  write PLAN.json OUTDIR        draft one part with the writer model
  render SCRIPT.txt OUTDIR      record a script in the hosts' voices and master it
  air COMMAND EPISODE_DIR       check | approve | upload | run | stop | status | cleanup (see docs/REFERENCE.md)
  sources EPISODE_DIR OUTDIR    transcript, joined recording and the facts each part used
  outlets COMMAND               list | check EPISODE_DIR | prefer | ban | remove | only on|off | seen
  ui [--listen HOST:PORT]       serve the show's web page (127.0.0.1:8740; other addresses ask for a password)

Every command takes --config PATH (default ./crosstalk.toml, or $CROSSTALK_CONFIG)."""


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(USAGE)
        return 0
    cmd, rest = sys.argv[1], sys.argv[2:]
    if cmd == "new":
        from .new import main as run
    elif cmd == "check":
        from .check import main as run
    elif cmd == "pair":
        from .pair import main as run
    elif cmd == "write":
        from .write import main as run
    elif cmd == "render":
        from .render import main as run
    elif cmd == "air":
        from .air import main as run
    elif cmd == "sources":
        from .sources import main as run
    elif cmd == "outlets":
        from .outlets import main as run
    elif cmd == "ui":
        from .ui import main as run
    else:
        print(USAGE)
        return 2
    try:
        return run(rest)
    except KeyboardInterrupt:
        return 130
    except (OSError, TimeoutError, ValueError, RuntimeError) as e:
        from .http import redact
        print(f"crosstalk {cmd}: {redact(e)}", file=sys.stderr)
        return 1


sys.exit(main())
