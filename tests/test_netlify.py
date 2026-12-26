import asyncio
import gzip
import json
import secrets

import httpx
import numpy as np
import pytest

from agent.publish import Publisher
from agent.shazam import fingerprint, parse_shazam
from backend.providers import recording_fields
from backend.schema import Recognition


def test_fingerprint(monkeypatch):
    shazamio = pytest.importorskip("shazamio")
    result = {
        "matches": [{"offset": 43.5}],
        "track": {
            "title": "Song",
            "subtitle": "Artist",
            "images": {"coverart": "https://is1-ssl.mzstatic.com/image/thumb/example.jpg"},
            "sections": [
                {
                    "metadata": [
                        {"title": "Album", "text": "Record"},
                        {"title": "Released", "text": "1999"},
                    ]
                }
            ],
        },
    }
    assert parse_shazam({}, 0) is None
    assert Recognition(**parse_shazam(result, 8)).position == 51.5
    signatures = []

    async def mock(self, sig, **kw):
        signatures.append(sig.signature.uri)
        return result

    monkeypatch.setattr(shazamio.Shazam, "send_recognize_request_v2", mock)
    samples = np.random.default_rng(42).normal(0, 0.1, 48000 * 8)
    match = asyncio.run(fingerprint(samples, 48000))
    assert match["album"] == "Record"
    assert signatures[0].startswith("data:audio/vnd.shazam.sig;base64,")
    assert len(signatures[0]) < samples.nbytes / 10


def test_publication():
    token = secrets.token_urlsafe(48)
    live = {"state": "idle", "demo": False, "revision": 1, "visual": True, "alerts": []}
    events = []

    def mock(req):
        if req.url.host == "127.0.0.1":
            assert "authorization" not in req.headers
            assert req.url.path in ("/api/live", "/api/records", "/api/history")
            return httpx.Response(200, json=live if req.url.path == "/api/live" else [])
        if req.url.path == "/api/pair":
            assert "authorization" not in req.headers
            return httpx.Response(200, json={"verifier": pub.verifier})
        assert req.headers["authorization"] == "Bearer " + token
        events.append((req.url.path, json.loads(gzip.decompress(req.content))))
        return httpx.Response(200, json={"ok": True})

    with httpx.Client(transport=httpx.MockTransport(mock)) as client:
        pub = Publisher(client, "https://example.test", token, "UTC")
        pub.tick()
        pub.tick()
        assert len(events) == 2
        assert events[0][1]["visual"] is False
        assert events[1][1] == {"zone": "UTC", "records": [], "history": []}
        live.update(state="private", revision=0)
        pub.tick()
        assert len(events) == 3 and events[-1][1]["state"] == "private"
        live["demo"] = True
        with pytest.raises(ValueError):
            pub.tick()


def test_catalog_estimate_requires_a_unique_match():
    key = ("artist", "song", "album")
    song = {
        "title": "Song",
        "artist-credit": [{"name": "Artist"}],
        "releases": [{"title": "Album"}],
        "length": 234100,
    }
    assert recording_fields({"recordings": [song]}, key) == {"duration": 234}
    assert recording_fields({"recordings": [song, {**song, "length": 200000}]}, key) == {}
    assert recording_fields({"recordings": [song]}, ("artist", "song", "other")) == {}


def test_catalog_album_fields_require_agreement():
    key = ("artist", "song", "album")
    mbid = "a" * 8 + "-aaaa-aaaa-aaaa-" + "a" * 12
    release = {
        "title": "Album",
        "id": mbid,
        "date": "2020-01-01",
        "cover-art-archive": {"front": True},
    }
    song = {
        "title": "Song",
        "artist-credit": [{"name": "Artist"}],
        "releases": [release],
        "length": 234000,
        "genres": [{"name": "Jazz"}],
    }
    assert recording_fields({"recordings": [song]}, key) == {
        "duration": 234,
        "genre": "Jazz",
        "year": 2020,
        "art": f"https://coverartarchive.org/release/{mbid}/front-500",
    }
    other = {**release, "id": mbid.replace("a", "b"), "date": "2021"}
    assert recording_fields({"recordings": [{**song, "releases": [release, other]}]}, key) == {
        "duration": 234,
        "genre": "Jazz",
    }
