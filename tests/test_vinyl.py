"""Synthetic pressings, synthetic timings, no network or microphone."""

import asyncio

import httpx
import pytest

from backend import main, vinyl
from tests.conftest import ORIGIN
from tests.test_albums import ALBUM
from tests.test_metadata import event, fields_equal
from tests.test_persistence import restart
from tests.test_system import config

SONGS = [f"Intro {i}" for i in range(6)] + [
    "Rocket Skates",
    "Sextape",
    "Risk",
    "976-EVIL",
    "Closer",
]
MBID = "a" * 36
KEY = ("deftones", "diamond eyes")


def positions(split=6):
    for i, title in enumerate(SONGS):
        yield title, f"A{i + 1}" if i < split else f"B{i + 1 - split}"


def pressing(rid=123, split=6, speed=None):
    return dict(
        id=rid,
        artists=[dict(name="Deftones")],
        title="Diamond Eyes",
        year=2010,
        formats=[dict(name="Vinyl", qty="1", descriptions=["LP", speed] if speed else ["LP"])],
        labels=[dict(catno="mock")],
        tracklist=[dict(title=t, position=p, duration="3:00") for t, p in positions(split)],
    )


@pytest.fixture
def catalog(monkeypatch):
    calls = []
    monkeypatch.setenv("DISCOGS_TOKEN", "private-mock")
    monkeypatch.setenv("MUSICBRAINZ_CONTACT", "test@example.test")

    async def mb(path, **params):
        calls.append(path)
        base = {"id": MBID, "artist-credit": [{"name": "Deftones"}], "title": "Diamond Eyes"}
        if not path:
            assert "format:" in params["query"]
            return dict(releases=[base])
        return dict(
            base,
            media=[
                dict(
                    position=1,
                    format='12" Vinyl',
                    tracks=[
                        dict(position=i, number=p, length=180000, title=t)
                        for i, (t, p) in enumerate(positions(), 1)
                    ],
                )
            ],
        )

    async def get(self, url, **kwargs):
        calls.append(url)
        assert kwargs["headers"]["Authorization"] == "Discogs token=private-mock"
        assert url.startswith("https://api.discogs.com/")
        vinyl.discogs_after = 0
        data = dict(results=[dict(id=123)]) if url.endswith("/search") else pressing()
        return httpx.Response(200, request=httpx.Request("GET", url), json=data)

    monkeypatch.setattr(vinyl, "discogs_after", 0)
    monkeypatch.setattr(main.providers, "musicbrainz", mb)
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    return calls


def test_playback(admin, catalog):
    config(admin)
    with admin.websocket_connect("ws://127.0.0.1:8000/api/ws", headers={"origin": ORIGIN}) as ws:
        ws.receive_json()
        event(admin, 1, title=SONGS[5], **ALBUM, year=2010)
        ws.receive_json()
        asyncio.run(main.enrich_vinyl())
        first = admin.get("/api/live").json()
        fields_equal(first, dict(side="A", track_position="A6", next="", rpm=33, record_id=None))
        assert first["flip"] == pytest.approx(168, abs=2)
        assert "private-mock" not in str(first)
        frame = ws.receive_json()
        if not frame["rpm"]:
            frame = ws.receive_json()
        assert frame["rpm"] == 33 and frame["discogs_ids"] == ["123"]
    for i, title in enumerate(SONGS[6:10], 1):
        d = event(admin, i + 1, title=title, **ALBUM)
        fields_equal(
            d,
            dict(
                index=i,
                count=5,
                next=SONGS[6 + i],
                side="B",
                rpm=33,
                side_duration=900,
                track_position=f"B{i}",
                vinyl_confidence="estimated",
                duration=180,
            ),
        )
        assert d["flip"] == pytest.approx((6 - i) * 180 - 12, abs=2)
        asyncio.run(main.enrich_vinyl())
    assert len(catalog) == 4
    event(admin, 6, title=None, state="idle", result="")
    restart()
    fields_equal(
        event(admin, 7, title="Risk", **ALBUM), dict(side="B", index=3, rpm=0, next="976-EVIL")
    )


def test_disagreement_and_gaps():
    track = dict(ALBUM, title="Risk", duration=0)

    def parse(**kw):
        return vinyl.parse("discogs", pressing(**kw), track)

    a = parse()
    b = parse(rid=456, speed="45 RPM")
    result = vinyl.resolve(track, {}, {}, [a, b])
    assert result["rpm"] == 0 and result["side"] == "B" and "rpm" in result["conflicts"]
    result = vinyl.resolve(track, {}, {}, [a, parse(rid=456, split=9)])
    assert not result["side"] and "tail" not in result and result["rpm"] == 33
    a["tracks"][-1]["duration"] = 0
    assert vinyl.resolve(track, {}, {}, [a])["tail"] is None
    assert parse()["rpm"] == 33
    a["tracks"][8]["codes"] = ["other"]
    assert not vinyl.resolve(track, {}, dict(isrc="recording"), [a])


def test_failure_backoff(admin, catalog, monkeypatch):
    config(admin)
    event(admin, 1, title="Risk", **ALBUM, duration=181, genre="Rock")
    asyncio.run(main.enrich_vinyl())
    cache = main.player.vinyl.transient[KEY]
    cache["retry"] = 0

    async def down(*args, **kwargs):
        catalog.append("down")
        raise httpx.ReadTimeout("mock")

    monkeypatch.setattr(vinyl, "discogs", down)
    asyncio.run(main.enrich_vinyl())
    asyncio.run(main.enrich_vinyl())
    assert catalog.count("down") == 1
    fields_equal(admin.get("/api/live").json(), dict(side="B", rpm=33, duration=181, genre="Rock"))
    main.player.vinyl.transient[KEY]["expires"] = 1
    asyncio.run(main.enrich_vinyl())
    fields_equal(admin.get("/api/live").json(), dict(side="B", rpm=0, duration=181, genre="Rock"))


def test_late_response(admin, catalog, monkeypatch):
    config(admin)
    event(admin, 1, title="Risk", **ALBUM)
    monkeypatch.delenv("DISCOGS_TOKEN")
    original = main.providers.musicbrainz

    async def late(path, **kwargs):
        if path:
            event(admin, 2, title="Other", album="Elsewhere")
        return await original(path, **kwargs)

    monkeypatch.setattr(main.providers, "musicbrainz", late)
    asyncio.run(main.enrich_vinyl())
    fields_equal(admin.get("/api/live").json(), dict(title="Other", side="", rpm=0, flip=None))
    fields_equal(event(admin, 3, title="Risk", **ALBUM), dict(side="B", index=3))


def test_discogs_only_missing_offset_and_duration(admin, catalog, monkeypatch):
    config(admin)
    monkeypatch.delenv("MUSICBRAINZ_CONTACT")
    data = pressing()
    data["tracklist"][-1]["duration"] = ""

    async def lookup(path, **kwargs):
        return {"results": [{"id": 123}]} if path.endswith("search") else data

    monkeypatch.setattr(vinyl, "discogs", lookup)
    event(admin, 1, title="Risk", position=None, **ALBUM)
    asyncio.run(main.enrich_vinyl())
    fields_equal(
        admin.get("/api/live").json(), dict(position_known=False, side="B", rpm=33, flip=None)
    )
    fields_equal(
        event(admin, 2, title="Risk", position=18, **ALBUM), dict(flip=None, next="976-EVIL")
    )
    key = main.player.metadata_key
    with main.Session.begin() as db:
        main.albums.store(
            db,
            key,
            dict(tracks=[dict(position=i, title=t, duration=180) for i, t in enumerate(SONGS, 1)]),
        )
    asyncio.run(main.enrich_vinyl())
    assert admin.get("/api/live").json()["flip"] == pytest.approx(522, abs=2)
    assert not catalog


def test_reject_incomplete_positions_and_mixed_speed():
    track = dict(ALBUM, title="Risk", duration=180)
    invalid = pressing()
    del invalid["tracklist"][2]
    assert vinyl.parse("discogs", invalid, track) is None
    mixed = pressing(speed="33 1/3 RPM")
    mixed["formats"][0]["descriptions"].append("45 RPM")
    candidates = [vinyl.parse("discogs", r, track) for r in (mixed, pressing(456))]
    result = vinyl.resolve(track, {}, {}, candidates)
    assert result["rpm"] == 0 and "rpm" in result["conflicts"]


def test_discogs_format_speed():
    track = dict(ALBUM, title="Risk", duration=180)

    def parse(*descriptions):
        release = pressing()
        release["formats"][0]["descriptions"] = list(descriptions)
        return vinyl.parse("discogs", release, track)

    assert parse("LP")["rpm"] == 33
    assert parse("LP", "45 RPM")["rpm"] == 45
    assert parse("33 \u2153 RPM")["rpm"] == 33
    assert parse("33 1/3 rpm")["rpm"] == 33
    assert parse("33.3 RPM")["rpm"] == 33
    assert parse('12"', "Album")["rpm"] == 0
    assert parse("LP", "78 RPM")["rpm"] == 0
    assert parse("33 RPM", "45 RPM")["mixed_speed"]


def test_duration_survives_conflicting_sides():
    track = dict(ALBUM, title="Risk", duration=0)
    a = vinyl.parse("discogs", pressing(), track)
    b = vinyl.parse("discogs", pressing(rid=456, split=9), track)
    result = vinyl.resolve(track, {}, {}, [a, b])
    assert result["duration"] == 180
    assert not result["side"] and not result.get("index") and "tail" not in result
    b["tracks"][8]["duration"] = 190
    result = vinyl.resolve(track, {}, {}, [a, b])
    assert not result.get("duration") and "duration" in result["conflicts"]


def test_catalog_reference_layout_is_distinct_from_confirmed_pressing():
    track = dict(ALBUM, title="Risk", duration=0, year=2010)
    a = vinyl.parse("discogs", pressing(), track)
    b = vinyl.parse("discogs", pressing(rid=456, split=9), track)
    b["year"] = 2020
    album = dict(tracks=[dict(title=t, position=i, duration=180) for i, t in enumerate(SONGS, 1)])
    result = vinyl.resolve(track, album, {}, [a, b])
    assert result["layout_reference"] and result["side"] == "B" and result["index"] == 3
    assert "layout" in result["conflicts"] and "side" in result["conflicts"]
    assert result["tail"] == 360
    b["year"] = 2010
    result = vinyl.resolve(track, album, {}, [a, b])
    assert not result.get("layout_reference") and not result["side"]
