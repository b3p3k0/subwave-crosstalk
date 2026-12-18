"""python3 -m crosstalk {check|write|render} ..."""
import sys

USAGE = """usage: python3 -m crosstalk COMMAND ...

  check                         read the config, reach the station, list each host's voice
  pair prep|air                 trade a pairing code from the web admin for a token file
  write PLAN.json OUTDIR        draft one part with the writer model
  render SCRIPT.txt OUTDIR      record a script in the hosts' voices and master it
  air COMMAND EPISODE_DIR       check | upload | run | stop | status | cleanup (see docs/REFERENCE.md)
  sources EPISODE_DIR OUTDIR    transcript, joined recording and the facts each part used

Every command takes --config PATH (default ./crosstalk.toml, or $CROSSTALK_CONFIG)."""


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(USAGE)
        return 0
    cmd, rest = sys.argv[1], sys.argv[2:]
    if cmd == "check":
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
    else:
        print(USAGE)
        return 2
    return run(rest)


sys.exit(main())
