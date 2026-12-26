import asyncio
import time

import httpx
from alembic import command
from alembic.config import Config
from sqlalchemy import select

from backend import main
from backend.db import ROOT, Record, RecordingMetadata, Session, engine, migrate
from backend.metadata_cache import claim_retry
from backend.playback import Playback
from tests.test_metadata import RICH, event, fields_equal
from tests.test_system import config


def restart():
    engine.dispose()
    main.player = Playback()
    with Session() as db:
        main.player.load(db)


def test_metadata_survives_restart(admin, monkeypatch):
    config(admin)
    event(admin, 1, **RICH)
    event(admin, 2, title=None, state="idle", result="")
    restart()

    async def offline(*args, **kwargs):
        raise AssertionError("Reading cached fields must not request the network")

    monkeypatch.setattr(httpx.AsyncClient, "get", offline)
    fields_equal(event(admin, 3), RICH)
    fields_equal(
        event(admin, 4, title="one", artist="ARTIST", album="album"),
        {k: v for k, v in RICH.items() if k != "album"},
    )
    event(admin, 4, **{**RICH, "genre": "Wrong"})  # duplicate event sequence
    with Session() as db:
        rows = db.scalars(select(RecordingMetadata)).all()
        assert len(rows) == 1
        assert rows[0].fields["genre"] == {"value": "Jazz", "source": "audd"}
    assert len(admin.get("/api/history").json()) == 2
    fields_equal(admin.get("/api/history").json()[0], {**RICH, "album": "album"})


def test_manual_pressings_are_separate(admin, rec):
    for rpm, genre, side, duration in ((33, "Rock", "A", 111), (45, "Funk", "B", 222)):
        data = {
            **rec,
            "album": "Album",
            "rpm": rpm,
            "genre": genre,
            "tracks": [{"title": "One", "side": side, "duration": duration}],
        }
        assert admin.post("/api/admin/records", json=data).is_success
    config(admin, preferred=1)
    fields_equal(
        event(admin, 1, **RICH),
        {**RICH, "genre": "Rock", "record_id": 1, "rpm": 33, "side": "A", "duration": 111},
    )
    config(admin, preferred=2)
    restart()
    fields_equal(
        event(admin, 2, album="Album"),
        {**RICH, "genre": "Funk", "record_id": 2, "rpm": 45, "side": "B", "duration": 222},
    )
    config(admin)
    fields_equal(event(admin, 3, album="Album"), {**RICH, "record_id": None, "rpm": 0, "side": ""})
    with Session() as db:
        row = db.get(RecordingMetadata, ("artist", "one", "album"))
        assert row.fields["duration"] == {"value": 180, "source": "audd"}
        assert set(row.fields) == set(RICH)
        assert db.get(Record, 2).public["art"] == ""


def test_complementary_fields_before_album_known_survive_restart(admin):
    config(admin)
    event(admin, 1, **{**RICH, "album": ""})
    fields_equal(event(admin, 2, album="Album"), RICH)
    event(admin, 3, title=None, state="idle", result="")
    restart()
    fields_equal(event(admin, 4, album="Album"), RICH)


def test_ambiguous_albums_and_versions_do_not_share_fields(admin):
    config(admin)
    event(admin, 1, **RICH)
    fields_equal(
        event(admin, 2, title="One (Live)", album="Album"), {"genre": "", "duration": 0, "art": ""}
    )
    event(admin, 3, **{**RICH, "album": "Other", "genre": "Soul"})
    event(admin, 4, title=None, state="idle", result="")
    restart()
    fields_equal(event(admin, 5), {"album": "", "genre": "", "duration": 0, "art": ""})


def test_lookup_retries_and_persists_result(admin, monkeypatch):
    config(admin)

    async def no_release(*args):
        return {}

    monkeypatch.setattr(main.albums, "brainz", no_release)
    monkeypatch.setenv("MUSICBRAINZ_CONTACT", "test@example.test")
    calls = []

    async def lookup(self, url, **kwargs):
        assert url.endswith("/recording")
        calls.append(kwargs["params"]["query"])
        song = {
            "title": "One",
            "artist-credit": [{"name": "Artist"}],
            "releases": [{"title": "Album"}],
            "length": 181000,
        }
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json=({"error": "busy"} if len(calls) == 1 else {"recordings": [song]}),
        )

    monkeypatch.setattr(httpx.AsyncClient, "get", lookup)
    event(admin, 1, album="Album", genre="Jazz")
    asyncio.run(main.enrich_current())
    asyncio.run(main.enrich_current())
    assert len(calls) == 1
    key = ("artist", "one", "album")
    with Session() as db:
        row = db.get(RecordingMetadata, key)
        assert row.attempts == 1 and row.retry_at > time.time()
        assert row.fields["genre"]["value"] == "Jazz"
    event(admin, 2, title=None, state="idle", result="")
    restart()
    event(admin, 3, album="Album")
    asyncio.run(main.enrich_current())
    assert len(calls) == 1
    with Session.begin() as db:
        db.get(RecordingMetadata, key).retry_at = time.time() - 1
        db.get(main.AlbumMetadata, ("artist", "album")).retry_at = time.time() - 1
    asyncio.run(main.enrich_current())
    assert len(calls) == 2
    with Session() as db:
        row = db.get(RecordingMetadata, key)
        assert row.attempts == 2 and row.retry_at > time.time() + 60
        assert row.fields["duration"] == {"value": 181, "source": "musicbrainz"}
    fields_equal(admin.get("/api/live").json(), {"genre": "Jazz", "duration": 181})
    fields_equal(admin.get("/api/history").json()[0], {"duration": 181})
    event(admin, 4, title=None, state="idle", result="")
    restart()
    fields_equal(event(admin, 5, album="Album"), {"genre": "Jazz", "duration": 181})
    asyncio.run(main.enrich_current())
    assert len(calls) == 2


def test_migration_rollback_preserves_library(admin, rec):
    assert admin.post("/api/admin/records", json=rec).is_success
    config(admin)
    event(admin, 1, **RICH)
    event(admin, 2, title=None, state="idle", result="")
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations").replace("%", "%%"))
    try:
        command.downgrade(cfg, "0001")
        assert admin.get("/api/records").json() == []
        assert admin.get("/api/admin/records").json()[0]["album"] == rec["album"]
        assert len(admin.get("/api/history").json()) == 1
    finally:
        migrate()
    with Session() as db:
        assert not db.scalars(select(RecordingMetadata)).all()


def test_retry_delay_is_bounded():
    row = RecordingMetadata(artist="a", title="b", album="c", fields={}, attempts=0, retry_at=0)
    now = 100.0
    for delay in (35, 70, 140, 280, 560, 1120, 2240, 3600, 3600):
        assert claim_retry(row, now)
        assert row.retry_at == now + delay
        assert not claim_retry(row, now + 1)
        now = row.retry_at


def test_late_catalog_response_does_not_change_next_track(admin, monkeypatch):
    config(admin)

    async def no_release(*args):
        return {}

    monkeypatch.setattr(main.albums, "brainz", no_release)
    monkeypatch.setenv("MUSICBRAINZ_CONTACT", "test@example.test")
    event(admin, 1, album="Album")

    async def lookup(track, key):
        event(admin, 2, title="Two", album="Other")
        return {"duration": 181, "genre": "Jazz"}

    monkeypatch.setattr(main.providers, "recording_metadata", lookup)
    asyncio.run(main.enrich_current())
    fields_equal(admin.get("/api/live").json(), {"title": "Two", "duration": 0, "genre": ""})
    with Session() as db:
        assert db.get(RecordingMetadata, ("artist", "one", "album")).fields["duration"] == {
            "value": 181,
            "source": "musicbrainz",
        }
