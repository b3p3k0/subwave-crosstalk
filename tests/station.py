# SPDX-License-Identifier: GPL-3.0-or-later
"""A test station: a fake Subwave controller and a fake writer model, for the tests and for trying the web page
without a real station. Nothing it holds is real, and nothing it "plays" reaches anyone.

  python3 tests/station.py [--port 8741] [--token swt_test_secret_value] [--show s_xt]

It serves the parts of the Subwave API the kit uses (settings, jingles, upload, delete, play, the seam, the public
schedule and now-playing reads, the voice preview, which answers with a tone) and an OpenAI-style chat completions
endpoint at /v1/chat/completions, which answers with a short canned draft in the speakers and fact IDs it was given.
GET / shows what it holds: uploaded parts, presses, voice previews and drafts.
"""
import argparse
import hashlib
import html
import io
import json
import math
import re
import struct
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = "swt_test_secret_value"


class Station:
    def __init__(self, show="s_xt", token=TOKEN, personas=("p_anchor",)):
        self.token = token
        self.ratio = 0
        self.show = show
        self.shows = [show]
        self.override = None
        self.personas = list(personas)
        self.jingles = {}          # filename -> seconds
        self.labels = {}           # filename -> label
        self.uploads = 0
        self.received = {}         # filename -> sha256 of the audio bytes the upload carried
        self.upload_delay = 0.0    # seconds an upload takes, after the station has kept the file
        self.list_delay = 0.0      # seconds the jingle listing takes
        self.refuse_delete = set()  # filenames the station won't delete (a fault, for the undo tests)
        self.presses = []          # filenames, in order
        self.pending = []
        self.marker = {}
        self.previews = 0
        self.drafts = 0
        self.echo_token_on_play = False
        self.pair_code = "123456"    # the one pairing code that works, once
        self.pair_once = True        # False (a demo): the code works every time
        self.pair_scopes = ["air", "read"]
        self.paired = []             # (code sent, name) for every pairing asked for
        self.issued = []             # tokens pairing handed out: they log in like the first one
        self.pair_token = None       # hand out this token instead (a fault: one a login can't carry)
        self.pair_echo = False       # a failed pairing whose error repeats the code it was sent (a fault)
        self.preview_fail = False    # the voice preview answers 500 (a fault)
        self.lock = threading.Lock()

    def tick(self):
        """Start the next pending jingle once the last one has ended (a track boundary every half second)."""
        now = time.time() * 1000
        with self.lock:
            end = self.marker.get("startedAt", 0) + self.marker.get("durationSec", 0) * 1000
            if self.pending and now >= end + 500:
                fn = self.pending.pop(0)
                self.marker = {"filename": fn, "startedAt": now, "durationSec": self.jingles[fn], "queuedSec": 0}


def tone(text, voice):
    """A quiet tone about as long as the text would take to say, pitched by the voice name."""
    rate = 24000
    secs = min(6.0, max(0.4, len(text) * 0.05))
    pitch = 180 + (sum(map(ord, voice or "x")) % 12) * 15
    frames = b"".join(struct.pack("<h", int(3000 * math.sin(2 * math.pi * pitch * i / rate)))
                      for i in range(int(secs * rate)))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)
    return buf.getvalue()


def draft(messages):
    """A short draft in the speakers the system prompt names, tagging the first facts the user prompt gives."""
    system = next((m["content"] for m in messages if m.get("role") == "system"), "")
    user = next((m["content"] for m in messages if m.get("role") == "user"), "")
    m = re.search(r"a colon \(([^)]*)\)", system)
    tags = re.findall(r"([A-Z]+):", m.group(1)) if m else []
    tags = tags or ["HOST"]
    ids = re.findall(r"^\s*([A-Z]+\d*-[0-9A-Z]+[a-z]?)\b", user, re.M)[:3] or ["A-1"]
    anchor, guests = tags[0], tags[1:] or tags
    lines = [f"{anchor}: This is a test draft from the test station. Nothing here is real. [{ids[0]}]"]
    for i, fid in enumerate(ids[1:]):
        lines.append(f"{guests[i % len(guests)]}: A second voice, with a fact to stand on. [{fid}]")
    lines.append(f"{guests[-1]}: And an opinion, which gets no tag.")
    lines.append(f"{anchor}: That's the part. Music is next.")
    return "\n\n".join(lines)


def make_server(st, port=0, host="127.0.0.1"):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, obj, ctype="application/json"):
            body = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def authed(self):
            if self.headers.get("Authorization") not in [f"Bearer {t}" for t in [st.token, *st.issued]]:
                self.send(401, {"error": "unauthorized"})
                return False
            return True

        def read_body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(n)

        def do_GET(self):
            st.tick()
            p = self.path
            if p == "/":
                return self.send(200, self.page().encode(), "text/html; charset=utf-8")
            if p == "/v1/models":
                return self.send(200, {"data": [{"id": "test"}]})
            if p == "/api/health":
                return self.send(200, {"status": "on-air", "test_station": True})
            if p == "/api/schedule":
                return self.send(200, {"override": st.override})
            if p == "/api/now-playing":
                return self.send(200, {"context": {"activeShow": {"id": st.show, "name": "Test show"},
                                                   "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")},
                                       "nowPlaying": {"title": "Test tone", "artist": "The test station"},
                                       "streamOnline": True, "listeners": {"current": 0}})
            if not self.authed():
                return
            if p == "/api/settings":
                return self.send(200, {"values": {
                    "jingleRatio": st.ratio, "shows": [{"id": s, "name": s} for s in st.shows],
                    "tts": {"defaultEngine": "kokoro"},
                    "personas": [{"id": pid, "name": pid, "tts": {"engine": "kokoro", "voice": pid}}
                                 for pid in st.personas]}})
            if p == "/api/jingles":
                if st.list_delay:
                    time.sleep(st.list_delay)
                return self.send(200, {"jingles": [{"filename": f} for f in st.jingles]})
            if p == "/api/dj/seam":
                return self.send(200, {"asOf": time.time() * 1000, "markers": {"jingle": st.marker}})
            self.send(404, {"error": "no route"})

        def do_POST(self):
            st.tick()
            if self.path == "/v1/chat/completions":
                body = json.loads(self.read_body() or b"{}")
                st.drafts += 1
                return self.send(200, {"choices": [{"message": {"role": "assistant",
                                                                "content": draft(body.get("messages") or [])}}]})
            if self.path == "/api/pair":            # no login: the code is the login
                body = json.loads(self.read_body() or b"{}")
                st.paired.append((body.get("code"), body.get("name")))
                if not st.pair_code or body.get("code") != st.pair_code:
                    return self.send(403, {"error": f"bad or used pairing code {body.get('code')}" if st.pair_echo
                                           else "bad or used pairing code"})
                if st.pair_once:
                    st.pair_code = None
                st.issued.append(st.pair_token or f"swt_paired_{len(st.paired):04d}_secret")
                return self.send(200, {"token": st.issued[-1], "scopes": st.pair_scopes})
            if not self.authed():
                return
            raw = self.read_body()
            if self.path == "/api/jingles/upload":
                fn = f"jingle_{st.uploads:04d}.wav"
                st.uploads += 1
                st.jingles[fn] = 1.0
                m = re.search(rb'name="label"\r\n\r\n([^\r]*)', raw)
                st.labels[fn] = m.group(1).decode(errors="replace") if m else ""
                f = re.search(rb'filename="[^"]*"\r\nContent-Type: [^\r]*\r\n\r\n(.*)\r\n--[^\r\n]*--\r\n$', raw, re.S)
                st.received[fn] = hashlib.sha256(f.group(1)).hexdigest() if f else None
                if st.upload_delay:
                    time.sleep(st.upload_delay)
                return self.send(200, {"filename": fn})
            if self.path == "/api/settings/tts/preview":
                if st.preview_fail:
                    return self.send(500, {"error": "the voice engine fell over"})
                body = json.loads(raw or b"{}")
                st.previews += 1
                return self.send(200, tone(body.get("text", ""), body.get("voice", "")), "audio/wav")
            if self.path.endswith("/play"):
                fn = self.path.split("/")[-2]
                if st.echo_token_on_play:
                    return self.send(500, {"error": f"boom Authorization: Bearer {st.token}"})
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
            if fn in st.refuse_delete:
                return self.send(500, {"error": "the station is busy"})
            if fn not in st.jingles:
                return self.send(400, {"error": f"unknown jingle: {fn}"})
            st.jingles.pop(fn)
            self.send(200, {"ok": True})

        def page(self):
            rows = "".join(f"<li>{html.escape(fn)}: {html.escape(st.labels.get(fn, ''))}</li>" for fn in st.jingles)
            presses = "".join(f"<li>{html.escape(fn)}</li>" for fn in st.presses)
            return ("<!doctype html><meta charset=utf-8><title>Test station</title>"
                    "<meta http-equiv=refresh content=5>"
                    "<h1>Test station</h1><p>Nothing here is real, and nothing it plays reaches anyone.</p>"
                    f"<h2>Parts on the station ({len(st.jingles)})</h2><ul>{rows or '<li>none</li>'}</ul>"
                    f"<h2>Presses ({len(st.presses)})</h2><ul>{presses or '<li>none</li>'}</ul>"
                    f"<p>Voice previews: {st.previews}. Drafts written: {st.drafts}.</p>")

    srv = ThreadingHTTPServer((host, port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main():
    ap = argparse.ArgumentParser(prog="tests/station.py")
    ap.add_argument("--port", type=int, default=8741)
    ap.add_argument("--token", default=TOKEN)
    ap.add_argument("--show", default="s_xt")
    ap.add_argument("--personas", default="p_anchor", help="comma-separated persona ids")
    ap.add_argument("--pair-code", default="123456", help="the pairing code that works (every time, for a demo)")
    a = ap.parse_args()
    st = Station(a.show, a.token, [p for p in a.personas.split(",") if p])
    st.pair_code, st.pair_once = a.pair_code, False
    srv = make_server(st, a.port)
    print(f"test station on http://127.0.0.1:{srv.server_address[1]}/ (API at /api, writer at /v1/chat/completions)",
          flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        srv.shutdown()


if __name__ == "__main__":
    main()
