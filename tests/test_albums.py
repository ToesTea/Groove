"""Synthetic catalogue responses and isolated SQLite only."""

import asyncio

import httpx

from backend import main
from tests.conftest import ORIGIN
from tests.test_metadata import ART, event, fields_equal
from tests.test_persistence import restart
from tests.test_system import config

ALBUM = dict(artist="Deftones", album="Diamond Eyes")
SONGS = ["Opening " + str(i) for i in range(1, 9)] + ["Risk", "976-EVIL", "Closer"]


def catalogue(monkeypatch, missing=False):
    monkeypatch.setenv("MUSICBRAINZ_CONTACT", "test@example.test")
    monkeypatch.setenv("GROOVE_ITUNES", "1")
    monkeypatch.setattr(main.albums, "itunes_after", 0)
    calls = []

    async def get(self, url, **kwargs):
        calls.append(url)
        request = httpx.Request("GET", url)
        if "musicbrainz.org" in url:
            return httpx.Response(503, request=request)
        assert url.startswith("https://itunes.apple.com/")
        album = dict(
            collectionId=45,
            collectionName="Diamond Eyes",
            artistName="Deftones",
            trackCount=11,
            wrapperType="collection",
        )
        rows = [album]
        if url.endswith("/lookup"):
            rows.extend(
                dict(
                    album,
                    wrapperType="track",
                    kind="song",
                    trackId=i + 100,
                    trackNumber=i,
                    trackName=name,
                    trackTimeMillis=0 if missing and i == 10 else 210000 + i * 1000,
                )
                for i, name in enumerate(SONGS, 1)
            )
        return httpx.Response(200, request=request, json={"results": rows})

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    return calls


def test_album_first(admin, monkeypatch):
    config(admin)
    calls = catalogue(monkeypatch)
    with admin.websocket_connect("ws://127.0.0.1:8000/api/ws", headers={"origin": ORIGIN}) as ws:
        ws.receive_json()
        event(admin, 1, title="Risk", **ALBUM, year=2010, genre="Hard Rock", art=ART, duration=219)
        ws.receive_json()
        asyncio.run(main.enrich_current())
        expected = dict(index=9, count=11, next="976-EVIL", duration=219, side="", rpm=0, flip=None)
        fields_equal(admin.get("/api/live").json(), expected)
        fields_equal(ws.receive_json(), expected)
    before = list(calls)
    expected = dict(
        duration=220,
        index=10,
        count=11,
        next="Closer",
        year=2010,
        genre="Hard Rock",
        art=ART,
        flip=None,
    )
    fields_equal(event(admin, 2, title="976–EVIL", **ALBUM), expected)
    asyncio.run(main.enrich_current())
    event(admin, 3, title=None, state="idle", result="")
    restart()
    fields_equal(event(admin, 4, title="976 evil", **ALBUM), expected)
    asyncio.run(main.enrich_current())
    assert len(before) == 3 and calls == before
    fields_equal(event(admin, 5, title="976-EVIL (Live)", **ALBUM), dict(duration=0, index=0))


def test_partial_album_repairs_and_survives_outage(admin, monkeypatch):
    config(admin)
    calls = catalogue(monkeypatch, missing=True)
    event(admin, 1, title="Risk", **ALBUM, year=2010, genre="Rock", art=ART)
    asyncio.run(main.enrich_current())
    fields_equal(event(admin, 2, title="976-EVIL", **ALBUM), dict(index=10, duration=0))
    asyncio.run(main.enrich_current())
    assert len(calls) == 3
    key = ("deftones", "diamond eyes")
    with main.Session.begin() as db:
        album = db.get(main.AlbumMetadata, key)
        assert album.fields["itunes_id"] == "45" and len(album.fields["tracks"]) == 11
        album.retry_at = 0

    async def down(*args, **kwargs):
        raise httpx.ReadTimeout("mock")

    monkeypatch.setattr(httpx.AsyncClient, "get", down)
    monkeypatch.setattr(main.albums, "itunes_after", 0)
    asyncio.run(main.enrich_current())
    with main.Session.begin() as db:
        album = db.get(main.AlbumMetadata, key)
        assert album.fields["tracks"][8]["duration"] == 219
        album.retry_at = 0
        db.get(main.RecordingMetadata, ("deftones", "976 evil", "diamond eyes")).retry_at = 0
    catalogue(monkeypatch)
    asyncio.run(main.enrich_current())
    fields_equal(admin.get("/api/live").json(), dict(index=10, duration=220, art=ART))


def test_brainz_release_late_result(admin, monkeypatch):
    config(admin)
    monkeypatch.setenv("MUSICBRAINZ_CONTACT", "test@example.test")
    mbid = "a" * 36
    release = {
        "id": mbid,
        "title": "Diamond Eyes",
        "artist-credit": [{"name": "Deftones"}],
        "date": "2010",
        "genres": [{"name": "Rock"}],
        "media": [
            {
                "tracks": [
                    {"title": name, "length": 210000 + i * 1000, "recording": {"id": str(i)}}
                    for i, name in enumerate(SONGS, 1)
                ]
            }
        ],
    }
    calls = []

    async def mb(path, **params):
        calls.append(path)
        if path == "":
            return {"releases": [release]}
        event(admin, 2, title="976-EVIL", **ALBUM)
        return release

    monkeypatch.setattr(main.providers, "musicbrainz", mb)
    event(admin, 1, title="Risk", **ALBUM, art=ART)
    asyncio.run(main.enrich_current())
    fields_equal(admin.get("/api/live").json(), dict(title="976-EVIL", duration=0))
    asyncio.run(main.enrich_current())
    fields_equal(admin.get("/api/live").json(), dict(title="976-EVIL", duration=220, index=10))
    assert calls == ["", "/" + mbid]
    with main.Session() as db:
        data = db.get(main.AlbumMetadata, ("deftones", "diamond eyes")).fields
        assert data["mbid"] == mbid and data["tracks"][9]["mbid"] == "10"


def test_identifiers_and_versions():
    from backend.metadata_cache import canonical

    assert canonical("976\u2014EVIL (feat. Guest)") == canonical(" 976-Evil - 2010 Remaster")
    assert canonical("Diamond Eyes (Deluxe Edition)") != canonical("Diamond Eyes")
    assert canonical("Risk (Live)") != canonical("Risk")
    album = {"tracks": [dict(title="One", isrc="A"), dict(title="One", isrc="B")]}
    assert main.albums.match(album, "One", {}) is None
    assert main.albums.match(album, "One", {"isrc": "B"}) == album["tracks"][1]
    assert main.albums.match(album, "One", {"isrc": "C"}) is None


def test_adapters_no_audio(admin, monkeypatch):
    from agent.recognize import parse_match
    from agent.shazam import parse_shazam

    config(admin)
    calls = catalogue(monkeypatch)
    first = parse_match(
        dict(
            title="Risk",
            artist="Deftones",
            release_date="2010",
            apple_music=dict(
                albumName="Diamond Eyes",
                durationInMillis=219000,
                id="109",
                isrc="US-ABC-11-12345",
                genreNames=["Rock"],
            ),
        ),
        0,
    )
    first["art"] = ART
    assert first["isrc"] == "USABC1112345"
    event(admin, 1, **first)
    asyncio.run(main.enrich_current())
    second = parse_shazam(
        dict(
            track=dict(
                title="976-EVIL",
                subtitle="Deftones",
                adamid="110",
                sections=[dict(metadata=[dict(title="Album", text="Diamond Eyes")])],
            ),
            matches=[dict(offset=65)],
        ),
        1,
    )
    assert second["duration"] == 0 and second["apple_id"] == "110"
    live = event(admin, 2, **second)
    fields_equal(live, dict(index=10, duration=220, position_known=True))
    assert "isrc" not in live and "apple_id" not in live
    assert len(calls) == 3


def test_import_without_side_or_speed(monkeypatch):
    async def lookup(*args, **kwargs):
        return {
            "title": "Album",
            "artist-credit": [{"name": "Artist"}],
            "media": [{"tracks": [{"number": "1", "title": "One"}]}],
        }

    monkeypatch.setattr(main.providers, "musicbrainz", lookup)
    item = asyncio.run(main.providers.release("abc"))
    assert item["uncertain"] and item["tracks"][0]["side"] == "" and item["rpm"] == 0


def test_conflicting_recording_ids(admin):
    config(admin)
    event(admin, 1, **ALBUM, title="Risk", isrc="USABC1112345", duration=219)
    other = event(admin, 2, **ALBUM, title="Risk", isrc="USABC1112346")
    assert other["duration"] == 0
    event(admin, 3, **ALBUM, title="Risk", isrc="USABC1112346", duration=240)
    assert event(admin, 4, **ALBUM, title="Risk", isrc="USABC1112345")["duration"] == 219
