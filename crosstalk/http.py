# SPDX-License-Identifier: GPL-3.0-or-later
"""HTTP for the kit: never follows redirects (a redirect could carry a login to another host), and never puts
a credential or a raw response body into an error message."""
import json
import re
import urllib.error
import urllib.request

_SECRETS = set()


def register_secret(s):
    if s:
        _SECRETS.add(s)


def redact(text):
    text = str(text)
    for s in _SECRETS:
        text = text.replace(s, "***")
    return re.sub(r"(?i)(authorization|bearer|basic|token|password|pass)([\"'=:\s]+)[^\s\"',}]+", r"\1\2***", text)


class HTTPFailure(RuntimeError):
    def __init__(self, method, url, code, reason="", message=""):
        self.code, self.reason = code, reason
        path = url.split("://", 1)[-1].split("/", 1)[-1].split("?", 1)[0]     # never the query: a key can ride there
        super().__init__(redact(f"{method} /{path}: HTTP {code}" + (f" {reason}" if reason else "")
                                + (f": {message[:160]}" if message else "")))


def check_scheme(url):
    """http and https only: a URL opener would also read file: and ftp: URLs."""
    import urllib.parse
    u = urllib.parse.urlsplit(str(url))
    register_secret(u.password)                    # a login in the URL never reaches a message or a log
    for k, v in urllib.parse.parse_qsl(u.query):
        if re.search(r"(?i)key|token|password|passwd|secret|sig|auth", k):
            register_secret(v)
    if u.scheme.lower() not in ("http", "https"):
        raise HTTPFailure("GET", str(url), 0, "refused", "only http:// and https:// addresses are called")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPFailure(req.get_method(), req.full_url, code, "redirect refused",
                          "the server answered with a redirect; point the config at the final address")


_opener = urllib.request.build_opener(_NoRedirect)


def call(method, url, data=None, headers=None, timeout=120):
    """Returns (bytes, content type). Raises HTTPFailure with only the server's short error fields."""
    check_scheme(url)
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with _opener.open(req, timeout=timeout) as r:
            return r.read(), r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        reason = message = ""
        try:
            body = json.loads(e.read()[:4096])
            if isinstance(body, dict):
                reason = str(body.get("reason") or "")
                message = str(body.get("error") or body.get("message") or "")
        except Exception:
            pass
        raise HTTPFailure(method, url, e.code, reason, message) from None
    except urllib.error.URLError as e:
        raise HTTPFailure(method, url, 0, "unreachable", redact(e.reason)) from None


def call_json(method, url, body=None, headers=None, timeout=120):
    headers = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    payload, _ = call(method, url, data, headers, timeout)
    return json.loads(payload) if payload else None
