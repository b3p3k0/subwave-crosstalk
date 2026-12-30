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
