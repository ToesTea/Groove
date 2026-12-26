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


def album_item(
    album_id=ALBUM, artist_id=ARTIST, name="Side Test", artist="Artist", year="1993", kind="album"
):
    return {
        "id": album_id,
        "name": name,
        "artists": [{"id": artist_id, "name": artist}],
        "release_date": year,
        "album_type": kind,
    }


def test_album_direct_link_even_without_track_match(admin, rec, monkeypatch):
    monkeypatch.setenv("SPOTIFY_CLIENT_ID", CLIENT)
    monkeypatch.setenv("SPOTIFY_CLIENT_SECRET", "test-secret")
    calls = []

    async def post(self, url, **kwargs):
        return httpx.Response(
            200,
            json={"access_token": "fixture", "expires_in": 3600},
            request=httpx.Request("POST", url),
        )

    async def get(self, url, **kwargs):
        kind = kwargs["params"]["type"]
        calls.append(kind)
        content = (
            {"tracks": {"items": []}}
            if kind == "track"
            else {"albums": {"items": [album_item(artist="Unrelated"), album_item()]}}
        )
        return httpx.Response(200, json=content, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    config(admin)
    assert admin.post("/api/admin/records", json=rec).is_success
    event(admin, 1, title="One", album="Side Test", year=1993)
    asyncio.run(main.enrich_spotify())
    first = admin.get("/api/live").json()
    assert first["spotify"]["album"] == ALBUM
    assert first["spotify"]["artist"] == ARTIST
    assert "track" not in first["spotify"]
    event(admin, 2, title="Two", album="Side Test", year=1993)
    asyncio.run(main.enrich_spotify())
    assert admin.get("/api/live").json()["spotify"]["album"] == ALBUM
    assert calls.count("album") == 1


def test_exact_album_editions_and_artist_ambiguity():
    edition = "f" * 22
    other_artist = "g" * 22
    other_album = "h" * 22
    releases = [album_item(album_id=edition, year="2023"), album_item()]
    assert spotify.match_album(releases, "Artist", "Side Test", 1993) == {
        "album": ALBUM,
        "artist": ARTIST,
    }
    assert spotify.match_album(releases, "Artist", "Side Test", 2023) == {
        "album": edition,
        "artist": ARTIST,
    }
    assert spotify.match_album(releases, "Artist", "Side Test") == {
        "album": edition,
        "artist": ARTIST,
    }
    assert (
        spotify.match_album(
            [album_item(album_id=edition, kind="single"), album_item()], "Artist", "Side Test"
        )["album"]
        == ALBUM
    )
    ambiguous = releases + [album_item(album_id=other_album, artist_id=other_artist)]
    assert spotify.match_album(ambiguous, "Artist", "Side Test", 1993) == {}
    assert spotify.match_album(ambiguous, "Artist", "Side Test", 1993, ARTIST)["album"] == ALBUM
    assert spotify.match_album([album_item(name="Side Test Deluxe")], "Artist", "Side Test") == {}
    assert spotify.match_album([album_item(album_id="invalid")], "Artist", "Side Test") == {}


def test_cached_album_does_not_override_a_different_verified_artist(monkeypatch):
    monkeypatch.setenv("SPOTIFY_CLIENT_ID", CLIENT)
    monkeypatch.setenv("SPOTIFY_CLIENT_SECRET", "test-secret")
    catalog = spotify.SpotifyCatalog()
    other_artist, other_album = "g" * 22, "h" * 22
    catalog.remember(
        catalog.album_cache,
        catalog.album_key("Artist", "Side Test", 1993),
        {"album": ALBUM, "artist": ARTIST},
        1000,
        True,
    )
    catalog.remember(
        catalog.cache,
        catalog.key("Artist", "Two", "Side Test"),
        {"album": other_album, "artist": other_artist, "track": TWO},
        1000,
        True,
    )
    data = {"artist": "Artist", "title": "Two", "album": "Side Test", "year": 1993}
    catalog.overlay(data, 1001)
    assert data["spotify"]["album"] == other_album
    asyncio.run(catalog.lookup_album("Artist", "Two", "Side Test", 1993, 1001))
    assert catalog.cached_album("Artist", "Side Test", 1993, 1002)["album"] == other_album


def test_catalog_recovers_album_order_and_duration(admin, monkeypatch):
    monkeypatch.setenv("SPOTIFY_CLIENT_ID", CLIENT)
    monkeypatch.setenv("SPOTIFY_CLIENT_SECRET", "test-secret")
    calls = []

    async def post(self, url, **kwargs):
        return httpx.Response(
            200,
            json={"access_token": "fixture", "expires_in": 3600},
            request=httpx.Request("POST", url),
        )

    async def get(self, url, **kwargs):
        calls.append(url)
        if url.endswith("/tracks"):
            assert url == f"https://api.spotify.com/v1/albums/{ALBUM}/tracks"
            assert kwargs["params"]["offset"] == 0
            songs = [
                dict(item(title, tid), disc_number=1, track_number=i, duration_ms=180000)
                for i, (title, tid) in enumerate((("One", ONE), ("Two", TWO)), 1)
            ]
            body = {"items": songs, "total": len(songs), "offset": 0}
        else:
            assert url == "https://api.spotify.com/v1/search"
            kind = kwargs["params"]["type"]
            body = (
                {"tracks": {"items": []}}
                if kind == "track"
                else {"albums": {"items": [album_item()]}}
            )
        return httpx.Response(200, json=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    config(admin)
    event(admin, 1, title="One", album="Side Test", year=1993)
    asyncio.run(main.enrich_spotify())
    live = admin.get("/api/live").json()
    assert (live["duration"], live["index"], live["count"], live["next"]) == (180, 1, 2, "Two")
    assert live["order_source"] == "digital" and live["side"] == "" and live["flip"] is None
    assert live["spotify"] == {"artist": ARTIST, "album": ALBUM, "track": ONE, "next": TWO}
    event(admin, 2, title="Two", album="Side Test", year=1993)
    live = admin.get("/api/live").json()
    assert (live["duration"], live["index"], live["next"]) == (180, 2, "")
    assert sum(url.endswith("/tracks") for url in calls) == 1
    assert live["spotify"]["track"] == TWO


def test_album_pages_are_complete_and_do_not_override_known_details(monkeypatch):
    monkeypatch.setenv("SPOTIFY_CLIENT_ID", CLIENT)
    monkeypatch.setenv("SPOTIFY_CLIENT_SECRET", "test-secret")
    catalog = spotify.SpotifyCatalog()
    data = dict(
        artist="Artist",
        title="Track 51",
        album="Side Test",
        year=1993,
        duration=0,
        index=0,
        position_known=True,
        position=12,
    )
    catalog.remember(
        catalog.album_cache,
        catalog.album_key("Artist", "Side Test", 1993),
        {"album": ALBUM, "artist": ARTIST},
        1000,
        True,
    )
    catalog.token, catalog.token_until = "fixture", 2000
    calls = []

    async def get(self, url, **kwargs):
        offset = kwargs["params"]["offset"]
        calls.append(offset)
        songs = [
            dict(item(f"Track {i}", f"{i:022d}"), disc_number=1, track_number=i, duration_ms=180000)
            for i in range(offset + 1, min(offset + 51, 52))
        ]
        return httpx.Response(
            200, json=dict(items=songs, total=51, offset=offset), request=httpx.Request("GET", url)
        )

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    asyncio.run(catalog.lookup_tracks(data, 1000))
    assert calls == [0, 50]
    catalog.apply_metadata(data, 1001)
    assert (data["index"], data["count"], data["duration"], data["next"]) == (51, 51, 180, "")
    known = dict(data, duration=190, index=2, count=3, next="Manual", order_source="vinyl")
    catalog.apply_metadata(known, 1001)
    assert (known["index"], known["count"], known["duration"], known["next"]) == (
        2,
        3,
        190,
        "Manual",
    )
    late = dict(data, duration=0, position=200)
    catalog.apply_metadata(late, 1001)
    assert late["duration"] == 0
    assert catalog.album_tracks(data, 4601) == []


def test_album_tracklist_rejects_missing_positions(monkeypatch):
    monkeypatch.setenv("SPOTIFY_CLIENT_ID", CLIENT)
    monkeypatch.setenv("SPOTIFY_CLIENT_SECRET", "test-secret")
    catalog = spotify.SpotifyCatalog()
    data = dict(artist="Artist", title="One", album="Side Test", year=1993)
    catalog.remember(
        catalog.album_cache,
        catalog.album_key("Artist", "Side Test", 1993),
        {"album": ALBUM, "artist": ARTIST},
        1000,
        True,
    )
    catalog.token, catalog.token_until = "fixture", 2000

    async def get(self, url, **kwargs):
        bad = dict(item(), disc_number=1, track_number=2, duration_ms=180000)
        return httpx.Response(
            200, json=dict(items=[bad], total=1, offset=0), request=httpx.Request("GET", url)
        )

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    asyncio.run(catalog.lookup_tracks(data, 1000))
    assert not catalog.album_tracks(data, 1001)
    catalog.apply_metadata(data, 1001)
    assert "duration" not in data and "index" not in data
