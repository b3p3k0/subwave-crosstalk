# SPDX-License-Identifier: GPL-3.0-or-later
"""Trade a pairing code from Subwave's web admin for an operator token, saved straight to a file only you can read.

  python3 -m crosstalk pair prep     (the code's scope: admin)
  python3 -m crosstalk pair air      (the code's scopes: read + air)

In the web admin: Connect > Access > "Pair a device", pick the scopes, "Make a pairing code". The code is six
digits, works once, for five minutes. Type it here when asked. The token is written to the file the config
names (station.token_file or station.air_token_file) and never printed.
"""
import argparse
import getpass
import os
import re
import sys

from . import config, http


def main(argv=None):
    ap = argparse.ArgumentParser(prog="crosstalk pair")
    ap.add_argument("kind", choices=["prep", "air"])
    ap.add_argument("--name", default=None, help="how the token is listed in the web admin")
    ap.add_argument("--config", default=None)
    a = ap.parse_args(argv)
    cfg = config.load(a.config)
    key = "token_file" if a.kind == "prep" else "air_token_file"
    f = cfg.get("station", {}).get(key)
    if not f:
        raise SystemExit(f"set station.{key} in the config first: the token is saved there")
    path = config.path_of(cfg, f)
    want = os.environ.get("CROSSTALK_PAIR_DEST")       # set by the web page: the file it checked
    if want and os.path.realpath(path) != want:
        raise SystemExit("the config changed since the page checked where this token goes: reload the page and look")
    api = os.environ.get("CROSSTALK_PAIR_API")         # set by the web page: the station the code is for
    if api is not None and api != cfg["station"].get("api", ""):
        raise SystemExit("the station address changed since the page checked it: reload the page and pair again")
    if path.exists():
        raise SystemExit(f"{path} exists: revoke that token in the web admin and delete the file first")
    config._check_transport(cfg)
    code = getpass.getpass("pairing code (6 digits, not shown): ").strip() if sys.stdin.isatty() \
        else sys.stdin.readline().strip()
    if not re.fullmatch(r"[0-9]{6}", code):
        raise SystemExit("a pairing code is six digits")
    http.register_secret(code)        # a station error that echoes the code never shows it
    name = a.name or f"crosstalk-{a.kind}"
    res = http.call_json("POST", cfg["station"]["api"].rstrip("/") + "/pair", {"code": code, "name": name}, timeout=20)
    token = res.get("token") if isinstance(res, dict) else None
    if not isinstance(token, str) or not re.fullmatch(r"[\x21-\x7e]+", token):
        raise SystemExit("the station answered without a usable token")
    http.register_secret(token)
    raw = res.get("scopes")
    scopes = sorted(http.redact(s) for s in raw if isinstance(s, str)) if isinstance(raw, list) else []
    want = ["admin"] if a.kind == "prep" else ["air", "read"]
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as out:
        out.write(token + "\n")
    print(f"saved {name} to {path} (mode 600); scopes: {', '.join(scopes)}")
    if scopes != want:
        print(f"note: a {a.kind} token should have exactly {', '.join(want)}. Revoke it and pair again if that "
              "matters to you.")
    return 0
