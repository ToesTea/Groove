"""Synthetic Spotify catalogue responses; no real API requests or audio."""

import asyncio

import httpx

from backend import main, spotify
from tests.test_metadata import event
from tests.test_system import config

ARTIST, ALBUM, ONE, TWO = (c * 22 for c in "abcd")
CLIENT = "e" * 32


def item(title="One", track_id=ONE, artist="Artist", album="Side Test"):
    return {
        "name": title,
        "id": track_id,
        "artists": [{"name": artist, "id": ARTIST}],
        "album": {"name": album, "id": ALBUM},
    }


def test_exact_ids_and_ambiguity():
    expected = {"track": ONE, "artist": ARTIST, "album": ALBUM}
    assert (
        spotify.match(
            [item(), item(artist="Different"), item(album="Other")], "Artist", "One", "Side Test"
        )
        == expected
    )
    assert spotify.match([item(), item(track_id=TWO)], "Artist", "One", "Side Test") == {
        "artist": ARTIST,
        "album": ALBUM,
    }
    assert spotify.match([item(title="One - Live")], "Artist", "One", "Side Test") == {}
    assert spotify.match([item(track_id="javascript:bad")], "Artist", "One", "Side Test") == {
        "artist": ARTIST,
        "album": ALBUM,
    }


def test_cached_public_links_and_next(admin, rec, monkeypatch):
    monkeypatch.setenv("SPOTIFY_CLIENT_ID", CLIENT)
    monkeypatch.setenv("SPOTIFY_CLIENT_SECRET", "test-secret-not-public")
    calls = []

    async def post(self, url, **kwargs):
        calls.append("token")
        assert url == "https://accounts.spotify.com/api/token"
        assert kwargs["auth"] == (CLIENT, "test-secret-not-public")
        return httpx.Response(
            200,
            json={"access_token": "private-token", "expires_in": 3600},
            request=httpx.Request("POST", url),
        )

    async def get(self, url, **kwargs):
        assert url == "https://api.spotify.com/v1/search"
        assert kwargs["headers"]["Authorization"] == "Bearer private-token"
        title = "Two" if "Two" in kwargs["params"]["q"] else "One"
        calls.append(title)
        return httpx.Response(
            200,
            json={"tracks": {"items": [item(title, TWO if title == "Two" else ONE)]}},
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    config(admin)
    assert admin.post("/api/admin/records", json=rec).is_success
    d = event(admin, 1, title="One", album="Side Test")
    assert not d.get("spotify")
    asyncio.run(main.enrich_spotify())
    d = admin.get("/api/live").json()
    assert d["spotify"] == {"track": ONE, "artist": ARTIST, "album": ALBUM, "next": TWO}
    assert d["spotify_client_id"] == CLIENT
    assert "private-token" not in str(d) and "test-secret-not-public" not in str(d)
    asyncio.run(main.enrich_spotify())
    assert calls == ["token", "One", "Two"]
    d = event(admin, 2, title="Two", album="Side Test")
    assert d["spotify"]["track"] == TWO and "next" not in d["spotify"]
    config(admin, public=False)
    assert "spotify" not in admin.get("/api/live").json()
    asyncio.run(main.enrich_spotify())
    assert calls == ["token", "One", "Two"]


def test_catalog_disabled_and_rate_limit(monkeypatch):
    catalog = spotify.SpotifyCatalog()
    calls = []

    async def post(self, url, **kwargs):
        calls.append("token")
        return httpx.Response(
            429, headers={"Retry-After": "180"}, request=httpx.Request("POST", url)
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    asyncio.run(catalog.lookup("Artist", "One", "Side Test", 1000))
    assert calls == []
    monkeypatch.setenv("SPOTIFY_CLIENT_ID", CLIENT)
    monkeypatch.setenv("SPOTIFY_CLIENT_SECRET", "test-secret")
    asyncio.run(catalog.lookup("Artist", "One", "Side Test", 1000))
    asyncio.run(catalog.lookup("Artist", "Two", "Side Test", 1100))
    assert calls == ["token"]
    assert catalog.retry_after == 1180
    assert catalog.cached("Artist", "One", "Side Test", 1100) == {}
