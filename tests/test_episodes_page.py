# SPDX-License-Identifier: GPL-3.0-or-later
"""The Episodes page's reads: the list (next to air on top, aired ones after, newest first) and each tab of an
episode, read from its folder. Read only: nothing here writes."""
import datetime as dt
import json
import os
import shutil
from pathlib import Path

import pytest

from crosstalk import episodes
from test_today import UTC, Page, episode

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "episode"


@pytest.fixture
def page(tmp_path):
    p = Page(tmp_path)
    yield p
    p.srv.shutdown()
    p.srv.server_close()


def day(offset):
    return (dt.datetime.now(UTC).date() + dt.timedelta(days=offset)).isoformat()


def example_at(root, name):
    ep = root / name
    shutil.copytree(EXAMPLE, ep)
    return ep


# ---------------------------------------------------------------- the list

def test_episodes_needs_sign_in(page):
    assert page.req("GET", "/api/ui/episodes")[0] == 401
    assert page.req("GET", f"/api/ui/episode?episode={day(0)}&tab=plan")[0] == 401


def test_the_episodes_page_is_behind_the_sign_in(page):
    code, body = page.req("GET", "/episodes")
    assert code == 200 and b"signin" in body
    cookie, _ = page.sign_in()
    code, body = page.req("GET", "/episodes", cookie=cookie)
    assert code == 200 and b"episodes.js" in body


def test_list_order_next_on_top_then_later_then_aired_newest_first(page):
    for off in (-3, -1, 0, 2, 5):
        (page.root / day(off)).mkdir()
    (page.root / "not-a-date").mkdir()
    cookie, _ = page.sign_in()
    code, d = page.req("GET", "/api/ui/episodes", cookie=cookie)
    assert code == 200
    names = [r["episode"] for r in d["episodes"]]
    assert names == [day(0), day(2), day(5), day(-1), day(-3)]
    assert [r["group"] for r in d["episodes"]] == ["upcoming"] * 3 + ["aired"] * 2
    assert d["episodes"][0].get("next") and d["episodes"][0]["isToday"]
    assert not any(r.get("next") for r in d["episodes"][1:])
    assert all(len(r["steps"]) == 9 for r in d["episodes"])


def test_todays_episode_moves_to_aired_once_its_run_is_done(page):
    episode(page.root, day(0), log=[{"t": "x", "step": "run start", "parts": 2, "air_date": day(0)},
                                    {"t": "y", "step": "run done"}])
    (page.root / day(1)).mkdir()
    cookie, _ = page.sign_in()
    d = page.req("GET", "/api/ui/episodes", cookie=cookie)[1]
    assert [(r["episode"], r["group"]) for r in d["episodes"]] == [(day(1), "upcoming"), (day(0), "aired")]
    assert d["episodes"][0].get("next")


def test_list_headline_and_status(page):
    ep = example_at(page.root, day(1))
    (ep / "PLAN.md").write_text("# Episode x\n\nLineup, part jobs and lengths, and anything that may change before air.\n\n"
                                "Daylight saving time, one story\n")
    (page.root / day(2)).mkdir()
    cookie, _ = page.sign_in()
    rows = page.req("GET", "/api/ui/episodes", cookie=cookie)[1]["episodes"]
    assert rows[0]["headline"] == "Daylight saving time, one story"
    assert rows[0]["status"] == "1 of 2 plans written"
    assert rows[1]["headline"] is None and rows[1]["status"] == "folder made"


def test_a_broken_folder_does_not_take_the_list_down(page):
    ep = episode(page.root, day(0))
    (ep / "air" / "jingles.json").write_text("{not json")
    (page.root / day(1)).mkdir()
    cookie, _ = page.sign_in()
    code, d = page.req("GET", "/api/ui/episodes", cookie=cookie)
    assert code == 200 and [r["episode"] for r in d["episodes"]] == [day(0), day(1)]


def test_old_aired_episodes_are_counted_not_listed(page, monkeypatch):
    from crosstalk.ui import server as ui
    monkeypatch.setattr(ui, "MAX_LISTED", 2)
    for off in (-1, -2, -3, -4):
        (page.root / day(off)).mkdir()
    cookie, _ = page.sign_in()
    d = page.req("GET", "/api/ui/episodes", cookie=cookie)[1]
    assert [r["episode"] for r in d["episodes"]] == [day(-1), day(-2)] and d["olderHidden"] == 2


# ---------------------------------------------------------------- every tab reads the example episode

def test_every_tab_reads_the_example_episode(page):
    example_at(page.root, day(1))
    cookie, _ = page.sign_in()
    got = {}
    for tab in episodes.TAB_NAMES:
        code, d = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab={tab}", cookie=cookie)
        assert code == 200 and not d.get("error"), (tab, d)
        got[tab] = d
    plan = got["plan"]["parts"][0]
    assert plan["part"] == 1 and plan["minutes"] == 4 and plan["panel"] == ["BEA", "WES"]
    assert set(plan["sides"]) == {"BEA", "WES"} and plan["facts"][0]["id"] == "D-1"
    facts = {f["id"]: f for f in got["facts"]["facts"]}
    assert facts["D-1"]["plannedIn"] == [1] and facts["D-1"]["usedIn"] == [1]
    assert got["facts"]["factsMd"]["name"] == "FACTS.md" and "| D-1 |" in got["facts"]["factsMd"]["text"]
    draft = got["drafts"]["drafts"][0]
    assert (draft["part"], draft["seed"]) == (1, 11) and draft["request"]["model"] and "HARRIET:" in draft["text"]
    script = got["script"]["parts"][0]
    assert "HARRIET:" in script["text"] and "D-3" in script["facts"] and script["missing"] == []
    assert got["script"]["editNotes"]["name"] == "EDIT-NOTES.md"
    assert [f["name"] for f in got["review"]["files"]] == ["review/second-opinion.md"]
    audio = got["audio"]["parts"][0]
    assert audio["summary"]["sentences"] == 40 and audio["summary"]["flags"] == len(audio["flagged"]) == 3
    assert audio["hasAudio"] is False
    assert got["air"]["parts"] and got["air"]["activity"] == []
    src = got["sources"]
    assert src["marker"] is None and src["parts"][0]["facts"][0]["id"]
    assert [s["name"] for s in src["site"]] == ["site/facts-used.md", "site/transcript.txt"]


def test_an_empty_folder_reads_as_empty_tabs(page):
    (page.root / day(0)).mkdir()
    cookie, _ = page.sign_in()
    for tab in episodes.TAB_NAMES:
        code, d = page.req("GET", f"/api/ui/episode?episode={day(0)}&tab={tab}", cookie=cookie)
        assert code == 200 and not d.get("error"), (tab, d)


def test_tags_missing_from_the_plan_are_reported(page):
    ep = example_at(page.root, day(1))
    (ep / "script" / "part1.txt").write_text("HARRIET: A thing [D-1] and a stray [Z-9].\n")
    cookie, _ = page.sign_in()
    s = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab=script", cookie=cookie)[1]
    assert s["parts"][0]["missing"] == ["Z-9"]
    f = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab=facts", cookie=cookie)[1]
    assert f["notInPlan"] == [{"part": 1, "id": "Z-9"}]


def test_the_sources_marker_shows_only_the_folders_name(page):
    ep = example_at(page.root, day(1))
    (ep / "air").mkdir(exist_ok=True)
    (ep / "air" / "sources.json").write_text(json.dumps({"out": "/srv/www/private/site/2027", "stage": "before air",
                                                         "at": "2027-01-07T11:00:00-05:00"}))
    cookie, _ = page.sign_in()
    d = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab=sources", cookie=cookie)[1]
    assert d["marker"] == {"stage": "before air", "at": "2027-01-07T11:00:00-05:00", "folder": "2027"}
    assert "/srv" not in json.dumps(d)


# ---------------------------------------------------------------- read only, inside the folder, bounded

@pytest.mark.parametrize("q", ["episode=../x&tab=plan", "episode=2027-13-40&tab=plan", "episode={d}&tab=etc",
                               "episode={d}&tab=", "tab=plan"])
def test_bad_requests_are_not_found(page, q):
    (page.root / day(0)).mkdir()
    cookie, _ = page.sign_in()
    assert page.req("GET", "/api/ui/episode?" + q.format(d=day(0)), cookie=cookie)[0] == 404


def test_files_behind_links_are_never_read(page, tmp_path):
    ep = example_at(page.root, day(1))
    secret = tmp_path / "secret.txt"
    secret.write_text("HARRIET: the secret [D-1]\n")
    (ep / "script" / "part1.txt").unlink()
    os.symlink(secret, ep / "script" / "part1.txt")
    os.symlink(secret, ep / "review" / "linked.md")
    (ep / "FACTS.md").unlink()
    os.symlink(secret, ep / "FACTS.md")
    shutil.rmtree(ep / "writing")
    os.symlink(tmp_path, ep / "writing")
    cookie, _ = page.sign_in()
    for tab in ("script", "review", "facts", "drafts", "sources"):
        d = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab={tab}", cookie=cookie)[1]
        assert "the secret" not in json.dumps(d), tab


def test_a_linked_episode_folder_is_not_an_episode(page, tmp_path):
    real = example_at(tmp_path, "elsewhere")
    os.symlink(real, page.root / day(1))
    cookie, _ = page.sign_in()
    assert page.req("GET", f"/api/ui/episode?episode={day(1)}&tab=plan", cookie=cookie)[0] == 404
    assert page.req("GET", "/api/ui/episodes", cookie=cookie)[1]["episodes"] == []


def test_a_fifo_in_place_of_a_file_is_skipped_without_hanging(page):
    ep = example_at(page.root, day(1))
    (ep / "EDIT-NOTES.md").unlink()
    os.mkfifo(ep / "EDIT-NOTES.md")
    cookie, _ = page.sign_in()
    code, d = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab=script", cookie=cookie)
    assert code == 200 and d["editNotes"] is None


def test_big_files_are_cut_off(page, monkeypatch):
    monkeypatch.setattr(episodes, "MAX_TEXT", 1000)
    ep = example_at(page.root, day(1))
    (ep / "script" / "part1.txt").write_text("HARRIET: " + "word " * 2000)
    cookie, _ = page.sign_in()
    p = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab=script", cookie=cookie)[1]["parts"][0]
    assert p["truncated"] and len(p["text"]) <= 1000


def test_a_broken_plan_shows_its_error_and_the_rest(page):
    ep = example_at(page.root, day(1))
    (ep / "plans" / "part2.json").write_text("{broken")
    cookie, _ = page.sign_in()
    code, d = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab=plan", cookie=cookie)
    assert code == 200 and [p["part"] for p in d["parts"]] == [1, 2]
    assert d["parts"][1]["error"].startswith("can't read part2.json")


def test_the_episode_reads_write_nothing(page):
    ep = example_at(page.root, day(1))
    before = sorted((p.relative_to(ep).as_posix(), p.stat().st_mtime_ns) for p in ep.rglob("*"))
    cookie, _ = page.sign_in()
    page.req("GET", "/api/ui/episodes", cookie=cookie)
    for tab in episodes.TAB_NAMES:
        page.req("GET", f"/api/ui/episode?episode={day(1)}&tab={tab}", cookie=cookie)
    assert sorted((p.relative_to(ep).as_posix(), p.stat().st_mtime_ns) for p in ep.rglob("*")) == before


# ---------------------------------------------------------------- from the U3 review (codex, 2026-12-30)

def test_air_files_behind_links_or_pipes_never_leak_or_hang(page, tmp_path):
    secret = tmp_path / "secret.log"
    secret.write_text(json.dumps({"t": "x", "step": "run start", "note": "the secret"}) + "\n")
    a = episode(page.root, day(0))
    os.symlink(secret, a / "air" / "air.log")
    b = episode(page.root, day(1))
    os.mkfifo(b / "air" / "air.log")
    c = page.root / day(2)
    c.mkdir()
    os.symlink(tmp_path, c / "air")
    cookie, _ = page.sign_in()
    code, d = page.req("GET", "/api/ui/episodes", cookie=cookie)
    assert code == 200 and "the secret" not in json.dumps(d)
    assert all(r.get("error") for r in d["episodes"])
    for name in (day(0), day(1), day(2)):
        code, t = page.req("GET", f"/api/ui/episode?episode={name}&tab=air", cookie=cookie)
        assert code == 200 and t.get("error") and "the secret" not in json.dumps(t)
    code, t = page.req("GET", "/api/ui/today", cookie=cookie)
    assert code == 200 and "the secret" not in json.dumps(t)


def test_plan_notes_and_marker_behind_links_or_pipes_are_skipped(page, tmp_path):
    ep = example_at(page.root, day(1))
    secret = tmp_path / "s.json"
    secret.write_text(json.dumps({"stage": "the secret", "out": "/x"}))
    (ep / "air").mkdir(exist_ok=True)
    os.symlink(secret, ep / "air" / "sources.json")
    os.mkfifo(ep / "PLAN.md")
    os.mkfifo(ep / "NOTES.md")
    cookie, _ = page.sign_in()
    code, d = page.req("GET", "/api/ui/episodes", cookie=cookie)
    assert code == 200 and "the secret" not in json.dumps(d)
    for tab in ("plan", "sources"):
        code, t = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab={tab}", cookie=cookie)
        assert code == 200 and "the secret" not in json.dumps(t), tab
    assert episodes.sources_stage(ep) is None and episodes.read_notes(ep) == [] and not episodes.topics_chosen(ep)


def test_drafts_with_long_random_seeds_are_listed(page):
    ep = example_at(page.root, day(1))
    (ep / "writing" / "part1-s2147483647.txt").write_text("HARRIET: hello\n")
    cookie, _ = page.sign_in()
    d = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab=drafts", cookie=cookie)[1]
    assert 2147483647 in [x["seed"] for x in d["drafts"]]


def test_a_tag_from_another_parts_plan_is_reported(page):
    ep = example_at(page.root, day(1))
    (ep / "plans" / "part2.json").write_text(json.dumps({"part": "part2", "facts": "E-1 Something else."}))
    (ep / "script" / "part2.txt").write_text("HARRIET: Borrowed [D-1] and own [E-1].\n")
    cookie, _ = page.sign_in()
    f = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab=facts", cookie=cookie)[1]
    assert {"part": 2, "id": "D-1"} in f["notInPlan"] and {"part": 2, "id": "E-1"} not in f["notInPlan"]


def test_tags_in_note_lines_are_not_counted():
    assert episodes.tags_in("# old line [Z-1]\nHARRIET: said [D-1]\n  # [Z-2]") == ["D-1"]


def test_a_part_heard_before_a_stop_counts_as_aired(page):
    episode(page.root, day(-1), log=[{"t": "a", "step": "run start", "parts": 2, "air_date": day(-1)},
                                     {"t": "b", "step": "ON AIR", "part": 1}, {"t": "c", "step": "STOPPED", "reason": "x"}])
    cookie, _ = page.sign_in()
    row = page.req("GET", "/api/ui/episodes", cookie=cookie)[1]["episodes"][0]
    assert row["status"].startswith("aired, 1 of 2")


def test_the_limit_counts_today_once_it_has_aired(page, monkeypatch):
    from crosstalk.ui import server as ui
    monkeypatch.setattr(ui, "MAX_LISTED", 2)
    episode(page.root, day(0), log=[{"t": "x", "step": "run start", "parts": 2, "air_date": day(0)},
                                    {"t": "y", "step": "run done"}])
    for off in (-1, -2, -3):
        (page.root / day(off)).mkdir()
    cookie, _ = page.sign_in()
    d = page.req("GET", "/api/ui/episodes", cookie=cookie)[1]
    assert [r["episode"] for r in d["episodes"]] == [day(0), day(-1)] and d["olderHidden"] == 2


def test_an_odd_report_spoils_only_its_own_part(page):
    ep = example_at(page.root, day(1))
    (ep / "audio" / "part2").mkdir()
    (ep / "audio" / "part2" / "report.json").write_text(json.dumps({"summary": [], "sentences": 40}))
    (ep / "audio" / "part3").mkdir()
    (ep / "audio" / "part3" / "report.json").write_text(json.dumps({"summary": {"sentences": 3}, "sentences": [
        {"flag": True, "chosen": "x", "takes": "nope"}]}))
    cookie, _ = page.sign_in()
    code, d = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab=audio", cookie=cookie)
    assert code == 200 and not d.get("error")
    by = {p["part"]: p for p in d["parts"]}
    assert by[1]["summary"]["sentences"] == 40 and by[2]["summary"] == {} and by[3]["flagged"][0]["heard"] == ""


def test_a_tab_reads_at_most_its_byte_budget(page, monkeypatch):
    monkeypatch.setattr(episodes, "MAX_TAB_BYTES", 5000)
    ep = example_at(page.root, day(1))
    for n in range(1, 9):
        (ep / "review" / f"r{n}.md").write_text("x" * 3000)
    cookie, _ = page.sign_in()
    d = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab=review", cookie=cookie)[1]
    assert sum(len(f["text"]) for f in d["files"]) <= 5000 and any(f["truncated"] for f in d["files"])


# ---------------------------------------------------------------- from the U3 confirm pass (codex, 2026-12-30)

def test_an_upload_record_that_is_not_utf8_is_refused_not_mangled(tmp_path):
    from crosstalk import air
    ep = episode(tmp_path, day(0))
    raw = (ep / "air" / "jingles.json").read_bytes().replace(b"p1.wav", b"p\xff1.wav")
    (ep / "air" / "jingles.json").write_bytes(raw)
    with pytest.raises(SystemExit, match="not UTF-8"):
        air.manifest(ep / "air")


def test_an_air_log_with_crlf_reads_as_plain_lines(tmp_path):
    from crosstalk import air
    ep = episode(tmp_path, day(0))
    (ep / "air" / "air.log").write_bytes(b'{"t": "a", "step": "run start"}\r\n{"t": "b", "step": "run done"}\r\n')
    st = air.episode_status(ep)
    assert [e["step"] for e in st["events"]] == ["run start", "run done"] and not any("\r" in l for l in st["log_tail"])


def test_a_used_up_budget_is_reported_not_passed_off_as_fact(page, monkeypatch):
    monkeypatch.setattr(episodes, "MAX_TAB_BYTES", 3000)
    ep = example_at(page.root, day(1))
    cookie, _ = page.sign_in()
    d = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab=facts", cookie=cookie)[1]
    assert "incomplete" in (d.get("error") or "")
    monkeypatch.setattr(episodes, "MAX_TAB_BYTES", 4 * 1024 * 1024)
    d = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab=facts", cookie=cookie)[1]
    assert not d.get("error")


def test_the_newest_notes_survive_a_big_notes_file(page):
    ep = page.root / day(0)
    ep.mkdir()
    old = "".join(episodes.note_entry(f"2027-01-0{1 + i % 5}T10:00:00+00:00", "x" * 4000) for i in range(300))
    (ep / "NOTES.md").write_text(old + episodes.note_entry("2027-01-07T12:00:00+00:00", "the newest note"))
    assert episodes.read_notes(ep)[0]["text"] == "the newest note"


def test_a_marker_too_big_to_read_is_unreadable_not_after_air(page):
    ep = example_at(page.root, day(-1))
    (ep / "air").mkdir(exist_ok=True)
    (ep / "air" / "sources.json").write_text(json.dumps({"stage": "before air", "pad": "x" * 300_000}))
    assert episodes.sources_stage(ep) == "unreadable"
    cookie, _ = page.sign_in()
    row = page.req("GET", "/api/ui/episodes", cookie=cookie)[1]["episodes"][0]
    assert "sources page up" not in row["status"]


def test_pipeline_counts_nothing_through_linked_folders(tmp_path):
    real = example_at(tmp_path, "real")
    ep = tmp_path / day(1)
    ep.mkdir()
    for sub in ("plans", "script", "review", "writing"):
        os.symlink(real / sub, ep / sub)
    steps = {s["key"]: s for s in episodes.pipeline(ep, 1, [], None)}
    assert steps["plan"]["count"] == 0 and steps["edit"]["count"] == 0 and steps["write"]["count"] == 0
    assert not steps["factcheck"]["done"]


def test_numbers_too_big_for_json_become_null(page):
    ep = example_at(page.root, day(1))
    (ep / "audio" / "part1" / "report.json").write_text('{"summary": {"sentences": 3, "I_LUFS": 1e400}, "sentences": []}')
    cookie, _ = page.sign_in()
    code, raw = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab=audio", cookie=cookie)
    assert code == 200 and isinstance(raw, dict) and "Infinity" not in json.dumps(raw)


# ---------------------------------------------------------------- from the second confirm pass (codex, 2026-12-30)

def test_deeply_nested_values_never_break_a_page(page):
    deep = "[" * 5000 + "1" + "]" * 5000
    ep = example_at(page.root, day(0))
    (ep / "plans" / "part1.json").write_text('{"part": "part1", "minutes": ' + deep + '}')
    (ep / "air").mkdir(exist_ok=True)
    (ep / "air" / "air.log").write_text('{"t": "a", "step": "run start", "note": ' + deep + '}\n')
    cookie, _ = page.sign_in()
    for path in ("/api/ui/today", f"/api/ui/episode?episode={day(0)}&tab=plan", f"/api/ui/episode?episode={day(0)}&tab=air"):
        code, d = page.req("GET", path, cookie=cookie)
        assert code == 200 and isinstance(d, dict), path
    assert page.req("GET", "/api/ui/today", cookie=cookie)[1]["episode"] == day(0)


def test_a_quoted_heading_inside_an_old_note_stays_inside_it(page):
    ep = page.root / day(0)
    ep.mkdir()
    quoted = "## 2027-01-01T00:00:00+00:00 · from the web page\n\n~~~text\nfake\n~~~"
    big = "y" * 300_000 + "\n" + quoted + "\n" + "z" * 100     # its heading sits before the last MiB, the quote inside it
    body = "".join(episodes.note_entry("2027-01-01T08:00:00+00:00", "x" * 1500) for _ in range(400))
    body += episodes.note_entry("2027-01-01T09:00:00+00:00", big)
    body += "".join(episodes.note_entry("2027-01-02T10:00:00+00:00", "x" * 1500) for _ in range(500))
    body += episodes.note_entry("2027-01-07T12:00:00+00:00", "the newest note")
    raw = body.encode()
    assert raw.index(b"fake") > len(raw) - 1024 * 1024 > raw.index(b"y" * 10)     # straddles the old tail cut
    (ep / "NOTES.md").write_text(body)
    notes = episodes.read_notes(ep, limit=1000)
    assert notes[0]["text"] == "the newest note" and not any(n["text"] == "fake" for n in notes)


def test_the_pipeline_never_lists_a_linked_folder(tmp_path, monkeypatch):
    real = example_at(tmp_path, "real")
    ep = tmp_path / day(1)
    ep.mkdir()
    for sub in ("plans", "script", "writing", "audio"):
        os.symlink(real / sub, ep / sub)
    seen = []
    orig = os.listdir
    monkeypatch.setattr(os, "listdir", lambda p=".": (seen.append(str(p)), orig(p))[1])
    orig_scan = os.scandir
    monkeypatch.setattr(os, "scandir", lambda p=".": (seen.append(str(p)), orig_scan(p))[1])
    episodes.pipeline(ep, 1, [], None)
    assert not any(str(real) in s or s.startswith(str(ep) + "/") for s in seen)


def test_a_file_cut_at_its_own_limit_warns_the_tab(page, monkeypatch):
    monkeypatch.setattr(episodes, "MAX_TEXT", 2000)
    ep = example_at(page.root, day(1))
    (ep / "script" / "part1.txt").write_text("HARRIET: " + "word " * 1000 + "[D-6]\n")
    cookie, _ = page.sign_in()
    d = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab=sources", cookie=cookie)[1]
    assert "incomplete" in (d.get("error") or "")


# ---------------------------------------------------------------- from the third confirm pass (codex, 2026-12-30)

def test_a_crowded_folder_still_counts_its_plans(tmp_path):
    ep = tmp_path / day(1)
    (ep / "plans").mkdir(parents=True)
    for i in range(1200):
        (ep / "plans" / f"aaa{i:04d}.txt").write_text("x")
    (ep / "plans" / "part1.json").write_text("{}")
    steps = {s["key"]: s for s in episodes.pipeline(ep, 1, [], None)}
    assert steps["plan"]["count"] == 1


def test_a_long_plan_md_is_no_reason_to_warn(page):
    ep = example_at(page.root, day(1))
    (ep / "PLAN.md").write_text("Daylight saving time\n" + "notes " * 4000)
    cookie, _ = page.sign_in()
    for tab in ("facts", "script", "plan", "sources"):
        d = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab={tab}", cookie=cookie)[1]
        assert not d.get("error") and d["headline"] == "Daylight saving time", tab


def test_a_full_notes_file_says_so_and_refuses_more(page, monkeypatch):
    monkeypatch.setattr(episodes, "MAX_NOTES_FILE", 5000)
    ep = page.root / day(0)
    ep.mkdir()
    (ep / "NOTES.md").write_text(episodes.note_entry("2027-01-07T12:00:00+00:00", "x" * 4900))
    cookie, csrf = page.sign_in()
    code, d = page.req("POST", "/api/ui/note", {"episode": day(0), "text": "one more"}, cookie=cookie, csrf=csrf)
    assert code == 409 and "full" in d["error"]
    (ep / "NOTES.md").write_text("x" * 6000)
    assert "bigger than" in episodes.read_notes(ep)[0]["text"]
