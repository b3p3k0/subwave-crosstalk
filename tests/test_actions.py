# SPDX-License-Identifier: GPL-3.0-or-later
"""The page's actions (U5): each runs its CLI command against the test station; the editor; Human in the loop.
Nothing here presses a part."""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from crosstalk import air, config
from crosstalk.ui import editor, jobs as ui_jobs, server as ui
from station import TOKEN, Station, make_server
from test_today import Page

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "episode"
DAY = "2031-05-06"


class Desk(Page):
    """The page, with a real config file pointing at the test station."""

    def __init__(self, tmp_path, gate=False):
        self.station = Station(show="s_xt", personas=("p_anchor", "p_guest"))
        self.station_srv = make_server(self.station)
        port = self.station_srv.server_address[1]
        (tmp_path / "cast").mkdir()
        (tmp_path / "cast" / "a.md").write_text("The anchor. Calm.\n")
        (tmp_path / "cast" / "g.md").write_text("The guest. Quick.\n")
        (tmp_path / "token").write_text(TOKEN + "\n")
        (tmp_path / "token").chmod(0o600)
        (tmp_path / "crosstalk.toml").write_text(f'''
[station]
name = "Test FM"
api = "http://127.0.0.1:{port}/api"
token_file = "token"
air_token_file = "token"
[show]
name = "Crosstalk"
anchor = "ANCHOR"
show_id = "s_xt"
default_panel = ["GUEST"]
[cast.ANCHOR]
name = "Ann Anchor"
persona = "p_anchor"
soul_file = "cast/a.md"
[cast.GUEST]
name = "Gus Guest"
persona = "p_guest"
soul_file = "cast/g.md"
[writer]
url = "http://127.0.0.1:{port}/v1/chat/completions"
model = "test"
[air]
timezone = "UTC"
part_times = ["12:00:00", "12:15:00"]
latest_start = ["12:05:00", "12:20:00"]
human_in_the_loop = {"true" if gate else "false"}
[ui]
password_file = "ui-password"
episodes = "episodes"
''')
        pwf = tmp_path / "ui-password"
        pwf.write_text(ui.hash_password("pw") + "\n")
        pwf.chmod(0o600)
        self.cfg = config.load(tmp_path / "crosstalk.toml")
        self.root = tmp_path / "episodes"
        self.root.mkdir()
        self.srv, self.st = ui.make_server(self.cfg, "127.0.0.1", 0, (), self.root)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.auth = f"127.0.0.1:{self.port}"
        self.cookie, self.csrf = self.sign_in()

    def post(self, path, body):
        return self.req("POST", path, body, self.cookie, self.csrf)

    def get(self, path):
        return self.req("GET", path, cookie=self.cookie)

    def run(self, body, timeout=60):
        """Start an action and wait for it to end; returns the finished job with its output."""
        code, out = self.post("/api/ui/action", body)
        assert code == 200, out
        name = out["job"]["name"]
        deadline = time.time() + timeout
        while time.time() < deadline:
            job = self.get(f"/api/ui/job?name={name}")[1]
            if not job["running"]:
                return job
            time.sleep(0.2)
        raise AssertionError(f"{name} still running")

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.station_srv.shutdown()


SECRET_ENV = ("SUBWAVE_TOKEN", "SUBWAVE_AIR_TOKEN", "SUBWAVE_ADMIN_USER", "SUBWAVE_ADMIN_PASS", "CROSSTALK_CONFIG")


@pytest.fixture
def desk(tmp_path, monkeypatch):
    for k in SECRET_ENV:
        monkeypatch.delenv(k, raising=False)
    d = Desk(tmp_path)
    yield d
    d.close()


@pytest.fixture
def gated(tmp_path, monkeypatch):
    for k in SECRET_ENV:
        monkeypatch.delenv(k, raising=False)
    d = Desk(tmp_path, gate=True)
    yield d
    d.close()


def sha(path):
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tone(path, secs=1):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=f=440:d={secs}", "-ac", "1",
                    "-ar", "24000", str(path)], check=True)


def recorded(root, day=DAY, parts=2):
    ep = root / day
    for sub in ("plans", "writing", "script", "review", "audio", "air"):
        (ep / sub).mkdir(parents=True, exist_ok=True)
    for n in range(1, parts + 1):
        tone(ep / "audio" / f"part{n}" / "upload.flac")
    return ep


# ---------------------------------------------------------------- actions run the CLI

def test_new_episode_runs_crosstalk_new(desk):
    job = desk.run({"action": "new", "date": DAY, "fromExample": True})
    assert job["code"] == 0, job["output"]
    assert job["command"].startswith("python3 -m crosstalk new 2031-05-06 --root")
    assert "made" in job["output"]
    ep = desk.root / DAY
    assert (ep / "PLAN.md").is_file() and (ep / "plans" / "part1.json").is_file()
    assert desk.post("/api/ui/action", {"action": "new", "date": DAY})[0] == 400      # exists now
    assert desk.post("/api/ui/action", {"action": "new", "date": "2031-02-30"})[0] == 400


def test_write_drafts_a_part_with_the_writer(desk):
    ep = desk.root / DAY
    (ep / "plans").mkdir(parents=True)
    (ep / "plans" / "part1.json").write_text(json.dumps({
        "part": "part1", "minutes": 1, "panel": ["GUEST"], "brief": "Open the show.",
        "facts": "T-1 The test is a test. (Test)\nT-2 Tests pass. (Test)"}))
    job = desk.run({"action": "write", "episode": DAY, "part": 1, "seed": 7})
    assert job["code"] == 0, job["output"]
    draft = (ep / "writing" / "part1-s7.txt").read_text()
    assert draft.startswith("ANCHOR:") and "[T-1]" in draft and "GUEST:" in draft
    assert desk.station.drafts == 1
    assert desk.post("/api/ui/action", {"action": "write", "episode": DAY, "part": 2})[0] == 400   # no plan


def test_record_renders_a_script_with_the_station_voices(desk):
    ep = desk.root / DAY
    (ep / "script").mkdir(parents=True)
    (ep / "script" / "part1.txt").write_text("ANCHOR: Hello there. [T-1]\n\nGUEST: Hi.\n")
    job = desk.run({"action": "record", "episode": DAY, "part": 1}, timeout=120)
    assert job["code"] == 0, job["output"]
    assert (ep / "audio" / "part1" / "upload.flac").is_file()
    assert json.loads((ep / "audio" / "part1" / "report.json").read_text())["summary"]["sentences"] == 2
    assert desk.station.previews == 2


def test_upload_dry_run_and_cleanup_press_nothing(desk):
    recorded(desk.root)
    assert desk.run({"action": "check", "episode": DAY})["code"] == 0
    up = desk.run({"action": "upload", "episode": DAY})
    assert up["code"] == 0, up["output"]
    assert len(desk.station.jingles) == 2
    dry = desk.run({"action": "dryrun", "episode": DAY})
    assert "dry run: ok" in dry["output"], dry["output"]
    gone = desk.run({"action": "cleanup", "episode": DAY})
    assert gone["code"] == 0 and desk.station.jingles == {}
    assert desk.station.presses == [] and not (desk.root / DAY / "air" / "pressed.json").exists()


def test_sources_page_lands_in_the_episodes_site_folder(desk):
    ep = desk.root / DAY
    (ep / "script").mkdir(parents=True)
    (ep / "script" / "part1.txt").write_text("ANCHOR: Hello there. [T-1]\n")
    job = desk.run({"action": "sources", "episode": DAY, "noAudio": True, "title": "Test, a day"})
    assert job["code"] == 0, job["output"]
    assert (ep / "site" / "transcript.txt").read_text().startswith("Test, a day")


def test_a_failing_command_shows_its_error_and_code(desk):
    recorded(desk.root, parts=0)
    job = desk.run({"action": "upload", "episode": DAY})
    assert job["code"] == 1 and "no parts" in job["output"]


def slow(jobs, secs=60):
    jobs._argv = lambda args, config: [sys.executable, "-c", f"import time; time.sleep({secs})"]


def test_one_action_at_a_time_and_cancel_tidies_up(desk):
    (desk.root / DAY).mkdir()
    slow(desk.st.jobs)
    code, out = desk.post("/api/ui/action", {"action": "check", "episode": DAY})
    assert code == 200
    name = out["job"]["name"]
    code, out = desk.post("/api/ui/action", {"action": "check", "episode": DAY})
    assert code == 409 and "still running" in out["error"]
    assert desk.get("/api/ui/jobs")[1]["running"]["name"] == name
    assert desk.post("/api/ui/cancel", {"name": name})[0] == 200
    deadline = time.time() + 10
    while desk.st.jobs.running() and time.time() < deadline:
        time.sleep(0.1)
    done = desk.get(f"/api/ui/job?name={name}")[1]
    assert not done["running"] and done["cancelled"] and done["code"] != 0
    assert desk.post("/api/ui/cancel", {"name": name})[0] == 409


def test_actions_need_the_page_token(desk):
    assert desk.req("POST", "/api/ui/action", {"action": "check", "episode": DAY}, desk.cookie)[0] == 403
    assert desk.req("POST", "/api/ui/action", {"action": "check"}, None, None)[0] in (401, 403)


GOOD_PLAN = {"part": "part1", "minutes": 1, "panel": ["GUEST"], "brief": "Open.", "facts": "T-1 A fact. (Test)"}


@pytest.mark.parametrize("body,code,says", [
    ({"action": "rm", "episode": DAY}, 400, "no such action"),
    ({"action": "write", "episode": DAY, "part": True}, 400, "which part"),
    ({"action": "write", "episode": DAY, "part": 99}, 400, "which part"),
    ({"action": "record", "episode": "../x", "part": 1}, 404, "no such episode"),
    ({"action": "new", "date": "../../tmp"}, 400, "YYYY-MM-DD"),
    ({"action": "sources", "episode": DAY, "title": "two\nlines"}, 400, "one line"),
    ({"action": "write", "episode": DAY, "part": 1, "seed": -1}, 400, "whole number"),
])
def test_bad_actions_are_refused(desk, body, code, says):
    ep = desk.root / DAY
    (ep / "plans").mkdir(parents=True)
    (ep / "plans" / "part1.json").write_text(json.dumps(GOOD_PLAN))
    (ep / "script").mkdir()
    (ep / "script" / "part1.txt").write_text("ANCHOR: Hi.\n")
    (desk.root.parent / "x" / "script").mkdir(parents=True, exist_ok=True)      # "../x" exists: refused by name
    (desk.root.parent / "x" / "script" / "part1.txt").write_text("ANCHOR: Hi.\n")
    got, out = desk.post("/api/ui/action", body)
    assert got == code and says in out["error"]
    assert desk.st.jobs.running() is None


def test_write_refuses_a_plan_whose_part_name_could_steer_its_files(desk):
    ep = desk.root / DAY
    (ep / "plans").mkdir(parents=True)
    (ep / "plans" / "part1.json").write_text(json.dumps(dict(GOOD_PLAN, part="../../escape")))
    code, out = desk.post("/api/ui/action", {"action": "write", "episode": DAY, "part": 1})
    assert code == 400 and '"part" must be "part1"' in out["error"]


def test_write_never_reuses_a_seed(desk):
    ep = desk.root / DAY
    (ep / "plans").mkdir(parents=True)
    (ep / "plans" / "part1.json").write_text(json.dumps(GOOD_PLAN))
    (ep / "writing").mkdir()
    (ep / "writing" / "part1-s7.txt").write_text("keep me\n")
    code, out = desk.post("/api/ui/action", {"action": "write", "episode": DAY, "part": 1, "seed": 7})
    assert code == 400 and "already has a draft with seed 7" in out["error"]
    assert (ep / "writing" / "part1-s7.txt").read_text() == "keep me\n"


@pytest.mark.parametrize("action,linked", [("write", "writing"), ("record", "audio/part1"), ("sources", "site"),
                                           ("upload", "air"), ("cleanup", "air")])
def test_actions_never_write_through_a_linked_folder(desk, tmp_path, action, linked):
    ep = recorded(desk.root, parts=1)
    (ep / "plans" / "part1.json").write_text(json.dumps(GOOD_PLAN))
    (ep / "script" / "part1.txt").write_text("ANCHOR: Hi. [T-1]\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    target = ep / linked
    if target.exists():
        shutil.rmtree(target)
    target.symlink_to(outside)
    code, out = desk.post("/api/ui/action", {"action": action, "episode": DAY, "part": 1})
    assert code == 400 and "link" in out["error"]
    assert list(outside.iterdir()) == []


def test_history_survives_a_restart_and_an_orphan_is_picked_up(desk, tmp_path):
    ep = desk.root / DAY
    ep.mkdir()
    slow(desk.st.jobs, 30)
    rec = desk.st.jobs.start("check", "Slow", [], DAY)
    again = ui_jobs.Jobs(desk.cfg)                       # a restart of the page
    assert again.running()["name"] == rec["name"]
    assert again.cancel(rec["name"])
    deadline = time.time() + 10
    while again.running() and time.time() < deadline:
        time.sleep(0.2)
    assert again.running() is None
    assert [r["name"] for r in again.history(DAY)] == [rec["name"]]


def test_a_record_left_running_by_a_dead_process_ends_unknown(desk):
    desk.st.jobs._write({"name": "20310506-120000-000-check", "action": "check", "label": "x", "episode": DAY,
                         "command": "x", "started": 1, "ended": None, "code": None, "pid": 2 ** 22 + 1,
                         "ticks": 1, "cancelled": False})
    again = ui_jobs.Jobs(desk.cfg)
    rec = again.record("20310506-120000-000-check")
    assert rec["ended"] and rec["code"] is None and "exit unknown" in rec["note"]


# ---------------------------------------------------------------- the editor

def test_edit_round_trip_and_conflict(desk):
    ep = desk.root / DAY
    (ep / "script").mkdir(parents=True)
    code, f = desk.get(f"/api/ui/file?episode={DAY}&file=script/part1.txt")
    assert code == 200 and f["exists"] is False and f["version"] is None
    code, out = desk.post("/api/ui/file", {"episode": DAY, "file": "script/part1.txt", "text": "ANCHOR: Hi.\r\n",
                                           "version": None})
    assert code == 200
    assert (ep / "script" / "part1.txt").read_bytes() == b"ANCHOR: Hi.\n"
    v1 = out["version"]
    (ep / "script" / "part1.txt").write_text("ANCHOR: The producer changed it.\n")
    code, out = desk.post("/api/ui/file", {"episode": DAY, "file": "script/part1.txt", "text": "mine", "version": v1})
    assert code == 409 and "changed since you opened it" in out["error"]
    assert (ep / "script" / "part1.txt").read_text() == "ANCHOR: The producer changed it.\n"
    assert desk.post("/api/ui/file", {"episode": DAY, "file": "script/part1.txt", "text": "x", "version": None})[0] == 409


def test_a_new_plan_starts_from_the_template_and_must_be_a_plan(desk):
    (desk.root / DAY).mkdir()
    code, f = desk.get(f"/api/ui/file?episode={DAY}&file=plans/part2.json")
    assert code == 200 and not f["exists"]
    plan = json.loads(f["text"])
    assert plan["part"] == "part2" and plan["panel"] == ["GUEST"]
    code, out = desk.post("/api/ui/file", {"episode": DAY, "file": "plans/part2.json", "text": f["text"], "version": None})
    assert code == 400 and "brief" in out["error"]
    plan["brief"] = "Do the thing."
    assert desk.post("/api/ui/file", {"episode": DAY, "file": "plans/part2.json", "text": json.dumps(plan),
                                      "version": None})[0] == 200
    plan["part"] = "part1"
    code, out = desk.post("/api/ui/file", {"episode": DAY, "file": "plans/part3.json", "text": json.dumps(plan),
                                           "version": None})
    assert code == 400 and '"part" must be "part3"' in out["error"]
    code, out = desk.post("/api/ui/file", {"episode": DAY, "file": "plans/part1.json", "text": "{nope", "version": None})
    assert code == 400 and "JSON" in out["error"]


@pytest.mark.parametrize("bad", ['{"part": "part1", "minutes": 4, "brief": "x", "heard": NaN}',
                                 '{"part": "part1", "minutes": 4, "brief": "x", "facts": ["T-1 ok", 7]}',
                                 '{"part": "part1", "minutes": 4, "brief": "x", "facts": {"T-1": "x"}}'])
def test_plans_are_strict(desk, bad):
    (desk.root / DAY).mkdir()
    assert desk.post("/api/ui/file", {"episode": DAY, "file": "plans/part1.json", "text": bad, "version": None})[0] == 400


@pytest.mark.parametrize("name", ["NOTES.md", "../x.md", "plans/part0.json", "plans/part41.json", "air/jingles.json",
                                  "script/part1.txt.bak", "writing/part1-s1.txt", "PLAN.md/", ""])
def test_only_the_editable_files(desk, name):
    (desk.root / DAY).mkdir()
    assert desk.post("/api/ui/file", {"episode": DAY, "file": name, "text": "x", "version": None})[0] == 400
    assert desk.get(f"/api/ui/file?episode={DAY}&file={name}")[0] in (400, 409)


def test_the_editor_never_writes_through_a_link(desk, tmp_path):
    ep = desk.root / DAY
    ep.mkdir()
    outside = tmp_path / "outside.md"
    outside.write_text("keep\n")
    (ep / "PLAN.md").symlink_to(outside)
    assert desk.get(f"/api/ui/file?episode={DAY}&file=PLAN.md")[0] == 409
    assert desk.post("/api/ui/file", {"episode": DAY, "file": "PLAN.md", "text": "x", "version": None})[0] in (400, 409)
    assert outside.read_text() == "keep\n"
    other = tmp_path / "elsewhere"
    other.mkdir()
    (ep / "script").symlink_to(other)
    assert desk.post("/api/ui/file", {"episode": DAY, "file": "script/part1.txt", "text": "x", "version": None})[0] == 400
    assert list(other.iterdir()) == []


def test_big_or_non_utf8_files_are_not_edited(desk):
    ep = desk.root / DAY
    ep.mkdir()
    (ep / "FACTS.md").write_bytes(b"caf\xe9\n")
    assert "UTF-8" in desk.get(f"/api/ui/file?episode={DAY}&file=FACTS.md")[1]["error"]
    big = "x" * (editor.MAX_EDIT + 1)
    assert desk.post("/api/ui/file", {"episode": DAY, "file": "EDIT-NOTES.md", "text": big, "version": None})[0] == 400


# ---------------------------------------------------------------- Human in the loop

def test_gate_off_upload_needs_no_approval(desk):
    recorded(desk.root)
    assert desk.get(f"/api/ui/approval?episode={DAY}")[1]["gate"] is False
    assert desk.run({"action": "upload", "episode": DAY})["code"] == 0


def test_gate_on_upload_waits_for_approval_of_exactly_these_recordings(gated):
    ep = recorded(gated.root)
    job = gated.run({"action": "upload", "episode": DAY})
    assert job["code"] == 1 and "nobody has approved" in job["output"]
    assert gated.station.jingles == {}
    a = gated.get(f"/api/ui/approval?episode={DAY}")[1]
    assert a["gate"] is True and a["approved"] is None and len(a["parts"]) == 2
    assert a["parts"][0]["seconds"] == pytest.approx(1.0, abs=0.1)
    code, out = gated.post("/api/ui/approve", {"episode": DAY, "parts": a["parts"]})
    assert code == 200, out
    assert gated.get(f"/api/ui/approval?episode={DAY}")[1]["problem"] is None
    # A recording changed after approval needs approving again.
    tone(ep / "audio" / "part2" / "upload.flac", secs=2)
    job = gated.run({"action": "upload", "episode": DAY})
    assert job["code"] == 1 and "part(s) 2 changed" in job["output"]
    a = gated.get(f"/api/ui/approval?episode={DAY}")[1]
    assert gated.post("/api/ui/approve", {"episode": DAY, "parts": a["parts"]})[0] == 200
    assert gated.run({"action": "upload", "episode": DAY})["code"] == 0
    assert len(gated.station.jingles) == 2 and gated.station.presses == []
    approved = json.loads((ep / "air" / "approved.json").read_text())["parts"]
    assert sorted(gated.station.received.values()) == sorted(r["sha256"] for r in approved)
    assert sha(ep / "audio" / "part2" / "upload.flac") in gated.station.received.values()


def test_approving_what_you_did_not_see_is_refused(gated):
    ep = recorded(gated.root)
    a = gated.get(f"/api/ui/approval?episode={DAY}")[1]
    tone(ep / "audio" / "part1" / "upload.flac", secs=2)          # changed while the page showed the old one
    code, out = gated.post("/api/ui/approve", {"episode": DAY, "parts": a["parts"]})
    assert code == 409 and "changed while you were looking" in out["error"]
    assert not (ep / "air" / "approved.json").exists()


def test_approve_in_a_terminal_only(gated):
    recorded(gated.root)
    r = subprocess.run([sys.executable, "-m", "crosstalk", "air", "approve", str(gated.root / DAY), "--config",
                        str(gated.cfg["_path"])], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                       cwd=Path(__file__).resolve().parent.parent)
    assert r.returncode == 1 and "run it in a terminal" in r.stderr
    assert not (gated.root / DAY / "air" / "approved.json").exists()


def test_dry_run_says_the_gate_is_waiting(gated):
    recorded(gated.root)
    job = gated.run({"action": "dryrun", "episode": DAY})
    assert "Human in the loop is on" in job["output"]


# ---------------------------------------------------------------- from the U5 review

def test_a_recording_changed_after_the_approval_check_is_not_uploaded(gated, monkeypatch):
    ep = recorded(gated.root)
    a = gated.get(f"/api/ui/approval?episode={DAY}")[1]
    assert gated.post("/api/ui/approve", {"episode": DAY, "parts": a["parts"]})[0] == 200
    real = air.approval_problem

    def then_change(*args, **kw):                 # the producer re-records just after the check
        out = real(*args, **kw)
        tone(ep / "audio" / "part2" / "upload.flac", secs=3)
        return out
    monkeypatch.setattr(air, "approval_problem", then_change)
    monkeypatch.setenv("SUBWAVE_TOKEN", TOKEN)
    with pytest.raises(SystemExit, match="part 2 changed since it was approved"):
        air.cmd_upload(gated.cfg, SimpleNamespace(episode=str(ep), date=None, dry_run=False, today=False))
    assert gated.station.jingles == {}           # part 1 went up, then was taken back


def test_listen_on_approve_plays_the_file_upload_sends(gated):
    ep = recorded(gated.root, parts=1)
    (ep / "audio" / "part1" / "final.mp3").write_bytes(b"an older preview")
    code, body = gated.req("GET", f"/api/ui/part?episode={DAY}&part=1&kind=upload", cookie=gated.cookie)
    assert code == 200 and body == (ep / "audio" / "part1" / "upload.flac").read_bytes()
    (ep / "air" / "part1.flac").write_bytes((ep / "audio" / "part1" / "upload.flac").read_bytes() + b"")
    tone(ep / "air" / "part1.flac", secs=2)      # upload prefers air/partN.flac: so does Listen
    code, body = gated.req("GET", f"/api/ui/part?episode={DAY}&part=1&kind=upload", cookie=gated.cookie)
    assert body == (ep / "air" / "part1.flac").read_bytes()


def test_cancel_during_an_upload_takes_back_what_the_station_kept(desk):
    recorded(desk.root)
    desk.station.upload_delay = 1.5
    code, out = desk.post("/api/ui/action", {"action": "upload", "episode": DAY})
    assert code == 200
    time.sleep(0.6)                               # part 1 is on the station, its answer not back yet
    assert desk.post("/api/ui/cancel", {"name": out["job"]["name"]})[0] == 200
    assert desk.post("/api/ui/cancel", {"name": out["job"]["name"]})[0] == 409     # once is enough
    deadline = time.time() + 20
    while desk.st.jobs.running() and time.time() < deadline:
        time.sleep(0.2)
    job = desk.get(f"/api/ui/job?name={out['job']['name']}")[1]
    assert job["cancelled"] and job["code"] != 0
    assert desk.station.uploads >= 1 and desk.station.jingles == {}
    assert "upload undone" in job["output"]
    assert not (desk.root / DAY / "air" / "jingles.json").exists()


def test_concurrent_saves_from_the_page_never_both_win(desk, monkeypatch):
    (desk.root / DAY).mkdir()
    real = editor._read_at

    def slow(*a):
        out = real(*a)
        time.sleep(0.5)
        return out
    monkeypatch.setattr(editor, "_read_at", slow)
    codes = []
    threads = [threading.Thread(target=lambda t=t: codes.append(desk.post(
        "/api/ui/file", {"episode": DAY, "file": "PLAN.md", "text": t, "version": None})[0])) for t in ("one", "two")]
    [x.start() for x in threads]
    [x.join() for x in threads]
    assert sorted(codes) == [200, 409]


def test_a_folder_swapped_for_a_link_during_a_save_is_not_written_through(desk, tmp_path, monkeypatch):
    ep = desk.root / DAY
    (ep / "script").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    real = editor._read_at

    def swap(*a):
        out = real(*a)
        (ep / "script").rename(ep / "script.real")
        (ep / "script").symlink_to(outside)
        return out
    monkeypatch.setattr(editor, "_read_at", swap)
    assert desk.post("/api/ui/file", {"episode": DAY, "file": "script/part1.txt", "text": "HI: x", "version": None})[0] == 200
    assert list(outside.iterdir()) == []
    assert (ep / "script.real" / "part1.txt").read_text() == "HI: x"


def test_nothing_starts_when_its_record_cannot_be_written(desk, monkeypatch):
    (desk.root / DAY).mkdir()

    def fail(rec):
        raise OSError("disk full")
    launched = []
    monkeypatch.setattr(ui_jobs.subprocess, "Popen", lambda *a, **k: launched.append(a))
    monkeypatch.setattr(desk.st.jobs, "_write", fail)
    code, out = desk.post("/api/ui/action", {"action": "check", "episode": DAY})
    assert code == 409 and "disk full" in out["error"]
    assert launched == [] and desk.st.jobs.running() is None


def test_a_run_whose_pid_cannot_be_recorded_is_stopped_at_once(desk, monkeypatch):
    (desk.root / DAY).mkdir()
    slow(desk.st.jobs)
    real, calls = desk.st.jobs._write, []

    def second_fails(rec):
        calls.append(rec.get("pid"))
        if rec.get("pid") and not rec.get("ended"):
            raise OSError("disk full")
        return real(rec)
    monkeypatch.setattr(desk.st.jobs, "_write", second_fails)
    code, out = desk.post("/api/ui/action", {"action": "check", "episode": DAY})
    assert code == 409
    pid = [c for c in calls if c][0]
    time.sleep(0.2)
    assert ui_jobs._start_ticks(pid) is None or not Path(f"/proc/{pid}").exists()
    assert desk.st.jobs.running() is None


def test_a_linked_jobs_folder_is_refused(desk, tmp_path):
    (desk.root / DAY).mkdir()
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (desk.cfg["_root"] / "ui-jobs").symlink_to(outside)
    assert desk.post("/api/ui/action", {"action": "check", "episode": DAY})[0] == 409
    assert list(outside.iterdir()) == []


def test_a_pid_without_its_start_time_is_never_ours():
    assert not ui_jobs._alive({"pid": os.getpid(), "ticks": None})
    assert ui_jobs._alive({"pid": os.getpid(), "ticks": ui_jobs._start_ticks(os.getpid())})
    assert not ui_jobs._alive({"pid": os.getpid(), "ticks": -1})


def test_station_secrets_never_reach_the_page(desk):
    (desk.root / DAY).mkdir()
    desk.st.jobs._argv = lambda args, config: [sys.executable, "-c", f"print('echoed: {TOKEN}')"]
    job = desk.run({"action": "check", "episode": DAY})
    assert TOKEN not in job["output"] and "echoed: [redacted]" in job["output"]


def test_a_pipe_in_place_of_a_recording_does_not_hang_the_air_tab(gated):
    ep = recorded(gated.root, parts=1)
    (ep / "audio" / "part1" / "upload.flac").unlink()
    os.mkfifo(ep / "audio" / "part1" / "upload.flac")
    t0 = time.time()
    code, a = gated.get(f"/api/ui/approval?episode={DAY}")
    assert time.time() - t0 < 10 and "not a plain file" in a["error"]


def test_the_gate_is_read_as_upload_will_read_it(gated):
    recorded(gated.root, parts=1)
    path = gated.cfg["_path"]
    path.write_text(path.read_text().replace("human_in_the_loop = true", "human_in_the_loop = false"))
    assert gated.get(f"/api/ui/approval?episode={DAY}")[1]["gate"] is False


# ---------------------------------------------------------------- from the U5 confirm pass

def test_cancel_during_the_final_listing_undoes_the_upload(desk):
    recorded(desk.root)
    desk.station.list_delay = 1.5
    code, out = desk.post("/api/ui/action", {"action": "upload", "episode": DAY})
    deadline = time.time() + 10
    while len(desk.station.jingles) < 2 and time.time() < deadline:   # both parts up: it is listing now
        time.sleep(0.05)
    time.sleep(0.3)
    assert desk.post("/api/ui/cancel", {"name": out["job"]["name"]})[0] == 200
    while desk.st.jobs.running() and time.time() < deadline + 20:
        time.sleep(0.2)
    job = desk.get(f"/api/ui/job?name={out['job']['name']}")[1]
    assert job["code"] != 0 and desk.station.jingles == {}
    assert not (desk.root / DAY / "air" / "jingles.json").exists()


def test_a_linked_recording_never_costs_the_upload_already_there(desk, tmp_path):
    ep = recorded(desk.root)
    assert desk.run({"action": "upload", "episode": DAY})["code"] == 0
    before = dict(desk.station.jingles)
    elsewhere = tmp_path / "elsewhere.flac"
    shutil.copy(ep / "audio" / "part2" / "upload.flac", elsewhere)
    (ep / "audio" / "part2" / "upload.flac").unlink()
    (ep / "audio" / "part2" / "upload.flac").symlink_to(elsewhere)
    job = desk.run({"action": "upload", "episode": DAY})
    assert job["code"] == 1 and "link is never followed" in job["output"]
    assert desk.station.jingles == before and (ep / "air" / "jingles.json").exists()


def test_cleanup_works_with_the_audio_folder_archived_behind_a_link(desk, tmp_path):
    ep = recorded(desk.root)
    assert desk.run({"action": "upload", "episode": DAY})["code"] == 0
    shutil.move(ep / "audio", tmp_path / "archive")
    (ep / "audio").symlink_to(tmp_path / "archive")
    assert desk.run({"action": "cleanup", "episode": DAY})["code"] == 0
    assert desk.station.jingles == {}


def test_a_second_cancel_stops_a_stuck_job_even_after_a_restart(desk):
    (desk.root / DAY).mkdir()
    desk.st.jobs._argv = lambda args, config: [
        sys.executable, "-c", "import signal, time; signal.signal(signal.SIGINT, signal.SIG_IGN); time.sleep(60)"]
    rec = desk.st.jobs.start("record", "Stuck", [], DAY)
    time.sleep(0.5)
    assert desk.st.jobs.cancel(rec["name"])
    time.sleep(0.5)
    again = ui_jobs.Jobs(desk.cfg)                 # the page restarts: its kill timer is gone
    assert again.running()["name"] == rec["name"]
    assert not again.cancel(rec["name"])           # a second plain Cancel never kills
    assert again.running()
    assert again.cancel(rec["name"], force=True)   # Stop does
    deadline = time.time() + 10
    while again.running() and time.time() < deadline:
        time.sleep(0.2)
    assert again.running() is None


@pytest.mark.parametrize("action", ["upload", "cleanup"])
def test_upload_and_cleanup_are_never_killed_by_a_second_cancel(desk, action):
    (desk.root / DAY).mkdir()
    slow(desk.st.jobs, 30)
    rec = desk.st.jobs.start(action, action, [], DAY)
    time.sleep(0.3)
    desk.st.jobs.current["cancelled"] = True       # as if the Ctrl-C had gone and it is tidying up
    code, out = desk.post("/api/ui/cancel", {"name": rec["name"], "force": True})
    assert code == 409 and "already cancelling" in out["error"]
    assert desk.st.jobs.proc.poll() is None        # still running: never killed
    desk.st.jobs.proc.kill()


@pytest.mark.parametrize("linked", ["audio/part1/takes", "air/air.log"])
def test_linked_takes_and_air_files_are_refused(desk, tmp_path, linked):
    ep = recorded(desk.root, parts=1)
    (ep / "script" / "part1.txt").write_text("ANCHOR: Hi.\n")
    target = ep / linked
    if target.exists():
        shutil.rmtree(target) if target.is_dir() else target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.symlink_to(tmp_path)
    action = "record" if "takes" in linked else "upload"
    code, out = desk.post("/api/ui/action", {"action": action, "episode": DAY, "part": 1})
    assert code == 400 and "link" in out["error"]


def test_a_cancelled_drafts_seed_is_not_reused_and_random_seeds_avoid_taken_ones(desk, monkeypatch):
    ep = desk.root / DAY
    (ep / "plans").mkdir(parents=True)
    (ep / "plans" / "part1.json").write_text(json.dumps(GOOD_PLAN))
    (ep / "writing").mkdir()
    (ep / "writing" / "request-part1-s9.json").write_text("{}")          # a draft cancelled after its request
    (ep / "writing" / "part1-s10.txt").write_text("keep\n")
    assert desk.post("/api/ui/action", {"action": "write", "episode": DAY, "part": 1, "seed": 9})[0] == 400
    picks = iter([9, 10, 11])                      # the first two random picks are taken
    monkeypatch.setattr(ui.secrets, "randbelow", lambda n: next(picks))
    job = desk.run({"action": "write", "episode": DAY, "part": 1})
    assert job["code"] == 0 and " --seed 11 " in job["command"]
    assert (ep / "writing" / "part1-s10.txt").read_text() == "keep\n"


def test_listen_refuses_a_recording_changed_since_the_page_showed_it(gated):
    ep = recorded(gated.root, parts=1)
    a = gated.get(f"/api/ui/approval?episode={DAY}")[1]
    sha_shown = a["parts"][0]["sha256"]
    assert gated.req("GET", f"/api/ui/part?episode={DAY}&part=1&kind=upload&sha256={sha_shown}", cookie=gated.cookie)[0] == 200
    tone(ep / "audio" / "part1" / "upload.flac", secs=2)
    code, out = gated.req("GET", f"/api/ui/part?episode={DAY}&part=1&kind=upload&sha256={sha_shown}", cookie=gated.cookie)
    assert code == 409 and "changed since the page showed it" in out["error"]


def test_an_encoded_admin_login_is_redacted_too(desk, monkeypatch):
    import base64
    (desk.root / DAY).mkdir()
    monkeypatch.setenv("SUBWAVE_ADMIN_USER", "admin")
    monkeypatch.setenv("SUBWAVE_ADMIN_PASS", "hunter22secret")
    basic = base64.b64encode(b"admin:hunter22secret").decode()
    desk.st.jobs._argv = lambda args, config: [sys.executable, "-c", f"print('Basic {basic} / hunter22secret')"]
    job = desk.run({"action": "check", "episode": DAY})
    assert basic not in job["output"] and "hunter22secret" not in job["output"]


# ---------------------------------------------------------------- from the second confirm pass

def test_cancel_during_the_manifest_write_with_a_refused_delete_keeps_a_record_for_cleanup(desk, monkeypatch):
    import signal as sig
    ep = recorded(desk.root)
    monkeypatch.setenv("SUBWAVE_TOKEN", TOKEN)
    monkeypatch.setenv("SUBWAVE_AIR_TOKEN", TOKEN)
    real, calls = air.write_json, []

    def then_cancel(path, obj):                   # Cancel lands while the manifest is being written
        real(path, obj)
        calls.append(path.name)
        if len(calls) == 1:
            os.kill(os.getpid(), sig.SIGINT)
    monkeypatch.setattr(air, "write_json", then_cancel)
    desk.station.refuse_delete = {"jingle_0001.wav"}
    args = SimpleNamespace(episode=str(ep), date=None, dry_run=False, today=False)
    with pytest.raises(KeyboardInterrupt):
        air.cmd_upload(desk.cfg, args)
    assert list(desk.station.jingles) == ["jingle_0001.wav"]          # part 2 stayed on the station
    m = json.loads((ep / "air" / "jingles.json").read_text())
    assert m["undo_failed"] is True and [p["part"] for p in m["parts"]] == [2]
    with pytest.raises(SystemExit, match="run `air cleanup`"):
        air.cmd_run(desk.cfg, args)
    desk.station.refuse_delete = set()
    assert air.cmd_cleanup(desk.cfg, args) == 0 and desk.station.jingles == {}


def test_a_cancel_during_the_manifest_write_takes_everything_back(desk, monkeypatch):
    import signal as sig
    ep = recorded(desk.root)
    monkeypatch.setenv("SUBWAVE_TOKEN", TOKEN)
    real = air.write_json

    def then_cancel(path, obj):
        real(path, obj)
        os.kill(os.getpid(), sig.SIGINT)
    monkeypatch.setattr(air, "write_json", then_cancel)
    with pytest.raises(KeyboardInterrupt):
        air.cmd_upload(desk.cfg, SimpleNamespace(episode=str(ep), date=None, dry_run=False, today=False))
    assert desk.station.jingles == {} and not (ep / "air" / "jingles.json").exists()


def test_an_upload_whose_pid_cannot_be_recorded_is_cancelled_not_killed(desk, monkeypatch, tmp_path):
    (desk.root / DAY).mkdir()
    marker = tmp_path / "got-ctrl-c"
    desk.st.jobs._argv = lambda args, config: [sys.executable, "-c", (
        "import signal, sys, time\n"
        f"def h(*a): open({str(marker)!r}, 'w').write('yes'); sys.exit(130)\n"
        "signal.signal(signal.SIGINT, h)\n"
        "time.sleep(30)")]
    real = desk.st.jobs._write

    def second_fails(rec):
        if rec.get("pid") and not rec.get("ended") and not rec.get("cancelled"):
            time.sleep(1.5)                        # a slow disk: the upload is already under way when it fails
            raise OSError("disk full")
        return real(rec)
    monkeypatch.setattr(desk.st.jobs, "_write", second_fails)
    code, out = desk.post("/api/ui/action", {"action": "upload", "episode": DAY})
    assert code == 409
    rec = desk.st.jobs.current
    assert rec["cancelled"] and "cancelled at once" in rec["note"]   # a Ctrl-C, so its undo runs
    deadline = time.time() + 10
    while desk.st.jobs.running() and time.time() < deadline:
        time.sleep(0.1)
    assert desk.st.jobs.running() is None
    assert marker.read_text() == "yes"            # it got a Ctrl-C (its undo would run), not a kill


def test_a_secret_stays_hidden_after_it_leaves_the_config(desk, monkeypatch):
    (desk.root / DAY).mkdir()
    monkeypatch.setenv("SUBWAVE_TOKEN", "swt_old_secret_value")
    desk.st.jobs._argv = lambda args, config: [sys.executable, "-c", "print('old: swt_old_secret_value')"]
    job = desk.run({"action": "check", "episode": DAY})
    assert "swt_old_secret_value" not in job["output"]
    monkeypatch.delenv("SUBWAVE_TOKEN")
    again = desk.get(f"/api/ui/job?name={job['name']}")[1]
    assert "swt_old_secret_value" not in again["output"]


def test_cleanup_ignores_markers_it_never_uses(desk, tmp_path):
    ep = recorded(desk.root)
    assert desk.run({"action": "upload", "episode": DAY})["code"] == 0
    (tmp_path / "m.json").write_text("{}")
    (ep / "air" / "sources.json").symlink_to(tmp_path / "m.json")
    assert desk.run({"action": "cleanup", "episode": DAY})["code"] == 0
    assert desk.station.jingles == {}


# ---------------------------------------------------------------- from the third confirm pass

def test_a_refused_undo_and_a_full_disk_still_leave_nothing_armed(desk, monkeypatch):
    import signal as sig
    ep = recorded(desk.root)
    monkeypatch.setenv("SUBWAVE_TOKEN", TOKEN)
    monkeypatch.setenv("SUBWAVE_AIR_TOKEN", TOKEN)
    real, calls = air.write_json, []

    def flaky(path, obj):
        calls.append(path.name)
        if len(calls) == 1:
            real(path, obj)
            os.kill(os.getpid(), sig.SIGINT)        # Cancel during the manifest write
        else:
            raise OSError(28, "No space left on device")
    monkeypatch.setattr(air, "write_json", flaky)
    desk.station.refuse_delete = set(desk.station.jingles) | {"jingle_0000.wav", "jingle_0001.wav"}
    args = SimpleNamespace(episode=str(ep), date=None, dry_run=False, today=False)
    with pytest.raises(KeyboardInterrupt):
        air.cmd_upload(desk.cfg, args)
    assert not (ep / "air" / "jingles.json").exists()           # nothing a run could press
    with pytest.raises(SystemExit, match="nothing uploaded"):
        air.cmd_run(desk.cfg, args)
    assert "remove the files above by hand" in (ep / "air" / "air.log").read_text()


def test_finished_logs_keep_no_secret_on_disk(desk, monkeypatch):
    (desk.root / DAY).mkdir()
    monkeypatch.setenv("SUBWAVE_TOKEN", "swt_disk_secret_value")
    desk.st.jobs._argv = lambda args, config: [sys.executable, "-c", "print('leak: swt_disk_secret_value')"]
    job = desk.run({"action": "check", "episode": DAY})
    raw = (desk.cfg["_root"] / "ui-jobs" / f"{job['name']}.log").read_text()
    assert "swt_disk_secret_value" not in raw and "[redacted]" in raw


def test_sources_refuses_a_linked_air_log(desk, tmp_path):
    ep = desk.root / DAY
    (ep / "script").mkdir(parents=True)
    (ep / "script" / "part1.txt").write_text("ANCHOR: Hi. [T-1]\n")
    (ep / "air").mkdir()
    (tmp_path / "other.log").write_text("")
    (ep / "air" / "air.log").symlink_to(tmp_path / "other.log")
    code, out = desk.post("/api/ui/action", {"action": "sources", "episode": DAY})
    assert code == 400 and "air.log" in out["error"]


def test_a_cancelled_uploads_leftovers_are_not_shown_as_uploaded(desk):
    from crosstalk import episodes
    ep = recorded(desk.root)
    (ep / "air" / "jingles.json").write_text(json.dumps({"air_date": DAY, "undo_failed": True,
                                                          "parts": [{"part": 2, "filename": "j2.wav"}]}))
    st = air.episode_status(ep)
    assert st["uploaded"] is None and st["undo_failed"]
    step = [x for x in episodes.pipeline(ep, 2, [], st) if x["key"] == "upload"][0]
    assert step["done"] is False and "run Clean up" in step["note"]


# ---------------------------------------------------------------- from the fourth confirm pass

def test_when_the_record_cant_be_moved_or_removed_stop_is_written(desk, monkeypatch):
    import signal as sig
    ep = recorded(desk.root)
    monkeypatch.setenv("SUBWAVE_TOKEN", TOKEN)
    monkeypatch.setenv("SUBWAVE_AIR_TOKEN", TOKEN)
    real, calls = air.write_json, []

    def then_cancel(path, obj):
        calls.append(1)
        real(path, obj)
        if len(calls) == 1:
            os.kill(os.getpid(), sig.SIGINT)
    monkeypatch.setattr(air, "write_json", then_cancel)

    def no(*a, **k):
        raise OSError(5, "Input/output error")
    monkeypatch.setattr(Path, "rename", no)
    monkeypatch.setattr(Path, "unlink", no)
    desk.station.refuse_delete = {"jingle_0000.wav", "jingle_0001.wav"}
    args = SimpleNamespace(episode=str(ep), date=None, dry_run=False, today=False)
    with pytest.raises(KeyboardInterrupt):
        air.cmd_upload(desk.cfg, args)
    monkeypatch.undo()
    assert (ep / "air" / "STOP").exists()                       # a run would press nothing
    assert desk.station.presses == []


def test_a_cleaned_up_cancelled_upload_does_not_count_as_uploaded(desk):
    from crosstalk import episodes
    ep = recorded(desk.root)
    (ep / "air" / "jingles.1.removed.json").write_text(json.dumps({"air_date": DAY, "undo_failed": True,
                                                                    "parts": [{"part": 2, "filename": "j2.wav"}]}))
    st = air.episode_status(ep)
    step = [x for x in episodes.pipeline(ep, 2, [], st) if x["key"] == "upload"][0]
    assert step["count"] == 0 and not step["done"]


def test_leftovers_show_on_the_air_tab_and_in_status(desk, capsys):
    ep = recorded(desk.root)
    (ep / "air" / "jingles.json").write_text(json.dumps({"air_date": DAY, "undo_failed": True,
                                                          "parts": [{"part": 2, "filename": "j2.wav"}]}))
    tab = desk.get(f"/api/ui/episode?episode={DAY}&tab=air")[1]
    assert "left 1 part on the station" in tab["error"]
    rows = desk.get("/api/ui/episodes")[1]["episodes"]
    assert "run Clean up" in [r for r in rows if r["episode"] == DAY][0]["status"]
    air.cmd_status(desk.cfg, SimpleNamespace(episode=str(ep)))
    assert "WARNING: A cancelled upload left 1 part" in capsys.readouterr().out


def test_a_bad_config_never_keeps_a_finished_job_running(desk):
    (desk.root / DAY).mkdir()
    path = desk.cfg["_path"]
    path.write_text(path.read_text().replace('token_file = "token"\n', 'token_file = true\n', 1))
    job = desk.run({"action": "check", "episode": DAY})
    assert not job["running"] and desk.st.jobs.running() is None


def test_logs_from_before_a_restart_are_scrubbed_at_start(desk, monkeypatch):
    (desk.root / DAY).mkdir()
    d = desk.cfg["_root"] / "ui-jobs"
    d.mkdir(exist_ok=True)
    name = "20310506-120000-000-check"
    (d / f"{name}.log").write_text(f"old: {TOKEN}\n")
    desk.st.jobs._write({"name": name, "action": "check", "label": "x", "episode": DAY, "command": "x",
                         "started": 1, "ended": 2, "code": 0, "pid": None, "ticks": None, "cancelled": False})
    ui.State(desk.cfg, "127.0.0.1", 0, True, "x", (), desk.root)        # a fresh start of the page
    assert TOKEN not in (d / f"{name}.log").read_text()
