"""The public collection includes recognized albums without registering pressings."""

from backend import main
from tests.test_metadata import event
from tests.test_persistence import restart
from tests.test_system import config


def test_automatic_collection_backfills_and_deduplicates(admin, rec):
    config(admin)
    assert admin.post("/api/admin/records", json=rec).is_success
    event(admin, 1, title="Opening", artist="Example Artist", album="Example Album", year=2001)
    event(admin, 2, title="Closing", artist="EXAMPLE ARTIST", album="example album", duration=180)
    event(admin, 3, title="Opening", artist="Other Artist", album="Example Album")
    event(admin, 4, title=None, state="idle", result="")
    with main.Session.begin() as db:
        for artist, titles in [
            ("example artist", ["Opening", "Closing"]),
            ("other artist", ["Opening"]),
        ]:
            main.albums.store(
                db,
                (artist, "opening", "example album"),
                dict(
                    tracks=[
                        dict(title=t, position=i, duration=180) for i, t in enumerate(titles, 1)
                    ]
                ),
            )
    restart()
    items = admin.get("/api/records").json()
    assert len(items) == 2
    automatic = next(a for a in items if a["artist"].casefold() == "example artist")
    assert automatic["automatic"] and automatic["id"] < 0 and automatic["plays"] == 1
    assert automatic["year"] == 2001 and automatic["rpm"] == 0 and automatic["size"] == 0
    assert [t["title"] for t in automatic["tracks"]] == ["Opening", "Closing"]
    assert all(not t["side"] for t in automatic["tracks"])
    assert admin.get(f"/api/records/{automatic['id']}").json() == automatic
    history = admin.get("/api/history").json()
    assert all(p["record_id"] is None for p in history)
    assert sum(p["collection_id"] == automatic["id"] for p in history) == 2
    assert len(admin.get("/api/admin/records").json()) == 1
    assert admin.get("/api/stats").json()["coverage"] == 100

    # A later owner-confirmed pressing represents the same album in collection;
    # historical album-only plays remain independent of exact pressing identity.
    assert admin.post(
        "/api/admin/records",
        json={
            **rec,
            "artist": "Example Artist",
            "album": "Example Album",
            "tracks": [dict(side="A", title=t, duration=180) for t in ("Opening", "Closing")],
        },
    ).is_success
    items = admin.get("/api/records").json()
    assert len(items) == 2
    saved = next(a for a in items if a["artist"] == "Example Artist")
    assert saved["id"] > 0 and saved["plays"] == 1
    assert all(p["record_id"] is None for p in admin.get("/api/history").json())


def test_automatic_collection_excludes_private_unknown_and_predicted(admin):
    config(admin, public=False)
    event(admin, 1, title="Private", artist="Artist", album="Private Album")
    config(admin)
    event(admin, 2, title="Unknown", artist="Artist", album="")
    event(admin, 3, title="Public", artist="Artist", album="Public Album")
    event(admin, 4, title=None, state="idle", result="")
    with main.Session.begin() as db:
        db.add(
            main.Play(
                started=1,
                session="prediction",
                seconds=10,
                record_id=None,
                confidence="predicted",
                hidden=False,
                track={"artist": "Artist", "album": "Predicted Album", "title": "Prediction"},
            )
        )
    assert admin.get("/api/records").json() == []
    assert [a["album"] for a in admin.get("/api/admin/collection").json()] == ["Public Album"]


def test_automatic_collection_uses_cached_digital_tracklist(admin):
    config(admin)
    event(admin, 1, title="First", artist="Example", album="Catalogued Album", duration=125)
    event(admin, 2, title=None, state="idle", result="")
    key = ("example", "first", "catalogued album")
    with main.Session.begin() as db:
        main.albums.store(
            db,
            key,
            dict(
                tracks=[
                    dict(title="First", position=1, duration=0),
                    dict(title="Second", position=2, duration=180),
                ]
            ),
        )
    a = admin.get("/api/admin/collection").json()[0]
    assert a["tracklist_source"] == "catalogue"
    assert a["tracks"] == [
        dict(side="", title="First", duration=125),
        dict(side="", title="Second", duration=180),
    ]
    assert a["automatic"] and a["rpm"] == 0


def test_owner_remove_restore_collection_without_erasing_history(admin, rec):
    config(admin)
    admin.post("/api/admin/records", json=rec)
    event(admin, 1, title="First", artist="Example", album="Heard")
    event(admin, 2, title=None, state="idle", result="")
    with main.Session.begin() as db:
        main.albums.store(
            db,
            ("example", "first", "heard"),
            dict(
                tracks=[
                    dict(title=t, position=i, duration=180)
                    for i, t in enumerate(("First", "Second"), 1)
                ]
            ),
        )
    entries = admin.get("/api/admin/collection").json()
    automatic = next(a for a in entries if a.get("automatic"))
    key = automatic["id"]
    assert admin.put(f"/api/admin/collection/{key}", json={"hidden": True}).is_success
    assert admin.put("/api/admin/collection/1", json={"hidden": True}).is_success
    assert admin.get("/api/records").json() == []
    assert len(admin.get("/api/history").json()) == 1
    assert len(admin.get("/api/admin/records").json()) == 1
    restart()
    event(admin, 3, title="Second", artist="Example", album="Heard")
    assert admin.get("/api/records").json() == []
    assert all(a["hidden"] for a in admin.get("/api/admin/collection").json())
    assert admin.put(f"/api/admin/collection/{key}", json={"hidden": False}).is_success
    assert [a["id"] for a in admin.get("/api/records").json()] == [key]
    assert len(admin.get("/api/history").json()) == 2


def test_collection_track_links_use_verified_cached_ids(admin, rec, monkeypatch):
    import time

    from tests.test_spotify import ALBUM, ARTIST, CLIENT, ONE

    monkeypatch.setenv("SPOTIFY_CLIENT_ID", CLIENT)
    monkeypatch.setenv("SPOTIFY_CLIENT_SECRET", "test-secret")
    assert admin.post("/api/admin/records", json=rec).is_success
    catalog = main.player.spotify
    catalog.remember(
        catalog.cache,
        catalog.key("Artist", "One", "Side Test"),
        {"artist": ARTIST, "album": ALBUM, "track": ONE},
        time.time(),
        True,
    )
    tracks = admin.get("/api/records/1").json()["tracks"]
    assert tracks[0]["spotify_id"] == ONE
    assert "spotify_id" not in tracks[1]
    assert "spotify_id" not in admin.get("/api/admin/records").json()[0]["tracks"][0]


def test_collection_waits_for_every_catalogue_track(admin):
    config(admin)
    event(admin, 1, title="First", artist="Example", album="Complete Album")
    with main.Session.begin() as db:
        main.albums.store(
            db,
            ("example", "first", "complete album"),
            dict(
                tracks=[
                    dict(title="First", position=1, duration=100),
                    dict(title="Second", position=2, duration=120),
                ]
            ),
        )
    assert admin.get("/api/records").json() == []
    pending = admin.get("/api/admin/collection").json()[0]
    assert (pending["heard_tracks"], pending["total_tracks"], pending["complete"]) == (1, 2, False)
    event(admin, 2, title="Second", artist="Example", album="Complete Album")
    event(admin, 3, title=None, state="idle", result="")
    restart()
    album = admin.get("/api/records").json()[0]
    assert album["complete"] and album["heard_tracks"] == 2


def test_spotify_completion_proof_survives_cache_expiry_without_storing_tracklist(admin):
    from backend import library

    config(admin)
    artist, album = "Example", "Transient Album"
    catalogue = [dict(title="First"), dict(title="Second")]
    event(admin, 1, title="First", artist=artist, album=album)
    with main.Session.begin() as db:
        assert not library.verify_transient_completion(
            db, dict(artist=artist, album=album), catalogue
        )
    assert admin.get("/api/records").json() == []
    event(admin, 2, title="Second", artist=artist, album=album)
    with main.Session.begin() as db:
        assert library.verify_transient_completion(db, dict(artist=artist, album=album), catalogue)
        assert "First" not in str(main.get(db, "collection_completion", {}))
    event(admin, 3, title=None, state="idle", result="")
    restart()
    assert admin.get("/api/records").json()[0]["complete"]
    with main.Session.begin() as db:
        p = db.get(main.Play, 1)
        p.hidden = True
    assert admin.get("/api/records").json() == []


def test_manual_pressing_requires_all_tracks_and_private_does_not_count(admin, rec):
    config(admin)
    assert admin.post("/api/admin/records", json=rec).is_success
    assert admin.get("/api/records").json() == []
    event(admin, 1, title="One", album="Side Test")
    config(admin, public=False)
    event(admin, 2, title="Two", album="Side Test")
    config(admin)
    event(admin, 3, title="Three", album="Side Test")
    assert admin.get("/api/records").json() == []
    event(admin, 4, title="Two", album="Side Test")
    assert admin.get("/api/records").json()[0]["complete"]
