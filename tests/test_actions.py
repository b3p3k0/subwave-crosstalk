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


@pytest.fixture
def desk(tmp_path):
    d = Desk(tmp_path)
    yield d
    d.close()


@pytest.fixture
def gated(tmp_path):
    d = Desk(tmp_path, gate=True)
    yield d
    d.close()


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


@pytest.mark.parametrize("body", [
    {"action": "rm"}, {"action": "write", "episode": DAY, "part": True}, {"action": "write", "episode": DAY, "part": 99},
    {"action": "record", "episode": "../x", "part": 1}, {"action": "new", "date": "../../tmp"},
    {"action": "sources", "episode": DAY, "title": "two\nlines"},
    {"action": "write", "episode": DAY, "part": 1, "seed": -1},
])
def test_bad_actions_are_refused(desk, body):
    (desk.root / DAY / "plans").mkdir(parents=True)
    (desk.root / DAY / "plans" / "part1.json").write_text("{}")
    assert desk.post("/api/ui/action", body)[0] in (400, 404)
    assert desk.st.jobs.running() is None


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
    code, out = desk.post("/api/ui/file", {"episode": DAY, "file": "plans/part1.json", "text": "{nope", "version": None})
    assert code == 400 and "JSON" in out["error"]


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
