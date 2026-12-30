# SPDX-License-Identifier: GPL-3.0-or-later
"""python3 -m crosstalk ui: a small web page for the show, in the style of Subwave's admin.

Standard library only. It listens on a loopback address unless told otherwise, and always asks for a
password, as Subwave's own admin does: a reverse proxy can make a loopback page reachable from anywhere
without this process being able to tell. The station tokens stay in this process: the browser never sees them.
"""
import argparse
import base64
import datetime as dt
import hashlib
import hmac
import http.server
import ipaddress
import json
import os
import re
import secrets
import socket
import stat
import sys
import tempfile
import threading
import time
import tomllib
import urllib.parse
from pathlib import Path

from .. import air, config, episodes, outlets, http as kit_http
from . import editor, jobs as ui_jobs, setup as ui_setup

STATIC = Path(__file__).resolve().parent / "static"
DEFAULT_LISTEN = "127.0.0.1:8740"
COOKIE = "crosstalk_session"
SESSION_SECONDS = 12 * 3600
MAX_BODY = 16384
MAX_EDIT_BODY = editor.MAX_EDIT * 7 + 4096     # a save: the text, JSON-escaped at worst
MAX_NOTE = 2000
MAX_AUDIO = 64 * 1024 * 1024
MAX_SCRIPT = 200_000
EVENT_FIELDS = ("t", "step", "part", "parts", "air_date", "reason", "note", "error")
MAX_THREADS = 32
MAX_LISTED = 100           # aired episodes in the list; older ones are counted, not shown
SEEN_DAYS = 14             # Outlets: research from this many days back counts as recent
MAX_CHECK_SHOWN = 400      # facts sent with an episode's outlet check (marked ones first; counts cover all)
READ_TIMEOUT = 15
# A reverse proxy adds one of these. Seeing one on a page that has no password means the page is being
# served to someone who isn't on this machine.
PROXY_HEADERS = ("X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto", "Forwarded", "X-Real-IP")
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".woff2": "font/woff2", ".svg": "image/svg+xml",
         ".txt": "text/plain; charset=utf-8"}
SETUP_ONLY_GET = {"/api/ui/session", "/api/ui/setup", "/api/ui/setup/file"}
SETUP_ONLY_POST = {"/api/ui/setup/file", "/api/ui/setup/start"}
# Where the kit sends its logins, and which secrets it sends. While this machine holds any login, the page doesn't
# change these: a person does, in a text editor. The page could otherwise point the station's tokens at a server of
# its choosing. (Before the first token is paired there is nothing to send, so a new user sets them up here.)
BINDINGS = ("station.api", "station.allow_plain_http", "writer.url", "writer.api_key_env")
# Which files hold the logins (and the page's own password): never changed from the page, before or after pairing.
LOGIN_FILES = ("station.token_file", "station.air_token_file", "station.admin_env_file", "ui.password_file")
# Folders the page reads and writes in: never moved from the page (a Stop could land in the wrong folder).
PLACES = ("ui.episodes", "outlets.file")
URL_LOGIN = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^/@\n]*@")    # any userinfo: spaces, quotes and all
URL_KEY = re.compile(r"(?i)://[^\s\"']*[?&][\w-]*(key|token|password|passwd|secret|sig|auth)[\w-]*=")
# Keys that hold a secret when someone puts one straight into the config (the kit never reads these: logins go in
# files or the environment). Their names, not their values, give them away. The file and variable names are fine.
SECRET_KEY_NAME = re.compile(r"(?i)password|passwd|secret|api[_-]?key|token|cookie")
ALLOWED_KEY_NAMES = {"token_file", "air_token_file", "admin_env_file", "api_key_env", "password_file"}
ENV_LINE = re.compile(r"(?m)^\s*api_key_env\s*=\s*[\"']([^\"'\n]*)[\"']")
CONFIG_ERRORS = (SystemExit, OSError, ValueError, TypeError, AttributeError, RuntimeError)
SETUP_ACTIONS = ("selfcheck", "say", "aircheck", "ids", "pair")
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")


def version():
    """The checkout's git description (the kit is run from a clone), or "dev"."""
    import subprocess
    try:
        out = subprocess.run(["git", "-C", str(STATIC.parent), "describe", "--always", "--tags"],
                             capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or "dev"
    except (OSError, subprocess.SubprocessError):
        return "dev"


# ---------------------------------------------------------------- listen address and request checks

def parse_listen(text):
    """'HOST:PORT', '[v6]:PORT' or 'PORT' -> (host, port)."""
    text = text.strip()
    if text.isdigit():
        host, port = "127.0.0.1", text
    elif text.startswith("["):
        host, _, port = text[1:].partition("]:")
    else:
        host, _, port = text.rpartition(":")
    if not host or not port.isdigit() or not 0 <= int(port) <= 65535:
        raise ValueError(f"--listen {text!r}: give HOST:PORT, for example 127.0.0.1:8740 or 192.168.1.20:8740")
    return host, int(port)


def is_loopback(host):
    """Every loopback address (127.0.0.0/8, ::1, localhost) is this machine only."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def is_wildcard(host):
    return host in ("0.0.0.0", "::", "")


def is_ip_literal(host):
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def split_authority(header):
    """'host:port' -> (host, port or None), or None when it isn't a plain authority."""
    if not header or not header.isascii() or any(c in header for c in "/?#@ \t\r\n"):
        return None
    try:
        u = urllib.parse.urlsplit("//" + header)
        return (u.hostname or "").lower(), u.port
    except ValueError:
        return None


def host_ok(header, port, loopback, allowed):
    """The Host header must name this server. A browser tricked by DNS rebinding sends the attacker's name,
    so names are refused unless given with --allow-host (a proxy's or a tailnet name, any port), or are
    localhost on a loopback listener. An IP literal can only arrive from a client that connected to that
    address, so it passes with our port."""
    a = split_authority(header)
    if not a or not a[0]:
        return False
    name, hport = a
    if name in allowed:
        return True
    if (hport or 80) != port:
        return False
    if name == "localhost":
        return loopback
    return is_ip_literal(name)


def origin_ok(origin, host_header):
    """A state-changing request must come from a page this server served (same host and port)."""
    if not origin or origin == "null" or not origin.isascii():
        return False
    try:
        u = urllib.parse.urlsplit(origin)
    except ValueError:
        return False
    return (u.scheme in ("http", "https") and not u.path.strip("/")
            and u.netloc.lower() == (host_header or "").lower())


def clean_for_log(text):
    return "".join(c if c.isprintable() and c.isascii() else "?" for c in text)[:200]


# ---------------------------------------------------------------- password

def hash_password(pw, salt=None):
    salt = salt or secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${salt.hex()}${h.hex()}"


def check_password(pw, stored):
    try:
        kind, n, r, p, salt, want = stored.strip().split("$")
        if kind != "scrypt" or int(n) > 2 ** 20:
            return False
        h = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(h.hex(), want)
    except (ValueError, TypeError):
        return False


def password_file(cfg):
    """[ui] password_file in the config, else ~/.config/crosstalk/ui-password: one password per person,
    not one per episode folder."""
    given = cfg.get("ui", {}).get("password_file")
    if given:
        return config.path_of(cfg, given)
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "crosstalk"
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    return base / "ui-password"


def read_password_file(path):
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode):
        raise config.ConfigError(f"{path} is not a plain file: remove it, then run --reset-password")
    if st.st_uid != os.getuid():
        raise config.ConfigError(f"{path} belongs to someone else: remove it, then run --reset-password")
    if st.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise config.ConfigError(f"{path} is readable by others: chmod 600 it first")
    return path.read_text().strip()


def new_password(path):
    """Write a new password's hash atomically (a temp file in the same folder, then rename over the old
    path; a link at the path is replaced, never followed) and print the password once."""
    pw = secrets.token_urlsafe(12)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".ui-password-")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(hash_password(pw) + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    print(f"crosstalk ui: new password for the web page: {pw}\n"
          f"  It is shown once. Only its hash is kept, in {path}.\n"
          f"  A page that is running keeps the old one until it is restarted.", file=sys.stderr)


def ensure_password(path):
    if not os.path.lexists(path):
        new_password(path)
    return read_password_file(path)


# ---------------------------------------------------------------- the server

class State:
    def __init__(self, cfg, host, port, need_login, stored_hash, allowed_hosts, episodes_root=None, problem=None,
                 password_path=None):
        self.cfg = cfg
        self.password_path = password_path        # the page's password, chosen at start: a reload never moves it
        self.episodes_given = episodes_root       # --episodes: fixed; otherwise it follows the config
        self.episodes = episodes_root or episodes.root_of(cfg)
        self.setup_only = problem is not None    # started without a config that loads: Setup only, till one does
        self.config_problem = problem
        self.cfg_stamp = config_stamp(cfg.get("_path"))
        self.host, self.port = host, port
        self.loopback = is_loopback(host)
        self.need_login = need_login
        self.stored = stored_hash
        self.allowed = {h.lower() for h in allowed_hosts}
        self.sessions = {}            # cookie value -> {"csrf": str, "until": epoch}
        self.local_csrf = secrets.token_urlsafe(24)
        self.failures = {}            # client address -> (count, last epoch)
        self.checking = threading.BoundedSemaphore(2)   # scrypt is slow on purpose: two checks at a time
        self.lock = threading.Lock()
        self.version = version()
        # Asset links carry this tag, new at every start: a browser can never pair a fresh page with an old
        # script it kept from an earlier run.
        self.asset_tag = secrets.token_hex(6)      # opaque: says nothing about the code it serves
        self.plain_lan = not self.loopback   # no TLS here: off this machine, everything travels in the clear
        self.secrets_seen = set()
        self.routing = threading.Lock()  # a pairing and a change to where logins go never overlap
        self.jobs = ui_jobs.Jobs(cfg, scrub=self.scrub_secrets)

    def refresh(self):
        """Read the config again when its file has changed. A config that doesn't load leaves the last good one
        in use (or Setup only, if none ever loaded), with the problem shown on Setup."""
        path = self.cfg.get("_path")
        stamp = config_stamp(path)
        if not path or stamp == self.cfg_stamp:
            return
        with self.lock:
            if stamp == self.cfg_stamp:
                return
            try:            # everything worked out before anything is published
                new = config.load(path)
                eps = self.episodes_given or episodes.root_of(new)
                pw = password_file(new)
                if self.password_path and os.path.abspath(pw) != os.path.abspath(self.password_path):
                    raise config.ConfigError(f"[ui] password_file now names {pw}, not the password this page started "
                                             "with: restart crosstalk ui to use it")
            except CONFIG_ERRORS as e:
                self.config_problem, self.cfg_stamp = str(e) or type(e).__name__, stamp
                return
            self.cfg, self.episodes, self.config_problem, self.setup_only = new, eps, None, False
            self.cfg_stamp = stamp           # last: a request that sees the new stamp also sees the new config

    def secrets(self):
        """The station and writer secrets this machine holds, so a command's output never carries one to the page."""
        cfg, found = self.cfg, []
        try:
            cfg = config.load(cfg["_path"]) if cfg.get("_path") else cfg     # secrets added since start-up too
        except (SystemExit, OSError, ValueError):
            pass
        key_env = (cfg.get("writer") or {}).get("api_key_env") if isinstance(cfg.get("writer"), dict) else None
        names = ["SUBWAVE_TOKEN", "SUBWAVE_AIR_TOKEN", "SUBWAVE_ADMIN_PASS", key_env if isinstance(key_env, str) else ""]
        found += [os.environ.get(n) for n in names if n]
        for key in ("token_file", "air_token_file"):
            f = (cfg.get("station") or {}).get(key)
            if f:
                try:
                    found.append(config.read_secret_file(config.path_of(cfg, f)))
                except (SystemExit, OSError, UnicodeDecodeError, TypeError, ValueError, RuntimeError):
                    pass
        try:
            user, pw = config.admin_login(cfg)
            found += [pw, base64.b64encode(f"{user}:{pw}".encode()).decode()]
        except (SystemExit, OSError, UnicodeDecodeError, TypeError, ValueError, AttributeError, RuntimeError):
            pass
        found = [x for x in found if isinstance(x, str)]
        with self.lock:                  # only ever grows: a secret since removed from the config stays hidden
            self.secrets_seen.update(x for x in found if x and len(x) >= 6)
            return sorted(self.secrets_seen, key=len, reverse=True)

    def scrub_secrets(self, text):
        for secret in self.secrets():
            text = text.replace(secret, "[redacted]")
        return text

    def new_session(self):
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        with self.lock:
            now = time.time()
            self.sessions = {k: v for k, v in self.sessions.items() if v["until"] > now}
            self.sessions[token] = {"csrf": csrf, "until": now + SESSION_SECONDS}
        return token

    def session(self, token):
        if not token:
            return None
        with self.lock:
            s = self.sessions.get(token)
            if s and s["until"] > time.time():
                return s
            self.sessions.pop(token, None)
        return None

    def drop(self, token):
        with self.lock:
            self.sessions.pop(token, None)

    def try_reserve(self, addr):
        """Count an attempt before checking it, so parallel guesses can't all slip past. Returns the seconds
        to wait (0 = go ahead). Entries expire after an hour."""
        now = time.time()
        with self.lock:
            self.failures = {k: v for k, v in self.failures.items() if now - v[1] < 3600}
            n, last = self.failures.get(addr, (0, 0))
            wait = max(0, min(2 ** n, 60) - (now - last)) if n >= 3 else 0
            if not wait:
                self.failures[addr] = (n + 1, now)
            return wait

    def cleared(self, addr):
        with self.lock:
            self.failures.pop(addr, None)


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "crosstalk-ui"
    sys_version = ""
    timeout = READ_TIMEOUT
    st: State = None

    def log_message(self, fmt, *args):  # one short line per request: no headers, no query strings
        raw = getattr(self, "path", None) or "-"
        try:
            path = clean_for_log(urllib.parse.urlsplit(raw).path)
        except ValueError:
            path = "?"
        code = args[1] if len(args) > 1 else ""
        sys.stderr.write(f"crosstalk ui: {self.address_string()} {clean_for_log(str(getattr(self, 'command', None) or '-'))} "
                         f"{path} {clean_for_log(str(code))}\n")

    # -- helpers

    def _headers(self, code, ctype, length, extra=None, cache=False):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cache-Control", "max-age=3600" if cache else "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _send(self, code, body, ctype="application/json", extra=None, cache=False):
        if isinstance(body, bytes):
            data = body
        elif ctype == "application/json":
            data, ctype = to_json(body), "application/json; charset=utf-8"
        else:
            data = body.encode()
        self._headers(code, ctype, len(data), extra, cache)
        if self.command != "HEAD":
            self.wfile.write(data)

    def _error(self, code, message):
        self._send(code, {"error": message})

    def _cookie(self):
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE:
                return v
        return None

    def _set_cookie(self, value, max_age):
        # Secure when the page was reached over https (a TLS proxy in front): the browser's Origin says so.
        secure = "; Secure" if (self.headers.get("Origin") or "").startswith("https://") else ""
        return {"Set-Cookie": f"{COOKIE}={value}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Strict{secure}"}

    def _signed_in(self):
        if not self.st.need_login:
            return {"csrf": self.st.local_csrf}
        return self.st.session(self._cookie())

    def _body(self, limit=MAX_BODY):
        if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length") or []) > 1:
            raise ValueError("only one plain Content-Length is accepted")
        raw_len = (self.headers.get("Content-Length") or "0").strip()
        if not raw_len.isdigit() or int(raw_len) > limit:
            raise ValueError("bad length")
        n = int(raw_len)
        raw = self.rfile.read(n) if n else b""
        if len(raw) != n:
            raise ValueError("short body")
        body = json.loads(raw) if raw else {}
        if not isinstance(body, dict):
            raise ValueError("not an object")
        return body

    def _guard(self):
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or not host_ok(hosts[0], self.st.port, self.st.loopback, self.st.allowed):
            self._send(421, "This address is not one this page answers on.\n", "text/plain; charset=utf-8")
            return False
        return True

    def _plain_http(self):
        """True when this request reached us from another machine over plain http, as far as we can tell:
        the listen address isn't loopback, or a proxy forwarded it without saying it was https."""
        if (self.headers.get("X-Forwarded-Proto") or "").lower() == "https":
            return False
        if any(self.headers.get(h) for h in PROXY_HEADERS):
            return True
        a = split_authority(self.headers.get("Host") or "")
        return self.st.plain_lan or bool(a and a[0] in self.st.allowed)

    def _path(self):
        try:
            return urllib.parse.urlsplit(self.path).path
        except ValueError:
            return None

    # -- routes

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self._guard():
            return
        path = self._path()
        if path is None:
            return self._error(400, "could not read the request")
        self.st.refresh()
        if self.st.setup_only and path in ("/", "/episodes", "/outlets") and self._signed_in():
            return self._redirect("/setup")
        if self.st.setup_only and path.startswith("/api/ui/") and path not in SETUP_ONLY_GET:
            return self._error(409, "set up first: the config doesn't load yet (see Setup)")
        if path == "/setup":
            return self._page("setup.html" if self._signed_in() else "signin.html")
        if path == "/":
            return self._page("index.html" if self._signed_in() else "signin.html")
        if path == "/episodes":
            return self._page("episodes.html" if self._signed_in() else "signin.html")
        if path == "/outlets":
            return self._page("outlets.html" if self._signed_in() else "signin.html")
        if path.startswith("/static/"):
            name = path[len("/static/"):]
            if name.endswith(".html"):          # the pages are served at / only, after the sign-in check
                return self._error(404, "not found")
            return self._static(name, cache=name.endswith(".woff2"))   # pages and scripts always fresh
        if path == "/api/ui/session":
            s = self._signed_in()
            out = {"signedIn": bool(s), "needLogin": self.st.need_login, "plainLan": self._plain_http(),
                   "station": self.st.cfg.get("station", {}).get("name") or ""}
            if s:
                out.update(csrf=s["csrf"], version=self.st.version,
                           show=self.st.cfg.get("show", {}).get("name") or "", stationAdmin=self._station_admin(),
                           setup=self._setup_summary())
            return self._send(200, out)
        if path == "/api/ui/station":
            return self._station()
        if path == "/api/ui/today":
            return self._today()
        if path == "/api/ui/part":
            return self._part()
        if path == "/api/ui/episodes":
            return self._episodes()
        if path == "/api/ui/episode":
            return self._episode_tab()
        if path == "/api/ui/outlets":
            return self._outlets()
        if path == "/api/ui/jobs":
            return self._jobs()
        if path == "/api/ui/job":
            return self._job()
        if path == "/api/ui/file":
            return self._file()
        if path == "/api/ui/approval":
            return self._approval()
        if path == "/api/ui/setup":
            return self._setup()
        if path == "/api/ui/setup/file":
            return self._setup_file()
        if path == "/api/ui/take":
            return self._take()
        return self._error(404, "not found")

    def do_POST(self):
        if not self._guard():
            return
        if not origin_ok(self.headers.get("Origin"), self.headers.get("Host")):
            return self._error(403, "this request did not come from this page")
        path = self._path()
        try:
            body = self._body(MAX_EDIT_BODY if path in ("/api/ui/file", "/api/ui/setup/file") else MAX_BODY)
        except (ValueError, UnicodeDecodeError, OSError):
            return self._error(400, "could not read the request")
        if path == "/api/ui/signin":
            return self._signin(body)
        s = self._signed_in()
        if not s:
            return self._error(401, "signed out")
        sent = (self.headers.get("X-Crosstalk-Csrf") or "").encode("utf-8", "replace")
        if not hmac.compare_digest(sent, s["csrf"].encode()):
            return self._error(403, "this page is out of date: reload it")
        if path == "/api/ui/signout":
            self.st.drop(self._cookie())
            return self._send(200, {"ok": True}, extra=self._set_cookie("", 0))
        self.st.refresh()
        if self.st.setup_only and path not in SETUP_ONLY_POST:
            return self._error(409, "set up first: the config doesn't load yet (see Setup)")
        if path == "/api/ui/setup/file":
            return self._setup_save(body)
        if path == "/api/ui/setup/start":
            return self._setup_start()
        if path == "/api/ui/stop":
            return self._stop(body)
        if path == "/api/ui/note":
            return self._note(body)
        if path == "/api/ui/outlets":
            return self._outlets_change(body)
        if path == "/api/ui/action":
            return self._action(body)
        if path == "/api/ui/cancel":
            return self._cancel(body)
        if path == "/api/ui/file":
            return self._save(body)
        if path == "/api/ui/approve":
            return self._approve(body)
        return self._error(404, "not found")

    def _signin(self, body):
        if not self.st.need_login:
            return self._send(200, {"ok": True})
        addr = self.client_address[0]
        wait = self.st.try_reserve(addr)
        if wait:
            return self._error(429, f"Too many tries. Wait {int(wait) + 1} seconds.")
        with self.st.checking:
            good = check_password(str(body.get("password") or ""), self.st.stored)
        if not good:
            time.sleep(0.5)
            return self._error(401, "That password isn't right.")
        self.st.cleared(addr)
        return self._send(200, {"ok": True}, extra=self._set_cookie(self.st.new_session(), SESSION_SECONDS))

    def _station_admin(self):
        """Subwave's own admin, beside its API: http://host:port/api -> http://host:port/admin.
        Any user:password in the configured URL is dropped."""
        try:
            u = urllib.parse.urlsplit(self.st.cfg["station"]["api"])
            netloc, port = u.hostname or "", u.port
        except (ValueError, KeyError, TypeError):
            return None
        if ":" in netloc:
            netloc = f"[{netloc}]"
        if port:
            netloc += f":{port}"
        base = u.path.rstrip("/")
        base = base[:-4] if base.endswith("/api") else base
        return urllib.parse.urlunsplit((u.scheme, netloc, base + "/admin", "", ""))

    def _station(self):
        """Public reads only (no token): on air, now playing, the show on air, the station's clock."""
        if not self._signed_in():
            return self._error(401, "signed out")
        api = self.st.cfg["station"]["api"].rstrip("/")
        out = {"reachable": False, "localMs": int(time.time() * 1000)}
        try:
            health = kit_http.call_json("GET", api + "/health", timeout=8) or {}
            np = kit_http.call_json("GET", api + "/now-playing", timeout=8) or {}
        except (kit_http.HTTPFailure, ValueError, OSError):
            out["error"] = "Can't reach the controller"
            return self._send(200, out)
        out["reachable"] = True
        out["health"] = {"status": health.get("status")}
        track = np.get("nowPlaying") or {}
        ctx = np.get("context") or {}
        top, inner = np.get("activeShow") or {}, ctx.get("activeShow") or {}
        out["nowPlaying"] = {"title": track.get("title"), "artist": track.get("artist")}
        # The show's id is only in context.activeShow (the read the air runner uses); the top-level copy
        # carries the host's name.
        out["show"] = {"id": inner.get("id"), "name": inner.get("name") or top.get("name"),
                       "host": (top.get("persona") or inner.get("persona") or {}).get("name")}
        out["stationAt"] = ctx.get("at")
        out["streamOnline"] = bool(np.get("streamOnline"))
        out["listeners"] = (np.get("listeners") or {}).get("current")
        out["configuredShow"] = self.st.cfg.get("show", {}).get("show_id")
        try:
            out["override"] = bool((kit_http.call_json("GET", api + "/schedule", timeout=8) or {}).get("override"))
        except (kit_http.HTTPFailure, ValueError, OSError, AttributeError):
            out["override"] = None
        return self._send(200, out)

    def _today(self):
        """The next episode to air, read from its folder: parts, pipeline, runner, activity, notes."""
        if not self._signed_in():
            return self._error(401, "signed out")
        try:
            return self._send(200, self._read_today())
        except Exception as e:                      # one bad file must not take the page down
            return self._send(200, {"episode": None, "error": self._plain(e)})

    def _plain(self, e):
        """An error for the page: no paths above the episodes folder."""
        return self._scrub(str(e) or type(e).__name__)[:300]

    def _scrub(self, text):
        """No paths above the episodes folder, and no home folder, in anything the page shows."""
        text = text.replace(str(self.st.episodes), self.st.episodes.name)
        text = text.replace(str(Path.home()), "~")
        # Any other absolute path (the station's, a library's) shows as its last part only.
        return re.sub(r"(?<![\w.~/-])/(?:[^\s/'\"]+/)+([^\s/'\"]*)", r"…/\1", text)

    def _read_today(self):
        try:
            ac = air.air_cfg(self.st.cfg)
        except SystemExit as e:
            return {"episode": None, "error": f"The [air] part of the config needs fixing: {e}. "
                                              "Fix it, then restart `crosstalk ui`."}
        today = dt.datetime.now(ac["tz"]).date()
        out = {"today": today.isoformat(), "timezone": ac["tz"].key, "folder": self.st.episodes.name, "episode": None}
        ep = episodes.next_to_air(self.st.episodes, today)
        if not ep:
            return out
        out.update(episode=ep.name, isToday=ep.name == today.isoformat())
        try:
            st = air.episode_status(ep)
            rows = air.part_states(self.st.cfg, ep, st)
        except (SystemExit, OSError, ValueError, TypeError, AttributeError) as e:
            out["error"] = f"Can't read this episode's air folder: {self._plain(e)}"
            return out
        h = st["holder"]
        if st.get("undo_failed"):
            out["error"] = air.leftover_warning(st)
        out["airAt"] = self._air_at(ep.name, ac)
        rows = [plain_values(r) for r in rows]
        for r in rows:
            r["hasScript"] = self._inside(ep, ep / "script" / f"part{r['part']}.txt")
            audio = self._audio_of(ep, r["part"])
            r["hasAudio"] = audio is not None
            r["audioName"] = audio[0].name if audio else None
        out.update(parts=rows,
                   runner={"busy": h["what"] if h else None, "since": h["since"] if h else None, "stop": st["stop"]},
                   activity=[{k: self._scrub(v) if isinstance(v, str) else v
                              for k, v in plain_values(e, EVENT_FIELDS).items()} for e in st["events"][-30:]][::-1])
        try:
            out["pipeline"] = episodes.pipeline(ep, len(ac["times"]), rows, st)
        except OSError as e:
            out["pipeline"], out["error"] = [], f"Can't read the episode folder: {self._plain(e)}"
        try:
            out["notes"] = episodes.read_notes(ep)
        except OSError as e:
            out["notes"], out["error"] = [], f"Can't read NOTES.md: {self._plain(e)}"
        return out

    @staticmethod
    def _air_at(name, ac):
        """When the first part is planned, in epoch ms, on the episode's air date in the station's zone."""
        try:
            h, m, *sec = (int(x) for x in ac["times"][0].split(":"))
            when = dt.datetime.combine(dt.date.fromisoformat(name), dt.time(h, m, sec[0] if sec else 0), ac["tz"])
            return int(when.timestamp() * 1000)
        except (IndexError, ValueError):
            return None

    @staticmethod
    def _inside(ep, f):
        return episodes.inside(ep, f)

    @classmethod
    def _audio_of(cls, ep, n):
        """The preview recording the page can play, if one is there and not too big."""
        for name, ctype in (("final.mp3", "audio/mpeg"), ("upload.flac", "audio/flac"), ("upload.mp3", "audio/mpeg")):
            f = ep / "audio" / f"part{n}" / name
            if cls._inside(ep, f) and f.stat().st_size <= MAX_AUDIO:
                return f, ctype
        return None

    def _part(self):
        """One part's script (as text) or its recording, for the page's Script and Listen buttons. Read only."""
        if not self._signed_in():
            return self._error(401, "signed out")
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        ep = episodes.by_name(self.st.episodes, (q.get("episode") or [""])[0])
        n, kind = (q.get("part") or [""])[0], (q.get("kind") or [""])[0]
        if not ep or not re.fullmatch(r"[1-9]\d?", n) or kind not in ("script", "audio", "upload"):
            return self._error(404, "not found")
        if kind == "upload":                # the very file `air upload` would send, for Approve
            parts = air.parts_of(ep)
            if int(n) > len(parts) or not self._inside(ep, parts[int(n) - 1]):
                return self._error(404, "no recording for upload for this part")
            f = parts[int(n) - 1]
            want = (q.get("sha256") or [""])[0]
            ctype = "audio/flac" if f.suffix == ".flac" else "audio/mpeg"
            if want:                        # only the version the page shows: these bytes, checked and sent
                try:
                    data = air.read_part(f)
                except SystemExit as e:
                    return self._error(409, self._plain(e))
                if hashlib.sha256(data).hexdigest() != want:
                    return self._error(409, "this recording changed since the page showed it: look again")
                return self._send(200, data, ctype)
            return self._stream(f, ctype)
        if kind == "script":
            f = ep / "script" / f"part{n}.txt"
            if not self._inside(ep, f):
                return self._error(404, "no script for this part yet")
            try:
                fd = os.open(f, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except OSError:
                return self._error(404, "no script for this part yet")
            with os.fdopen(fd, encoding="utf-8", errors="replace") as fh:
                if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                    return self._error(404, "no script for this part yet")
                text = fh.read(MAX_SCRIPT + 1)
            return self._send(200, {"part": int(n), "text": text[:MAX_SCRIPT], "truncated": len(text) > MAX_SCRIPT})
        found = self._audio_of(ep, n)
        if not found:
            return self._error(404, "no recording for this part yet")
        return self._stream(found[0], found[1])

    def _stream(self, f, ctype, fd=None):
        """Send a file in chunks: never the whole recording in memory, and no body for HEAD. FD: one already open."""
        if fd is None:
            try:
                fd = os.open(f, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except OSError:
                return self._error(404, "no recording for this part yet")
        with os.fdopen(fd, "rb") as fh:
            st = os.fstat(fh.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_AUDIO:     # checked on what was opened
                return self._error(404, "no recording for this part yet")
            size = st.st_size
            self._headers(200, ctype, size, {"Accept-Ranges": "none", "Content-Disposition": "inline"})
            if self.command == "HEAD":
                return
            left = size
            while left > 0:
                chunk = fh.read(min(65536, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    # -- the Episodes page (read only)

    def _air_read(self, ep, ac):
        """Status and part rows for one folder, or (None, None, error)."""
        try:
            st = air.episode_status(ep)
            return st, air.part_states(self.st.cfg, ep, st), None
        except (SystemExit, OSError, ValueError, TypeError, AttributeError) as e:
            return None, None, f"Can't read this episode's air folder: {self._plain(e)}"

    @staticmethod
    def _finished(st, rows):
        """The latest run logged an end, or every part has played: the episode is behind us."""
        steps = [e.get("step") for e in (st or {}).get("events") or []]
        if "run start" in steps:
            steps = steps[len(steps) - 1 - steps[::-1].index("run start"):]
        return any(x in ("run done", "STOPPED") for x in steps) or (bool(rows) and all(r["state"] == "finished" for r in rows))

    def _episodes(self):
        """Every date folder: the next to air on top, then later ones, then aired ones, newest first."""
        if not self._signed_in():
            return self._error(401, "signed out")
        try:
            ac = air.air_cfg(self.st.cfg)
        except SystemExit as e:
            return self._send(200, {"episodes": [], "error": f"The [air] part of the config needs fixing: {e}. "
                                                              "Fix it, then restart `crosstalk ui`."})
        today = dt.datetime.now(ac["tz"]).date()
        n_parts = len(ac["times"])
        upcoming, aired = [], []
        for day, ep in episodes.dated(self.st.episodes):
            (upcoming if day >= today else aired).append((day, ep))
        aired.reverse()
        rows = []
        for day, ep in upcoming + aired[:MAX_LISTED]:
            row = {"episode": ep.name, "isToday": day == today}
            try:
                row["headline"] = episodes.headline(ep)
                st, parts, err = self._air_read(ep, ac)
                row["error"] = err
                parts = parts or []
                steps = episodes.pipeline(ep, n_parts, parts, st)
                row["steps"] = [{"key": x["key"], "label": x["label"], "done": x["done"],
                                 "partway": bool(x["count"]) and not x["done"]} for x in steps]
                on = [r["part"] for r in parts if r["state"] == "on air"]
                played = sum(1 for r in parts if r["state"] in ("finished", "heard"))   # heard: aired, run stopped
                done = day < today or (day == today and self._finished(st, parts))
                row["onAir"] = on[0] if on else None
                row["group"] = "aired" if done and not on else "upcoming"
                planned = next((x["count"] for x in steps if x["key"] == "plan"), 0)
                stage = episodes.sources_stage(ep)
                if st and st.get("undo_failed"):
                    row["status"] = air.leftover_warning(st)
                elif on:
                    row["status"] = f"on air now, part {on[0]} of {len(parts)}"
                elif done:
                    row["status"] = (f"aired, {played} of {len(parts)} parts" if played else "nothing aired")
                    if stage in ("after air", "all parts"):
                        row["status"] += " · sources page up"
                elif planned:
                    row["status"] = f"{planned} of {n_parts} plans written"
                else:
                    row["status"] = "folder made"
            except Exception as e:                  # one bad folder must not take the list down
                row.update(group="aired" if day < today else "upcoming", error=self._plain(e), steps=[],
                           status="can't read this folder")
            rows.append(row)
        nxt = next((r for r in rows if r["group"] == "upcoming"), None)
        if nxt:
            nxt["next"] = True
        up = [r for r in rows if r["group"] == "upcoming"]
        done = sorted((r for r in rows if r["group"] == "aired"), key=lambda r: r["episode"], reverse=True)
        # Today's episode can join Aired once its run is done, so the limit applies after the grouping.
        total_aired = len(done) + max(0, len(aired) - MAX_LISTED)
        done = done[:MAX_LISTED]
        return self._send(200, {"today": today.isoformat(), "timezone": ac["tz"].key, "folder": self.st.episodes.name,
                                "parts": n_parts, "episodes": up + done, "olderHidden": total_aired - len(done)})

    def _episode_tab(self):
        """One tab of one episode, read from its folder."""
        if not self._signed_in():
            return self._error(401, "signed out")
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        ep = episodes.by_name(self.st.episodes, (q.get("episode") or [""])[0])
        name = (q.get("tab") or [""])[0]
        if not ep or name not in episodes.TAB_NAMES:
            return self._error(404, "not found")
        out = {"episode": ep.name, "tab": name, "headline": None}
        try:
            out["headline"] = episodes.headline(ep)
            if name == "air":
                ac = air.air_cfg(self.st.cfg)
                st, rows, err = self._air_read(ep, ac)
                out["error"] = err or (air.leftover_warning(st) if st else None)
                if rows is not None:
                    rows = [plain_values(r) for r in rows]
                    for r in rows:
                        audio = self._audio_of(ep, r["part"])
                        r["hasScript"] = self._inside(ep, ep / "script" / f"part{r['part']}.txt")
                        r["hasAudio"] = audio is not None
                    h = st["holder"]
                    out.update(parts=rows, runner={"busy": h["what"] if h else None,
                                                   "since": h["since"] if h else None, "stop": st["stop"]},
                               activity=[{k: self._scrub(v) if isinstance(v, str) else v
                                          for k, v in plain_values(e, EVENT_FIELDS).items()}
                                         for e in st["events"][-60:]][::-1])
            else:
                out.update(episodes.tab(ep, name))
                if name in ("facts", "script"):
                    out["outlets"] = self._outlet_check(ep)
                if name == "audio":
                    for p in out["parts"]:
                        found = self._audio_of(ep, p["part"])
                        p["hasAudio"], p["audioName"] = found is not None, found[0].name if found else None
        except SystemExit as e:
            out["error"] = f"The [air] part of the config needs fixing: {e}."
        except Exception as e:                      # one bad file must not take the page down
            out["error"] = f"Can't read this tab: {self._plain(e)}"
        try:
            out["timezone"] = air.air_cfg(self.st.cfg)["tz"].key
        except SystemExit:
            out["timezone"] = None
        return self._send(200, out)

    # -- outlets: where research may look

    def _outlet_check(self, ep):
        """Each fact's sources marked against the lists, for the Facts and Script tabs."""
        try:
            lists = outlets.read(outlets.path_of(self.st.cfg))
            facts, problems = outlets.check(ep, lists)
        except outlets.OutletError as e:
            return {"error": self._plain(e), "facts": [], "total": 0, "marked": 0}
        marked = [f for f in facts if f["marks"]]
        shown = (marked + [f for f in facts if not f["marks"]])[:MAX_CHECK_SHOWN]     # marked ones always first
        return {"preferredOnly": lists["preferred_only"], "total": len(facts), "marked": len(marked),
                "incomplete": [self._plain(p) for p in problems],
                "facts": [{"id": f["id"], "fact": f["fact"][:600], "from": f["from"], "marks": f["marks"],
                           "sources": [{k: (v[:400] if isinstance(v, str) else v) for k, v in src.items()}
                                       for src in f["sources"]]} for f in shown]}

    def _outlets_out(self, lists=None):
        path = outlets.path_of(self.st.cfg)
        out = {"file": path.name, "error": None}
        try:
            out["timezone"] = air.air_cfg(self.st.cfg)["tz"].key
        except SystemExit:
            out["timezone"] = None
        try:
            lists = lists or outlets.read(path)
        except outlets.OutletError as e:
            return dict(out, error=self._plain(e), preferredOnly=False, preferred=[], banned=[], seen=[])
        out.update(preferredOnly=lists["preferred_only"], preferred=lists["preferred"], banned=lists["banned"])
        out["seenDays"], out["seenAhead"] = SEEN_DAYS, outlets.SEEN_AHEAD
        try:
            ac = air.air_cfg(self.st.cfg)
            today = dt.datetime.now(ac["tz"]).date()

            def aired(ep):
                # The air folder's files count against Seen's read budget too; once it is spent, "can't tell".
                if not episodes.charge(air_bytes(ep)):
                    return None
                _, rows, err = self._air_read(ep, ac)
                return None if err else {r["part"]: r["state"] for r in rows or []}     # None: can't tell
            out["seen"], problems = outlets.seen(self.st.episodes, lists, today, SEEN_DAYS, aired)
            out["seenIncomplete"] = [self._plain(p) for p in problems]
        except SystemExit as e:                     # the [air] settings: the lists still show
            out["seen"], out["seenError"] = [], f"The [air] part of the config needs fixing: {e}."
        except Exception as e:                      # the lists still show when research can't be read
            out["seen"], out["seenError"] = [], f"Can't read recent research: {self._plain(e)}"
        return out

    def _outlets(self):
        if not self._signed_in():
            return self._error(401, "signed out")
        return self._send(200, self._outlets_out())

    def _outlets_change(self, body):
        """prefer, ban, remove, or the preferred-only switch, through the functions `crosstalk outlets` uses."""
        op = body.get("op")
        path = outlets.path_of(self.st.cfg)
        try:
            if op == "prefer":
                lists = outlets.prefer(path, body.get("address"), body.get("name"), body.get("why"))
            elif op == "ban":
                lists = outlets.ban(path, body.get("address"), body.get("why"))
            elif op == "remove":
                lists = outlets.remove(path, body.get("address"))
            elif op == "only":
                if not isinstance(body.get("on"), bool):
                    return self._error(400, "say on or off")
                lists = outlets.only(path, body["on"])
            else:
                return self._error(400, "unknown change")
        except outlets.OutletError as e:
            return self._error(400, self._plain(e))
        except OSError as e:
            return self._error(409, f"couldn't write {path.name}: {self._plain(e)}")
        return self._send(200, dict(self._outlets_out(lists), ok=True))

    def _episode(self, body):
        return episodes.by_name(self.st.episodes, body.get("episode"))

    def _stop(self, body):
        ep = self._episode(body)
        if not ep:
            return self._error(404, "no such episode")
        d = ep / "air"
        if d.is_symlink() or (d.exists() and not d.is_dir()):
            return self._error(409, "the episode's air folder is a link or a file: not writing through it")
        try:
            d.mkdir(exist_ok=True)
            air.write_stop(d)
        except OSError as e:
            return self._error(409, f"couldn't write the STOP file: {self._plain(e)}")
        return self._send(200, {"ok": True, "message": "Stopped: nothing more will be pressed. A part already "
                                "queued still plays. Deleting air/STOP lets a run start again only if the runner "
                                "hasn't recorded a press (air/pressed.json)."})

    def _note(self, body):
        ep = self._episode(body)
        if not ep:
            return self._error(404, "no such episode")
        text = body.get("text")
        if not isinstance(text, str):
            return self._error(400, "a note needs some text")
        text = re.sub(r"[^\S\n]+\n", "\n", text.replace("\r\n", "\n").replace("\r", "\n"))
        text = "".join(c for c in text if c in "\n\t" or c.isprintable()).strip("\n").rstrip()
        if not text.strip():
            return self._error(400, "a note needs some text")
        if len(text) > MAX_NOTE:
            return self._error(400, f"a note is at most {MAX_NOTE} characters")
        try:
            tz = air.air_cfg(self.st.cfg)["tz"]
        except SystemExit:
            tz = None
        stamp = dt.datetime.now(tz).astimezone(tz).isoformat(timespec="seconds")
        try:
            episodes.append_note(ep, episodes.note_entry(stamp, text))
        except OSError as e:
            return self._error(409, f"couldn't write NOTES.md: {self._plain(e)}")
        return self._send(200, {"ok": True, "message": "Note left for the producer in NOTES.md."})

    # -- actions: each runs its CLI command (ui/jobs.py)

    def _query(self, key):
        return (urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get(key) or [""])[0]

    def _job_text(self, text):
        for secret in self.st.secrets():
            text = text.replace(secret, "[redacted]")
        return self._scrub(text)

    def _job_out(self, rec, output=False):
        out = plain_values(rec, ("name", "action", "label", "episode", "started", "ended", "code", "cancelled", "note"))
        out["command"] = self._job_text(str(rec.get("command") or ""))
        out["running"] = not rec.get("ended")
        if output:
            text, cut = self.st.jobs.output(rec["name"])
            out["output"], out["cut"] = self._job_text(text), cut
        return out

    def _jobs(self):
        if not self._signed_in():
            return self._error(401, "signed out")
        ep = self._query("episode") or None
        run = self.st.jobs.running()
        return self._send(200, {"running": self._job_out(run, output=True) if run else None,
                                "history": [self._job_out(r) for r in self.st.jobs.history(ep, 20)]})

    def _job(self):
        if not self._signed_in():
            return self._error(401, "signed out")
        rec = self.st.jobs.record(self._query("name"))
        if not rec:
            return self._error(404, "no such action")
        return self._send(200, self._job_out(rec, output=True))

    @staticmethod
    def _part_no(body):
        n = body.get("part")
        if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= editor.MAX_PART:
            raise ValueError(f"which part? 1 to {editor.MAX_PART}")
        return n

    @staticmethod
    def _real_dirs(ep, *rels):
        """Each folder an action writes in is a real folder of the episode, or not there yet: never a link."""
        for rel in rels:
            p = Path(ep)
            for part in Path(rel).parts:
                p = p / part
                if p.is_symlink() or (p.exists() and not p.is_dir()):
                    raise ValueError(f"{p.relative_to(ep)}/ is a link or a file: the page doesn't act through it")

    @staticmethod
    def _no_linked_files(ep, *rels):
        """Files a command appends to or replaces in place (the air log, the lock, the sources marker): never links."""
        for rel in rels:
            if (Path(ep) / rel).is_symlink():
                raise ValueError(f"{rel} is a link: the page doesn't act through it")

    AIR_FILES = ("air/air.log", "air/run.lock", "air/jingles.json")       # what upload, dry run and clean up touch

    @staticmethod
    def _plain_file(f, what):
        if f.is_symlink() or not f.is_file():
            raise ValueError(f"no {what} yet")
        return f

    def _command(self, body):
        """(action, label, args, episode name, pass --config) for a request, checked."""
        action = body.get("action")
        if action == "new":
            day = body.get("date")
            if not isinstance(day, str) or not episodes.DATE.fullmatch(day):
                raise ValueError("the air date is YYYY-MM-DD")
            try:
                dt.date.fromisoformat(day)
            except ValueError:
                raise ValueError(f"{day} is not a date")
            if os.path.lexists(self.st.episodes / day):
                raise ValueError(f"episode {day} already exists")
            args = ["new", day, "--root", self.st.episodes]
            if body.get("fromExample") is True:
                args.append("--from-example")
            return action, f"New episode {day}", args, day, False
        if action in SETUP_ACTIONS:
            return self._setup_command(action, body)
        ep = self._episode(body)
        if not ep:
            raise LookupError("no such episode")
        if action == "write":
            n = self._part_no(body)
            self._real_dirs(ep, "plans", "writing")
            plan = self._plain_file(ep / "plans" / f"part{n}.json", f"plan for part {n} (plans/part{n}.json)")
            text, _ = editor.read(ep, f"plans/part{n}.json")
            try:
                editor.check_plan(text, n)      # the writer names its files after the plan's "part"
            except ValueError as e:
                raise ValueError(f"plans/part{n}.json: {e}")
            args = ["write", plan, ep / "writing"]
            seed, temp = body.get("seed"), body.get("temperature")

            def taken(x):        # a draft, or the request or response of one (a cancelled draft leaves those)
                return any(os.path.lexists(ep / "writing" / f"{pre}part{n}-s{x}{suf}") for pre, suf in
                           (("", ".txt"), ("request-", ".json"), ("response-", ".json")))
            if seed is not None:
                if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2 ** 31:
                    raise ValueError("a seed is a whole number from 0")
                if taken(seed):
                    raise ValueError(f"part {n} already has a draft with seed {seed}: pick another, or leave it empty")
            else:
                seed = next(x for x in iter(lambda: secrets.randbelow(2 ** 31), None) if not taken(x))
            args += ["--seed", seed]
            if temp is not None:
                if isinstance(temp, bool) or not isinstance(temp, (int, float)) or not 0 <= temp <= 2:
                    raise ValueError("temperature is a number from 0 to 2")
                args += ["--temperature", temp]
            return action, f"Write part {n}", args, ep.name, True
        if action == "record":
            n = self._part_no(body)
            self._real_dirs(ep, "script", f"audio/part{n}/takes")
            script = self._plain_file(ep / "script" / f"part{n}.txt", f"script for part {n} (script/part{n}.txt)")
            return action, f"Record part {n}", ["render", script, ep / "audio" / f"part{n}"], ep.name, True
        if action == "sources":
            self._real_dirs(ep, "script", "plans", "audio", "site", "air")
            self._no_linked_files(ep, "air/sources.json", "air/air.log", "air/pressed.json")
            args = ["sources", ep, ep / "site"]
            title = body.get("title")
            if title:
                if not isinstance(title, str) or len(title) > 200 or not title.isprintable():
                    raise ValueError("a title is one line, at most 200 characters")
                args += ["--title", title]
            if body.get("noAudio") is True:
                args.append("--no-audio")
            return action, "Make the sources page", args, ep.name, True
        simple = {"check": ("Check the station", ["air", "check", "--report", self._report("aircheck")]),
                  "upload": ("Upload", ["air", "upload", ep]),
                  "dryrun": ("Dry run", ["air", "run", ep, "--dry-run"]),
                  "cleanup": ("Clean up", ["air", "cleanup", ep])}
        if action in simple:
            if action != "check":
                self._real_dirs(ep, "air", *(["audio"] if action in ("upload", "dryrun") else []))
                self._no_linked_files(ep, *self.AIR_FILES)
            label, args = simple[action]
            return action, label, args, ep.name, True
        raise ValueError("no such action")

    def _report(self, which):
        self.st.jobs._folder()            # OSError (a linked ui-jobs/): refused as a conflict, like the run itself
        return ui_setup.report_path(self._root(), which)

    def _setup_command(self, action, body):
        """Setup's actions: the kit's check (and a test line), air check, the station's ids, pairing a token."""
        report = self._report
        if action == "selfcheck":
            return action, "Check", ["check", "--report", report("check")], "", True
        if action == "say":
            line = ui_setup.check_line(body.get("line"))
            # --say=LINE, so a line that starts with a dash is still the line and never an option
            return action, "Record a test line", ["check", f"--say={line}", "--report", report("check")], "", True
        if action == "aircheck":
            return action, "Air check", ["air", "check", "--report", report("aircheck")], "", True
        if action == "ids":
            return action, "List show and persona ids", ["air", "ids"], "", True
        kind, code = body.get("kind"), body.get("code")
        if kind not in ("prep", "air"):
            raise ValueError("pair which token: prep or air?")
        if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
            raise ValueError("a pairing code is six digits")
        if self.st.config_problem:
            raise ValueError(f"not pairing while the config on disk doesn't load as the page runs it: "
                             f"{self.st.config_problem}")
        if body.get("pairKey") != ui_setup.pair_key(self.st.cfg):
            raise ValueError("the station address changed since this Pair was opened: reload Setup and pair again")
        row = ui_setup.login(self.st.cfg, kind, self.st.episodes)
        if not row["canPair"]:
            raise ValueError(f"nothing to pair: {row['state']}")
        dest = os.path.realpath(config.path_of(self.st.cfg, row["file"]))
        # the command checks it writes exactly here: a config changed meanwhile can't send the token elsewhere
        return action, f"Pair the {kind} token", ["pair", kind], "", True, code, \
            {"CROSSTALK_PAIR_DEST": dest, "CROSSTALK_PAIR_API": str(self.st.cfg["station"].get("api", ""))}

    def _action(self, body):
        if body.get("action") == "pair":
            with self.st.routing:       # held until the pairing is the page's current job
                return self._action_locked(body)
        return self._action_locked(body)

    def _action_locked(self, body):
        try:
            action, label, args, ep, with_config, *code = self._command(body)
        except LookupError as e:
            return self._error(404, str(e))
        except ValueError as e:
            return self._error(400, self._plain(e))
        except OSError as e:
            return self._error(409, f"couldn't start it: {self._plain(e)}")
        try:
            env = code[1] if len(code) > 1 else None
            rec = self.st.jobs.start(action, label, args, ep, with_config, stdin_text=code[0] if code else None,
                                     env=env)
        except ui_jobs.Busy as e:
            return self._error(409, str(e))
        except OSError as e:
            cur = self.st.jobs.current
            if cur and cur.get("action") in ui_jobs.NO_KILL and cur.get("pid") and cur.get("label") == label:
                what = ("it is taking back anything it sent" if action == "upload"
                        else "it stops between deletions; run Clean up again after")
                if not cur.get("ended") and cur.get("cancelled"):
                    return self._error(409, f"it started but couldn't be recorded ({self._plain(e)}), so it was "
                                            f"cancelled at once: {what}. Watch the strip.")
                return self._error(409, f"it started but couldn't be recorded ({self._plain(e)}), and it has already "
                                        "ended: see its output under Earlier, and check the Air tab before going on.")
            return self._error(409, f"couldn't start it: {self._plain(e)}")
        return self._send(200, {"ok": True, "job": self._job_out(rec, output=True)})

    def _cancel(self, body):
        name = body.get("name")
        rec = self.st.jobs.record(name) if isinstance(name, str) else None
        again = bool(rec and rec.get("cancelled"))
        force = body.get("force") is True
        if not isinstance(name, str) or not self.st.jobs.cancel(name, force):
            if again and not rec.get("ended"):
                if rec.get("action") == "upload":
                    return self._error(409, "already cancelling: it is taking back what it sent to the station")
                if rec.get("action") == "cleanup":
                    return self._error(409, "already cancelling: it stops between deletions; run Clean up again after")
                return self._error(409, "already cancelling: reload to see it, then Stop it if it hasn't ended")
            return self._error(409, "that action isn't running")
        return self._send(200, {"ok": True, "message": "Stopped it." if again else
                                "Cancelling: the command gets a Ctrl-C and tidies up."})

    # -- the editor (ui/editor.py)

    def _file(self):
        if not self._signed_in():
            return self._error(401, "signed out")
        ep = episodes.by_name(self.st.episodes, self._query("episode"))
        if not ep:
            return self._error(404, "no such episode")
        rel = self._query("file")
        try:
            text, version = editor.read(ep, rel)
        except ValueError as e:
            return self._error(409, self._plain(e))
        if text is None and rel.startswith("plans/"):
            n = editor.check_name(rel)
            text = editor.plan_template(n, self.st.cfg.get("show", {}).get("default_panel") or [])
        return self._send(200, {"episode": ep.name, "file": rel, "text": text or "", "version": version,
                                "exists": version is not None, "maxBytes": editor.MAX_EDIT})

    def _save(self, body):
        ep = self._episode(body)
        if not ep:
            return self._error(404, "no such episode")
        version = body.get("version")
        if version is not None and not isinstance(version, str):
            return self._error(400, "bad version")
        try:
            new = editor.save(ep, body.get("file"), body.get("text"), version)
        except editor.Conflict as e:
            return self._error(409, str(e))
        except ValueError as e:
            return self._error(400, self._plain(e))
        except OSError as e:
            return self._error(409, f"couldn't save: {self._plain(e)}")
        return self._send(200, {"ok": True, "version": new, "message": f"Saved {body.get('file')}."})

    # -- Human in the loop

    def _approval_rows(self, ep):
        rows = air.recordings(ep)
        shown = []
        for r in rows:
            row = dict(r)
            try:
                row["seconds"] = round(air.seconds_of(Path(ep).resolve() / r["source"]), 1)
            except SystemExit:
                row["seconds"] = None
            rep = episodes.read_text(ep, f"audio/part{r['part']}/report.json")
            row["flags"] = None
            if rep and not rep[1]:
                try:
                    n = (json.loads(rep[0]).get("summary") or {}).get("flags")
                    row["flags"] = n if isinstance(n, int) and not isinstance(n, bool) else None
                except (ValueError, AttributeError):
                    pass
            shown.append(row)
        return rows, shown

    def _approval(self):
        if not self._signed_in():
            return self._error(401, "signed out")
        ep = episodes.by_name(self.st.episodes, self._query("episode"))
        if not ep:
            return self._error(404, "no such episode")
        try:
            fresh = config.load(self.st.cfg["_path"]) if self.st.cfg.get("_path") else self.st.cfg
            gate = air.gate_on(fresh)       # as the upload command will read it, not as it was at start-up
            rows, shown = self._approval_rows(ep)
            a = air.approval(Path(ep).resolve() / "air")
            problem = air.approval_problem(ep, rows)
        except (SystemExit, OSError, ValueError) as e:
            return self._send(200, {"gate": None, "error": self._plain(e)})
        return self._send(200, {"gate": gate, "parts": shown, "problem": problem,
                                "approved": plain_values(a, ("at", "by")) if a else None})

    def _approve(self, body):
        ep = self._episode(body)
        if not ep:
            return self._error(404, "no such episode")
        seen = body.get("parts")
        if not isinstance(seen, list) or not all(isinstance(r, dict) for r in seen):
            return self._error(400, "approve what? the page sends the parts it showed")
        seen = [{"part": r.get("part"), "source": r.get("source"), "sha256": r.get("sha256")} for r in seen]
        try:
            at = air.approve(ep, seen, "the web page")
        except (SystemExit, OSError) as e:
            return self._error(409, self._plain(e))
        return self._send(200, {"ok": True, "message": f"Approved {len(seen)} recording(s) for upload."})

    # -- Setup (ui/setup.py)

    def _root(self):
        return Path(self.st.cfg["_root"])

    def _redirect(self, where):
        self._headers(303, "text/plain; charset=utf-8", 0, {"Location": where})

    def _setup_summary(self):
        try:
            return ui_setup.summary(self.st.cfg, self._root(), self.st.jobs, self.st.config_problem, self.st.setup_only,
                                    self.st.episodes)
        except CONFIG_ERRORS + (KeyError,):       # every page needs the session: a count is never worth losing it
            return None

    def _setup(self):
        if not self._signed_in():
            return self._error(401, "signed out")
        try:
            g = ui_setup.gather(self.st.cfg, self._root(), self.st.jobs, self.st.config_problem, self.st.setup_only,
                                self.st.episodes)
        except CONFIG_ERRORS as e:
            return self._error(409, f"can't read the setup: {self._plain(e)}")
        g["stationAdmin"] = None if self.st.setup_only else self._station_admin()
        g["stationName"] = (self.st.cfg.get("station") or {}).get("name") or ""
        known = self.st.secrets()          # read once for the whole answer

        def scrub(text):
            for secret in known:
                text = text.replace(secret, "[redacted]")
            return text
        return self._send(200, _scrub_values(g, scrub))

    def _setup_target(self, which):
        """(folder, file inside it, label, check) for a file Setup edits: the config, a character note, the house
        rules. Notes and rules are edited here only when they sit inside the config's folder."""
        cfg = self.st.cfg
        if which == "config":
            p = Path(cfg["_path"])
            return p.parent, p.name, p.name, ui_setup.check_toml
        if which == "rules":
            rel, label = (cfg.get("show") or {}).get("house_rules_file"), "house rules"
        elif isinstance(which, str) and which.startswith("note:"):
            host = (cfg.get("cast") or {}).get(which[5:])
            if not isinstance(host, dict):
                raise LookupError("no such host")
            rel, label = host.get("soul_file"), f"character note {which[5:]}"
        else:
            raise LookupError("not a file Setup edits")
        inside = ui_setup.inside(cfg, rel, [self.st.password_path])
        if not inside:
            raise ValueError(f"the {label} isn't set, or isn't inside the config's folder: edit it in a text editor")
        return self._root(), inside, label, None

    def _no_logins_in(self, text):
        """The page never shows or takes a config with a login in it: a user:password in a URL, or a secret. Checked
        on the text and, when it parses, on every value as TOML decodes it (escapes can't hide one)."""
        secrets_known = self.st.secrets()
        values = []
        try:
            values = list(_strings(tomllib.loads(text)))
        except tomllib.TOMLDecodeError:
            pass
        joined = re.sub(r"\\[ \t]*\r?\n\s*", "", text)      # a line-ending backslash joins lines in TOML
        unescaped = re.sub(r"\\(?:u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8})|([btnfre\"\\\\]))",
                           _unescape, joined)          # TOML's escapes, even in a config that doesn't parse
        values.append(unescaped)

        def has_login(s):
            if URL_LOGIN.search(s) or URL_KEY.search(s) or any(x in s for x in secrets_known):
                return True
            if "://" in s:
                try:
                    u = urllib.parse.urlsplit(s.strip())
                    return u.username is not None or u.password is not None
                except ValueError:
                    return True
            return False
        pasted = any(v and not config.ENV_NAME.fullmatch(v) for v in ENV_LINE.findall(unescaped))  # a key, not a name
        try:
            parsed = tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            parsed = {}
        env = ui_setup.value_of(parsed, "writer.api_key_env")
        pasted = pasted or (isinstance(env, str) and env and not config.ENV_NAME.fullmatch(env))
        pasted = pasted or _secret_named(parsed)
        for k in ("token_file", "air_token_file"):     # a token pasted where its file's name goes
            v = ui_setup.value_of(parsed, f"station.{k}")
            if isinstance(v, str) and len(v) >= 16 and "/" not in v and "." not in v:
                pasted = True
        if pasted or has_login(text) or any(has_login(v) for v in values):
            raise ValueError("this config has a login in it (a user:password in a URL, or a token): the page won't "
                             "show or save it. Move the login to its own file and edit the config in a text editor")

    def _config_check(self, text):
        """A save of the config: TOML, no login in it; once a config has loaded, the login files never move, where
        logins go doesn't change while a login exists or a pairing runs, the working folders stay, and a new note
        path passes the note rule."""
        ui_setup.check_toml(text)
        self._no_logins_in(text)
        if self.st.setup_only:
            return
        new = tomllib.loads(text)
        old = self.st.cfg
        for key in LOGIN_FILES:
            if ui_setup.value_of(new, key) != ui_setup.value_of(old, key):
                raise ValueError(f"{key} names a file that holds a login: the page doesn't change it. Edit it in a "
                                 "text editor; the page picks it up")
        cur = self.st.jobs.current
        pairing = bool(cur and not cur.get("ended") and cur.get("action") == "pair")
        locked = pairing or ui_setup.logins_exist(old) or \
            ui_setup.logins_exist(dict(new, _root=old["_root"], _path=old["_path"]))
        for key in BINDINGS if locked else ():
            if ui_setup.value_of(new, key) != ui_setup.value_of(old, key):
                raise ValueError(f"{key} says where the kit sends its logins, or which, and this machine holds a "
                                 "login: the page doesn't change it. Edit it in a text editor; the page picks it up")
        for key in PLACES:
            if ui_setup.value_of(new, key) != ui_setup.value_of(old, key):
                raise ValueError(f"{key} is a folder the page works in: the page doesn't move it. Edit it in a text "
                                 "editor and restart the page")
        # the writer reads these and sends them to the model: a changed one must be a note the page could edit
        probe = dict(new, _root=old["_root"], _path=old["_path"])
        tbl = ui_setup.table
        named = [(tbl(new, "show").get("house_rules_file"), tbl(old, "show").get("house_rules_file"),
                  "show.house_rules_file")]
        for tag, host in tbl(new, "cast").items():
            was = tbl(tbl(old, "cast"), tag).get("soul_file")
            named.append((host.get("soul_file") if isinstance(host, dict) else None, was, f"cast.{tag}.soul_file"))
        for now, was, key in named:
            if now != was and now is not None and not ui_setup.inside(probe, now, [self.st.password_path]):
                raise ValueError(f"{key}: a note is a .md or .txt file inside the config's folder, and never a login "
                                 "file. Name another, or edit it in a text editor")

    def _setup_file(self):
        if not self._signed_in():
            return self._error(401, "signed out")
        which = self._query("file")
        try:
            root, rel, label, _ = self._setup_target(which)
            text, version = editor.read_in(root, rel)
            if which == "config" and text:
                self._no_logins_in(text)
        except LookupError as e:
            return self._error(404, str(e))
        except ValueError as e:
            return self._error(409, self._plain(e))
        return self._send(200, {"file": which, "name": rel, "label": label, "text": text or "", "version": version,
                                "exists": version is not None, "maxBytes": editor.MAX_EDIT})

    def _setup_save(self, body):
        which = body.get("file")
        version = body.get("version")
        if version is not None and not isinstance(version, str):
            return self._error(400, "bad version")
        try:
            root, rel, label, check = self._setup_target(which)
            if body.get("name") != rel:
                raise editor.Conflict(f"the {label} now points at {rel}, not the file you opened: copy your text, "
                                      "reload, and look again")
            if which == "config":
                with self.st.routing:   # never while a pairing is starting
                    new = editor.save_in(root, rel, body.get("text"), version, self._config_check)
            else:
                new = editor.save_in(root, rel, body.get("text"), version, check)
        except LookupError as e:
            return self._error(404, str(e))
        except editor.Conflict as e:
            return self._error(409, str(e))
        except ValueError as e:
            return self._error(400, self._plain(e))
        except OSError as e:
            return self._error(409, f"couldn't save: {self._plain(e)}")
        problem = None
        if which == "config":
            problem = ui_setup.load_problem(self.st.cfg["_path"])
            self.st.refresh()
            problem = problem or self.st.config_problem      # it loads, but the page can't take it (a new password file)
        msg = f"Saved {rel}." if not problem else f"Saved {rel}, but the kit can't load it: {problem}"
        return self._send(200, {"ok": True, "version": new, "message": self._plain(msg), "problem": problem})

    def _setup_start(self):
        if not self.st.setup_only:
            return self._error(409, "the config has loaded: edit it instead")
        p = Path(self.st.cfg["_path"])
        if os.path.lexists(p):
            return self._error(409, f"{p.name} exists already: edit it instead")
        if not p.parent.is_dir():
            return self._error(409, f"the folder for {p.name} doesn't exist")
        try:
            text = ui_setup.EXAMPLE.read_text(encoding="utf-8")
            editor.save_in(p.parent, p.name, text, None, ui_setup.check_toml, create_dirs=False)
        except editor.Conflict:
            return self._error(409, f"{p.name} exists already: edit it instead")
        except (OSError, ValueError) as e:
            return self._error(409, f"couldn't copy the example: {self._plain(e)}")
        self.st.refresh()
        return self._send(200, {"ok": True, "message": f"Copied the example to {p.name}: now make it yours."})

    def _take(self):
        if not self._signed_in():
            return self._error(401, "signed out")
        tag = self._query("tag")
        if tag not in (self.st.cfg.get("cast") or {}):
            return self._error(404, "no such host")
        check, _, _ = ui_setup.read_report(self.st.cfg, self._root(), "check", self.st.jobs)
        fd = ui_setup.current_take(self._root(), tag, check)
        if fd is None:
            return self._error(404, "no test line for this host yet: Record a test line first")
        return self._stream(None, "audio/wav", fd)

    def _page(self, name):
        html = (STATIC / name).read_bytes().replace(b"?v=dev", f"?v={self.st.asset_tag}".encode())
        return self._send(200, html, TYPES[".html"])

    def _static(self, name, cache=False):
        p = (STATIC / name).resolve()
        if STATIC not in p.parents or not p.is_file() or p.suffix not in TYPES:
            return self._error(404, "not found")
        return self._send(200, p.read_bytes(), TYPES[p.suffix], cache=cache)


def to_json(body):
    """JSON a browser accepts. Infinity and NaN aren't JSON (a file can hold 1e400), so they become null, by a
    round trip through the json module rather than a walk of our own. An answer that can't be sent at all
    becomes an error the page can show."""
    try:
        return json.dumps(body, allow_nan=False).encode()
    except ValueError:
        pass
    except RecursionError:
        return json.dumps({"error": "this answer is nested too deeply to send"}).encode()
    try:
        return json.dumps(json.loads(json.dumps(body), parse_constant=lambda _: None), allow_nan=False).encode()
    except (ValueError, RecursionError):
        return json.dumps({"error": "this answer can't be sent as JSON"}).encode()


def air_bytes(ep):
    """The size of what episode_status reads in EP/air, from the folder listing (nothing opened)."""
    total = 0
    d = Path(ep) / "air"
    if d.is_symlink() or not d.is_dir():
        return 0
    for name in ("jingles.json", "pressed.json", "run.lock", "air.log"):
        try:
            total += os.lstat(d / name).st_size
        except OSError:
            pass
    return total


def plain_values(d, keys=None):
    """Only text, numbers, true/false and null from a record read off disk: nothing nested reaches the page."""
    return {k: v for k, v in d.items() if (keys is None or k in keys)
            and (v is None or isinstance(v, (str, int, float, bool)))}


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, host, port, handler):
        self.address_family = socket.AF_INET6 if ":" in host else socket.AF_INET
        self._slots = threading.BoundedSemaphore(MAX_THREADS)
        super().__init__((host, port), handler)

    def process_request(self, request, client_address):
        if not self._slots.acquire(timeout=5):     # too busy: drop the connection rather than pile up threads
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


TOML_ESCAPES = {"b": "\b", "t": "\t", "n": "\n", "f": "\f", "r": "\r", "e": "\x1b", '"': '"', "\\": "\\"}


def _unescape(m):
    return _char(m.group(1) or m.group(2)) if (m.group(1) or m.group(2)) else TOML_ESCAPES[m.group(3)]


def _secret_named(v):
    """True when any key in the parsed config is named like a secret and holds something."""
    if isinstance(v, dict):
        for k, x in v.items():
            if isinstance(k, str) and k not in ALLOWED_KEY_NAMES and SECRET_KEY_NAME.search(k) and x not in ("", None, False):
                return True
            if _secret_named(x):
                return True
    elif isinstance(v, list):
        return any(_secret_named(x) for x in v)
    return False


def _scrub_values(v, scrub):
    """SCRUB applied to every string value; keys (the page's own field names) are left alone."""
    if isinstance(v, str):
        return scrub(v)
    if isinstance(v, dict):
        return {k: _scrub_values(x, scrub) for k, x in v.items()}
    if isinstance(v, list):
        return [_scrub_values(x, scrub) for x in v]
    return v


def _char(hexdigits):
    try:
        return chr(int(hexdigits, 16))
    except (ValueError, OverflowError):
        return ""


def _strings(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for k, x in v.items():
            yield str(k)
            yield from _strings(x)
    elif isinstance(v, list):
        for x in v:
            yield from _strings(x)


def config_stamp(path):
    try:
        s = os.stat(path)
    except (OSError, TypeError):
        return None
    return s.st_mtime_ns, s.st_size, s.st_ino


def make_server(cfg, host, port, allowed_hosts=(), episodes_root=None, problem=None):
    pw = password_file(cfg)
    stored = ensure_password(pw)
    st = State(cfg, host, port, True, stored, allowed_hosts, episodes_root, problem, pw)
    handler = type("BoundHandler", (Handler,), {"st": st})
    srv = Server(host, port, handler)
    st.port = srv.server_address[1]          # the real port, when 0 asked for any free one
    return srv, st


def main(argv=None):
    ap = argparse.ArgumentParser(prog="crosstalk ui", description="Serve the show's web page.")
    ap.add_argument("--listen", default=DEFAULT_LISTEN,
                    help=f"HOST:PORT (default {DEFAULT_LISTEN}); 0.0.0.0:PORT for every address of this machine")
    ap.add_argument("--allow-host", action="append", default=[], metavar="NAME",
                    help="a host name the page may be reached by (a tailnet name, a proxy's name); repeatable")
    ap.add_argument("--reset-password", action="store_true", help="make and print a new password, then exit")
    ap.add_argument("--episodes", metavar="DIR",
                    help="the folder of date folders (default: [ui] episodes in the config, else episodes/ beside it)")
    ap.add_argument("--config")
    a = ap.parse_args(argv)
    path = Path(a.config or os.environ.get("CROSSTALK_CONFIG") or config.DEFAULT_PATH).resolve()
    problem = None
    try:
        cfg = config.load(path)
        episodes.root_of(cfg)
    except CONFIG_ERRORS as e:
        # Start anyway, with Setup only: it can make the config from the example, or show what's wrong with it.
        cfg, problem = {"_root": path.parent, "_path": path}, str(e) or "the config doesn't load"
    if a.reset_password:
        new_password(password_file(cfg))
        return 0
    host, port = parse_listen(a.listen)
    given = Path(a.episodes).expanduser().resolve() if a.episodes else None
    srv, st = make_server(cfg, host, port, a.allow_host, given, problem)
    if problem:
        print(f"crosstalk ui: {problem}\n  Starting with Setup only, until the config loads.", file=sys.stderr)
    if is_wildcard(host):
        print(f"crosstalk ui: listening on every address of this machine, port {st.port}: open "
              f"http://<this machine's address>:{st.port}/", file=sys.stderr)
    else:
        shown = f"[{host}]" if ":" in host else host
        print(f"crosstalk ui: open http://{shown}:{st.port}/", file=sys.stderr)
    if st.plain_lan:
        print("crosstalk ui: this address is reachable from other machines over plain http: the password and the\n"
              "  page cross the network unencrypted. On a shared network, put the page behind a tailnet or a\n"
              "  reverse proxy with TLS.", file=sys.stderr)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0
