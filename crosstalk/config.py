# SPDX-License-Identifier: GPL-3.0-or-later
"""Load crosstalk.toml and the Subwave admin login."""
import base64
import hashlib
import json
import os
import re
import urllib.parse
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
    cfg["_path"] = p
    _check_shape(cfg)
    _check_services(cfg)
    cast = cfg.get("cast") or {}
    if not cast:
        raise ConfigError("config has no [cast.*] hosts")
    anchor = cfg.get("show", {}).get("anchor")
    if not isinstance(anchor, str) or anchor not in cast:
        raise ConfigError(f"show.anchor {anchor!r} is not one of the [cast.*] tags: {', '.join(cast)}")
    for tag in cast:
        if not re.fullmatch(r"[A-Z]+", tag):
            raise ConfigError(f"cast tag {tag!r}: use the capital letters A to Z only (it is the speaker tag in scripts)")
    return cfg


TABLES = ("station", "show", "writer", "air", "ui", "voice", "ears", "master", "outlets", "cast")
TEXT_KEYS = {"station": ("api", "name", "token_file", "air_token_file", "admin_env_file"),
             "show": ("name", "show_id", "persona_id", "house_rules_file"),
             "writer": ("url", "model", "api_key_env"), "ui": ("episodes", "password_file"),
             "voice": ("backend", "url", "model"), "ears": ("url",)}


def _check_shape(cfg):
    """A config that parses but has the wrong shape (show = 3, a host that isn't a table) is a ConfigError,
    like any other config problem, never a crash further on."""
    for t in TABLES:
        if t in cfg and not isinstance(cfg[t], dict):
            raise ConfigError(f"[{t}] must be a table")
    for tag, host in (cfg.get("cast") or {}).items():
        if not isinstance(host, dict):
            raise ConfigError(f"[cast.{tag}] must be a table")
        for k in ("name", "persona", "soul_file", "voice"):
            if k in host and not isinstance(host[k], str):
                raise ConfigError(f"cast.{tag}.{k} must be text")
    for t, keys in TEXT_KEYS.items():
        for k in keys:
            if k in (cfg.get(t) or {}) and not isinstance(cfg[t][k], str):
                raise ConfigError(f"{t}.{k} must be text")
            if "\x00" in str((cfg.get(t) or {}).get(k, "")):
                raise ConfigError(f"{t}.{k} has a NUL character in it")


URL_KEYS = (("station", "api"), ("writer", "url"), ("voice", "url"), ("ears", "url"))
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _check_services(cfg):
    """Every service the kit calls is http or https (never file: or anything else a URL opener would follow), and
    writer.api_key_env is the name of a variable, not a key pasted in its place (never echoed)."""
    for t, k in URL_KEYS:
        url = (cfg.get(t) or {}).get(k)
        if url and urllib.parse.urlsplit(url).scheme.lower() not in ("http", "https"):
            raise ConfigError(f"{t}.{k} must start with http:// or https://")
    env = (cfg.get("writer") or {}).get("api_key_env")
    if env and not ENV_NAME.fullmatch(env):
        raise ConfigError("writer.api_key_env takes the name of an environment variable, not the key itself")


def fingerprint(cfg):
    """Names one version of the config (all of it but [ui]): a check's report counts only for the config it ran on."""
    body = {k: v for k, v in cfg.items() if not k.startswith("_") and k != "ui"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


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


def _check_transport(cfg):
    st = cfg.get("station", {})
    u = urllib.parse.urlsplit(st.get("api", ""))
    if u.scheme.lower() not in ("http", "https"):
        raise ConfigError(f"station.api must start with http:// or https://")
    if u.scheme.lower() == "http" and (u.hostname or "") not in ("127.0.0.1", "localhost", "::1") \
            and not st.get("allow_plain_http"):
        raise ConfigError("refusing to send a login over plain http to another machine: use https, "
                          "or set station.allow_plain_http = true if the link is private (a VPN or tailnet)")


def _clean(secret, what):
    if not re.fullmatch(r"[\x21-\x7e]+", secret or ""):
        raise ConfigError(f"the {what} has spaces, line breaks or other characters a login can't carry: check the file")
    from .http import register_secret
    register_secret(secret)
    return secret


def auth_header(cfg, kind="prep"):
    """The Authorization header for the station API. Never printed, never logged.

    Preferred: an operator token (made in Subwave's web admin, revocable).
      kind "air"  -> SUBWAVE_AIR_TOKEN or station.air_token_file  (scopes read + air: the on-air run)
      kind "prep" -> SUBWAVE_TOKEN or station.token_file          (scope admin: upload, delete, checks)
    Fallback for "prep" only: the admin login (SUBWAVE_ADMIN_USER / SUBWAVE_ADMIN_PASS or admin_env_file).
    """
    _check_transport(cfg)
    st = cfg.get("station", {})
    env, key = ("SUBWAVE_AIR_TOKEN", "air_token_file") if kind == "air" else ("SUBWAVE_TOKEN", "token_file")
    token = os.environ.get(env)
    if not token and st.get(key):
        token = read_secret_file(path_of(cfg, st[key]))
        if not token:          # a named token file that is empty is a problem, never a quiet fall back to the admin login
            raise ConfigError(f"{st[key]} is empty: delete it, then pair again")
    if token:
        return f"Bearer {_clean(token, 'token')}"
    if kind == "air":
        raise ConfigError("the on-air run needs its own token: SUBWAVE_AIR_TOKEN or station.air_token_file "
                          "(scopes read + air), so the on-air run holds no admin login")
    user, pw = admin_login(cfg)
    if "\n" in pw or "\r" in pw:
        raise ConfigError("the admin password has a line break in it: check the file")
    from .http import register_secret
    register_secret(pw)
    return "Basic " + _clean(base64.b64encode(f"{user}:{pw}".encode()).decode(), "login")
