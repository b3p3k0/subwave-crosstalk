"""Load crosstalk.toml and the Subwave admin login."""
import base64
import os
import stat
import tomllib
from pathlib import Path

DEFAULT_PATH = "crosstalk.toml"


class ConfigError(SystemExit):
    pass


def load(path=None):
    p = Path(path or os.environ.get("CROSSTALK_CONFIG") or DEFAULT_PATH).resolve()
    if not p.exists():
        raise ConfigError(f"no config at {p}: copy crosstalk.example.toml to crosstalk.toml and edit it")
    cfg = tomllib.loads(p.read_text())
    cfg["_root"] = p.parent
    cast = cfg.get("cast") or {}
    if not cast:
        raise ConfigError("config has no [cast.*] hosts")
    anchor = cfg.get("show", {}).get("anchor")
    if anchor not in cast:
        raise ConfigError(f"show.anchor {anchor!r} is not one of the [cast.*] tags: {', '.join(cast)}")
    for tag in cast:
        if not tag.isalpha() or not tag.isupper():
            raise ConfigError(f"cast tag {tag!r}: use capital letters only (it is the speaker tag in scripts)")
    return cfg


def path_of(cfg, rel):
    """Resolve a path from the config relative to the config file."""
    p = Path(rel).expanduser()
    return p if p.is_absolute() else (cfg["_root"] / p)


def admin_login(cfg):
    """(user, password) from the environment, or from an env file that only its owner can read.

    Never printed, never written anywhere.
    """
    user = os.environ.get("SUBWAVE_ADMIN_USER")
    pw = os.environ.get("SUBWAVE_ADMIN_PASS")
    if user and pw:
        return user, pw
    f = cfg.get("station", {}).get("admin_env_file")
    if not f:
        raise ConfigError("no admin login: set SUBWAVE_ADMIN_USER and SUBWAVE_ADMIN_PASS, "
                          "or station.admin_env_file in the config")
    p = path_of(cfg, f)
    mode = p.stat().st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ConfigError(f"{p} is readable by others: chmod 600 it first")
    vals = {}
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        vals[k.strip()] = v.strip().strip("'\"")
    user = vals.get("SUBWAVE_ADMIN_USER") or vals.get("ADMIN_USER")
    pw = vals.get("SUBWAVE_ADMIN_PASS") or vals.get("ADMIN_PASS")
    if not (user and pw):
        raise ConfigError(f"{p} has no SUBWAVE_ADMIN_USER / SUBWAVE_ADMIN_PASS (or ADMIN_USER / ADMIN_PASS)")
    return user, pw


def read_secret_file(p):
    st = p.stat()
    if not p.is_file() or st.st_uid != os.getuid():
        raise ConfigError(f"{p}: must be a regular file you own")
    if st.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ConfigError(f"{p} is readable by others: chmod 600 it first")
    return p.read_text().strip()


def auth_header(cfg, kind="prep"):
    """The Authorization header for the station API. Never printed, never logged.

    Preferred: an operator token (made in Subwave's web admin, revocable).
      kind "air"  -> SUBWAVE_AIR_TOKEN or station.air_token_file  (scopes read + air: the noon run)
      kind "prep" -> SUBWAVE_TOKEN or station.token_file          (scope admin: upload, delete, checks)
    Fallback for "prep" only: the admin login (SUBWAVE_ADMIN_USER / SUBWAVE_ADMIN_PASS or admin_env_file).
    """
    st = cfg.get("station", {})
    env, key = ("SUBWAVE_AIR_TOKEN", "air_token_file") if kind == "air" else ("SUBWAVE_TOKEN", "token_file")
    token = os.environ.get(env)
    if not token and st.get(key):
        token = read_secret_file(path_of(cfg, st[key]))
    if token:
        api = st.get("api", "")
        host = api.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
        if api.startswith("http://") and host not in ("127.0.0.1", "localhost", "::1") and not st.get("allow_plain_http"):
            raise ConfigError("refusing to send a token over plain http to another machine: use https, "
                              "or set station.allow_plain_http = true if the link is private (a VPN or tailnet)")
        return f"Bearer {token}"
    if kind == "air":
        raise ConfigError("the on-air run needs its own token: SUBWAVE_AIR_TOKEN or station.air_token_file "
                          "(scopes read + air), so the noon job can press play and nothing else")
    user, pw = admin_login(cfg)
    return "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()
