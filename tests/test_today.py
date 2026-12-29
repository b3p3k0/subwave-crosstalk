# SPDX-License-Identifier: GPL-3.0-or-later
"""The Today page's reads: the shared status function, part states, which folder airs next, the pipeline,
and the two things the page may do (stop, leave a note)."""
import argparse
import datetime as dt
import http.client
import json
import os
import re
import threading
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from crosstalk import air, episodes
from crosstalk.ui import server as ui

UTC = ZoneInfo("UTC")
LINUX_LOCKS = pytest.mark.skipif(not Path("/proc/locks").exists(), reason="reads /proc/locks (Linux)")


def cfg_for(tmp_path, **ui_extra):
    return {"_root": tmp_path, "ui": {"password_file": str(tmp_path / "ui-password"), **ui_extra},
            "station": {"api": "http://127.0.0.1:9/api", "name": "Test FM"},
            "show": {"name": "Crosstalk", "anchor": "A", "show_id": "s_xt"}, "cast": {"A": {}},
            "air": {"timezone": "UTC", "part_times": ["12:00:00", "12:15:00"], "latest_start": ["12:05", "12:20"]}}


def at(day, hhmm):
    h, m = map(int, hhmm.split(":"))
    return dt.datetime.combine(dt.date.fromisoformat(day), dt.time(h, m), UTC).timestamp()


def episode(root, day="2027-01-07", uploaded=True, pressed=None, log=None, stop=False):
    ep = root / day
    (ep / "air").mkdir(parents=True)
    if uploaded:
        (ep / "air" / "jingles.json").write_text(json.dumps({"air_date": day, "parts": [
            {"part": 1, "filename": "p1.wav", "seconds": 290.0}, {"part": 2, "filename": "p2.wav", "seconds": 410.5}]}))
    if pressed is not None:
        (ep / "air" / "pressed.json").write_text(json.dumps(pressed))
    if log is not None:
        (ep / "air" / "air.log").write_text("".join(json.dumps(r) + "\n" for r in log))
    if stop:
        (ep / "air" / "STOP").write_text("x\n")
    return ep


# ---------------------------------------------------------------- `air status` is unchanged

def old_status(ep):
    """`air status` as it was before the shared function (2026-12-28), for comparison."""
    d = Path(ep).resolve() / "air"
    out = ["uploaded: " + json.dumps(air.manifest(d))]
    pressed = d / "pressed.json"
    out.append("pressed: " + (pressed.read_text().strip() if pressed.exists() else "nothing"))
    out.append(f"STOP: {(d / 'STOP').exists()}")
    holder = "none"
    lockf = d / "run.lock"
    if lockf.exists():
        parts = lockf.read_text().split()
        if parts and Path(f"/proc/{parts[0]}").exists():
            holder = " ".join(parts[1:2]) + f" (pid {parts[0]})"
    out.append(f"in progress: {holder}")
    text = "\n".join(out) + "\n"
    if (d / "air.log").exists():
        text += "log tail:\n" + "".join((d / "air.log").read_text().splitlines(keepends=True)[-8:])
    return text


@pytest.mark.parametrize("kind", ["empty", "full", "empty-log", "stale-lock"])
@LINUX_LOCKS
def test_air_status_prints_what_it_always_did(tmp_path, capsys, kind):
    if kind == "empty":
        ep = tmp_path / "2027-01-07"
        ep.mkdir()
    else:
        log = [] if kind == "empty-log" else [{"t": f"2027-01-07T12:00:{i:02d}+00:00", "step": "x", "n": i} for i in range(12)]
        ep = episode(tmp_path, pressed=[{"part": 1, "filename": "p1.wav", "at": 1.0}], log=log, stop=True)
        held = None
        if kind == "stale-lock":
            (ep / "air" / "run.lock").write_text("999999999 run\n")
        else:
            held = air.EpisodeLock(ep / "air", "run")       # a real holder, as a running show would be
    want = old_status(ep)
    air.cmd_status({}, argparse.Namespace(episode=str(ep)))
    assert capsys.readouterr().out == want
    if kind not in ("empty", "stale-lock"):
        held.f.close()


@LINUX_LOCKS
def test_a_live_pid_that_does_not_hold_the_lock_is_not_a_holder(tmp_path, capsys):
    """Changed on purpose (2026-12-29): a reused pid used to show as "in progress"."""
    ep = episode(tmp_path)
    (ep / "air" / "run.lock").write_text(f"{os.getpid()} run\n")
    assert air.episode_status(ep)["holder"] is None
    air.cmd_status({}, argparse.Namespace(episode=str(ep)))
    assert "in progress: none" in capsys.readouterr().out


# ---------------------------------------------------------------- part states

def states(cfg, ep, now):
    return [r["state"] for r in air.part_states(cfg, ep, air.episode_status(ep), now=now)]


def test_not_uploaded_then_missed(tmp_path):
    cfg = cfg_for(tmp_path)
    ep = episode(tmp_path, uploaded=False)
    assert states(cfg, ep, at("2027-01-07", "11:00")) == ["not uploaded", "not uploaded"]
    assert states(cfg, ep, at("2027-01-07", "12:10")) == ["missed", "not uploaded"]


def test_uploaded_pressed_on_air_finished(tmp_path):
    """The happy path, one log line at a time."""
    cfg = cfg_for(tmp_path)
    ep = episode(tmp_path, pressed=[{"part": 1, "filename": "p1.wav", "at": at("2027-01-07", "12:00")}],
                 log=[{"step": "run start", "parts": 2}, {"step": "pressed", "part": 1}])
    assert states(cfg, ep, at("2027-01-07", "12:01")) == ["pressed", "uploaded"]
    with open(ep / "air" / "air.log", "a") as f:
        f.write(json.dumps({"step": "ON AIR", "part": 1, "startedAt": 1}) + "\n")
    assert states(cfg, ep, at("2027-01-07", "12:02")) == ["on air", "uploaded"]
    with open(ep / "air" / "air.log", "a") as f:
        f.write(json.dumps({"step": "finished", "part": 1}) + "\n")
    rows = air.part_states(cfg, ep, air.episode_status(ep), now=at("2027-01-07", "12:06"))
    assert [r["state"] for r in rows] == ["finished", "uploaded"]
    assert rows[1]["seconds"] == 410.5 and rows[1]["planned"] == "12:15:00" and rows[1]["latest"] == "12:20"


def test_pressed_json_alone_is_not_a_press(tmp_path):
    cfg = cfg_for(tmp_path)
    ep = episode(tmp_path, pressed=[{"part": 1, "at": 1}],
                 log=[{"step": "run start"}, {"step": "STOPPED", "reason": "part 1: the station refused to play it"}])
    assert states(cfg, ep, at("2027-01-07", "12:01")) == ["stopped", "stopped"]


@LINUX_LOCKS
def test_a_recorded_press_is_pressing_only_while_a_run_holds_the_episode(tmp_path):
    cfg = cfg_for(tmp_path)
    ep = episode(tmp_path, pressed=[{"part": 1, "at": 1}], log=[{"step": "run start"}])
    lock = air.EpisodeLock(ep / "air", "run")
    try:
        rows = air.part_states(cfg, ep, air.episode_status(ep), now=at("2027-01-07", "12:01"))
        assert rows[0]["state"] == "pressing" and rows[0]["pressedAt"] is None
    finally:
        lock.f.close()
    assert states(cfg, ep, at("2027-01-07", "12:01")) == ["uncertain", "uploaded"]   # the runner died mid-press


def test_after_cleanup_the_parts_read_as_removed(tmp_path):
    cfg = cfg_for(tmp_path)
    ep = episode(tmp_path, pressed=[{"part": 1, "at": 1}],
                 log=[{"step": "run start"}, {"step": "pressed", "part": 1}, {"step": "ON AIR", "part": 1},
                      {"step": "finished", "part": 1}, {"step": "run done"}])
    (ep / "air" / "jingles.json").rename(ep / "air" / "jingles.1700000000.removed.json")
    st = air.episode_status(ep)
    assert st["uploaded"] is None and st["archived"]
    assert states(cfg, ep, at("2027-01-07", "11:00")) == ["finished", "removed"]
    rows = air.part_states(cfg, ep, st, now=at("2027-01-07", "11:00"))
    assert {s["key"]: s["count"] for s in episodes.pipeline(ep, 2, rows, st)}["upload"] == 2


def test_uncertain_and_not_heard(tmp_path):
    cfg = cfg_for(tmp_path)
    ep = episode(tmp_path, pressed=[{"part": 1, "at": 1}],
                 log=[{"step": "run start"}, {"step": "press uncertain: watching, not pressing again", "part": 1}])
    assert states(cfg, ep, at("2027-01-07", "12:01")) == ["uncertain", "uploaded"]
    with open(ep / "air" / "air.log", "a") as f:
        f.write(json.dumps({"step": "STOPPED", "reason": "p1.wav not heard on air within 900 s"}) + "\n")
    assert states(cfg, ep, at("2027-01-07", "12:20")) == ["not heard", "stopped"]


def test_a_stop_while_on_air_is_not_left_on_air(tmp_path):
    cfg = cfg_for(tmp_path)
    ep = episode(tmp_path, pressed=[{"part": 1, "at": 1}],
                 log=[{"step": "run start"}, {"step": "pressed", "part": 1}, {"step": "ON AIR", "part": 1},
                      {"step": "STOPPED", "reason": "STOP file"}])
    assert states(cfg, ep, at("2027-01-07", "12:03")) == ["heard", "stopped"]


def test_the_part_that_ran_late_is_missed_the_rest_stopped(tmp_path):
    cfg = cfg_for(tmp_path)
    cfg["air"]["part_times"].append("12:30:00")
    cfg["air"]["latest_start"].append("12:35")
    ep = episode(tmp_path, uploaded=False, log=[{"step": "run start"}, {"step": "STOPPED",
                 "reason": "part 1: its latest start, 12:05, has passed"}])
    assert states(cfg, ep, at("2027-01-07", "12:06")) == ["missed", "stopped", "stopped"]


def test_an_episode_with_fewer_parts_than_slots_shows_only_its_parts(tmp_path):
    cfg = cfg_for(tmp_path)
    ep = episode(tmp_path)
    (ep / "air" / "jingles.json").write_text(json.dumps({"air_date": "2027-01-07", "parts": [{"part": 1, "filename": "p1.wav"}]}))
    assert states(cfg, ep, at("2027-01-07", "13:00")) == ["missed", "not in upload"]


def test_a_stopped_run_marks_the_rest_stopped(tmp_path):
    cfg = cfg_for(tmp_path)
    ep = episode(tmp_path, pressed=[{"part": 1, "at": 1}],
                 log=[{"step": "run start"}, {"step": "ON AIR", "part": 1}, {"step": "finished", "part": 1},
                      {"step": "STOPPED", "reason": "STOP file"}])
    assert states(cfg, ep, at("2027-01-07", "12:10")) == ["finished", "stopped"]


def test_only_the_latest_run_counts(tmp_path):
    cfg = cfg_for(tmp_path)
    ep = episode(tmp_path, log=[{"step": "run start"}, {"step": "ON AIR", "part": 1}, {"step": "finished", "part": 1},
                                {"step": "run start"}])
    assert states(cfg, ep, at("2027-01-07", "11:00")) == ["uploaded", "uploaded"]


def test_a_broken_log_line_is_skipped(tmp_path):
    cfg = cfg_for(tmp_path)
    ep = episode(tmp_path, log=[{"step": "run start"}])
    with open(ep / "air" / "air.log", "a") as f:
        f.write("not json\n[1, 2]\n" + json.dumps({"step": "ON AIR", "part": 2}) + "\n")
    assert states(cfg, ep, at("2027-01-07", "11:00")) == ["uploaded", "on air"]


# ---------------------------------------------------------------- which folder, and how far it has come

def test_next_to_air(tmp_path):
    for name in ("2027-01-05", "2027-01-09", "2027-01-12", "notes", "2027-13-40"):
        (tmp_path / name).mkdir()
    (tmp_path / "2027-01-08").symlink_to(tmp_path / "2027-01-12")
    (tmp_path / "2027-01-07").write_text("a file, not a folder")
    assert episodes.next_to_air(tmp_path, dt.date(2027, 1, 9)).name == "2027-01-09"
    assert episodes.next_to_air(tmp_path, dt.date(2027, 1, 6)).name == "2027-01-09"
    assert episodes.next_to_air(tmp_path, dt.date(2027, 1, 13)) is None
    assert episodes.next_to_air(tmp_path / "missing", dt.date(2027, 1, 1)) is None


@pytest.mark.parametrize("name", ["../x", "2027-01-07/../..", "2027-1-7", "", None, 7, "2027-01-08", "2027-02-30"])
def test_by_name_refuses_anything_but_a_real_date_folder(tmp_path, name):
    (tmp_path / "2027-01-07").mkdir()
    (tmp_path / "2027-01-08").symlink_to(tmp_path / "2027-01-07")
    (tmp_path / "2027-02-30").mkdir()
    assert episodes.by_name(tmp_path, name) is None


def test_root_of(tmp_path):
    assert episodes.root_of(cfg_for(tmp_path)) == tmp_path / "episodes"
    assert episodes.root_of(cfg_for(tmp_path, episodes="shows")) == tmp_path / "shows"
    assert episodes.root_of(cfg_for(tmp_path), str(tmp_path / "x")) == tmp_path / "x"


def test_pipeline_counts_what_is_in_the_folder(tmp_path):
    cfg = cfg_for(tmp_path)
    ep = episode(tmp_path)
    for f in ("plans/part1.json", "plans/part2.json", "writing/part1-s11.txt", "writing/part1-s22.txt",
              "script/part1.txt", "audio/part1/upload.flac", "audio/part2/final.mp3", "plans/notes.json",
              "script/part3.txt", "plans/part1.json.bak", "plans/part02.json", "writing/part2-s-7.txt"):
        (ep / f).parent.mkdir(parents=True, exist_ok=True)
        (ep / f).write_text("x")
    (ep / "review").mkdir()
    rows = air.part_states(cfg, ep, air.episode_status(ep), now=at("2027-01-07", "11:00"))
    st = air.episode_status(ep)
    got = {s["key"]: (s["count"], s["done"]) for s in episodes.pipeline(ep, 2, rows, st)}
    assert list(got) == ["topics", "plan", "write", "edit", "factcheck", "record", "sources", "upload", "air"]
    assert got == {"topics": (None, True), "plan": (2, True), "write": (2, True), "edit": (1, False),
                   "factcheck": (None, False), "record": (1, False), "sources": (None, False), "upload": (2, True),
                   "air": (0, False)}
    (ep / "review" / "second-opinion.md").write_text("x")
    (ep / "air" / "sources.json").write_text("{}")
    got = {s["key"]: s["done"] for s in episodes.pipeline(ep, 2, rows, st)}
    assert got["factcheck"] and got["sources"]


def test_topic_selection_counts_once_plan_md_says_more_than_the_template(tmp_path):
    from crosstalk import new
    new.main(["2027-01-07", "--root", str(tmp_path)])
    ep = tmp_path / "2027-01-07"
    assert not episodes.topics_chosen(ep)
    with open(ep / "PLAN.md", "a") as f:
        f.write("1. The ferry vote (report)\n")
    assert episodes.topics_chosen(ep)


# ---------------------------------------------------------------- the page

class Page:
    def __init__(self, tmp_path):
        cfg = cfg_for(tmp_path)
        pwf = tmp_path / "ui-password"
        pwf.write_text(ui.hash_password("pw") + "\n")
        pwf.chmod(0o600)
        self.root = tmp_path / "episodes"
        self.root.mkdir()
        self.srv, self.st = ui.make_server(cfg, "127.0.0.1", 0, (), self.root)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.auth = f"127.0.0.1:{self.port}"

    def req(self, method, path, body=None, cookie=None, csrf=None, origin=True):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        h = {"Host": self.auth}
        if origin:
            h["Origin"] = f"http://{self.auth}"
        if cookie:
            h["Cookie"] = cookie
        if csrf:
            h["X-Crosstalk-Csrf"] = csrf
        data = json.dumps(body).encode() if body is not None else None
        if data is not None:
            h["Content-Type"] = "application/json"
        c.request(method, path, data, h)
        r = c.getresponse()
        out = r.status, r.read()
        c.close()
        return out[0], (json.loads(out[1]) if out[1][:1] in (b"{", b"[") else out[1])

    def sign_in(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.request("POST", "/api/ui/signin", json.dumps({"password": "pw"}).encode(),
                  {"Host": self.auth, "Origin": f"http://{self.auth}", "Content-Type": "application/json"})
        r = c.getresponse()
        cookie = r.getheader("Set-Cookie").split(";")[0]
        r.read()
        c.close()
        return cookie, self.req("GET", "/api/ui/session", cookie=cookie)[1]["csrf"]


@pytest.fixture
def page(tmp_path):
    p = Page(tmp_path)
    yield p
    p.srv.shutdown()
    p.srv.server_close()


def today_name():
    return dt.datetime.now(UTC).date().isoformat()


def test_today_needs_sign_in(page):
    assert page.req("GET", "/api/ui/today")[0] == 401


def test_today_with_nothing_coming_up(page):
    cookie, _ = page.sign_in()
    code, d = page.req("GET", "/api/ui/today", cookie=cookie)
    assert code == 200 and d["episode"] is None and d["folder"] == "episodes" and d["timezone"] == "UTC"


def test_today_reads_the_episode(page):
    episode(page.root, today_name(), log=[{"t": "2027-01-07T11:50:00+00:00", "step": "run start", "parts": 2,
                                           "air_date": today_name(), "secret": "never shown"}])
    cookie, _ = page.sign_in()
    code, d = page.req("GET", "/api/ui/today", cookie=cookie)
    assert code == 200 and d["episode"] == today_name() and d["isToday"]
    assert [r["state"] for r in d["parts"]] in (["uploaded", "uploaded"], ["missed", "uploaded"], ["missed", "missed"])
    assert [s["key"] for s in d["pipeline"]][0] == "topics"
    assert d["runner"] == {"busy": None, "since": None, "stop": False}
    assert d["activity"] == [{"t": "2027-01-07T11:50:00+00:00", "step": "run start", "parts": 2, "air_date": today_name()}]


def test_activity_never_shows_paths_above_the_folder(page):
    ep = episode(page.root, today_name(), log=[{"t": "2027-01-07T12:00:00+00:00", "step": "STOPPED",
                 "reason": f"error: can't open {page.root}/x/air/a and {Path.home()}/secret"}])
    cookie, _ = page.sign_in()
    reason = page.req("GET", "/api/ui/today", cookie=cookie)[1]["activity"][0]["reason"]
    assert str(page.root) not in reason and str(Path.home()) not in reason and "episodes/x/air/a" in reason


def test_activity_shortens_other_absolute_paths(page):
    episode(page.root, today_name(), log=[{"t": "2027-01-07T12:00:00+00:00", "step": "STOPPED",
            "reason": "part 1: the station refused to play it: 404 path:/srv/subwave/library/part1.wav (see http://x/a/b)"}])
    cookie, _ = page.sign_in()
    reason = page.req("GET", "/api/ui/today", cookie=cookie)[1]["activity"][0]["reason"]
    assert "/srv" not in reason and "…/part1.wav" in reason and "http://x/a/b" in reason


@LINUX_LOCKS
def test_a_refused_lock_leaves_the_holder_on_record(tmp_path, capsys):
    ep = episode(tmp_path)
    run = air.EpisodeLock(ep / "air", "run")
    try:
        with pytest.raises(SystemExit):
            air.EpisodeLock(ep / "air", "cleanup")
        h = air.episode_status(ep)["holder"]
        assert h and h["what"] == "run" and h["pid"] == str(os.getpid())
    finally:
        run.f.close()


def test_pressing_only_during_a_run_not_a_cleanup(tmp_path):
    cfg = cfg_for(tmp_path)
    ep = episode(tmp_path, pressed=[{"part": 1, "at": 1}], log=[{"step": "run start"}])
    lock = air.EpisodeLock(ep / "air", "cleanup")
    try:
        assert states(cfg, ep, at("2027-01-07", "12:01"))[0] == "uncertain"
    finally:
        lock.f.close()


def test_a_fifo_in_place_of_notes_is_refused_without_hanging(page):
    ep = episode(page.root, today_name())
    os.mkfifo(ep / "NOTES.md")
    os.mkfifo(ep / "air" / "STOP")
    cookie, csrf = page.sign_in()
    assert page.req("POST", "/api/ui/note", {"episode": ep.name, "text": "x"}, cookie=cookie, csrf=csrf)[0] == 409
    assert page.req("POST", "/api/ui/stop", {"episode": ep.name}, cookie=cookie, csrf=csrf)[0] == 409


def test_today_reports_a_broken_upload_record(page):
    ep = episode(page.root, today_name())
    (ep / "air" / "jingles.json").write_text(json.dumps({"air_date": today_name(), "parts": [{"part": 2}]}))
    cookie, _ = page.sign_in()
    d = page.req("GET", "/api/ui/today", cookie=cookie)[1]
    assert d["episode"] == today_name() and "parts must be 1..N" in d["error"] and "parts" not in d
    assert str(page.root) not in d["error"] and "episodes/" in d["error"]          # no path above the folder


def test_stop_writes_the_stop_file_after_the_checks(page):
    ep = episode(page.root, today_name())
    cookie, csrf = page.sign_in()
    assert page.req("POST", "/api/ui/stop", {"episode": ep.name}, cookie=cookie)[0] == 403              # no CSRF
    assert page.req("POST", "/api/ui/stop", {"episode": ep.name}, cookie=cookie, csrf=csrf, origin=False)[0] == 403
    assert not (ep / "air" / "STOP").exists()
    code, d = page.req("POST", "/api/ui/stop", {"episode": ep.name}, cookie=cookie, csrf=csrf)
    assert code == 200 and "A part already queued still plays" in d["message"]
    assert (ep / "air" / "STOP").exists()
    assert page.req("GET", "/api/ui/today", cookie=cookie)[1]["runner"]["stop"] is True


@pytest.mark.parametrize("name", ["../episodes", "..", "2099-01-01", None, ["2027-01-07"]])
def test_stop_refuses_anything_but_an_episode_folder(page, name):
    cookie, csrf = page.sign_in()
    assert page.req("POST", "/api/ui/stop", {"episode": name}, cookie=cookie, csrf=csrf)[0] == 404


def test_note_is_appended_and_read_back(page):
    ep = episode(page.root, today_name())
    (ep / "NOTES.md").write_text("# Notes\n\n## the producer's own heading\n\nnot ours\n")
    cookie, csrf = page.sign_in()
    text = "Fewer 'look,' openers.\r\n\n## not a heading\n  indented ~~~ tildes\n![img](http://x/y) \x07"
    code, d = page.req("POST", "/api/ui/note", {"episode": ep.name, "text": text}, cookie=cookie, csrf=csrf)
    assert code == 200
    body = (ep / "NOTES.md").read_text()
    assert body.startswith("# Notes\n") and "\n~~~~text\n" in body and "\x07" not in body
    notes = page.req("GET", "/api/ui/today", cookie=cookie)[1]["notes"]
    assert len(notes) == 1
    assert notes[0]["text"] == "Fewer 'look,' openers.\n\n## not a heading\n  indented ~~~ tildes\n![img](http://x/y)"
    assert dt.datetime.fromisoformat(notes[0]["at"]).utcoffset() is not None


def test_note_needs_sign_in_and_csrf(page):
    ep = episode(page.root, today_name())
    cookie, csrf = page.sign_in()
    assert page.req("POST", "/api/ui/note", {"episode": ep.name, "text": "x"})[0] == 401
    assert page.req("POST", "/api/ui/note", {"episode": ep.name, "text": "x"}, cookie=cookie)[0] == 403
    assert page.req("POST", "/api/ui/note", {"episode": ep.name, "text": "x"}, cookie=cookie, csrf=csrf, origin=False)[0] == 403
    assert not (ep / "NOTES.md").exists()


def test_writes_never_go_through_links(page, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    ep = page.root / today_name()
    ep.mkdir()
    (ep / "air").symlink_to(elsewhere)
    (ep / "NOTES.md").symlink_to(elsewhere / "notes.md")
    cookie, csrf = page.sign_in()
    assert page.req("POST", "/api/ui/stop", {"episode": ep.name}, cookie=cookie, csrf=csrf)[0] == 409
    assert page.req("POST", "/api/ui/note", {"episode": ep.name, "text": "x"}, cookie=cookie, csrf=csrf)[0] == 409
    assert list(elsewhere.iterdir()) == []
    (ep / "air").unlink()
    (ep / "air").mkdir()
    (ep / "air" / "STOP").symlink_to(elsewhere / "stop")
    assert page.req("POST", "/api/ui/stop", {"episode": ep.name}, cookie=cookie, csrf=csrf)[0] == 409
    assert list(elsewhere.iterdir()) == []


@LINUX_LOCKS
def test_a_held_lock_shows_what_holds_it_and_the_page_never_takes_it(page):
    ep = episode(page.root, today_name())
    lock = air.EpisodeLock(ep / "air", "upload")
    try:
        cookie, _ = page.sign_in()
        assert page.req("GET", "/api/ui/today", cookie=cookie)[1]["runner"]["busy"] == "upload"
    finally:
        lock.f.close()
    air.EpisodeLock(ep / "air", "run").f.close()          # free again: the page didn't keep it


@pytest.mark.parametrize("text,code", [("", 400), ("   \n ", 400), (None, 400), (7, 400), ("x" * 2001, 400),
                                       ("x" * 2000, 200), ("ü" * 2000, 200)])
def test_note_limits(page, text, code):
    ep = episode(page.root, today_name())
    cookie, csrf = page.sign_in()
    assert page.req("POST", "/api/ui/note", {"episode": ep.name, "text": text}, cookie=cookie, csrf=csrf)[0] == code


def test_station_read_reports_the_override_as_unknown_when_unreachable(page):
    cookie, _ = page.sign_in()
    d = page.req("GET", "/api/ui/station", cookie=cookie)[1]
    assert d["reachable"] is False


def test_station_read_carries_the_override(tmp_path):
    import http.server
    answers = {"/api/health": {"status": "on-air"}, "/api/now-playing": {"context": {"activeShow": {"id": "s_xt"}}},
               "/api/schedule": {"override": {"until": 1}}}

    class Fake(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps(answers.get(self.path, {})).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    fake = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    p = Page(tmp_path)
    p.st.cfg["station"]["api"] = f"http://127.0.0.1:{fake.server_address[1]}/api"
    try:
        cookie, _ = p.sign_in()
        d = p.req("GET", "/api/ui/station", cookie=cookie)[1]
        assert d["reachable"] and d["override"] is True and d["show"]["id"] == "s_xt"
        answers["/api/schedule"] = {"override": None}
        assert p.req("GET", "/api/ui/station", cookie=cookie)[1]["override"] is False
    finally:
        p.srv.shutdown()
        p.srv.server_close()
        fake.shutdown()
        fake.server_close()


def test_sources_before_air_includes_every_part(tmp_path, capsys):
    from crosstalk import sources
    conf = tmp_path / "crosstalk.toml"
    conf.write_text('[show]\nanchor = "A"\n[cast.A]\nname = "Ann"\n')
    ep = tmp_path / "2027-01-07"
    (ep / "script").mkdir(parents=True)
    (ep / "air").mkdir()
    for n in (1, 2):
        (ep / "script" / f"part{n}.txt").write_text(f"A: Part {n} here.\n")
    (ep / "air" / "air.log").write_text(json.dumps({"step": "uploaded", "part": 1}) + "\n")   # upload logs, no run yet
    sources.main([str(ep), str(tmp_path / "site"), "--no-audio", "--config", str(conf)])
    assert "before air" in capsys.readouterr().out
    text = (tmp_path / "site" / "transcript.txt").read_text()
    assert "Part 1 here" in text and "Part 2 here" in text
    with open(ep / "air" / "air.log", "a") as f:                 # after a run: only what aired
        f.write("".join(json.dumps(r) + "\n" for r in ({"step": "run start"}, {"step": "ON AIR", "part": 2},
                                                       {"step": "run done"})))
    sources.main([str(ep), str(tmp_path / "site"), "--no-audio", "--config", str(conf)])
    text = (tmp_path / "site" / "transcript.txt").read_text()
    assert "Part 1 here" not in text and "Part 2 here" in text


def sources_ep(tmp_path, log):
    conf = tmp_path / "crosstalk.toml"
    conf.write_text('[show]\nanchor = "A"\n[cast.A]\nname = "Ann"\n')
    ep = tmp_path / "2027-01-07"
    (ep / "script").mkdir(parents=True)
    (ep / "air").mkdir()
    for n in (1, 2):
        (ep / "script" / f"part{n}.txt").write_text(f"A: Part {n} here.\n")
    (ep / "air" / "air.log").write_text("".join(json.dumps(r) + "\n" for r in log))
    return conf, ep


def run_sources(tmp_path, conf, ep, *extra):
    from crosstalk import sources
    sources.main([str(ep), str(tmp_path / "site"), "--no-audio", "--config", str(conf), *extra])
    return (tmp_path / "site" / "transcript.txt").read_text(), json.loads((ep / "air" / "sources.json").read_text())


def test_sources_play_records_without_a_run_start_still_count_as_a_run(tmp_path):
    conf, ep = sources_ep(tmp_path, [{"step": "ON AIR", "part": 2}, {"step": "run done"}])
    text, marker = run_sources(tmp_path, conf, ep)
    assert "Part 1 here" not in text and "Part 2 here" in text and marker["stage"] == "after air"


def test_sources_reads_only_the_latest_run(tmp_path):
    conf, ep = sources_ep(tmp_path, [{"step": "run start"}, {"step": "ON AIR", "part": 1},
                                     {"step": "run start"}, {"step": "ON AIR", "part": 2}, {"step": "run done"}])
    text, _ = run_sources(tmp_path, conf, ep)
    assert "Part 1 here" not in text and "Part 2 here" in text


def test_sources_when_nothing_aired_says_take_the_page_down(tmp_path):
    conf, ep = sources_ep(tmp_path, [])
    text, marker = run_sources(tmp_path, conf, ep)                        # before air: everything
    assert marker["stage"] == "before air" and "Before air" in text
    assert "before air" in (tmp_path / "site" / "facts-used.md").read_text().lower()
    with open(ep / "air" / "air.log", "a") as f:
        f.write(json.dumps({"step": "run start"}) + "\n" + json.dumps({"step": "STOPPED", "reason": "STOP file"}) + "\n")
    with pytest.raises(SystemExit, match="take it down"):
        run_sources(tmp_path, conf, ep)
    marker = json.loads((ep / "air" / "sources.json").read_text())
    assert marker["stage"] == "did not air"
    rows = air.part_states(cfg_for(tmp_path), ep, air.episode_status(ep), now=at("2027-01-07", "13:00"))
    src = [s for s in episodes.pipeline(ep, 2, rows, air.episode_status(ep)) if s["key"] == "sources"][0]
    assert not src["done"] and "take the page down" in src["note"]


def test_sources_only_takes_canonical_script_names(tmp_path):
    conf, ep = sources_ep(tmp_path, [])
    (ep / "script" / "part1-draft.txt").write_text("A: An unaired draft line.\n")
    (ep / "script" / "part2.txt.bak").write_text("A: A backup line.\n")
    text, _ = run_sources(tmp_path, conf, ep)
    assert "draft" not in text and "backup" not in text and "Part 1 here" in text


@pytest.mark.parametrize("sign", ["uncertain", "pressed.json", "broken line"])
def test_sources_any_sign_of_a_run_is_not_before_air(tmp_path, sign):
    conf, ep = sources_ep(tmp_path, [])
    if sign == "uncertain":
        (ep / "air" / "air.log").write_text(json.dumps({"step": "press uncertain: watching", "part": 1}) + "\n")
    elif sign == "pressed.json":
        (ep / "air" / "pressed.json").write_text("[]")
    else:
        (ep / "air" / "air.log").write_text("{not json\n")
    with pytest.raises(SystemExit, match="under way"):        # a run, with no end logged: not "before air"
        run_sources(tmp_path, conf, ep)
    assert not (tmp_path / "site" / "transcript.txt").exists()


def test_sources_refuses_while_a_run_is_under_way(tmp_path):
    conf, ep = sources_ep(tmp_path, [])
    text, _ = run_sources(tmp_path, conf, ep)                 # the before-air page
    with open(ep / "air" / "air.log", "a") as f:
        f.write(json.dumps({"step": "run start"}) + "\n")
    with pytest.raises(SystemExit, match="under way"):
        run_sources(tmp_path, conf, ep)
    assert (tmp_path / "site" / "transcript.txt").read_text() == text     # untouched


def test_sources_did_not_air_replaces_the_files_and_drops_old_audio(tmp_path):
    conf, ep = sources_ep(tmp_path, [])
    run_sources(tmp_path, conf, ep)
    (tmp_path / "site" / "episode.mp3").write_bytes(b"old full show")
    with open(ep / "air" / "air.log", "a") as f:
        f.write(json.dumps({"step": "run start"}) + "\n" + json.dumps({"step": "STOPPED", "reason": "x"}) + "\n")
    with pytest.raises(SystemExit, match="did not air"):
        run_sources(tmp_path, conf, ep)
    site = tmp_path / "site"
    assert "did not air" in (site / "transcript.txt").read_text()
    assert json.loads((site / "episode.json").read_text())["aired"] is False
    assert not (site / "episode.mp3").exists() and not list(site.glob(".sources-*"))


def test_sources_no_audio_rebuild_drops_a_fuller_runs_audio(tmp_path):
    conf, ep = sources_ep(tmp_path, [])
    run_sources(tmp_path, conf, ep)
    (tmp_path / "site" / "episode.mp3").write_bytes(b"both parts")
    with open(ep / "air" / "air.log", "a") as f:
        f.write("".join(json.dumps(r) + "\n" for r in ({"step": "run start"}, {"step": "ON AIR", "part": 1},
                                                       {"step": "STOPPED", "reason": "x"})))
    text, marker = run_sources(tmp_path, conf, ep)
    assert "Part 2 here" not in text and marker["stage"] == "after air"
    assert not (tmp_path / "site" / "episode.mp3").exists()


def test_sources_refuses_when_an_aired_part_has_no_script(tmp_path):
    conf, ep = sources_ep(tmp_path, [])
    text, _ = run_sources(tmp_path, conf, ep)
    with open(ep / "air" / "air.log", "a") as f:
        f.write("".join(json.dumps(r) + "\n" for r in ({"step": "run start"}, {"step": "ON AIR", "part": 3},
                                                       {"step": "run done"})))
    with pytest.raises(SystemExit, match=r"parts \[3\] aired but have no script"):
        run_sources(tmp_path, conf, ep)
    assert (tmp_path / "site" / "transcript.txt").read_text() == text


def test_sources_missing_recordings_leave_the_last_page_whole(tmp_path):
    from crosstalk import sources
    conf, ep = sources_ep(tmp_path, [])
    text, _ = run_sources(tmp_path, conf, ep)
    with pytest.raises(SystemExit, match="missing recordings"):
        sources.main([str(ep), str(tmp_path / "site"), "--config", str(conf)])      # audio wanted, none there
    assert (tmp_path / "site" / "transcript.txt").read_text() == text


def test_sources_ignores_non_ascii_digits_in_names(tmp_path):
    conf, ep = sources_ep(tmp_path, [])
    (ep / "script" / "part1\uff12.txt").write_text("A: A sneaky line.\n")
    text, _ = run_sources(tmp_path, conf, ep)
    assert "sneaky" not in text


@pytest.mark.parametrize("log", [
    [{"step": "run start"}, {"step": "pressed", "part": 1}, {"step": "STOPPED", "reason": "STOP file"}],
    [{"step": "run start"}, {"step": "press uncertain: watching", "part": 1}, {"step": "STOPPED", "reason": "x"}],
])
def test_sources_wont_say_did_not_air_while_a_press_is_unresolved(tmp_path, log):
    conf, ep = sources_ep(tmp_path, [])
    text, _ = run_sources(tmp_path, conf, ep)
    (ep / "air" / "air.log").write_text("".join(json.dumps(r) + "\n" for r in log))
    with pytest.raises(SystemExit, match="may still play"):
        run_sources(tmp_path, conf, ep)
    assert (tmp_path / "site" / "transcript.txt").read_text() == text


@pytest.mark.parametrize("bad", ["{not json", "{}", "[1]"])
def test_sources_refuses_a_run_whose_log_cant_be_read(tmp_path, bad):
    conf, ep = sources_ep(tmp_path, [])
    text, _ = run_sources(tmp_path, conf, ep)
    (ep / "air" / "air.log").write_text(json.dumps({"step": "run start"}) + "\n" + json.dumps({"step": "pressed", "part": 1})
                                        + "\n" + bad + "\n" + json.dumps({"step": "finished", "part": 1}) + "\n"
                                        + json.dumps({"step": "run done"}) + "\n")
    with pytest.raises(SystemExit, match="can't be read"):
        run_sources(tmp_path, conf, ep)
    assert (tmp_path / "site" / "transcript.txt").read_text() == text


def test_sources_refuses_an_empty_script(tmp_path):
    conf, ep = sources_ep(tmp_path, [])
    (ep / "script" / "part2.txt").write_text("\n\n")
    with pytest.raises(SystemExit, match="no speaker lines"):
        run_sources(tmp_path, conf, ep)


def test_publish_puts_the_old_set_back_when_a_swap_fails(tmp_path, monkeypatch):
    from crosstalk import sources
    out = tmp_path / "site"
    sources.publish(out, {"transcript.txt": "old t", "facts-used.md": "old f", "episode.json": "{}"}, audio=None)
    (out / "episode.mp3").write_bytes(b"old audio")
    real = os.replace

    def flaky(src, dst):
        if Path(dst) == out / "episode.json" and ".sources-" in str(src) and "/old/" not in str(src):
            raise OSError("disk full")
        return real(src, dst)

    monkeypatch.setattr(sources.os, "replace", flaky)
    with pytest.raises(OSError):
        sources.publish(out, {"transcript.txt": "new t", "facts-used.md": "new f", "episode.json": "{\"new\": 1}"}, audio=None)
    assert (out / "transcript.txt").read_text() == "old t" and (out / "facts-used.md").read_text() == "old f"
    assert (out / "episode.json").read_text() == "{}" and (out / "episode.mp3").read_bytes() == b"old audio"
    assert not list(out.glob(".sources-*"))


def test_audio_ok_rejects_an_empty_recording(tmp_path):
    from crosstalk import sources
    (tmp_path / "empty.mp3").write_bytes(b"")
    assert not sources.audio_ok(tmp_path / "empty.mp3")


def test_pipeline_asks_for_sources_again_after_a_run(tmp_path):
    conf, ep = sources_ep(tmp_path, [])
    run_sources(tmp_path, conf, ep)
    with open(ep / "air" / "air.log", "a") as f:
        f.write(json.dumps({"step": "run start"}) + "\n")
    st = air.episode_status(ep)
    src = [s for s in episodes.pipeline(ep, 2, [], st) if s["key"] == "sources"][0]
    assert src["done"] and "again after the show" in src["note"]


def test_part_reads_refuse_links_out_of_the_episode(page, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("password=hunter2")
    ep = episode(page.root, today_name())
    (ep / "script").mkdir()
    (ep / "script" / "part1.txt").symlink_to(secret)
    (ep / "audio").mkdir()
    (ep / "audio" / "part2").symlink_to(tmp_path)
    (tmp_path / "final.mp3").write_bytes(b"x")
    cookie, _ = page.sign_in()
    q = f"/api/ui/part?episode={ep.name}"
    assert page.req("GET", q + "&part=1&kind=script", cookie=cookie)[0] == 404
    assert page.req("GET", q + "&part=2&kind=audio", cookie=cookie)[0] == 404
    rows = page.req("GET", "/api/ui/today", cookie=cookie)[1]["parts"]
    assert [(r["hasScript"], r["hasAudio"]) for r in rows] == [(False, False), (False, False)]


def test_part_audio_head_has_no_body_and_long_scripts_say_so(page, monkeypatch):
    ep = episode(page.root, today_name())
    (ep / "audio" / "part1").mkdir(parents=True)
    (ep / "audio" / "part1" / "final.mp3").write_bytes(b"A" * 200_000)
    (ep / "script").mkdir()
    (ep / "script" / "part1.txt").write_text("x" * 10)
    monkeypatch.setattr(ui, "MAX_SCRIPT", 5)
    cookie, _ = page.sign_in()
    c = http.client.HTTPConnection("127.0.0.1", page.port, timeout=20)
    c.request("HEAD", f"/api/ui/part?episode={ep.name}&part=1&kind=audio", headers={"Host": page.auth, "Cookie": cookie})
    r = c.getresponse()
    assert r.status == 200 and r.getheader("Content-Length") == "200000" and r.read() == b""
    c.close()
    d = page.req("GET", f"/api/ui/part?episode={ep.name}&part=1&kind=script", cookie=cookie)[1]
    assert d["text"] == "xxxxx" and d["truncated"] is True


def test_part_script_and_audio(page):
    ep = episode(page.root, today_name())
    (ep / "script").mkdir()
    (ep / "script" / "part1.txt").write_text("A: Hello.\n")
    (ep / "audio" / "part2").mkdir(parents=True)
    (ep / "audio" / "part2" / "final.mp3").write_bytes(b"ID3fake")
    cookie, _ = page.sign_in()
    q = f"/api/ui/part?episode={ep.name}"
    assert page.req("GET", q + "&part=1&kind=script")[0] == 401
    code, d = page.req("GET", q + "&part=1&kind=script", cookie=cookie)
    assert code == 200 and d["text"] == "A: Hello.\n"
    c = http.client.HTTPConnection("127.0.0.1", page.port, timeout=20)
    c.request("GET", q + "&part=2&kind=audio", headers={"Host": page.auth, "Cookie": cookie})
    r = c.getresponse()
    assert r.status == 200 and r.getheader("Content-Type") == "audio/mpeg" and r.read() == b"ID3fake"
    c.close()
    for bad in ("&part=2&kind=script", "&part=1&kind=audio", "&part=0&kind=script", "&part=../1&kind=script",
                "&part=1&kind=plan", "&part=100&kind=script"):
        assert page.req("GET", q + bad, cookie=cookie)[0] == 404, bad
    assert page.req("GET", "/api/ui/part?episode=../x&part=1&kind=script", cookie=cookie)[0] == 404
    rows = page.req("GET", "/api/ui/today", cookie=cookie)[1]["parts"]
    assert [(r["hasScript"], r["hasAudio"]) for r in rows] == [(True, False), (False, True)]


def test_air_at_is_the_first_part_on_the_air_date_in_the_station_zone(page):
    episode(page.root, today_name())
    cookie, _ = page.sign_in()
    d = page.req("GET", "/api/ui/today", cookie=cookie)[1]
    assert d["airAt"] == int(at(today_name(), "12:00") * 1000)


def test_pages_and_scripts_are_never_cached_fonts_are(page):
    c = http.client.HTTPConnection("127.0.0.1", page.port, timeout=20)
    for name, want in (("app.js", "no-store"), ("kit.css", "no-store"), ("fonts/fraunces-latin.woff2", "max-age=3600")):
        c.request("GET", f"/static/{name}", headers={"Host": page.auth})
        r = c.getresponse()
        r.read()
        assert r.getheader("Cache-Control") == want, name
    c.close()


def test_served_pages_tag_their_assets_with_this_start(page):
    for path, cookie in (("/", None), ("/", page.sign_in()[0])):
        c = http.client.HTTPConnection("127.0.0.1", page.port, timeout=20)
        c.request("GET", path, headers={"Host": page.auth, **({"Cookie": cookie} if cookie else {})})
        html = c.getresponse().read().decode()
        c.close()
        tags = set(re.findall(r'\?v=([^"]+)"', html))
        assert tags == {page.st.asset_tag} and re.fullmatch(r"[0-9a-f]{12}", page.st.asset_tag)


def test_sources_leaves_its_marker(tmp_path):
    from crosstalk import sources
    conf = tmp_path / "crosstalk.toml"
    conf.write_text('[show]\nanchor = "A"\n[cast.A]\nname = "Ann"\n')
    ep = tmp_path / "2027-01-07"
    (ep / "script").mkdir(parents=True)
    (ep / "script" / "part1.txt").write_text("A: Hello there.\n")
    assert not (ep / "air" / "sources.json").exists()
    sources.main([str(ep), str(tmp_path / "site"), "--no-audio", "--all-parts", "--config", str(conf)])
    marker = json.loads((ep / "air" / "sources.json").read_text())
    assert marker["out"] == str((tmp_path / "site").resolve()) and marker["at"]
    empty = tmp_path / "2027-01-08"
    (empty / "script").mkdir(parents=True)
    with pytest.raises(SystemExit):
        sources.main([str(empty), str(tmp_path / "site2"), "--no-audio", "--config", str(conf)])
    assert not (empty / "air" / "sources.json").exists()
