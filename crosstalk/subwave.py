# SPDX-License-Identifier: GPL-3.0-or-later
"""A small client for the Subwave controller API."""
import time
from urllib.parse import quote

from . import config, http


class Subwave:
    def __init__(self, cfg, token_kind="prep"):
        self.api = cfg["station"]["api"].rstrip("/")
        self._auth = config.auth_header(cfg, token_kind)
        self._personas = None
        self._settings = None

    def request(self, method, path, body=None, timeout=120, raw=False):
        headers = {"Authorization": self._auth}
        if raw:
            import json
            data = json.dumps(body).encode() if body is not None else None
            if data:
                headers["Content-Type"] = "application/json"
            return http.call(method, self.api + path, data, headers, timeout)
        return http.call_json(method, self.api + path, body, headers, timeout)

    def post_bytes(self, path, data, content_type, timeout=300):
        import json
        payload, _ = http.call("POST", self.api + path, data,
                               {"Authorization": self._auth, "Content-Type": content_type}, timeout)
        return json.loads(payload) if payload else None

    def health(self):
        return self.request("GET", "/health")

    def settings(self):
        # Station settings carry the personas and the TTS defaults. Held in memory only.
        if self._settings is None:
            res = self.request("GET", "/settings")
            self._settings = res.get("values", res)
        return self._settings

    def personas(self):
        if self._personas is None:
            self._personas = {p["id"]: p for p in self.settings().get("personas", [])}
        return self._personas

    def persona(self, pid):
        p = self.personas().get(pid)
        if not p:
            raise RuntimeError(f"no persona {pid!r} on the station")
        return p

    def persona_extras(self, pid):
        """The persona's own voice options the preview accepts: speed, language, cloud provider and model."""
        p = self.persona(pid)
        tts = p.get("tts") or {}
        out = {}
        for k in ("speed", "cloudProvider", "cloudModel"):
            if tts.get(k) not in (None, ""):
                out[k] = tts[k]
        if p.get("language"):
            out["language"] = p["language"]
        return out

    def persona_voice(self, pid):
        """(engine, voice, gain_db) a persona speaks with on air; 'inherit' resolves to the station default."""
        tts = self.persona(pid).get("tts") or {}
        engine = tts.get("engine") or "inherit"
        if engine == "inherit":
            engine = (self.settings().get("tts") or {}).get("defaultEngine") or ""
        if not engine:
            raise RuntimeError(f"persona {pid}: no TTS engine set and no station default")
        return engine, tts.get("voice") or "", float(tts.get("gainDb") or 0.0)

    # A render shares the voice engine with the air path; while a live clip renders the preview can answer 502
    # or 504 once and then recover. Retry those a couple of times before giving the render up.
    PREVIEW_RETRY_CODES = (0, 502, 503, 504)
    PREVIEW_RETRIES = 2
    PREVIEW_RETRY_SLEEP = 8.0

    def preview(self, engine, voice, text, extras=None, timeout=300):
        """Render text in an engine + voice the station already has. Returns (bytes, content type)."""
        body = {"engine": engine, "voice": voice, "text": text, **(extras or {})}
        for attempt in range(self.PREVIEW_RETRIES + 1):
            try:
                return self.request("POST", "/settings/tts/preview", body, timeout=timeout, raw=True)
            except http.HTTPFailure as e:
                if e.code not in self.PREVIEW_RETRY_CODES or attempt == self.PREVIEW_RETRIES:
                    raise
                time.sleep(self.PREVIEW_RETRY_SLEEP)

    def jingle_path(self, filename):
        return "/jingles/" + quote(filename, safe="")
