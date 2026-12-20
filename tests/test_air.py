# SPDX-License-Identifier: GPL-3.0-or-later
"""The air runner against a fake Subwave station: the rules that keep a show from playing twice or off its schedule."""
import datetime as dt
import json
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from crosstalk import air, config

TOKEN = "swt_test_secret_value"


class Station:
    def __init__(self):
        self.ratio = 0
        self.show = "s_xt"
        self.override = None
        self.jingles = {}          # filename -> seconds
        self.presses = []          # filenames, in order
        self.pending = []
        self.marker = {}
        self.echo_token_on_play = False
        self.lock = threading.Lock()

    def tick(self):
        """Start the next pending jingle once the last one has ended (a track boundary every half second)."""
        now = time.time() * 1000
        with self.lock:
            end = self.marker.get("startedAt", 0) + self.marker.get("durationSec", 0) * 1000
            if self.pending and now >= end + 500:
                fn = self.pending.pop(0)
                self.marker = {"filename": fn, "startedAt": now, "durationSec": self.jingles[fn], "queuedSec": 0}


def make_server(st):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def authed(self):
            if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                self.send(401, {"error": "unauthorized"})
                return False
            return True

        def do_GET(self):
            st.tick()
            p = self.path
            if p == "/api/schedule":
                return self.send(200, {"override": st.override})
            if p == "/api/now-playing":
                return self.send(200, {"context": {"activeShow": {"id": st.show}}})
            if not self.authed():
                return
            if p == "/api/settings":
                return self.send(200, {"values": {"jingleRatio": st.ratio, "shows": [{"id": "s_xt"}],
                                                  "personas": [{"id": "p_anchor", "tts": {"engine": "kokoro"}}]}})
            if p == "/api/jingles":
                return self.send(200, {"jingles": [{"filename": f} for f in st.jingles]})
            if p == "/api/dj/seam":
                return self.send(200, {"asOf": time.time() * 1000, "markers": {"jingle": st.marker}})
            self.send(404, {"error": "no route"})

        def do_POST(self):
            st.tick()
            if not self.authed():
                return
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            if self.path == "/api/jingles/upload":
                fn = f"jingle_{len(st.jingles):04d}.wav"
                st.jingles[fn] = 1.0
                return self.send(200, {"filename": fn})
            if self.path.endswith("/play"):
                fn = self.path.split("/")[-2]
                if st.echo_token_on_play:
                    return self.send(500, {"error": f"boom Authorization: Bearer {TOKEN}"})
                if fn in st.pending:
                    return self.send(409, {"error": "already queued", "reason": "already-queued"})
                st.presses.append(fn)
                st.pending.append(fn)
                return self.send(200, {"ok": True})
            self.send(404, {"error": "no route"})

        def do_DELETE(self):
            if not self.authed():
                return
            fn = self.path.split("/")[-1]
            if fn not in st.jingles:
                return self.send(400, {"error": f"unknown jingle: {fn}"})
            st.jingles.pop(fn)
            self.send(200, {"ok": True})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture
def env(tmp_path, monkeypatch):
    st = Station()
    srv = make_server(st)
    monkeypatch.setattr(air, "POLL", 0.2)
    monkeypatch.setenv("SUBWAVE_TOKEN", TOKEN)
    monkeypatch.setenv("SUBWAVE_AIR_TOKEN", TOKEN)
    now = dt.datetime.now(dt.timezone.utc)
    t = lambda s: (now + dt.timedelta(seconds=s)).strftime("%H:%M:%S")
    if t(0) > t(120):
        pytest.skip("too close to midnight UTC for a same-day schedule")
    (tmp_path / "cast").mkdir()
    (tmp_path / "cast" / "a.md").write_text("anchor")
    cfg_text = f'''
[station]
api = "http://127.0.0.1:{srv.server_address[1]}/api"
[show]
anchor = "ANCHOR"
show_id = "s_xt"
[cast.ANCHOR]
soul_file = "cast/a.md"
[air]
timezone = "UTC"
part_times = ["{t(1)}", "{t(2)}"]
latest_start = ["{t(60)}", "{t(90)}"]
max_wait_on_air_s = 20
'''
    (tmp_path / "crosstalk.toml").write_text(cfg_text)
    cfg = config.load(tmp_path / "crosstalk.toml")
    ep = tmp_path / f"episodes/{now.date().isoformat()}"
    for n in (1, 2):
        d = ep / "audio" / f"part{n}"
        d.mkdir(parents=True)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:d=1", "-ac", "1", "-ar", "24000",
                        str(d / "upload.flac")], check=True)
    yield SimpleNamespace(st=st, cfg=cfg, ep=ep)
    srv.shutdown()


def args(ep, **kw):
    return SimpleNamespace(episode=str(ep), dry_run=kw.get("dry_run", False), date=kw.get("date"), today=False)


def log_steps(ep):
    return [json.loads(l)["step"] for l in (ep / "air" / "air.log").read_text().splitlines()]


def test_plays_each_part_once_in_order(env):
    air.cmd_upload(env.cfg, args(env.ep))
    assert air.cmd_run(env.cfg, args(env.ep)) == 0
    assert env.st.presses == ["jingle_0000.wav", "jingle_0001.wav"]
    assert log_steps(env.ep).count("ON AIR") == 2


def test_never_runs_twice(env):
    air.cmd_upload(env.cfg, args(env.ep))
    air.cmd_run(env.cfg, args(env.ep))
    with pytest.raises(SystemExit, match="already pressed"):
        air.cmd_run(env.cfg, args(env.ep))
    assert len(env.st.presses) == 2


def test_stop_file_means_no_press(env):
    air.cmd_upload(env.cfg, args(env.ep))
    air.cmd_stop(env.cfg, args(env.ep))
    assert air.cmd_run(env.cfg, args(env.ep)) == 1
    assert env.st.presses == []


def test_wrong_show_on_air_means_no_press(env):
    air.cmd_upload(env.cfg, args(env.ep))
    env.st.show = "s_other"
    assert air.cmd_run(env.cfg, args(env.ep)) == 1
    assert env.st.presses == []


def test_override_means_no_press(env):
    air.cmd_upload(env.cfg, args(env.ep))
    env.st.override = {"show": "s_other"}
    assert air.cmd_run(env.cfg, args(env.ep)) == 1
    assert env.st.presses == []


def test_dry_run_presses_nothing(env):
    air.cmd_upload(env.cfg, args(env.ep))
    assert air.cmd_run(env.cfg, args(env.ep, dry_run=True)) == 0
    assert env.st.presses == []
    assert not (env.ep / "air" / "pressed.json").exists()


def test_already_queued_is_not_pressed_again(env):
    air.cmd_upload(env.cfg, args(env.ep))
    env.st.jingles["track.mp3"] = 2.5             # a track is on air, so part 1 waits in the queue
    env.st.marker = {"filename": "track.mp3", "startedAt": time.time() * 1000, "durationSec": 2.5}
    env.st.pending.append("jingle_0000.wav")      # someone pressed part 1 by hand
    assert air.cmd_run(env.cfg, args(env.ep)) == 0
    assert env.st.presses == ["jingle_0001.wav"]


@pytest.mark.parametrize("ratio", [30, 0.5, None])
def test_upload_refused_while_rotation_may_be_on(env, ratio):
    env.st.ratio = ratio
    with pytest.raises(SystemExit, match="jingle ratio"):
        air.cmd_upload(env.cfg, args(env.ep))
    assert env.st.jingles == {}


def test_wrong_air_date_refused(env):
    air.cmd_upload(env.cfg, args(env.ep, date="2020-01-01"))
    with pytest.raises(SystemExit, match="this episode is for 2020-01-01"):
        air.cmd_run(env.cfg, args(env.ep))
    assert env.st.presses == []


def test_secrets_never_reach_the_log(env, capsys):
    air.cmd_upload(env.cfg, args(env.ep))
    env.st.echo_token_on_play = True
    air.cmd_run(env.cfg, args(env.ep))
    out = capsys.readouterr().out + (env.ep / "air" / "air.log").read_text()
    assert TOKEN not in out


def test_cleanup_removes_uploaded_parts(env):
    air.cmd_upload(env.cfg, args(env.ep))
    assert len(env.st.jingles) == 2
    air.cmd_cleanup(env.cfg, args(env.ep))
    assert env.st.jingles == {}


def test_cleanup_when_a_part_is_already_gone(env):
    air.cmd_upload(env.cfg, args(env.ep))
    env.st.jingles.pop("jingle_0000.wav")         # removed by hand in the web admin
    air.cmd_cleanup(env.cfg, args(env.ep))
    assert env.st.jingles == {}


def test_upload_refused_while_a_run_holds_the_episode(env):
    air.cmd_upload(env.cfg, args(env.ep))
    holder = air.EpisodeLock(air.air_dir(env.ep), "run")
    with pytest.raises(SystemExit, match="another upload, cleanup or run"):
        air.cmd_upload(env.cfg, args(env.ep))
    assert len(env.st.jingles) == 2


def test_dry_run_takes_no_lock_and_does_not_wait(env):
    air.cmd_upload(env.cfg, args(env.ep))
    holder = air.EpisodeLock(air.air_dir(env.ep), "run")   # a real run is waiting for its time
    t0 = time.time()
    assert air.cmd_run(env.cfg, args(env.ep, dry_run=True)) == 0
    assert time.time() - t0 < 5


def test_parts_of_accepts_mp3_parts(tmp_path):
    from crosstalk.air import parts_of
    (tmp_path / "air").mkdir()
    (tmp_path / "air" / "part1.mp3").write_bytes(b"x")
    (tmp_path / "air" / "part2.flac").write_bytes(b"x")
    (tmp_path / "air" / "part4.mp3").write_bytes(b"x")   # a gap at 3 ends the list
    assert [p.name for p in parts_of(tmp_path)] == ["part1.mp3", "part2.flac"]
