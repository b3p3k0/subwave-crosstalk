# SPDX-License-Identifier: GPL-3.0-or-later
"""Outlets: the preferred and banned lists, the check that marks facts, Seen in research, and the page's reads
and changes (the same functions as `crosstalk outlets`)."""
import datetime as dt
import json
import os
import shutil
import tomllib
from pathlib import Path

import pytest

from crosstalk import outlets
from test_today import UTC, Page

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "episode"


def day(offset):
    return (dt.datetime.now(UTC).date() + dt.timedelta(days=offset)).isoformat()


def lists(preferred=(), banned=(), only=False):
    mk = lambda a: {"address": outlets.address_of(a), "name": "", "why": ""}
    return {"preferred_only": only, "preferred": [mk(a) for a in preferred], "banned": [mk(a) for a in banned]}


# ---------------------------------------------------------------- addresses and matching

@pytest.mark.parametrize("raw,want", [("https://www.County.gov/path?x", "county.gov"), ("county.gov", "county.gov"),
                                      ("WWW.apnews.com/article/1", "apnews.com"), ("*.Content-Mill.example", "*.content-mill.example"),
                                      ("example.com:8080", "example.com"), ("AP", "AP"), ("Associated Press", "Associated Press")])
def test_addresses_are_kept_in_one_form(raw, want):
    assert outlets.address_of(raw) == want


@pytest.mark.parametrize("raw", ["", " ", "x", "a" * 121])
def test_bad_addresses_are_refused(raw):
    with pytest.raises(outlets.OutletError):
        outlets.address_of(raw)


@pytest.mark.parametrize("entry,piece,hit", [
    ("county.gov", "County report, https://www.county.gov/item/6", True),
    ("county.gov", "https://news.county.gov/x", False),
    ("*.county.gov", "https://news.county.gov/x", True),
    ("*.county.gov", "https://county.gov/x", True),
    ("county.gov", "https://notcounty.gov/x", False),
    ("congress.gov", "Congress.gov, S.623, 117th Congress (primary)", True),
    ("AP", "Congress.gov (primary); AP", True),
    ("AP", "APPLE Daily", False),
    ("Associated Press", "the Associated   Press wire", True),
    ("AP", "https://ap.example/AP-story", False),
])
def test_matching(entry, piece, hit):
    assert outlets.matches(outlets.address_of(entry), piece) is hit


def test_sources_split_at_semicolons_outside_brackets():
    assert outlets.split_sources("A (one; two); B, https://b.example/x;  ; C") == ["A (one; two)", "B, https://b.example/x", "C"]


# ---------------------------------------------------------------- the file

def test_changes_round_trip_and_keep_one_list_per_address(tmp_path):
    f = tmp_path / "outlets.toml"
    outlets.prefer(f, "https://www.county.gov/", name='County "gov"', why="primary\\records")
    outlets.ban(f, "*.mill.example", why="copies\tother outlets")
    outlets.ban(f, "county.gov", why="changed my mind")           # banning takes it off the preferred list
    outlets.only(f, True)
    got = outlets.read(f)
    assert got["preferred_only"] is True and got["preferred"] == []
    assert [e["address"] for e in got["banned"]] == ["*.mill.example", "county.gov"]
    outlets.prefer(f, "Ünïcode Wire 📻", why="names are fine")
    assert outlets.read(f)["preferred"][0]["address"] == "Ünïcode Wire 📻"
    tomllib.loads(f.read_text())
    outlets.remove(f, "COUNTY.GOV")
    assert [e["address"] for e in outlets.read(f)["banned"]] == ["*.mill.example"]
    with pytest.raises(outlets.OutletError, match="neither list"):
        outlets.remove(f, "nowhere.example")


def test_a_missing_file_is_empty_lists(tmp_path):
    assert outlets.read(tmp_path / "outlets.toml") == outlets.empty()


def test_a_file_written_by_hand_is_read(tmp_path):
    f = tmp_path / "outlets.toml"
    f.write_text('# mine\npreferred_only = true\npreferred = ["apnews.com"]\n[[banned]]\naddress = "x.example"\nwhy = "no"\n')
    got = outlets.read(f)
    assert got["preferred_only"] and got["preferred"][0]["address"] == "apnews.com" and got["banned"][0]["why"] == "no"


@pytest.mark.parametrize("text", ["preferred = 3\n", "[[preferred]]\nname = \"no address\"\n", "not toml ="])
def test_a_broken_file_is_reported(tmp_path, text):
    f = tmp_path / "outlets.toml"
    f.write_text(text)
    with pytest.raises(outlets.OutletError):
        outlets.read(f)


def test_a_linked_file_is_never_read_or_written(tmp_path):
    real = tmp_path / "elsewhere.toml"
    real.write_text('preferred = ["secret.example"]\n')
    f = tmp_path / "outlets.toml"
    os.symlink(real, f)
    with pytest.raises(outlets.OutletError):
        outlets.read(f)
    with pytest.raises(outlets.OutletError):
        outlets.ban(f, "x.example")
    assert real.read_text() == 'preferred = ["secret.example"]\n'


# ---------------------------------------------------------------- facts and the check

def test_the_example_facts_and_their_sources():
    facts = {f["id"]: f for f in outlets.episode_facts(EXAMPLE)[0]}
    assert sorted(facts) == ["D-1", "D-2", "D-3", "D-4", "D-5", "D-6"]
    assert [outlets.key_of(p) for p in facts["D-3"]["sources"]] == ["congress.gov", "AP"]
    assert facts["D-5"]["from"] == "FACTS.md"


def test_a_fact_only_in_a_plan_takes_its_sources_from_the_bracket(tmp_path):
    ep = tmp_path / "ep"
    shutil.copytree(EXAMPLE, ep)
    (ep / "plans" / "part2.json").write_text(json.dumps({"facts": "E-1 The ferry runs twice a day. (County ferry office; https://ferry.example/times)"}))
    f = {x["id"]: x for x in outlets.episode_facts(ep)[0]}["E-1"]
    assert f["fact"] == "The ferry runs twice a day." and [outlets.key_of(p) for p in f["sources"]] == ["County ferry office", "ferry.example"]


def test_the_check_marks_banned_and_missing_preferred():
    out = {f["id"]: f for f in outlets.check(EXAMPLE, lists(preferred=["congress.gov"], banned=["*.aasm.org"], only=True))[0]}
    assert out["D-3"]["marks"] == []
    assert any("banned outlet: *.aasm.org" in m for m in out["D-5"]["marks"])
    assert all("no preferred outlet" in " ".join(out[i]["marks"]) for i in ("D-1", "D-2", "D-4", "D-6"))
    off = {f["id"]: f for f in outlets.check(EXAMPLE, lists(banned=["*.aasm.org"]))[0]}
    assert [i for i, f in off.items() if f["marks"]] == ["D-5"]


def test_seen_lists_outlets_on_neither_list_with_their_facts(tmp_path):
    root = tmp_path / "episodes"
    ep = root / day(-1)
    shutil.copytree(EXAMPLE, ep)
    old = root / day(-30)
    shutil.copytree(EXAMPLE, old)
    rows, problems = outlets.seen(root, lists(preferred=["congress.gov"]), dt.datetime.now(UTC).date(), 14,
                                  aired=lambda e: {1: "finished"})
    assert problems == []
    by = {r["address"]: r for r in rows}
    assert "congress.gov" not in by and "AP" in by
    ap = by["AP"]
    assert ap["count"] == 1 and ap["last"] == day(-1)
    f = ap["facts"][0]
    assert f["id"] == "D-3" and f["others"] == ["congress.gov"] and f["usedIn"] == [1] and f["aired"] == [1]


def run_cli(tmp_path, *args):
    conf = tmp_path / "crosstalk.toml"
    if not conf.exists():
        conf.write_text('[station]\napi = "http://127.0.0.1:9/api"\n[show]\nanchor = "A"\n[cast.A]\nname = "A"\n'
                        '[air]\ntimezone = "UTC"\npart_times = ["12:00:00"]\nlatest_start = ["12:05"]\n')
    return outlets.main(["--config", str(conf), *args])


def test_the_cli_changes_the_lists_and_checks_an_episode(tmp_path, capsys):
    assert run_cli(tmp_path, "check", str(EXAMPLE)) == 0
    assert run_cli(tmp_path, "ban", "jcsm.aasm.org", "--why", "test") == 0
    assert (tmp_path / "outlets.toml").exists()
    assert run_cli(tmp_path, "check", str(EXAMPLE)) == 1
    assert "D-5: cites a banned outlet: jcsm.aasm.org (test)" in capsys.readouterr().out
    assert run_cli(tmp_path, "remove", "nowhere.example") == 2
    assert run_cli(tmp_path, "only", "on") == 0 and outlets.read(tmp_path / "outlets.toml")["preferred_only"]


# ---------------------------------------------------------------- the page

@pytest.fixture
def page(tmp_path):
    p = Page(tmp_path)
    yield p
    p.srv.shutdown()
    p.srv.server_close()


def test_outlets_need_sign_in_and_csrf(page):
    assert page.req("GET", "/api/ui/outlets")[0] == 401
    code, body = page.req("GET", "/outlets")
    assert code == 200 and b"signin" in body
    cookie, csrf = page.sign_in()
    assert page.req("POST", "/api/ui/outlets", {"op": "ban", "address": "x.example"}, cookie=cookie)[0] == 403
    assert page.req("POST", "/api/ui/outlets", {"op": "ban", "address": "x.example"}, cookie=cookie, csrf=csrf,
                    origin=False)[0] == 403
    assert not (page.root.parent / "outlets.toml").exists()


def test_the_page_changes_the_lists_through_the_shared_functions(page):
    cookie, csrf = page.sign_in()
    code, d = page.req("POST", "/api/ui/outlets", {"op": "prefer", "address": "https://www.County.gov/", "name": "County",
                                                    "why": "primary"}, cookie=cookie, csrf=csrf)
    assert code == 200 and d["ok"] and d["preferred"][0]["address"] == "county.gov"
    code, d = page.req("POST", "/api/ui/outlets", {"op": "only", "on": True}, cookie=cookie, csrf=csrf)
    assert code == 200 and d["preferredOnly"] is True
    assert outlets.read(page.root.parent / "outlets.toml")["preferred_only"] is True
    for bad in ({"op": "nuke"}, {"op": "only", "on": "yes"}, {"op": "ban", "address": ""}, {"op": "ban", "address": "a" * 200}):
        assert page.req("POST", "/api/ui/outlets", bad, cookie=cookie, csrf=csrf)[0] == 400, bad
    assert page.req("GET", "/api/ui/outlets", cookie=cookie)[1]["preferred"][0]["name"] == "County"


def test_seen_and_the_facts_tab_read_the_lists(page):
    shutil.copytree(EXAMPLE, page.root / day(-1))
    cookie, csrf = page.sign_in()
    page.req("POST", "/api/ui/outlets", {"op": "ban", "address": "jcsm.aasm.org", "why": "test"}, cookie=cookie, csrf=csrf)
    d = page.req("GET", "/api/ui/outlets", cookie=cookie)[1]
    assert "AP" in [r["address"] for r in d["seen"]] and "jcsm.aasm.org" not in [r["address"] for r in d["seen"]]
    f = page.req("GET", f"/api/ui/episode?episode={day(-1)}&tab=facts", cookie=cookie)[1]
    marked = {x["id"]: x["marks"] for x in f["outlets"]["facts"] if x["marks"]}
    assert list(marked) == ["D-5"]
    s = page.req("GET", f"/api/ui/episode?episode={day(-1)}&tab=script", cookie=cookie)[1]
    assert any(x["id"] == "D-5" and x["sources"][0]["banned"] for x in s["outlets"]["facts"])


def test_a_broken_outlets_file_shows_its_error_and_nothing_breaks(page):
    (page.root.parent / "outlets.toml").write_text("preferred = 3\n")
    shutil.copytree(EXAMPLE, page.root / day(1))
    cookie, _ = page.sign_in()
    code, d = page.req("GET", "/api/ui/outlets", cookie=cookie)
    assert code == 200 and d["error"]
    code, f = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab=facts", cookie=cookie)
    assert code == 200 and f["outlets"]["error"] and f["facts"]


# ---------------------------------------------------------------- from the U4 review (codex, 2026-12-30)

def test_more_entries_than_allowed_is_an_error_not_a_quiet_cut(tmp_path):
    f = tmp_path / "outlets.toml"
    f.write_text("banned = [" + ", ".join(f'"b{i}.example"' for i in range(outlets.MAX_ENTRIES + 1)) + "]\n")
    with pytest.raises(outlets.OutletError, match="at most"):
        outlets.read(f)
    with pytest.raises(outlets.OutletError):
        outlets.prefer(f, "x.example")
    assert f.read_text().count(".example") == outlets.MAX_ENTRIES + 1          # nothing was lost


@pytest.mark.parametrize("piece", ["see https://county.gov, page 2", "<https://county.gov>", "the county.gov.",
                                   "County (county.gov)", "https://other.example/x and county.gov",
                                   "HTTPS://WWW.COUNTY.GOV/x", "[county](https://county.gov/a)"])
def test_domains_are_found_however_they_are_written(piece):
    assert outlets.matches("county.gov", piece)


def test_names_ignore_links_in_any_case_and_collapse_spaces():
    assert not outlets.matches("AP", "HTTPS://other.example/AP-story")
    assert outlets.address_of("Associated   Press") == "Associated Press"
    assert outlets.matches("Associated Press", "the Associated \n Press")
    assert outlets.address_of("county.gov?topic=x") == "county.gov"
    assert outlets.address_of("county.gov#top") == "county.gov"


def test_a_missing_or_broken_episode_is_not_a_pass(tmp_path):
    with pytest.raises(outlets.OutletError):
        outlets.check(tmp_path / "nope", lists())
    ep = tmp_path / "ep"
    shutil.copytree(EXAMPLE, ep)
    (ep / "plans" / "part2.json").write_text("{broken")
    facts, problems = outlets.check(ep, lists())
    assert facts and any("part2.json" in p for p in problems)
    assert run_cli(tmp_path, "check", str(ep)) == 1


def test_a_fact_sheet_too_big_is_not_a_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(outlets.episodes, "MAX_TEXT", 500)
    ep = tmp_path / "ep"
    shutil.copytree(EXAMPLE, ep)
    assert outlets.check(ep, lists())[1]


def test_a_linked_or_odd_lists_file_is_refused(tmp_path):
    f = tmp_path / "outlets.toml"
    os.mkfifo(f)
    with pytest.raises(outlets.OutletError):
        outlets.read(f)


def test_the_writer_never_makes_a_file_it_cannot_read(tmp_path, monkeypatch):
    monkeypatch.setattr(outlets, "MAX_FILE", 2000)
    f = tmp_path / "outlets.toml"
    with pytest.raises(outlets.OutletError, match="bigger than"):
        for i in range(100):
            outlets.ban(f, f"b{i}.example", why="x" * 150)
    outlets.read(f)


@pytest.mark.parametrize("text,msg", [('preferred_only = "true"\n', "true or false"),
                                      ('preferred = [{address = ["a.example"]}]\n', "must be text"),
                                      ('preferred = ["a.example"]\nbanned = ["A.example"]\n', "both lists")])
def test_the_file_is_read_strictly(tmp_path, text, msg):
    f = tmp_path / "outlets.toml"
    f.write_text(text)
    with pytest.raises(outlets.OutletError, match=msg):
        outlets.read(f)


def test_tables_with_escaped_pipes_and_empty_cells():
    text = "| ID | Fact | Sources |\n|---|---|---|\n| D-1 | a \\| b | county.gov |\n| D-2 | c | |\n\n" \
           "| ID | Sources |\n|--|--|\n| D-3 | AP |\n"
    rows = outlets.sheet_facts(text)
    assert rows == [("D-1", "a | b", "county.gov"), ("D-2", "c", ""), ("D-3", "", "AP")]
    marked = outlets.check_facts([{"id": "D-2", "fact": "c", "sources": [], "from": "x"}], lists())
    assert marked[0]["marks"] == ["no source given"]


def test_plan_brackets_may_nest():
    assert outlets.last_bracket("News. (County (primary); AP)") == ("News.", "County (primary); AP")
    assert outlets.split_sources("County (primary); AP") == ["County (primary)", "AP"]


def test_many_sources_are_marked_not_dropped():
    f = {"id": "D-1", "fact": "x", "sources": [f"s{i}.example" for i in range(outlets.MAX_SOURCES + 1)], "from": "x"}
    assert any("more than" in m for m in outlets.check_facts([f], lists())[0]["marks"])


def test_seen_stays_near_today_and_counts_a_fact_once_per_outlet(tmp_path):
    root = tmp_path / "episodes"
    for name in (day(0), day(100)):
        ep = root / name
        (ep / "plans").mkdir(parents=True)
        (ep / "plans" / "part1.json").write_text(json.dumps({"facts": "E-1 X. (https://a.example/1; https://a.example/2)"}))
    rows, _ = outlets.seen(root, lists(), dt.datetime.now(UTC).date(), 14, aired=lambda e: None)
    assert [(r["address"], r["count"]) for r in rows] == [("a.example", 1)]
    assert rows[0]["facts"][0]["aired"] is None


def test_regexes_stay_fast_on_long_input():
    import time
    for piece in ["a" * 20000 + ".", "(" * 8000 + "x", "a-" * 10000, "Associated" + " " * 3000 + "Pressx"]:
        t = time.perf_counter()
        outlets.hosts_in(piece)
        outlets.key_of(piece)
        outlets.matches("Associated Press News", piece)
        assert time.perf_counter() - t < 0.5, piece[:20]


def test_the_page_survives_broken_air_settings(page):
    page.st.cfg["air"] = {"timezone": "UTC"}
    cookie, csrf = page.sign_in()
    code, d = page.req("GET", "/api/ui/outlets", cookie=cookie)
    assert code == 200 and d["seenError"]
    code, d = page.req("POST", "/api/ui/outlets", {"op": "ban", "address": "x.example"}, cookie=cookie, csrf=csrf)
    assert code == 200 and d["ok"] and d["banned"][0]["address"] == "x.example"


def test_the_web_check_counts_every_fact_and_puts_marked_ones_first(page, monkeypatch):
    from crosstalk.ui import server as ui
    monkeypatch.setattr(ui, "MAX_CHECK_SHOWN", 3)
    ep = page.root / day(1)
    (ep / "plans").mkdir(parents=True)
    lines = "\n".join(f"E-{i} Fact {i}. (ok.example)" for i in range(1, 8)) + "\nE-8 Bad. (bad.example)"
    (ep / "plans" / "part1.json").write_text(json.dumps({"facts": lines}))
    cookie, csrf = page.sign_in()
    page.req("POST", "/api/ui/outlets", {"op": "ban", "address": "bad.example"}, cookie=cookie, csrf=csrf)
    d = page.req("GET", f"/api/ui/episode?episode={day(1)}&tab=facts", cookie=cookie)[1]["outlets"]
    assert d["total"] == 8 and d["marked"] == 1 and d["facts"][0]["id"] == "E-8" and len(d["facts"]) == 3


# ---------------------------------------------------------------- from the U4 confirm pass (codex, 2026-12-30)

@pytest.mark.parametrize("piece", ["https://other.example/search?q=county.gov", "https://other.example/#county.gov",
                                   "https://other.example/county.gov/page"])
def test_a_link_path_is_never_read_as_an_address(piece):
    assert not outlets.matches("county.gov", piece)
    assert outlets.hosts_in(piece)[0] == "other.example"


def test_the_link_host_comes_before_names_that_look_like_files():
    assert outlets.key_of("[report.pdf](https://county.gov/report.pdf)") == "county.gov"
    assert outlets.key_of("[v1.2.beta](https://county.gov/release)") == "county.gov"


def test_many_links_stay_fast():
    import time
    piece = " ".join(f"https://h{i}.example/x" for i in range(8000))
    entries = [{"address": f"e{i}.example", "name": "", "why": ""} for i in range(200)]
    t = time.perf_counter()
    outlets.match_list(entries, piece)
    assert time.perf_counter() - t < 0.5


def test_a_folder_in_place_of_the_lists_file_is_an_error_without_a_leak(tmp_path):
    f = tmp_path / "outlets.toml"
    f.mkdir()
    before = len(os.listdir("/proc/self/fd")) if os.path.isdir("/proc/self/fd") else None
    for _ in range(5):
        with pytest.raises(outlets.OutletError):
            outlets.read(f)
    if before is not None:
        assert len(os.listdir("/proc/self/fd")) == before


@pytest.mark.parametrize("text", ["banned = false\n", "preferred = 0\n",
                                  'preferred = ["a.example", {address = "a.example", name = 3}]\n'])
def test_lists_of_the_wrong_kind_are_errors(tmp_path, text):
    f = tmp_path / "outlets.toml"
    f.write_text(text)
    with pytest.raises(outlets.OutletError):
        outlets.read(f)


def test_an_unreadable_sheet_or_too_many_plans_is_not_a_pass(tmp_path, monkeypatch):
    ep = tmp_path / "ep"
    shutil.copytree(EXAMPLE, ep)
    (ep / "FACTS.md").unlink()
    os.symlink(EXAMPLE / "FACTS.md", ep / "FACTS.md")
    assert any("FACTS.md" in p for p in outlets.check(ep, lists())[1])
    monkeypatch.setattr(outlets.episodes, "MAX_FILES", 2)
    for n in (2, 3):
        (ep / "plans" / f"part{n}.json").write_text("{}")
    assert any("more than 2 plans" in p for p in outlets.check(ep, lists())[1])


def test_tables_without_edge_pipes_are_read():
    text = "| ID | Sources |\n|---|---|\n| D-1 | AP |\n\nID | Fact | Sources\n---|---|---\nD-2 | b | county.gov\n"
    assert outlets.sheet_facts(text) == [("D-1", "", "AP"), ("D-2", "b", "county.gov")]


def test_seen_charges_air_reads_to_its_budget(page, monkeypatch):
    monkeypatch.setattr(outlets, "SEEN_BYTES", 10)
    shutil.copytree(EXAMPLE, page.root / day(-1))
    cookie, _ = page.sign_in()
    d = page.req("GET", "/api/ui/outlets", cookie=cookie)[1]
    assert d["seenIncomplete"]


def test_the_zone_comes_back_even_with_a_broken_lists_file(page):
    (page.root.parent / "outlets.toml").write_text("preferred = 3\n")
    cookie, _ = page.sign_in()
    d = page.req("GET", "/api/ui/outlets", cookie=cookie)[1]
    assert d["error"] and d["timezone"] == "UTC"


def test_page_fields_of_the_wrong_type_are_refused(page):
    cookie, csrf = page.sign_in()
    for body in ({"op": "prefer", "address": "a.example", "name": 0}, {"op": "ban", "address": "a.example", "why": False}):
        assert page.req("POST", "/api/ui/outlets", body, cookie=cookie, csrf=csrf)[0] == 400, body
