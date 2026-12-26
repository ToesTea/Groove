import httpx
import pytest

from tests.conftest import ORIGIN
from tests.test_system import HEAD, config

ART = "https://is1-ssl.mzstatic.com/image/test.jpg"
RICH = dict(album="Album", year=2020, genre="Jazz", art=ART, duration=180)
UNKNOWN = dict(album="", year=0, genre="", art="", duration=0, rpm=0, side="")


def event(
    client,
    seq,
    *,
    title="One",
    artist="Artist",
    position=12,
    state="playing",
    result="match",
    **fields,
):
    response = client.post(
        "/api/pi/update",
        headers=HEAD,
        json=dict(
            state=state,
            status={},
            seq=seq,
            boot="a" * 32,
            result=result,
            match=dict(artist=artist, title=title, position=position, **fields) if title else None,
        ),
    )
    assert response.is_success, response.text
    return client.get("/api/live").json()


def fields_equal(snapshot, expected):
    assert {k: snapshot[k] for k in expected} == expected


def test_unmatched_rich_partial_rich_and_switch(admin):
    config(admin)
    with admin.websocket_connect("ws://127.0.0.1:8000/api/ws", headers={"origin": ORIGIN}) as ws:
        ws.receive_json()
        rich = event(admin, 1, **RICH)
        fields_equal(rich, {**RICH, "rpm": 0, "side": "", "record_id": None})
        fields_equal(ws.receive_json(), RICH)
        partial = event(admin, 2)
        fields_equal(partial, RICH)
        fields_equal(ws.receive_json(), RICH)
        refreshed = {**RICH, "year": 2021, "genre": "Soul"}
        fields_equal(event(admin, 3, **refreshed), refreshed)
        fields_equal(ws.receive_json(), refreshed)
        history = admin.get("/api/history").json()
        assert len(history) == 1
        fields_equal(history[0], refreshed)

        fields_equal(event(admin, 4, title="Two"), UNKNOWN)
        fields_equal(ws.receive_json(), UNKNOWN)
        assert len(admin.get("/api/history").json()) == 2


def test_same_title_different_known_album_does_not_inherit(admin):
    config(admin)
    event(admin, 1, **RICH)
    fields_equal(event(admin, 2, album="Other Album"), {**UNKNOWN, "album": "Other Album"})
    assert len(admin.get("/api/history").json()) == 2
    fields_equal(event(admin, 3, artist="Different Artist"), UNKNOWN)


def test_matched_partial_keeps_pressing_and_fills_missing_fields(admin, rec):
    config(admin)
    # Two albums contain the same track; only the rich payload disambiguates them.
    for album in ("Side Test", "Other Album"):
        assert admin.post(
            "/api/admin/records", json={**rec, "album": album, "genre": ""}
        ).is_success
    expected = dict(
        album="Side Test",
        genre="Jazz",
        year=2020,
        art=ART,
        duration=100,
        rpm=45,
        side="A",
        record_id=1,
        next="Two",
    )
    fields_equal(event(admin, 1, **{**RICH, "album": "Side Test"}), expected)
    fields_equal(event(admin, 2), expected)
    fields_equal(event(admin, 3, **{**RICH, "album": "Side Test"}), expected)
    fields_equal(
        event(admin, 4, album="Other Album"),
        {
            **UNKNOWN,
            "album": "Other Album",
            "duration": 100,
            "rpm": 45,
            "side": "A",
            "record_id": 2,
            "next": "Two",
        },
    )
    fields_equal(
        event(admin, 5, album="Unregistered Album"),
        {
            **UNKNOWN,
            "album": "Unregistered Album",
            "record_id": None,
        },
    )


def test_partial_after_short_dropout_and_impossible_duration(admin):
    config(admin)
    event(admin, 1, position=80, **RICH)
    event(admin, 2, title=None, state="idle", result="")
    fields_equal(event(admin, 3, position=81), RICH)
    assert len(admin.get("/api/history").json()) == 1
    fields_equal(event(admin, 4, position=190), {**RICH, "duration": 0})


def test_provider_errors_are_not_negative_recognition_results(admin):
    config(admin)
    event(admin, 1, **RICH)
    for seq in (2, 3):
        fields_equal(
            event(admin, seq, title=None, state="unavailable", result="error"),
            {**RICH, "state": "playing"},
        )
    assert event(admin, 4, title=None, state="unknown", result="miss")["state"] == "playing"
    assert event(admin, 5, title=None, state="unknown", result="miss")["state"] == "unknown"


@pytest.mark.parametrize("status", [200, 503])
def test_musicbrainz_busy_is_not_empty_metadata(admin, monkeypatch, status):
    config(admin)
    event(admin, 1, **RICH)
    monkeypatch.setenv("MUSICBRAINZ_CONTACT", "test@example.test")

    async def busy(self, url, **kwargs):
        assert url.startswith("https://musicbrainz.org/")
        return httpx.Response(
            status,
            request=httpx.Request("GET", url),
            json={"error": "The MusicBrainz web server is currently busy."},
        )

    monkeypatch.setattr(httpx.AsyncClient, "get", busy)
    response = admin.get("/api/admin/search", params={"q": "Album"})
    assert response.status_code == 502
    assert "MusicBrainz" in response.json()["detail"]
    fields_equal(admin.get("/api/live").json(), RICH)


def test_musicbrainz_successful_empty_search(admin, monkeypatch):
    monkeypatch.setenv("MUSICBRAINZ_CONTACT", "test@example.test")

    async def empty(self, url, **kwargs):
        return httpx.Response(200, request=httpx.Request("GET", url), json={"releases": []})

    monkeypatch.setattr(httpx.AsyncClient, "get", empty)
    response = admin.get("/api/admin/search", params={"q": "Album"})
    assert response.status_code == 200 and response.json() == []
