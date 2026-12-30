# SPDX-License-Identifier: GPL-3.0-or-later
"""Setup (U6): starting with no config, the config and notes edited as files, pairing by code on stdin, the checks'
reports, test lines. Everything runs against the test station."""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from crosstalk import config
from crosstalk.ui import server as ui, setup as ui_setup
from station import TOKEN
from test_actions import SECRET_ENV, Desk
from test_today import Page

KIT = Path(__file__).resolve().parent.parent


@pytest.fixture
def desk(tmp_path, monkeypatch):
    for k in SECRET_ENV:
        monkeypatch.delenv(k, raising=False)
    d = Desk(tmp_path)
    yield d
    d.close()


class Bare(Page):
    """The page started the way `crosstalk ui` starts with a config that doesn't load (or isn't there)."""

    def __init__(self, tmp_path, monkeypatch, text=None):
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
        pw = tmp_path / "xdg" / "crosstalk" / "ui-password"
        pw.parent.mkdir(parents=True)
        pw.write_text(ui.hash_password("pw") + "\n")
        pw.chmod(0o600)
        self.path = tmp_path / "crosstalk.toml"
        if text is not None:
            self.path.write_text(text)
        try:
            cfg, problem = config.load(self.path), None
        except (SystemExit, ValueError) as e:
            cfg, problem = {"_root": tmp_path, "_path": self.path}, str(e)
        self.srv, self.st = ui.make_server(cfg, "127.0.0.1", 0, (), None, problem)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.auth = f"127.0.0.1:{self.port}"
        self.cookie, self.csrf = self.sign_in()

    def post(self, path, body):
        return self.req("POST", path, body, self.cookie, self.csrf)

    def get(self, path):
        return self.req("GET", path, cookie=self.cookie)

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture
def bare(tmp_path, monkeypatch):
    for k in SECRET_ENV:
        monkeypatch.delenv(k, raising=False)
    made = []

    def make(text=None):
        b = Bare(tmp_path, monkeypatch, text)
        made.append(b)
        return b
    yield make
    for b in made:
        b.close()


def pair(desk, kind, code="123456"):
    """A Pair request as the dialog sends it: with the key of the station Setup showed."""
    return {"action": "pair", "kind": kind, "code": code, "pairKey": desk.get("/api/ui/setup")[1]["pairKey"]}


def touch_config(desk, old, new):
    """Change the config on disk the way an editor would (a new size, so the page sees it changed)."""
    p = desk.cfg["_path"]
    text = p.read_text()
    assert old in text
    p.write_text(text.replace(old, new))
    st = os.stat(p)
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))


# ---- no config yet

def test_no_config_opens_setup_only(bare):
    b = bare()
    code, _ = b.req("GET", "/", cookie=b.cookie)
    assert code == 303
    code, page = b.req("GET", "/setup", cookie=b.cookie)
    assert code == 200 and b"setup.js" in page
    assert b.get("/api/ui/today")[0] == 409
    assert b.post("/api/ui/action", {"action": "selfcheck"})[0] == 409
    code, g = b.get("/api/ui/setup")
    assert code == 200 and g["setupOnly"] and not g["configExists"] and g["example"]
    assert g["machine"] and g["ready"] <= 1
    s = b.get("/api/ui/session")[1]
    assert s["setup"]["setupOnly"] and s["setup"]["of"] == 6


def test_start_from_the_example_then_the_page_opens(bare):
    b = bare()
    code, out = b.post("/api/ui/setup/start", {})
    assert code == 200, out
    assert b.path.read_text() == (KIT / "crosstalk.example.toml").read_text()
    assert b.post("/api/ui/setup/start", {})[0] == 409            # never over a config that exists
    g = b.get("/api/ui/setup")[1]
    assert not g["setupOnly"] and g["configProblem"] is None
    assert [r["key"] for r in g["config"]][0] == "station.api"
    assert b.req("GET", "/", cookie=b.cookie)[0] == 200


def test_a_config_that_doesnt_load_is_fixed_on_setup(bare):
    b = bare("[station\nbroken = \n")
    g = b.get("/api/ui/setup")[1]
    assert g["setupOnly"] and g["configExists"] and g["configProblem"]
    code, f = b.get("/api/ui/setup/file?file=config")
    assert code == 200 and f["text"].startswith("[station")
    code, out = b.post("/api/ui/setup/file", {"file": "config", "name": "crosstalk.toml", "text": "[station\n", "version": f["version"]})
    assert code == 400 and "TOML" in out["error"]
    assert b.path.read_text().startswith("[station\nbroken")          # a save that isn't TOML is refused
    good = (KIT / "crosstalk.example.toml").read_text()
    code, out = b.post("/api/ui/setup/file", {"file": "config", "name": "crosstalk.toml", "text": good, "version": f["version"]})
    assert code == 200 and out["problem"] is None
    assert not b.get("/api/ui/setup")[1]["setupOnly"]


def test_no_config_main_starts_with_setup_only(tmp_path):
    env = dict(os.environ, XDG_CONFIG_HOME=str(tmp_path / "xdg"), PYTHONPATH=str(KIT))
    for k in SECRET_ENV:
        env.pop(k, None)
    p = subprocess.Popen([sys.executable, "-m", "crosstalk", "ui", "--listen", "127.0.0.1:0",
                          "--config", str(tmp_path / "missing.toml")], cwd=tmp_path, env=env,
                         stderr=subprocess.PIPE, text=True)
    lines = []
    reader = threading.Thread(target=lambda: lines.extend(iter(p.stderr.readline, "")), daemon=True)
    reader.start()
    try:
        deadline = time.time() + 20
        while time.time() < deadline and p.poll() is None and not (
                any("Setup only" in x for x in lines) and any("open http" in x for x in lines)):
            time.sleep(0.1)
        shown = [x for x in lines if "password" not in x]          # the new password never lands in a failure
        assert any("Setup only" in x for x in lines), shown
        assert any("open http://127.0.0.1:" in x for x in lines), shown
    finally:
        p.terminate()
        p.wait(10)


# ---- the config, edited as the file

def test_config_save_that_doesnt_load_keeps_the_last_good_one(desk):
    f = desk.get("/api/ui/setup/file?file=config")[1]
    broken = f["text"].replace('anchor = "ANCHOR"', 'anchor = "NOBODY"')
    code, out = desk.post("/api/ui/setup/file", {"file": "config", "name": "crosstalk.toml", "text": broken, "version": f["version"]})
    assert code == 200 and "NOBODY" in out["problem"]
    g = desk.get("/api/ui/setup")[1]
    assert "NOBODY" in g["configProblem"] and not g["setupOnly"]
    assert desk.st.cfg["show"]["anchor"] == "ANCHOR"                 # the page goes on with the last good config
    assert desk.get("/api/ui/episodes")[0] == 200


def test_config_save_keeps_comments_and_mode(desk):
    p = desk.cfg["_path"]
    p.write_text("# my note about the station\n" + p.read_text())
    p.chmod(0o600)
    f = desk.get("/api/ui/setup/file?file=config")[1]
    text = f["text"].replace('name = "Crosstalk"', 'name = "Crosstalk Live"')
    code, out = desk.post("/api/ui/setup/file", {"file": "config", "name": "crosstalk.toml", "text": text, "version": f["version"]})
    assert code == 200, out
    assert p.read_text().startswith("# my note about the station\n")
    assert oct(p.stat().st_mode & 0o777) == "0o600"
    assert desk.get("/api/ui/session")[1]["show"] == "Crosstalk Live"      # the page reads the new config


def test_config_save_refused_when_it_changed_underneath(desk):
    f = desk.get("/api/ui/setup/file?file=config")[1]
    touch_config(desk, 'name = "Test FM"', 'name = "Test FM 2"')
    code, out = desk.post("/api/ui/setup/file", {"file": "config", "name": "crosstalk.toml", "text": f["text"], "version": f["version"]})
    assert code == 409 and "changed" in out["error"]


def test_live_config_follows_edits_made_elsewhere(desk):
    touch_config(desk, 'name = "Test FM"', 'name = "Other FM"')
    assert desk.get("/api/ui/session")[1]["station"] == "Other FM"


def test_config_rows_hide_a_login_in_a_url(desk):
    touch_config(desk, 'api = "http://127.0.0.1', 'api = "http://user:hunter22@127.0.0.1')
    g = desk.get("/api/ui/setup")[1]
    row = next(r for r in g["config"] if r["key"] == "station.api")
    assert "hunter22" not in json.dumps(g) and "user" not in row["value"]


# ---- character notes and house rules

def test_character_note_edit(desk):
    code, f = desk.get("/api/ui/setup/file?file=note:ANCHOR")
    assert code == 200 and f["text"].startswith("The anchor") and f["name"] == "cast/a.md"
    code, out = desk.post("/api/ui/setup/file", {"file": "note:ANCHOR", "name": f["name"], "text": "Calmer.\n",
                                                 "version": f["version"]})
    assert code == 200, out
    assert (desk.cfg["_root"] / "cast" / "a.md").read_text() == "Calmer.\n"
    assert desk.get("/api/ui/setup/file?file=note:NOBODY")[0] == 404
    assert desk.get("/api/ui/setup/file?file=../crosstalk.toml")[0] == 404


@pytest.mark.parametrize("where", ["../outside.md", "/etc/hostname", ".hidden/a.md"])
def test_note_outside_the_config_folder_is_not_edited(desk, where):
    touch_config(desk, 'soul_file = "cast/a.md"', f'soul_file = "{where}"')
    code, out = desk.get("/api/ui/setup/file?file=note:ANCHOR")
    assert code == 409 and "text editor" in out["error"]
    code, _ = desk.post("/api/ui/setup/file", {"file": "note:ANCHOR", "text": "x", "version": None})
    assert code == 400
    h = next(h for h in desk.get("/api/ui/setup")[1]["hosts"] if h["tag"] == "ANCHOR")
    assert not h["noteEditable"]


def test_note_named_by_an_absolute_path_inside_the_folder(desk, tmp_path):
    touch_config(desk, 'soul_file = "cast/a.md"', f'soul_file = "{tmp_path}/cast/a.md"')
    code, f = desk.get("/api/ui/setup/file?file=note:ANCHOR")
    assert code == 200 and f["name"] == "cast/a.md"


def test_note_through_a_link_is_refused(desk, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "a.md").write_text("theirs\n")
    os.rename(tmp_path / "cast", tmp_path / "cast-real")
    os.symlink(tmp_path / "elsewhere", tmp_path / "cast")
    code, out = desk.get("/api/ui/setup/file?file=note:ANCHOR")
    assert code == 409
    assert desk.post("/api/ui/setup/file", {"file": "note:ANCHOR", "text": "mine", "version": None})[0] == 400
    assert (tmp_path / "elsewhere" / "a.md").read_text() == "theirs\n"


# ---- logins

def test_login_states(desk):
    g = desk.get("/api/ui/setup")[1]
    assert [r["state"] for r in g["logins"]] == ["paired · mode 600", "paired · mode 600"]
    (desk.cfg["_root"] / "token").chmod(0o644)
    g = desk.get("/api/ui/setup")[1]
    assert all("readable by others" in r["state"] and not r["ok"] for r in g["logins"])
    assert TOKEN not in json.dumps(g)


def test_pair_sends_the_code_on_stdin_only(desk):
    touch_config(desk, 'air_token_file = "token"', 'air_token_file = "secrets/air.token"')
    row = desk.get("/api/ui/setup")[1]["logins"][1]
    assert row["state"] == "not paired" and row["canPair"]
    job = desk.run(pair(desk, "air", "123456"))
    assert job["code"] == 0, job["output"]
    tok = desk.cfg["_root"] / "secrets" / "air.token"
    assert oct(tok.stat().st_mode & 0o777) == "0o600"
    assert desk.station.paired == [("123456", "crosstalk-air")]
    secret = tok.read_text().strip()
    assert "123456" not in job["command"] and "123456" not in job["output"]
    log = next((desk.cfg["_root"] / "ui-jobs").glob("*-pair.log")).read_text()
    rec = next((desk.cfg["_root"] / "ui-jobs").glob("*-pair.json")).read_text()
    assert "123456" not in log + rec and secret not in log + rec
    row = desk.get("/api/ui/setup")[1]["logins"][1]
    assert row["ok"] and not row["canPair"]


@pytest.mark.parametrize("body", [{"kind": "air", "code": "12345"}, {"kind": "air", "code": "12345a"},
                                  {"kind": "air", "code": 123456}, {"kind": "root", "code": "123456"},
                                  {"kind": "air", "code": "١٢٣٤٥٦"}])
def test_pair_refuses_bad_requests(desk, body):
    touch_config(desk, 'air_token_file = "token"', 'air_token_file = "air.token"')
    code, out = desk.post("/api/ui/action", dict(body, action="pair", pairKey=pair(desk, "air")["pairKey"]))
    assert code == 400, out
    assert desk.station.paired == []


def test_pair_refused_when_already_paired(desk):
    code, out = desk.post("/api/ui/action", pair(desk, "prep", "123456"))
    assert code == 400 and "nothing to pair" in out["error"]


# ---- the checks

def test_check_fills_in_hosts(desk):
    job = desk.run({"action": "selfcheck"})
    assert job["code"] == 0, job["output"]
    g = desk.get("/api/ui/setup")[1]
    assert [(h["tag"], h["onStation"], h["voiceOk"], h["engine"]) for h in g["hosts"]] == [
        ("ANCHOR", True, True, "kokoro"), ("GUEST", True, True, "kokoro")]
    assert g["checks"]["check"]["reported"] and not g["checks"]["check"]["failed"]
    assert g["steps"][3]


def test_check_finds_a_missing_persona(desk):
    desk.station.personas = ["p_anchor"]
    job = desk.run({"action": "selfcheck"})
    assert job["code"] == 1
    g = desk.get("/api/ui/setup")[1]
    guest = next(h for h in g["hosts"] if h["tag"] == "GUEST")
    assert guest["onStation"] is False and guest["voiceOk"] is False and "p_guest" in guest["voiceProblem"]
    assert not g["steps"][3] and g["checks"]["check"]["failed"]


def test_air_check_fills_in_station_setup(desk):
    job = desk.run({"action": "aircheck"})
    assert job["code"] == 0, job["output"]
    g = desk.get("/api/ui/setup")[1]
    states = {r["what"]: r["state"] for r in g["station"]}
    assert states["Automatic jingles off (jingle ratio 0)"] == "ok"
    assert states["This machine's clock within 5 s of the station's"] == "ok"
    assert [r["state"] for r in g["station"]].count("yours") == 3
    assert g["steps"][4]
    desk.station.ratio = 2
    desk.run({"action": "aircheck"})
    g = desk.get("/api/ui/setup")[1]
    row = next(r for r in g["station"] if r["what"].startswith("Automatic jingles"))
    assert row["state"] == "problem" and "ratio" in row["problem"] and not g["steps"][4]


def test_a_run_that_didnt_report_never_shows_the_older_answer(desk):
    desk.run({"action": "aircheck"})
    assert desk.get("/api/ui/setup")[1]["checks"]["aircheck"]["reported"]
    desk.station_srv.shutdown()
    desk.station_srv.server_close()
    job = desk.run({"action": "aircheck"})
    assert job["code"] != 0
    g = desk.get("/api/ui/setup")[1]
    assert not g["checks"]["aircheck"]["reported"]
    assert all(r["state"] in (None, "yours") for r in g["station"])
    assert not g["steps"][4]


def test_report_through_a_link_is_not_read(desk, tmp_path):
    desk.run({"action": "aircheck"})
    rep = tmp_path / "ui-jobs" / "setup-air-check.json"
    real = tmp_path / "real.json"
    os.rename(rep, real)
    os.symlink(real, rep)
    assert not desk.get("/api/ui/setup")[1]["checks"]["aircheck"]["reported"]


def test_ids_lists_shows_and_personas(desk):
    job = desk.run({"action": "ids"})
    assert job["code"] == 0 and "p_anchor" in job["output"] and "s_xt" in job["output"]


# ---- test lines

@pytest.mark.parametrize("line", ["--help", "--config=elsewhere.toml", "--report=other.json", "Good afternoon."])
def test_test_line_records_each_host_and_plays(desk, tmp_path, line):
    job = desk.run({"action": "say", "line": line})      # a line, never an option
    assert job["code"] == 0, job["output"]
    assert (tmp_path / "check-voices" / "anchor.wav").is_file()
    assert not (tmp_path / "other.json").exists()
    g = desk.get("/api/ui/setup")[1]
    assert g["said"]["line"] == line
    assert all(h["take"] for h in g["hosts"])
    code, data = desk.req("GET", "/api/ui/take?tag=ANCHOR", cookie=desk.cookie)
    assert code == 200 and data[:4] == b"RIFF"
    assert desk.get("/api/ui/take?tag=NOBODY")[0] == 404


def test_a_failed_recording_never_shows_as_passed(desk, tmp_path):
    desk.run({"action": "say", "line": "First take."})
    desk.station.preview_fail = True
    job = desk.run({"action": "say", "line": "Second take."})
    assert job["code"] != 0
    g = desk.get("/api/ui/setup")[1]
    assert not g["checks"]["check"]["reported"] and not g["steps"][3] and not g["steps"][5]
    assert all(h["take"] is None for h in g["hosts"])          # the old takes aren't this run's


def test_recording_never_writes_through_a_link(desk, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "anchor.wav").write_bytes(b"precious")
    os.symlink(tmp_path / "elsewhere", tmp_path / "check-voices")
    job = desk.run({"action": "say", "line": "Hello."})
    assert job["code"] != 0 and "link" in job["output"]
    assert (tmp_path / "elsewhere" / "anchor.wav").read_bytes() == b"precious"


def test_recording_replaces_a_linked_take_instead_of_writing_through_it(desk, tmp_path):
    (tmp_path / "check-voices").mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("precious")
    os.symlink(victim, tmp_path / "check-voices" / "anchor.wav")
    job = desk.run({"action": "say", "line": "Hello."})
    assert job["code"] == 0, job["output"]
    assert victim.read_text() == "precious"
    assert not (tmp_path / "check-voices" / "anchor.wav").is_symlink()


@pytest.mark.parametrize("line", ["", "   ", "two\nlines", "x" * 201, 7])
def test_test_line_refuses_bad_lines(desk, line):
    assert desk.post("/api/ui/action", {"action": "say", "line": line})[0] == 400


def test_take_through_a_link_is_not_played(desk, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "anchor.wav").write_bytes(b"RIFFsecret")
    os.symlink(tmp_path / "elsewhere", tmp_path / "check-voices")
    assert desk.get("/api/ui/take?tag=ANCHOR")[0] == 404
    h = next(h for h in desk.get("/api/ui/setup")[1]["hosts"] if h["tag"] == "ANCHOR")
    assert h["take"] is None


# ---- this machine, the count

def test_machine_rows_have_path_and_version(desk):
    rows = {r["tool"]: r for r in desk.get("/api/ui/setup")[1]["machine"]}
    assert rows["Python"]["path"] == sys.executable and rows["Python"]["version"]
    assert rows["numpy"]["ok"] and rows["numpy"]["version"]


def test_session_carries_the_count(desk):
    s = desk.get("/api/ui/session")[1]["setup"]
    assert s["of"] == 6 and 0 <= s["ready"] <= 6 and not s["setupOnly"]
    desk.run({"action": "selfcheck"})
    desk.run({"action": "aircheck"})
    assert desk.get("/api/ui/session")[1]["setup"]["ready"] == 6


def test_check_report_cli(tmp_path, desk):
    out = tmp_path / "r.json"
    p = subprocess.run([sys.executable, "-m", "crosstalk", "check", "--config", str(desk.cfg["_path"]),
                        "--report", str(out)], cwd=tmp_path, env=dict(os.environ, PYTHONPATH=str(KIT)),
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stdout + p.stderr
    rep = json.loads(out.read_text())
    assert rep["hosts"]["ANCHOR"]["on_station"] is True and not rep["failed"]
    assert TOKEN not in out.read_text()


def test_air_report_only_for_check(tmp_path, desk):
    p = subprocess.run([sys.executable, "-m", "crosstalk", "air", "ids", "--report", str(tmp_path / "x.json"),
                        "--config", str(desk.cfg["_path"])], env=dict(os.environ, PYTHONPATH=str(KIT)),
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 2 and "--report is for `check` only" in p.stderr


# ---- the review's findings (round 1)

def test_page_never_changes_where_logins_go(desk):
    f = desk.get("/api/ui/setup/file?file=config")[1]
    for old, new in (('api = "http://127.0.0.1', 'api = "http://127.0.0.2'),
                     ('token_file = "token"\n', 'token_file = "other"\n'),
                     ('[writer]\n', '[writer]\napi_key_env = "SUBWAVE_TOKEN"\n'),
                     ('password_file = "ui-password"', 'password_file = "other"'),
                     ('[station]\n', '[station]\nallow_plain_http = true\n')):
        assert old in f["text"], old
        code, out = desk.post("/api/ui/setup/file", {"file": "config", "name": "crosstalk.toml", "text": f["text"].replace(old, new, 1),
                                                     "version": f["version"]})
        assert code == 400 and "text editor" in out["error"], (old, out)
    ok = f["text"].replace('name = "Crosstalk"', 'name = "Crosstalk 2"')
    assert desk.post("/api/ui/setup/file", {"file": "config", "name": "crosstalk.toml", "text": ok, "version": f["version"]})[0] == 200


def test_config_with_a_login_in_it_is_not_shown(desk):
    touch_config(desk, 'name = "Test FM"', f'name = "Test FM"\n# old token: {TOKEN}')
    code, out = desk.get("/api/ui/setup/file?file=config")
    assert code == 409 and TOKEN not in json.dumps(out)
    touch_config(desk, f"# old token: {TOKEN}", "# gone")
    touch_config(desk, 'api = "http://127.0.0.1', 'api = "http://user:hunter22@127.0.0.1')
    code, out = desk.get("/api/ui/setup/file?file=config")
    assert code == 409 and "hunter22" not in json.dumps(out)


def test_config_save_with_a_login_is_refused(bare):
    b = bare("[station\n")
    text = (KIT / "crosstalk.example.toml").read_text().replace("http://127.0.0.1", "http://u:pw12345@127.0.0.1", 1)
    f = b.get("/api/ui/setup/file?file=config")[1]
    code, out = b.post("/api/ui/setup/file", {"file": "config", "name": "crosstalk.toml", "text": text, "version": f["version"]})
    assert code == 400 and "login" in out["error"]


@pytest.mark.parametrize("where", ["token", "ui-password", "secrets/notes.md", "ui-jobs/x.md", "crosstalk.toml",
                                   "cast/a.py"])
def test_notes_never_reach_login_files_or_code(desk, where):
    touch_config(desk, 'soul_file = "cast/a.md"', f'soul_file = "{where}"')
    assert desk.get("/api/ui/setup/file?file=note:ANCHOR")[0] == 409


def test_a_login_file_named_like_a_note_is_still_not_a_note(desk, tmp_path):
    (tmp_path / "token.md").write_text(TOKEN + "\n")
    (tmp_path / "token.md").chmod(0o600)
    touch_config(desk, '\ntoken_file = "token"\n', '\ntoken_file = "token.md"\n')
    touch_config(desk, 'soul_file = "cast/a.md"', 'soul_file = "token.md"')
    code, out = desk.get("/api/ui/setup/file?file=note:ANCHOR")
    assert code == 409 and TOKEN not in json.dumps(out)


def test_a_pairing_error_that_echoes_the_code_never_logs_it(desk):
    touch_config(desk, 'air_token_file = "token"', 'air_token_file = "air.token"')
    desk.station.pair_echo = True
    desk.station.pair_code = "999999"
    job = desk.run(pair(desk, "air", "123456"))
    assert job["code"] != 0 and desk.station.paired[0][0] == "123456"
    log = next((desk.cfg["_root"] / "ui-jobs").glob("*-pair.log")).read_text()
    assert "123456" not in log + job["output"]


def test_check_redacts_what_the_station_says(desk, tmp_path):
    touch_config(desk, 'persona = "p_guest"', f'persona = "p_{TOKEN}"')
    job = desk.run({"action": "selfcheck"})
    assert job["code"] == 1
    rep = tmp_path / "ui-jobs" / "setup-check.json"
    assert TOKEN not in job["output"] and TOKEN not in rep.read_text()
    assert oct(rep.stat().st_mode & 0o777) == "0o600"


def test_a_report_from_before_a_config_change_doesnt_count(desk):
    desk.run({"action": "selfcheck"})
    assert desk.get("/api/ui/setup")[1]["checks"]["check"]["reported"]
    touch_config(desk, 'name = "Crosstalk"', 'name = "Crosstalk 2"')
    run = desk.get("/api/ui/setup")[1]["checks"]["check"]
    assert not run["reported"] and "config changed" in run["why"]


def test_the_episodes_air_check_counts_for_setup(desk):
    desk.run({"action": "aircheck"})
    (desk.root / "2031-05-06").mkdir()
    desk.station.ratio = 3
    job = desk.run({"action": "check", "episode": "2031-05-06"})
    assert job["code"] == 1
    g = desk.get("/api/ui/setup")[1]
    assert g["checks"]["aircheck"]["label"] == "Check the station" and g["checks"]["aircheck"]["failed"]
    assert not g["steps"][4]


def test_setup_only_hides_other_jobs(bare, tmp_path):
    (tmp_path / "ui-jobs").mkdir()
    (tmp_path / "ui-jobs" / "20310101-000000-000-upload.json").write_text(json.dumps(
        {"name": "20310101-000000-000-upload", "action": "upload", "label": "Upload", "episode": "2031-01-01",
         "command": "secret command", "started": 1, "ended": 2, "code": 0}))
    b = bare()
    assert b.get("/api/ui/jobs")[0] == 409
    assert b.get("/api/ui/job?name=20310101-000000-000-upload")[0] == 409
    assert b.post("/api/ui/cancel", {"name": "20310101-000000-000-upload"})[0] == 409


def test_login_states_match_how_the_kit_logs_in(desk, tmp_path, monkeypatch):
    (tmp_path / "admin.env").write_text("SUBWAVE_ADMIN_USER=a\nSUBWAVE_ADMIN_PASS=b-long-pass\n")
    (tmp_path / "admin.env").chmod(0o600)
    touch_config(desk, '\ntoken_file = "token"\n', '\ntoken_file = "missing.token"\nadmin_env_file = "admin.env"\n')
    prep = desk.get("/api/ui/setup")[1]["logins"][0]
    assert not prep["ok"] and prep["canPair"]             # a named token file that's missing: no fallback
    (tmp_path / "missing.token").write_text("")
    (tmp_path / "missing.token").chmod(0o600)
    prep = desk.get("/api/ui/setup")[1]["logins"][0]
    assert not prep["ok"] and "empty" in prep["state"]


def test_a_new_note_respects_the_umask(desk, tmp_path):
    touch_config(desk, 'soul_file = "cast/a.md"', 'soul_file = "cast/new.md"')
    old = os.umask(0o077)
    try:
        code, out = desk.post("/api/ui/setup/file", {"file": "note:ANCHOR", "name": "cast/new.md", "text": "New.\n",
                                                     "version": None})
    finally:
        os.umask(old)
    assert code == 200, out
    assert oct((tmp_path / "cast" / "new.md").stat().st_mode & 0o777) == "0o600"


def test_a_repaired_config_naming_another_password_stays_in_setup(bare):
    b = bare("[station\n")
    text = (KIT / "crosstalk.example.toml").read_text() + '\n[ui]\npassword_file = "elsewhere-password"\n'
    f = b.get("/api/ui/setup/file?file=config")[1]
    code, out = b.post("/api/ui/setup/file", {"file": "config", "name": "crosstalk.toml", "text": text, "version": f["version"]})
    assert code == 200 and "restart" in out["problem"]
    g = b.get("/api/ui/setup")[1]
    assert g["setupOnly"] and "restart" in g["configProblem"]


@pytest.mark.parametrize("bad", ["show = 3\n", "[cast]\nANCHOR = 1\n", "[ui]\nepisodes = 5\n",
                                 "[station]\napi = 7\n"])
def test_a_config_of_the_wrong_shape_opens_setup(bare, bad):
    b = bare(bad)
    g = b.get("/api/ui/setup")[1]
    assert g["setupOnly"] and g["configProblem"]
    assert b.get("/api/ui/session")[0] == 200


# ---- the review's findings (confirm pass)

def test_a_new_user_sets_where_logins_go_until_the_first_is_paired(bare, tmp_path):
    b = bare()
    assert b.post("/api/ui/setup/start", {})[0] == 200
    f = b.get("/api/ui/setup/file?file=config")[1]
    mine = f["text"].replace("http://127.0.0.1:7700/api", "http://127.0.0.1:7711/api", 1)
    assert mine != f["text"]
    code, out = b.post("/api/ui/setup/file", {"file": "config", "name": "crosstalk.toml", "text": mine, "version": f["version"]})
    assert code == 200, out
    cfg = config.load(b.path)
    tok = config.path_of(cfg, cfg["station"]["token_file"])
    tok.parent.mkdir(parents=True, exist_ok=True)
    tok.write_text("swt_now_paired_secret\n")
    tok.chmod(0o600)
    f = b.get("/api/ui/setup/file?file=config")[1]
    again = f["text"].replace("http://127.0.0.1:7711/api", "http://127.0.0.1:7722/api", 1)
    code, out = b.post("/api/ui/setup/file", {"file": "config", "name": "crosstalk.toml", "text": again, "version": f["version"]})
    assert code == 400 and "holds a login" in out["error"]


def test_start_from_the_example_only_before_a_config_loads(desk):
    desk.cfg["_path"].rename(desk.cfg["_path"].with_name("moved.toml"))
    code, out = desk.post("/api/ui/setup/start", {})
    assert code == 409 and not desk.cfg["_path"].exists()


def test_page_never_moves_the_folders_it_works_in(desk):
    f = desk.get("/api/ui/setup/file?file=config")[1]
    text = f["text"].replace('episodes = "episodes"', 'episodes = "elsewhere"')
    code, out = desk.post("/api/ui/setup/file", {"file": "config", "name": "crosstalk.toml", "text": text, "version": f["version"]})
    assert code == 400 and "ui.episodes" in out["error"]


@pytest.mark.parametrize("where", ["token", "secrets/a.md", "crosstalk.toml", "../a.md"])
def test_a_config_save_never_points_a_note_at_a_secret(desk, where):
    f = desk.get("/api/ui/setup/file?file=config")[1]
    text = f["text"].replace('soul_file = "cast/a.md"', f'soul_file = "{where}"')
    code, out = desk.post("/api/ui/setup/file", {"file": "config", "name": "crosstalk.toml", "text": text, "version": f["version"]})
    assert code == 400 and "soul_file" in out["error"]
    ok = f["text"].replace('soul_file = "cast/a.md"', 'soul_file = "cast/b.md"')
    assert desk.post("/api/ui/setup/file", {"file": "config", "name": "crosstalk.toml", "text": ok, "version": f["version"]})[0] == 200


def test_the_config_and_hard_links_to_logins_are_never_notes(tmp_path):
    (tmp_path / "show.txt").write_text("[show]\n")
    (tmp_path / "token").write_text("x\n")
    os.link(tmp_path / "token", tmp_path / "alias.md")
    cfg = {"_root": tmp_path, "_path": tmp_path / "show.txt", "station": {"token_file": "token"}}
    assert ui_setup.inside(cfg, "show.txt") is None
    assert ui_setup.inside(cfg, "alias.md") is None
    assert ui_setup.inside(cfg, "notes.md") == "notes.md"


def test_escaped_logins_in_the_config_are_found(desk):
    touch_config(desk, 'api = "http://127.0.0.1', 'api = "http://u:p\\u0040127.0.0.1')
    assert desk.get("/api/ui/setup/file?file=config")[0] == 409


def test_report_redaction_keeps_the_structure():
    from crosstalk import check, http
    http.register_secret("hunter2hunter2")
    out = check._redacted({"BYPASS": {"detail": "pass: hunter2hunter2", "n": 3}, "rows": ["token=abc"]})
    assert out["BYPASS"]["n"] == 3 and "hunter2hunter2" not in json.dumps(out)
    json.loads(json.dumps(out))


def test_a_malformed_report_never_breaks_the_session(desk, tmp_path):
    desk.run({"action": "selfcheck"})
    rep = tmp_path / "ui-jobs" / "setup-check.json"
    body = json.loads(rep.read_text())
    body["rows"] = 5
    rep.write_text(json.dumps(body))
    assert desk.get("/api/ui/session")[0] == 200
    assert not desk.get("/api/ui/setup")[1]["checks"]["check"]["reported"]


def test_a_note_remapped_while_open_is_not_saved(desk, tmp_path):
    f = desk.get("/api/ui/setup/file?file=note:ANCHOR")[1]
    touch_config(desk, 'soul_file = "cast/a.md"', 'soul_file = "cast/g.md"')
    code, out = desk.post("/api/ui/setup/file", {"file": "note:ANCHOR", "name": f["name"], "text": "mine\n",
                                                 "version": f["version"]})
    assert code == 409
    assert (tmp_path / "cast" / "g.md").read_text().startswith("The guest")


def test_a_paired_token_works_for_the_checks(desk):
    touch_config(desk, 'air_token_file = "token"', 'air_token_file = "air.token"')
    assert desk.run(pair(desk, "air", "123456"))["code"] == 0
    job = desk.run({"action": "aircheck"})
    assert job["code"] == 0, job["output"]


def test_a_take_changed_after_the_check_doesnt_play(desk, tmp_path):
    desk.run({"action": "say", "line": "Hello."})
    (tmp_path / "check-voices" / "anchor.wav").write_bytes(b"RIFF something else entirely")
    h = next(h for h in desk.get("/api/ui/setup")[1]["hosts"] if h["tag"] == "ANCHOR")
    assert h["take"] is None
    assert desk.get("/api/ui/take?tag=ANCHOR")[0] == 404


def test_an_unreadable_newest_run_hides_older_answers(desk, tmp_path):
    desk.run({"action": "selfcheck"})
    (tmp_path / "ui-jobs" / "29991231-235959-999-selfcheck.json").write_text("{not json")
    assert not desk.get("/api/ui/setup")[1]["checks"]["check"]["reported"]


def test_an_empty_or_blank_token_file_is_never_used(desk, tmp_path):
    (tmp_path / "token").write_text("  \n")
    g = desk.get("/api/ui/setup")[1]
    assert all("empty" in r["state"] for r in g["logins"])
    with pytest.raises(SystemExit):
        config.auth_header(config.load(desk.cfg["_path"]), "prep")


def test_a_note_under_an_unknown_home_never_breaks_the_page(desk):
    touch_config(desk, 'soul_file = "cast/a.md"', 'soul_file = "~nosuchuser_xyz/a.md"')
    assert desk.get("/api/ui/session")[0] == 200
    assert desk.get("/api/ui/setup")[0] == 200


# ---- the review's findings (second confirm pass)

def test_login_files_never_move_from_the_page_even_before_pairing(bare):
    b = bare()
    b.post("/api/ui/setup/start", {})
    f = b.get("/api/ui/setup/file?file=config")[1]
    text = f["text"].replace('token_file = "secrets/prep.token"', 'token_file = "notes/prep.token"', 1)
    assert text != f["text"]
    code, out = b.post("/api/ui/setup/file", {"file": "config", "name": "crosstalk.toml", "text": text,
                                              "version": f["version"]})
    assert code == 400 and "holds a login" in out["error"]


def test_where_logins_go_is_locked_while_a_pairing_runs(bare):
    b = bare()
    b.post("/api/ui/setup/start", {})
    f = b.get("/api/ui/setup/file?file=config")[1]
    text = f["text"].replace("http://127.0.0.1:7700/api", "http://127.0.0.1:7711/api", 1)
    b.st.jobs.current = {"action": "pair", "ended": None, "label": "Pair the air token"}
    try:
        code, out = b.post("/api/ui/setup/file", {"file": "config", "name": "crosstalk.toml", "text": text,
                                                  "version": f["version"]})
    finally:
        b.st.jobs.current = None
    assert code == 400 and "station.api" in out["error"]


@pytest.mark.parametrize("dest", ["air.tok", "episodes/air.token"])
def test_the_page_pairs_only_into_a_token_file_outside_the_episodes(desk, dest):
    touch_config(desk, 'air_token_file = "token"', f'air_token_file = "{dest}"')
    code, out = desk.post("/api/ui/action", pair(desk, "air", "123456"))
    assert code == 400 and ".token" in out["error"]
    assert desk.station.paired == []


def test_a_save_must_name_the_file_it_opened(desk, tmp_path):
    (tmp_path / "cast" / "a2.md").write_text((tmp_path / "cast" / "a.md").read_text())   # same contents
    f = desk.get("/api/ui/setup/file?file=note:ANCHOR")[1]
    touch_config(desk, 'soul_file = "cast/a.md"', 'soul_file = "cast/a2.md"')
    for name in (f["name"], None):
        body = {"file": "note:ANCHOR", "text": "mine\n", "version": f["version"]}
        if name:
            body["name"] = name
        assert desk.post("/api/ui/setup/file", body)[0] == 409
    assert (tmp_path / "cast" / "a2.md").read_text().startswith("The anchor")


def test_pairing_survives_an_odd_scopes_answer(desk):
    touch_config(desk, 'air_token_file = "token"', 'air_token_file = "air.token"')
    desk.station.pair_scopes = "air"
    job = desk.run(pair(desk, "air", "123456"))
    assert job["code"] == 0, job["output"]
    assert (desk.cfg["_root"] / "air.token").is_file()


def test_a_paired_prep_token_works_for_the_checks(desk):
    touch_config(desk, '\ntoken_file = "token"\n', '\ntoken_file = "prep.token"\n')
    desk.station.pair_scopes = ["admin"]
    assert desk.run(pair(desk, "prep", "123456"))["code"] == 0
    job = desk.run({"action": "selfcheck"})
    assert job["code"] == 0, job["output"]


def test_a_config_save_of_the_wrong_shape_is_saved_with_its_problem(desk):
    f = desk.get("/api/ui/setup/file?file=config")[1]
    text = "show = 3\n" + f["text"].replace("[show]\n", "[show_old]\n", 1)
    code, out = desk.post("/api/ui/setup/file", {"file": "config", "name": "crosstalk.toml", "text": text,
                                                 "version": f["version"]})
    assert code == 200 and "[show] must be a table" in out["problem"]


def test_a_login_file_under_an_unknown_home_keeps_setup_open(desk):
    touch_config(desk, 'air_token_file = "token"', 'air_token_file = "~nosuchuser_xyz/air.token"')
    g = desk.get("/api/ui/setup")
    assert g[0] == 200 and "no such home" in g[1]["logins"][1]["state"]
    assert desk.get("/api/ui/setup/file?file=config")[0] == 200


def test_a_note_path_through_a_link_is_refused_in_a_config_save(desk, tmp_path):
    (tmp_path / "outside.md").write_text("x")
    os.symlink(tmp_path / "outside.md", tmp_path / "cast" / "link.md")
    f = desk.get("/api/ui/setup/file?file=config")[1]
    text = f["text"].replace('soul_file = "cast/a.md"', 'soul_file = "cast/link.md"')
    code, out = desk.post("/api/ui/setup/file", {"file": "config", "name": "crosstalk.toml", "text": text,
                                                 "version": f["version"]})
    assert code == 400 and "soul_file" in out["error"]


def test_the_pages_own_password_file_is_never_a_note(tmp_path):
    cfg = {"_root": tmp_path, "_path": tmp_path / "crosstalk.toml"}
    (tmp_path / "pw.md").write_text("hash")
    assert ui_setup.inside(cfg, "pw.md", [tmp_path / "pw.md"]) is None


def test_a_report_row_of_the_wrong_type_never_breaks_setup(desk, tmp_path):
    desk.run({"action": "aircheck"})
    rep = tmp_path / "ui-jobs" / "setup-air-check.json"
    body = json.loads(rep.read_text())
    body["rows"][0]["key"] = [1]
    rep.write_text(json.dumps(body))
    code, g = desk.get("/api/ui/setup")
    assert code == 200 and not g["checks"]["aircheck"]["reported"]


def test_escaped_logins_are_found_in_a_config_that_doesnt_parse(bare):
    b = bare('[station\napi = "http://u:p\\u0040127.0.0.1"\n')
    assert b.get("/api/ui/setup/file?file=config")[0] == 409


# ---- the review's findings (third confirm pass)

def test_no_pairing_while_the_config_on_disk_is_refused(desk):
    touch_config(desk, 'air_token_file = "token"', 'air_token_file = "air.token"')
    desk.get("/api/ui/setup")
    desk.st.config_problem = "[ui] password_file now names another file: restart crosstalk ui"
    code, out = desk.post("/api/ui/action", pair(desk, "air", "123456"))
    assert code == 400 and "doesn't load" in out["error"] and desk.station.paired == []


def test_pair_writes_only_where_the_page_checked(desk, tmp_path):
    touch_config(desk, 'air_token_file = "token"', 'air_token_file = "air.token"')
    env = dict(os.environ, PYTHONPATH=str(KIT), CROSSTALK_PAIR_DEST=str(tmp_path / "elsewhere.token"))
    p = subprocess.run([sys.executable, "-m", "crosstalk", "pair", "air", "--config", str(desk.cfg["_path"])],
                       input="123456\n", env=env, capture_output=True, text=True, timeout=60)
    assert p.returncode != 0 and "changed since the page checked" in p.stderr
    assert desk.station.paired == [] and not (tmp_path / "air.token").exists()


def test_a_station_token_a_login_cant_carry_is_never_saved(desk, tmp_path):
    touch_config(desk, 'air_token_file = "token"', 'air_token_file = "air.token"')
    desk.station.pair_token = "two words"
    job = desk.run(pair(desk, "air", "123456"))
    assert job["code"] != 0 and not (tmp_path / "air.token").exists()


def test_secret_sounding_fields_are_masked_in_reports():
    from crosstalk import check
    out = check._redacted({"status": "on-air", "password": "p4ss-word-value", "nested": {"api_key": "k-123456"}},
                          mask=True)
    assert out == {"status": "on-air", "password": "***", "nested": {"api_key": "***"}}


def test_a_note_path_with_dot_dot_is_refused(tmp_path):
    (tmp_path / "cast").mkdir()
    (tmp_path / "cast" / "a.md").write_text("x")
    cfg = {"_root": tmp_path, "_path": tmp_path / "crosstalk.toml"}
    assert ui_setup.inside(cfg, "cast/../cast/a.md") is None
    assert ui_setup.inside(cfg, "cast/a.md") == "cast/a.md"


def test_an_air_report_without_its_clock_row_doesnt_count(desk, tmp_path):
    desk.run({"action": "aircheck"})
    rep = tmp_path / "ui-jobs" / "setup-air-check.json"
    body = json.loads(rep.read_text())
    body["rows"] = [r for r in body["rows"] if r["key"] not in ("clock", "air_token")]
    rep.write_text(json.dumps(body))
    assert not desk.get("/api/ui/setup")[1]["checks"]["aircheck"]["reported"]


def test_an_admin_file_under_an_unknown_home_keeps_setup_open(desk):
    touch_config(desk, '\ntoken_file = "token"\n', '\nadmin_env_file = "~nosuchuser_xyz/admin.env"\n')
    code, g = desk.get("/api/ui/setup")
    assert code == 200 and not g["logins"][0]["ok"]


def test_pair_is_not_offered_where_the_page_wont_pair(desk):
    touch_config(desk, 'air_token_file = "token"', 'air_token_file = "air.tok"')
    row = desk.get("/api/ui/setup")[1]["logins"][1]
    assert not row["canPair"] and ".token" in row["state"]


def test_toml_escapes_are_undone_before_looking_for_logins(bare):
    b = bare('[station\nname = "x"\napi = "http://u:p\\u0040h"\nnote = "a\\tb"\n')
    assert b.get("/api/ui/setup/file?file=config")[0] == 409


# ---- the review's findings (fourth confirm pass)

def test_secret_fields_are_masked_whole():
    from crosstalk import check
    out = check._redacted({"auth": {"token": {"value": "abc-123-secret"}}, "cookies": ["c1-secret-value"]}, mask=True)
    assert "abc-123-secret" not in json.dumps(out) and "c1-secret-value" not in json.dumps(out)


def test_a_login_split_across_a_line_continuation_is_found(bare):
    b = bare('[station\napi = """http://u:p\\\n   @127.0.0.1"""\n')
    assert b.get("/api/ui/setup/file?file=config")[0] == 409


def test_a_check_report_missing_its_rows_or_hosts_doesnt_count(desk, tmp_path):
    desk.run({"action": "selfcheck"})
    rep = tmp_path / "ui-jobs" / "setup-check.json"
    body = json.loads(rep.read_text())
    body["rows"], body["hosts"] = [{"name": "x", "ok": True, "result": "ok"}], {}
    rep.write_text(json.dumps(body))
    assert not desk.get("/api/ui/setup")[1]["checks"]["check"]["reported"]


def test_pair_is_not_offered_while_a_reload_is_refused(desk):
    touch_config(desk, 'air_token_file = "token"', 'air_token_file = "air.token"')
    desk.get("/api/ui/setup")
    desk.st.config_problem = "restart crosstalk ui"
    assert not desk.get("/api/ui/setup")[1]["logins"][1]["canPair"]


def test_a_pair_dialog_from_before_the_address_changed_is_refused(bare, tmp_path):
    b = bare()
    b.post("/api/ui/setup/start", {})
    key = b.get("/api/ui/setup")[1]["pairKey"]
    f = b.get("/api/ui/setup/file?file=config")[1]
    text = f["text"].replace("http://127.0.0.1:7700/api", "http://127.0.0.1:7711/api", 1)
    assert b.post("/api/ui/setup/file", {"file": "config", "name": "crosstalk.toml", "text": text,
                                         "version": f["version"]})[0] == 200
    code, out = b.post("/api/ui/action", {"action": "pair", "kind": "air", "code": "123456", "pairKey": key})
    assert code == 400 and "address changed" in out["error"]


def test_pair_sends_the_code_only_to_the_station_the_page_checked(desk, tmp_path):
    touch_config(desk, 'air_token_file = "token"', 'air_token_file = "air.token"')
    env = dict(os.environ, PYTHONPATH=str(KIT), CROSSTALK_PAIR_API="http://127.0.0.1:1/api")
    p = subprocess.run([sys.executable, "-m", "crosstalk", "pair", "air", "--config", str(desk.cfg["_path"])],
                       input="123456\n", env=env, capture_output=True, text=True, timeout=60)
    assert p.returncode != 0 and "address changed" in p.stderr and desk.station.paired == []


def test_tokens_a_login_cant_carry_are_not_ready(desk, tmp_path, monkeypatch):
    (tmp_path / "token").write_text(f"Bearer {TOKEN}\n")
    g = desk.get("/api/ui/setup")[1]
    assert not g["logins"][0]["ok"] and "Bearer" in g["logins"][0]["state"]
    monkeypatch.setenv("SUBWAVE_AIR_TOKEN", "two words")
    assert not desk.get("/api/ui/setup")[1]["logins"][1]["ok"]


def test_a_note_under_an_unknown_home_is_not_editable(tmp_path):
    cfg = {"_root": tmp_path, "_path": tmp_path / "crosstalk.toml"}
    assert ui_setup.inside(cfg, "~nosuchuser_xyz/a.md") is None


def test_a_nul_in_a_login_path_is_a_config_problem(desk):
    touch_config(desk, 'air_token_file = "token"', 'air_token_file = "a\\u0000b.token"')
    g = desk.get("/api/ui/setup")
    assert g[0] == 200 and "NUL" in (g[1]["configProblem"] or "")


# ---- the review's findings (fifth confirm pass)

def test_a_note_path_is_judged_where_the_writer_reads_it(tmp_path):
    cfg = {"_root": tmp_path, "_path": tmp_path / "crosstalk.toml"}
    assert ui_setup.inside(cfg, "./~/Documents/station.txt") is None
    assert ui_setup.inside(cfg, "./cast/a.md") == "cast/a.md"


def test_a_host_tag_that_sounds_secret_keeps_its_report(desk, tmp_path):
    touch_config(desk, "[cast.GUEST]", "[cast.COOKIE]")
    touch_config(desk, 'default_panel = ["GUEST"]', 'default_panel = ["COOKIE"]')
    job = desk.run({"action": "selfcheck"})
    assert job["code"] == 0, job["output"]
    g = desk.get("/api/ui/setup")[1]
    assert g["checks"]["check"]["reported"] and any(h["tag"] == "COOKIE" and h["voiceOk"] for h in g["hosts"])


def test_check_fails_when_the_writer_key_isnt_set(desk):
    touch_config(desk, 'model = "test"', 'model = "test"\napi_key_env = "CROSSTALK_TEST_KEY_UNSET"')
    job = desk.run({"action": "selfcheck"})
    assert job["code"] == 1 and "isn't set" in job["output"] and "CROSSTALK_TEST_KEY_UNSET" not in job["output"]


def test_a_secret_that_matches_a_field_name_never_breaks_setup(desk, monkeypatch):
    monkeypatch.setenv("SUBWAVE_ADMIN_USER", "admin")
    monkeypatch.setenv("SUBWAVE_ADMIN_PASS", "station")
    code, g = desk.get("/api/ui/setup")
    assert code == 200 and isinstance(g["station"], list)


def test_a_url_login_with_a_space_is_found_in_broken_toml(bare):
    b = bare('[station\napi = "http://user:pass word@127.0.0.1/api"\n')
    assert b.get("/api/ui/setup/file?file=config")[0] == 409


def test_a_check_report_without_its_voice_rows_doesnt_count(desk, tmp_path):
    desk.run({"action": "selfcheck"})
    rep = tmp_path / "ui-jobs" / "setup-check.json"
    body = json.loads(rep.read_text())
    body["rows"] = [r for r in body["rows"] if not r["name"].startswith("voice ")]
    rep.write_text(json.dumps(body))
    assert not desk.get("/api/ui/setup")[1]["checks"]["check"]["reported"]


# ---- the review's findings (sixth confirm pass)

def test_a_key_pasted_where_its_name_goes_is_never_echoed(desk, tmp_path):
    touch_config(desk, 'model = "test"', 'model = "test"\napi_key_env = "sk-pasted-key-value-123"')
    job = desk.run({"action": "selfcheck"})
    assert job["code"] == 1 and "sk-pasted-key-value-123" not in job["output"]
    rep = tmp_path / "ui-jobs" / "setup-check.json"
    assert not rep.exists() or "sk-pasted-key-value-123" not in rep.read_text()
    code, out = desk.get("/api/ui/setup/file?file=config")
    assert code == 409 and "sk-pasted-key-value-123" not in json.dumps(out)
    assert "sk-pasted-key-value-123" not in json.dumps(desk.get("/api/ui/setup")[1])


@pytest.mark.parametrize("where", [".", "./"])
def test_a_note_named_as_a_folder_dot_never_breaks_setup(desk, where):
    touch_config(desk, 'soul_file = "cast/a.md"', f'soul_file = "{where}"')
    assert desk.get("/api/ui/session")[0] == 200 and desk.get("/api/ui/setup")[0] == 200


def test_check_fails_without_a_writer_model(desk):
    touch_config(desk, 'model = "test"', 'model = ""')
    job = desk.run({"action": "selfcheck"})
    assert job["code"] == 1 and "writer.model" in job["output"]


def test_check_fails_on_an_unknown_voice_backend(desk):
    touch_config(desk, "[writer]", '[voice]\nbackend = "subawve"\n\n[writer]')
    job = desk.run({"action": "selfcheck"})
    assert job["code"] == 1 and "subawve" in job["output"]


def test_a_note_that_is_a_folder_fails_the_check(desk, tmp_path):
    (tmp_path / "cast" / "dir.md").mkdir()
    touch_config(desk, 'soul_file = "cast/a.md"', 'soul_file = "cast/dir.md"')
    job = desk.run({"action": "selfcheck"})
    assert job["code"] == 1 and "not a file" in job["output"]


def test_the_config_step_needs_latest_start_to_match(desk):
    touch_config(desk, 'latest_start = ["12:05:00", "12:20:00"]', 'latest_start = ["12:05:00"]')
    g = desk.get("/api/ui/setup")[1]
    assert not next(r for r in g["config"] if r["key"] == "air.latest_start")["ok"] and not g["steps"][1]


def test_a_url_login_with_an_apostrophe_is_found_in_broken_toml(bare):
    b = bare("[station\napi = \"http://user:it's@127.0.0.1/api\"\n")
    assert b.get("/api/ui/setup/file?file=config")[0] == 409


def test_a_check_report_with_an_empty_host_record_doesnt_count(desk, tmp_path):
    desk.run({"action": "selfcheck"})
    rep = tmp_path / "ui-jobs" / "setup-check.json"
    body = json.loads(rep.read_text())
    body["hosts"]["ANCHOR"] = {}
    rep.write_text(json.dumps(body))
    assert not desk.get("/api/ui/setup")[1]["checks"]["check"]["reported"]


# ---- the review's findings (seventh pass)

@pytest.mark.parametrize("key", ["ears", "voice"])
def test_a_service_address_must_be_http(desk, key):
    touch_config(desk, "[writer]", f'[{key}]\nurl = "file:///etc/hostname"\n\n[writer]')
    g = desk.get("/api/ui/setup")[1]
    assert "http" in (g["configProblem"] or "")


def test_the_kit_never_opens_a_non_http_url():
    from crosstalk import http
    with pytest.raises(http.HTTPFailure):
        http.call("GET", "file:///etc/hostname")


def test_an_escaped_quote_in_a_url_password_is_found(bare):
    b = bare('[station\napi = "http://u:p\\"q@127.0.0.1/api"\n')
    assert b.get("/api/ui/setup/file?file=config")[0] == 409


def test_a_key_in_a_url_query_is_neither_shown_nor_edited(desk):
    touch_config(desk, '/v1/chat/completions"', '/v1/chat/completions?api_key=sk-query-secret-999"')
    g = desk.get("/api/ui/setup")[1]
    assert "sk-query-secret-999" not in json.dumps(g)
    code, out = desk.get("/api/ui/setup/file?file=config")
    assert code == 409 and "sk-query-secret-999" not in json.dumps(out)


def test_a_latest_start_before_its_part_is_not_ready(desk):
    touch_config(desk, 'latest_start = ["12:05:00", "12:20:00"]', 'latest_start = ["11:55:00", "12:20:00"]')
    g = desk.get("/api/ui/setup")[1]
    assert not next(r for r in g["config"] if r["key"] == "air.latest_start")["ok"]


def test_check_fails_on_a_blank_writer_model(desk):
    touch_config(desk, 'model = "test"', 'model = "   "')
    assert desk.run({"action": "selfcheck"})["code"] == 1


def test_a_check_report_with_a_null_host_doesnt_count(desk, tmp_path):
    desk.run({"action": "selfcheck"})
    rep = tmp_path / "ui-jobs" / "setup-check.json"
    body = json.loads(rep.read_text())
    body["hosts"]["ANCHOR"] = None
    rep.write_text(json.dumps(body))
    code, g = desk.get("/api/ui/setup")
    assert code == 200 and not g["checks"]["check"]["reported"]


# ---- the review's findings (eighth pass)

def test_an_http_error_never_carries_the_query():
    from crosstalk import http
    e = http.HTTPFailure("GET", "http://h/v1/models?api_key=sk-q-123456", 401, "unauthorized")
    assert "sk-q-123456" not in str(e)


def test_a_login_in_the_writer_url_never_reaches_the_check_output(desk, tmp_path):
    touch_config(desk, 'url = "http://127.0.0.1', 'url = "http://u:pw-in-url-999@127.0.0.1')
    job = desk.run({"action": "selfcheck"})
    assert "pw-in-url-999" not in job["output"]
    rep = tmp_path / "ui-jobs" / "setup-check.json"
    assert not rep.exists() or "pw-in-url-999" not in rep.read_text()


@pytest.mark.parametrize("line", ['api_key = "sk-direct-123"', 'admin_password = "hunter2hunter2"'])
def test_a_secret_typed_into_the_config_is_not_shown(desk, line):
    touch_config(desk, "[writer]\n", f"[writer]\n{line}\n")
    code, out = desk.get("/api/ui/setup/file?file=config")
    assert code == 409 and "sk-direct-123" not in json.dumps(out) and "hunter2hunter2" not in json.dumps(out)


def test_a_token_pasted_as_a_file_name_is_hidden(desk):
    touch_config(desk, 'air_token_file = "token"', 'air_token_file = "swtPastedTokenValue12345"')
    g = desk.get("/api/ui/setup")[1]
    assert "swtPastedTokenValue12345" not in json.dumps(g)
    assert desk.get("/api/ui/setup/file?file=config")[0] == 409


@pytest.mark.parametrize("times,latest", [('["12:00:00", "11:00:00"]', '["12:05:00", "12:20:00"]'),
                                          ('["12:00:00", "25:00:00"]', '["12:05:00", "25:10:00"]')])
def test_part_times_must_be_real_and_in_order(desk, times, latest):
    touch_config(desk, 'part_times = ["12:00:00", "12:15:00"]', f"part_times = {times}")
    touch_config(desk, 'latest_start = ["12:05:00", "12:20:00"]', f"latest_start = {latest}")
    g = desk.get("/api/ui/setup")[1]
    assert not next(r for r in g["config"] if r["key"] == "air.latest_start")["ok"]


def test_a_report_that_says_passed_with_a_failed_row_doesnt_count(desk, tmp_path):
    desk.run({"action": "selfcheck"})
    rep = tmp_path / "ui-jobs" / "setup-check.json"
    body = json.loads(rep.read_text())
    body["rows"][0]["ok"] = False
    rep.write_text(json.dumps(body))
    assert not desk.get("/api/ui/setup")[1]["checks"]["check"]["reported"]
