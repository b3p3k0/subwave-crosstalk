# SPDX-License-Identifier: GPL-3.0-or-later
"""The station client: a preview render survives a transient gateway error, and gives up on a real one."""
import pytest

from crosstalk import http, subwave


@pytest.fixture(autouse=True)
def _no_auth_lookup(monkeypatch):
    monkeypatch.setattr(subwave.config, "auth_header", lambda cfg, kind: "Bearer test-token")


def _client():
    return subwave.Subwave({"station": {"api": "http://station.test/api"}})


def test_preview_retries_a_transient_502_then_succeeds(monkeypatch):
    calls = []

    def fake_call(method, url, data=None, headers=None, timeout=120):
        calls.append((method, url))
        if len(calls) == 1:
            raise http.HTTPFailure(method, url, 502, "Bad Gateway")
        return b"RIFF....", "audio/wav"

    monkeypatch.setattr(http, "call", fake_call)
    monkeypatch.setattr(subwave.time, "sleep", lambda s: None)
    data, ctype = _client().preview("chatterbox", "voice-x.wav", "Hello.")
    assert (data, ctype) == (b"RIFF....", "audio/wav")
    assert len(calls) == 2
    assert calls[0][1].endswith("/settings/tts/preview")


def test_preview_gives_up_after_the_retries(monkeypatch):
    calls = []

    def fake_call(method, url, data=None, headers=None, timeout=120):
        calls.append(method)
        raise http.HTTPFailure(method, url, 503, "Service Unavailable")

    monkeypatch.setattr(http, "call", fake_call)
    monkeypatch.setattr(subwave.time, "sleep", lambda s: None)
    with pytest.raises(http.HTTPFailure) as e:
        _client().preview("chatterbox", "voice-x.wav", "Hello.")
    assert e.value.code == 503
    assert len(calls) == subwave.Subwave.PREVIEW_RETRIES + 1


def test_preview_does_not_retry_a_client_error(monkeypatch):
    calls = []

    def fake_call(method, url, data=None, headers=None, timeout=120):
        calls.append(method)
        raise http.HTTPFailure(method, url, 400, "bad voice")

    monkeypatch.setattr(http, "call", fake_call)
    with pytest.raises(http.HTTPFailure):
        _client().preview("chatterbox", "voice-x.wav", "Hello.")
    assert len(calls) == 1
