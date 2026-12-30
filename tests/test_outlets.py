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
    facts = {f["id"]: f for f in outlets.episode_facts(EXAMPLE)}
    assert sorted(facts) == ["D-1", "D-2", "D-3", "D-4", "D-5", "D-6"]
    assert [outlets.key_of(p) for p in facts["D-3"]["sources"]] == ["congress.gov", "AP"]
    assert facts["D-5"]["from"] == "FACTS.md"


def test_a_fact_only_in_a_plan_takes_its_sources_from_the_bracket(tmp_path):
    ep = tmp_path / "ep"
    shutil.copytree(EXAMPLE, ep)
    (ep / "plans" / "part2.json").write_text(json.dumps({"facts": "E-1 The ferry runs twice a day. (County ferry office; https://ferry.example/times)"}))
    f = {x["id"]: x for x in outlets.episode_facts(ep)}["E-1"]
    assert f["fact"] == "The ferry runs twice a day." and [outlets.key_of(p) for p in f["sources"]] == ["County ferry office", "ferry.example"]


def test_the_check_marks_banned_and_missing_preferred():
    out = {f["id"]: f for f in outlets.check(EXAMPLE, lists(preferred=["congress.gov"], banned=["*.aasm.org"], only=True))}
    assert out["D-3"]["marks"] == []
    assert any("banned outlet: *.aasm.org" in m for m in out["D-5"]["marks"])
    assert all("no preferred outlet" in " ".join(out[i]["marks"]) for i in ("D-1", "D-2", "D-4", "D-6"))
    off = {f["id"]: f for f in outlets.check(EXAMPLE, lists(banned=["*.aasm.org"]))}
    assert [i for i, f in off.items() if f["marks"]] == ["D-5"]


def test_seen_lists_outlets_on_neither_list_with_their_facts(tmp_path):
    root = tmp_path / "episodes"
    ep = root / day(-1)
    shutil.copytree(EXAMPLE, ep)
    old = root / day(-30)
    shutil.copytree(EXAMPLE, old)
    rows = outlets.seen(root, lists(preferred=["congress.gov"]), dt.datetime.now(UTC).date(), 14,
                        aired=lambda e: {1: "finished"})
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
