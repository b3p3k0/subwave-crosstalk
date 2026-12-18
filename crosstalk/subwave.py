"""A small client for the Subwave admin API (HTTP basic auth)."""
import json
import urllib.error
import urllib.request

from . import config


class Subwave:
    def __init__(self, cfg, token_kind="prep"):
        self.api = cfg["station"]["api"].rstrip("/")
        self._auth = config.auth_header(cfg, token_kind)
        self._personas = None
        self._settings = None

    def request(self, method, path, body=None, timeout=120, raw=False):
        data = None
        headers = {"Authorization": self._auth}
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.api + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                payload = r.read()
                ctype = r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            detail = e.read()[:300].decode(errors="replace")
            raise RuntimeError(f"{method} {path}: HTTP {e.code} {detail}") from None
        if raw:
            return payload, ctype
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

    def persona_voice(self, pid):
        """(engine, voice, gain_db) a persona speaks with on air; 'inherit' resolves to the station default."""
        tts = self.persona(pid).get("tts") or {}
        engine = tts.get("engine") or "inherit"
        if engine == "inherit":
            engine = (self.settings().get("tts") or {}).get("defaultEngine") or ""
        if not engine:
            raise RuntimeError(f"persona {pid}: no TTS engine set and no station default")
        return engine, tts.get("voice") or "", float(tts.get("gainDb") or 0.0)

    def persona(self, pid):
        p = self.personas().get(pid)
        if not p:
            raise RuntimeError(f"no persona {pid!r} on the station (ids: {', '.join(sorted(self.personas()))})")
        return p

    def preview(self, engine, voice, text, timeout=300):
        """Render text in an engine + voice the station already has. Returns (bytes, content type)."""
        return self.request("POST", "/settings/tts/preview",
                            {"engine": engine, "voice": voice, "text": text}, timeout=timeout, raw=True)
