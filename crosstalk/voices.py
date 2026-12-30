# SPDX-License-Identifier: GPL-3.0-or-later
"""Turn one sentence into audio in a host's voice.

Backends (config [voice] backend):
  subwave  the station renders it: each host's persona engine and voice, through the admin
           API's voice preview. Uses the voices already configured; nothing to set up twice.
  remote   Subwave's "remote" TTS contract: POST {url}/speak {text, voice} -> WAV bytes.
  openai   an OpenAI-style speech endpoint: POST {url}/v1/audio/speech -> WAV bytes.
Every backend returns mono float32 at SR, decoded by ffmpeg whatever the engine sent.
"""
import json
import re
import subprocess
import urllib.request

import numpy as np

SR = 24000
PREVIEW_MAX = 200          # the station's preview endpoint keeps only this many characters
CHUNK_GAP = 0.12           # seconds between the pieces of a sentence split for that cap


def decode(data):
    p = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", "pipe:0",
                        "-ac", "1", "-ar", str(SR), "-f", "f32le", "pipe:1"],
                       input=data, capture_output=True, check=True)
    return np.frombuffer(p.stdout, dtype="<f4").copy()


def split_for_cap(text, cap=PREVIEW_MAX):
    """Split a long sentence at the comma, semicolon or dash nearest its middle, until every piece fits."""
    if len(text) <= cap:
        return [text]
    marks = [m.end() for m in re.finditer(r"[,;:]\s|\s[-–—]\s", text)]
    if not marks:
        marks = [m.start() for m in re.finditer(r"\s", text)]
    marks = [i for i in marks if 0 < i < len(text)]
    cut = min(marks, key=lambda i: abs(i - len(text) / 2)) if marks else cap
    return split_for_cap(text[:cut].strip(), cap) + split_for_cap(text[cut:].strip(), cap)


class Voices:
    def __init__(self, cfg, station=None):
        v = cfg.get("voice") or {}
        self.backend = v.get("backend", "subwave")
        self.url = (v.get("url") or "").rstrip("/")
        self.model = v.get("model", "")
        self.cast = cfg["cast"]
        self.station = station
        if self.backend not in ("subwave", "remote", "openai"):
            raise SystemExit(f"voice backend {self.backend!r}: use subwave, remote or openai")
        if self.backend == "subwave" and station is None:
            raise SystemExit("voice backend 'subwave' needs the station API and an admin login")
        if self.backend in ("remote", "openai") and not self.url:
            raise SystemExit(f"voice backend {self.backend!r} needs voice.url")

    def voice_of(self, who):
        """(engine, voice id, gain dB) for a speaker tag."""
        host = self.cast[who]
        if self.backend == "subwave":
            engine, voice, gain = self.station.persona_voice(host["persona"])
        else:
            engine, voice, gain = self.backend, host.get("voice", ""), 0.0
        if "gain_db" in host:
            gain = float(host["gain_db"])
        return engine, voice, gain

    def key(self, who):
        """Identifies the voice for the take cache: backend, server and model as well as the voice."""
        engine, voice, _ = self.voice_of(who)
        return f"{self.backend}|{self.url}|{self.model}|{engine}:{voice}"

    def gain_db(self, who):
        return self.voice_of(who)[2]

    def render(self, text, who):
        engine, voice, _ = self.voice_of(who)
        if self.backend == "subwave":
            pieces = []
            extras = self.station.persona_extras(self.cast[who]["persona"])
            for chunk in split_for_cap(text):
                data, _ = self.station.preview(engine, voice, chunk, extras)
                if pieces:
                    pieces.append(np.zeros(int(SR * CHUNK_GAP), dtype=np.float32))
                pieces.append(decode(data))
            return np.concatenate(pieces)
        if self.backend == "remote":
            body = {"text": text, "voice": voice}
            url = f"{self.url}/speak"
        else:
            body = {"model": self.model, "voice": voice, "input": text, "response_format": "wav"}
            url = f"{self.url}/v1/audio/speech"
        from .http import check_scheme
        check_scheme(url)
        req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=300) as r:
            if r.headers.get("X-TTS-Fell-Back"):
                raise RuntimeError(f"{who}: the voice server fell back to another voice")
            return decode(r.read())
