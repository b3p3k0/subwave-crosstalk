# SPDX-License-Identifier: GPL-3.0-or-later
"""The web page's guard rails: which addresses it answers on, the password, sessions and request checks."""
import http.client
import json
import re
import socket
import threading
import time

import pytest

from crosstalk import config
from crosstalk.ui import server as ui


def cfg_for(tmp_path):
    return {"_root": tmp_path, "ui": {"password_file": str(tmp_path / "ui-password")},
            "station": {"api": "http://127.0.0.1:9/api", "name": "Test FM"},
            "show": {"name": "Crosstalk", "anchor": "A", "show_id": "s_xt"}, "cast": {"A": {}}}


# ---------------------------------------------------------------- pure checks

@pytest.mark.parametrize("text,want", [
    ("8740", ("127.0.0.1", 8740)),
    ("192.168.1.20:8740", ("192.168.1.20", 8740)),
    ("[::1]:9000", ("::1", 9000)),
    ("0.0.0.0:8740", ("0.0.0.0", 8740)),
])
def test_parse_listen(text, want):
    assert ui.parse_listen(text) == want


@pytest.mark.parametrize("text", ["nonsense", "127.0.0.1:70000", "127.0.0.1:", ":8740"])
def test_parse_listen_rejects_junk(text):
    with pytest.raises(ValueError):
        ui.parse_listen(text)


@pytest.mark.parametrize("header,loopback,allowed,ok", [
    ("127.0.0.1:8740", True, set(), True),
    ("localhost:8740", True, set(), True),
    ("localhost:8740", False, set(), False),        # localhost only means us when we listen on loopback
    ("192.168.1.20:8740", False, set(), True),
    ("[::1]:8740", True, set(), True),
    ("evil.example:8740", True, set(), False),      # DNS rebinding: a name that isn't ours
    ("studio.lan:8740", False, {"studio.lan"}, True),
    ("studio.lan", False, {"studio.lan"}, True),    # behind an https proxy: no port in the Host
    ("127.0.0.1:9999", True, set(), False),         # wrong port
    ("127.0.0.1", True, set(), False),              # no port means 80
    ("", True, set(), False),
    ("127.0.0.1:8740/x", True, set(), False),
    ("user@127.0.0.1:8740", True, set(), False),
    ("127.0.0.1:87a0", True, set(), False),
    ("ünïcode:8740", True, set(), False),
])
def test_host_ok(header, loopback, allowed, ok):
    assert ui.host_ok(header, 8740, loopback, allowed) is ok


def test_origin_ok():
    assert ui.origin_ok("http://127.0.0.1:8740", "127.0.0.1:8740")
    assert ui.origin_ok("https://studio.lan", "studio.lan")
    assert not ui.origin_ok("http://evil.example", "127.0.0.1:8740")
    assert not ui.origin_ok("http://127.0.0.1:8740/path", "127.0.0.1:8740")
    assert not ui.origin_ok("null", "127.0.0.1:8740")
    assert not ui.origin_ok(None, "127.0.0.1:8740")
    assert not ui.origin_ok("http://ünïcode", "ünïcode")


def test_password_hash_round_trip():
    stored = ui.hash_password("correct horse")
    assert ui.check_password("correct horse", stored)
    assert not ui.check_password("wrong", stored)
    assert not ui.check_password("x", "garbage")
    assert not ui.check_password("x", "scrypt$99999999$8$1$00$00")   # refuse absurd cost settings


def test_ensure_password_makes_a_private_file(tmp_path, capsys):
    p = tmp_path / "pw"
    stored = ui.ensure_password(p)
    pw = capsys.readouterr().err.split("web page: ")[1].split()[0]
    assert ui.check_password(pw, stored)
    assert p.stat().st_mode & 0o077 == 0
    assert pw not in p.read_text()
    assert ui.ensure_password(p) == stored          # kept on the next start
    p.chmod(0o644)
    with pytest.raises(config.ConfigError):
        ui.ensure_password(p)


def test_password_file_that_is_a_link_is_refused_and_reset_replaces_it(tmp_path, capsys):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me\n")
    link = tmp_path / "pw"
    link.symlink_to(victim)
    with pytest.raises(config.ConfigError):
        ui.ensure_password(link)
    ui.new_password(link)                           # replaces the link, never writes through it
    assert victim.read_text() == "keep me\n"
    assert not link.is_symlink() and link.read_text().startswith("scrypt$")


def test_password_file_defaults_to_the_user_config_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    cfg = cfg_for(tmp_path)
    del cfg["ui"]
    assert ui.password_file(cfg) == tmp_path / "xdg" / "crosstalk" / "ui-password"


def test_reset_password_works_without_starting_a_server(tmp_path, monkeypatch, capsys):
    cfg = cfg_for(tmp_path)
    monkeypatch.setattr(config, "load", lambda path=None: cfg)
    assert ui.main(["--reset-password"]) == 0
    pw = capsys.readouterr().err.split("web page: ")[1].split()[0]
    assert ui.check_password(pw, (tmp_path / "ui-password").read_text())


# ---------------------------------------------------------------- a real server

class Running:
    def __init__(self, tmp_path, host="127.0.0.1", allowed_hosts=()):
        cfg = cfg_for(tmp_path)
        pwf = tmp_path / "ui-password"
        pwf.write_text(ui.hash_password("pw") + "\n")
        pwf.chmod(0o600)
        self.host = "127.0.0.1" if host == "0.0.0.0" else host
        self.srv, self.st = ui.make_server(cfg, host, 0, allowed_hosts)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    @property
    def authority(self):
        return f"[{self.host}]:{self.port}" if ":" in self.host else f"{self.host}:{self.port}"

    def req(self, method, path, body=None, host=None, origin=None, cookie=None, csrf=None, headers=None):
        c = http.client.HTTPConnection(self.host, self.port, timeout=20)
        h = {"Host": host or self.authority}
        if origin is not None:
            h["Origin"] = origin
        if cookie:
            h["Cookie"] = cookie
        if csrf:
            h["X-Crosstalk-Csrf"] = csrf
        h.update(headers or {})
        data = json.dumps(body).encode() if body is not None else None
        if data is not None:
            h["Content-Type"] = "application/json"
        c.request(method, path, data, h)
        r = c.getresponse()
        out = r.status, dict(r.getheaders()), r.read()
        c.close()
        return out

    def raw(self, text):
        c = socket.create_connection((self.host, self.port), timeout=20)
        c.sendall(text.encode())
        reply = c.recv(300)
        c.close()
        return reply

    def origin(self):
        return f"http://{self.authority}"

    def sign_in(self):
        code, headers, _ = self.req("POST", "/api/ui/signin", {"password": "pw"}, origin=self.origin())
        assert code == 200
        cookie = headers["Set-Cookie"].split(";")[0]
        csrf = json.loads(self.req("GET", "/api/ui/session", cookie=cookie)[2])["csrf"]
        return cookie, csrf

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture
def page(tmp_path):
    r = Running(tmp_path)
    yield r
    r.close()


def test_port_zero_records_the_real_port(page):
    assert page.st.port == page.port != 0


def test_loopback_asks_for_the_password_too(page):
    code, headers, body = page.req("GET", "/")
    assert code == 200 and b"sign-in" in body and b'method="post"' in body
    assert "default-src 'self'" in headers["Content-Security-Policy"]
    assert page.req("GET", "/api/ui/station")[0] == 401
    s = json.loads(page.req("GET", "/api/ui/session")[2])
    assert set(s) == {"signedIn", "needLogin", "plainLan", "station"}   # no version, show, token or links
    assert not s["signedIn"] and not s["plainLan"]


def test_every_asset_the_pages_name_is_served(page):
    for name in ("index.html", "signin.html"):
        html = (ui.STATIC / name).read_text()
        for ref in re.findall(r'(?:href|src)="(/static/[^"]+)"', html):
            assert page.req("GET", ref)[0] == 200, ref
    css = (ui.STATIC / "kit.css").read_text()
    for ref in re.findall(r'url\("(fonts/[^"]+)"\)', css):
        assert page.req("GET", "/static/" + ref)[0] == 200, ref


def test_rebinding_host_is_refused(page):
    assert page.req("GET", "/", host=f"evil.example:{page.port}")[0] == 421


def test_two_host_headers_are_refused(page):
    reply = page.raw(f"GET / HTTP/1.1\r\nHost: {page.authority}\r\nHost: evil.example\r\nConnection: close\r\n\r\n")
    assert b" 421 " in reply.split(b"\r\n")[0]


def test_plain_http_warning_follows_the_request(page):
    s = lambda h: json.loads(page.req("GET", "/api/ui/session", headers=h)[2])["plainLan"]
    assert s({}) is False
    assert s({"X-Forwarded-For": "203.0.113.9"}) is True                     # a proxy, scheme unknown
    assert s({"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "https"}) is False


def test_static_files_stay_inside_the_folder(tmp_path, monkeypatch, page):
    root = tmp_path / "pkg"
    (root / "static").mkdir(parents=True)
    (root / "static" / "ok.css").write_text("a{}")
    (root / "secret.css").write_text("secret")
    (root / "static" / "escape.css").symlink_to(root / "secret.css")
    monkeypatch.setattr(ui, "STATIC", (root / "static").resolve())
    assert page.req("GET", "/static/ok.css")[0] == 200
    assert page.req("GET", "/static/../secret.css")[0] == 404
    assert page.req("GET", "/static/%2e%2e/secret.css")[0] == 404
    assert page.req("GET", "/static/escape.css")[0] == 404          # a link out of the folder


def test_post_checks_origin_and_csrf_separately(page):
    cookie, csrf = page.sign_in()
    o = page.origin()
    assert page.req("POST", "/api/ui/signout", {}, cookie=cookie, csrf=csrf)[0] == 403              # no Origin
    assert page.req("POST", "/api/ui/signout", {}, origin="http://evil.example", cookie=cookie, csrf=csrf)[0] == 403
    assert page.req("POST", "/api/ui/signout", {}, origin=o, cookie=cookie)[0] == 403              # no token
    assert page.req("POST", "/api/ui/signout", {}, origin=o, cookie=cookie, csrf="wrong")[0] == 403
    assert page.req("POST", "/api/ui/signout", {}, origin=o, cookie=cookie,
                    headers={"X-Crosstalk-Csrf": "\u00e9t\u00e9"})[0] in (400, 403)                # never a crash
    assert page.req("POST", "/api/ui/signout", {}, origin=o, cookie=cookie, csrf=csrf)[0] == 200


@pytest.mark.parametrize("extra,raw", [
    ("Content-Length: -1", "{}"), ("Content-Length: abc", "{}"), ("Content-Length: 99999", "{}"),
    ("Content-Length: 2", "[]"), ("Content-Length: 4", "null"), ("Content-Length: 3", "{x}"),
    ("Transfer-Encoding: chunked", "2\r\n{}\r\n0\r\n\r\n"),
])
def test_bad_bodies_get_a_400(page, extra, raw):
    reply = page.raw(f"POST /api/ui/signin HTTP/1.1\r\nHost: {page.authority}\r\nOrigin: {page.origin()}\r\n"
                     f"Content-Type: application/json\r\n{extra}\r\nConnection: close\r\n\r\n{raw}")
    assert b" 400 " in reply.split(b"\r\n")[0], reply


def test_a_malformed_path_is_logged_not_crashed(page):
    reply = page.raw(f"GET http://[bad/ HTTP/1.1\r\nHost: {page.authority}\r\nConnection: close\r\n\r\n")
    assert reply.split(b"\r\n")[0].split(b" ")[1] in (b"400", b"404")


def test_station_unreachable_is_reported_without_details(page):
    cookie, _ = page.sign_in()
    code, _, body = page.req("GET", "/api/ui/station", cookie=cookie)
    s = json.loads(body)
    assert code == 200 and s["reachable"] is False and s["error"] == "Can't reach the controller"


def test_sign_in_flow(page):
    o = page.origin()
    assert page.req("POST", "/api/ui/signin", {"password": "pw"})[0] == 403          # no Origin
    assert page.req("POST", "/api/ui/signin", {"password": "nope"}, origin=o)[0] == 401
    code, headers, _ = page.req("POST", "/api/ui/signin", {"password": "pw"}, origin=o)
    assert code == 200
    sc = headers["Set-Cookie"]
    assert "HttpOnly" in sc and "SameSite=Strict" in sc and "Secure" not in sc
    cookie = sc.split(";")[0]
    code, _, body = page.req("GET", "/", cookie=cookie)
    assert code == 200 and b"Parts" in body
    s = json.loads(page.req("GET", "/api/ui/session", cookie=cookie)[2])
    assert s["signedIn"] and s["stationAdmin"] == "http://127.0.0.1:9/admin"
    assert page.req("POST", "/api/ui/signout", {}, origin=o, cookie=cookie)[0] == 403   # CSRF missing
    assert page.req("POST", "/api/ui/signout", {}, origin=o, cookie=cookie, csrf=s["csrf"])[0] == 200
    assert page.req("GET", "/api/ui/station", cookie=cookie)[0] == 401                 # session gone


def test_station_admin_link_survives_a_bad_api_url(page):
    cookie, _ = page.sign_in()
    page.st.cfg["station"]["api"] = "http://user:secret@127.0.0.1:99999/api"
    s = json.loads(page.req("GET", "/api/ui/session", cookie=cookie)[2])
    assert s["signedIn"] and s["stationAdmin"] is None
    page.st.cfg["station"]["api"] = "http://user:secret@127.0.0.1:7700/api"
    s = json.loads(page.req("GET", "/api/ui/session", cookie=cookie)[2])
    assert s["stationAdmin"] == "http://127.0.0.1:7700/admin"


def test_one_sessions_csrf_does_not_work_for_another(page):
    a_cookie, a_csrf = page.sign_in()
    b_cookie, b_csrf = page.sign_in()
    o = page.origin()
    assert page.req("POST", "/api/ui/signout", {}, origin=o, cookie=a_cookie, csrf=b_csrf)[0] == 403
    assert page.req("POST", "/api/ui/signout", {}, origin=o, cookie=a_cookie, csrf=a_csrf)[0] == 200


def test_expired_sessions_are_signed_out(page):
    cookie, _ = page.sign_in()
    token = cookie.split("=", 1)[1]
    page.st.sessions[token]["until"] = time.time() - 1
    assert page.req("GET", "/api/ui/station", cookie=cookie)[0] == 401


def test_secure_cookie_behind_https(tmp_path):
    r = Running(tmp_path, allowed_hosts=("studio.lan",))
    try:
        code, headers, _ = r.req("POST", "/api/ui/signin", {"password": "pw"}, host="studio.lan",
                                 origin="https://studio.lan")
        assert code == 200 and "; Secure" in headers["Set-Cookie"]
    finally:
        r.close()


def test_repeated_wrong_passwords_slow_down_even_in_parallel(page):
    o = page.origin()
    codes = []
    threads = [threading.Thread(target=lambda: codes.append(
        page.req("POST", "/api/ui/signin", {"password": "nope"}, origin=o)[0])) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes.count(401) <= 4 and codes.count(429) >= 4
    assert page.req("POST", "/api/ui/signin", {"password": "pw"}, origin=o)[0] == 429


def test_throttle_recovers_after_the_wait(page, monkeypatch):
    o = page.origin()
    for _ in range(3):
        page.req("POST", "/api/ui/signin", {"password": "nope"}, origin=o)
    assert page.req("POST", "/api/ui/signin", {"password": "pw"}, origin=o)[0] == 429
    real = time.time
    monkeypatch.setattr(ui.time, "time", lambda: real() + 61)
    assert page.req("POST", "/api/ui/signin", {"password": "pw"}, origin=o)[0] == 200


def test_allowed_name_reaches_the_page(tmp_path):
    r = Running(tmp_path, allowed_hosts=("studio.lan",))
    try:
        assert r.req("GET", "/", host=f"studio.lan:{r.port}")[0] == 200
        assert r.req("GET", "/api/ui/station", host=f"studio.lan:{r.port}")[0] == 401
    finally:
        r.close()


def test_ipv6_loopback_listen(tmp_path):
    if not socket.has_ipv6:
        pytest.skip("no IPv6")
    try:
        r = Running(tmp_path, host="::1")
    except OSError:
        pytest.skip("IPv6 loopback not available here")
    try:
        assert r.req("GET", "/")[0] == 200
    finally:
        r.close()


def test_listening_on_every_address_is_marked_plain_http(tmp_path):
    r = Running(tmp_path, host="0.0.0.0")
    try:
        assert r.st.plain_lan
        s = json.loads(r.req("GET", "/api/ui/session")[2])
        assert s["plainLan"] is True and s["needLogin"] is True
    finally:
        r.close()


def test_pages_are_not_served_from_static(page):
    assert page.req("GET", "/static/index.html")[0] == 404     # else a signed-out visit reloads forever
    assert page.req("GET", "/static/signin.html")[0] == 404


def test_two_content_lengths_are_refused(page):
    reply = page.raw(f"POST /api/ui/signin HTTP/1.1\r\nHost: {page.authority}\r\nOrigin: {page.origin()}\r\n"
                     f"Content-Type: application/json\r\nContent-Length: 2\r\nContent-Length: 20\r\n"
                     f"Connection: close\r\n\r\n{{}}")
    assert b" 400 " in reply.split(b"\r\n")[0]
