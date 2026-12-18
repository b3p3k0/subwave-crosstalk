"""A small client for the Subwave admin API (HTTP basic auth)."""
import base64
import json
import urllib.error
import urllib.request

from . import config


class Subwave:
    def __init__(self, cfg):
        self.api = cfg["station"]["api"].rstrip("/")
        user, pw = config.admin_login(cfg)
        self._auth = "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()
        self._personas = None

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

    def personas(self):
        if self._personas is None:
            res = self.request("GET", "/personas")
            items = res.get("personas", res) if isinstance(res, dict) else res
            self._personas = {p["id"]: p for p in items}
        return self._personas

    def persona(self, pid):
        p = self.personas().get(pid)
        if not p:
            raise RuntimeError(f"no persona {pid!r} on the station (ids: {', '.join(sorted(self.personas()))})")
        return p

    def preview(self, engine, voice, text, timeout=300):
        """Render text in an engine + voice the station already has. Returns (bytes, content type)."""
        return self.request("POST", "/settings/tts/preview",
                            {"engine": engine, "voice": voice, "text": text}, timeout=timeout, raw=True)
