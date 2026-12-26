import io
import sqlite3

import pytest
from fastapi.websockets import WebSocketDisconnect
from PIL import Image

from backend import main
from backend.db import Session
from backend.schema import Recognition
from tests.conftest import ORIGIN, TOKEN

HEAD = {"Authorization": "Bearer " + TOKEN}


def update(c, num=1, state="playing", title="One", pos=12, **extra):
    return c.post(
        "/api/pi/update",
        headers=HEAD,
        json=dict(
            state=state,
            status=dict(devices=["PRIVATE USB"]),
            seq=num,
            boot="f" * 32,
            result="match" if title else "",
            match=dict(artist="Artist", title=title, position=pos) if title else None,
            **extra,
        ),
    )


def config(c, **kwargs):
    res = c.put("/api/admin/config", json=dict(mic=True, recognize=True, **kwargs))
    assert res.status_code == 200, res.text


def test_fail_closed(client):
    assert client.get("/api/live").json()["state"] == "offline"
    assert client.get("/api/admin/status").status_code == 401
    assert client.get("/api/admin/openapi.json").status_code == 401
    assert client.post("/api/pi/update", json={}).status_code == 401
    assert client.post("/api/admin/login", headers={"x-groove": ""}, json={}).status_code == 403
    assert (
        client.get("/api/history", headers={"origin": "https://elsewhere.test"}).status_code == 403
    )
    for _ in range(6):
        assert client.post("/api/admin/login", json=dict(password="no")).status_code == 401
    assert client.post("/api/admin/login", json=dict(password="no")).status_code == 429
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "ws://127.0.0.1:8000/api/ws", headers={"origin": "http://elsewhere.test"}
        ):
            pass


def test_session_and_validation(admin, rec):
    assert "paths" in admin.get("/api/admin/openapi.json").json()
    assert (
        admin.post("/api/admin/records", json={**rec, "art": "javascript:alert()"}).status_code
        == 422
    )
    assert (
        admin.post(
            "/api/pi/frame", json=dict(level=0.1, bands=[0.5] * 24, audio="abc"), headers=HEAD
        ).status_code
        == 422
    )
    assert (
        admin.post(
            "/api/pi/frame", json=dict(level=0.5, bands=[0.5] * 24), headers=HEAD
        ).status_code
        == 200
    )
    assert admin.post("/api/admin/logout").status_code == 200
    assert admin.get("/api/admin/backup").status_code == 401


def test_recognition_lifecycle(admin, rec):
    config(admin)
    assert admin.post("/api/admin/records", json=rec).status_code == 200
    with admin.websocket_connect("ws://127.0.0.1:8000/api/ws", headers={"origin": ORIGIN}) as ws:
        ws.receive_json()
        response = update(admin)
        assert response.status_code == 200, response.text
        assert "notes" not in response.text
        live = ws.receive_json()
        assert live["side"] == "A" and live["next"] == "Two"
        assert live["flip"] == pytest.approx(288, abs=0.5)
        assert "PRIVATE" not in str(live)
    update(admin, 1, title="Two")
    update(admin, 2, pos=39)
    assert len(admin.get("/api/history").json()) == 1
    assert admin.get("/api/live").json()["position"] == pytest.approx(39, abs=0.5)
    update(admin, 3, state="idle", title=None)
    assert admin.get("/api/live").json()["last"]["album"] == "Side Test"
    for path in ("records", "records/1", "history", "stats", "live"):
        response = admin.get("/api/" + path)
        assert response.status_code == 200
        assert all(s not in response.text for s in ("private", "PRIVATE", "2020-05-01"))
    assert admin.get("/api/admin/records").json()[0]["price"] == "private price"


def test_hidden_sessions(admin, rec):
    admin.post("/api/admin/records", json=rec)
    config(admin, public=False, visual=True)
    assert not update(admin).json()["visual"]
    live = admin.get("/api/live").json()
    assert live["state"] == "private" and "title" not in live
    assert admin.get("/api/history").json() == []
    assert admin.get("/api/stats").json()["songs"] == 0
    assert admin.get("/api/records").json() == []
    assert admin.get("/api/admin/collection").json()[0]["plays"] == 0
    config(admin)
    assert admin.get("/api/history").json() == []
    assert admin.get("/api/admin/history").json()[0]["hidden"]


def test_side_and_prediction(admin, rec):
    admin.post("/api/admin/records", json=rec)
    config(admin)
    update(admin, pos=95)
    p = main.player
    now = p.last_seen
    with Session.begin() as db:
        p.tick(db, now + 6)
        assert p.current.confidence == "predicted"
        db.flush()
        assert p.snapshot(db, now + 6)["title"] == "Two"
    assert len(admin.get("/api/history").json()) == 1
    with Session.begin() as db:
        p.identify(db, Recognition(artist="Artist", title="Two", position=198), now + 10)
        p.tick(db, now + 13)
    assert p.state == "flip"
    assert len(admin.get("/api/history").json()) == 2
    with Session.begin() as db:
        p.tick(db, now + 45)
    assert p.state == "offline"
    assert admin.get("/api/stats").json()["records"] == 1


def test_pressing_ambiguity(admin, rec):
    for rpm in (33, 45):
        admin.post("/api/admin/records", json={**rec, "rpm": rpm})
    config(admin)
    update(admin)
    assert not admin.get("/api/live").json()["side"]
    config(admin, preferred=2)
    update(admin, 2)
    assert admin.get("/api/live").json()["rpm"] == 45


def test_backup_and_maintenance(admin, tmp_path, rec):
    admin.post("/api/admin/records", json=rec)
    config(admin)
    update(admin)
    update(admin, 2, "idle", None)
    play = admin.get("/api/admin/history").json()[0]
    assert (
        admin.put(
            "/api/admin/history/" + str(play["id"]),
            json=dict(
                artist="Artist", album="Side Test", side="A", title="One", seconds=42, record_id=1
            ),
        ).status_code
        == 200
    )
    assert admin.get("/api/stats?period=Today").json()["seconds"] == 42
    assert (
        admin.put(
            "/api/admin/maintenance",
            json=dict(styli=[dict(installed="2025-01-01", name="Test", lifetime=800, offset=5)]),
        ).status_code
        == 200
    )
    assert admin.get("/api/admin/maintenance").json()["usage"][0]["hours"] == 5.01
    path = tmp_path / "restore.db"
    path.write_bytes(admin.get("/api/admin/backup").content)
    with sqlite3.connect(path) as restored:
        assert restored.execute("pragma integrity_check").fetchone() == ("ok",)
        assert restored.execute("select seconds from plays").fetchone()[0] == 42


def test_art(admin):
    f = io.BytesIO()
    Image.new("RGB", (16, 16)).save(f, format="PNG")
    response = admin.post("/api/admin/art", files={"file": ("art.png", f.getvalue())})
    assert response.status_code == 200, response.text
    assert admin.get(response.json()["art"]).headers["content-type"] == "image/jpeg"
    assert admin.post("/api/admin/art", files={"file": ("fake.png", b"no")}).status_code == 422


def test_loud_threshold_owner_config_and_pi_advice(admin):
    assert admin.get("/api/admin/status").json()["config"]["loud_threshold"] is None
    for invalid in (-61, 0):
        assert admin.put("/api/admin/config", json={"loud_threshold": invalid}).status_code == 422
    config(admin, loud_threshold=-25)
    assert admin.get("/api/admin/status").json()["config"]["loud_threshold"] == -25
    assert update(admin, state="idle", title=None).json()["loud_threshold"] == -25
    assert "loud_threshold" not in admin.get("/api/live").json()
    config(admin, loud_threshold=None)
    assert update(admin, num=2, state="idle", title=None).json()["loud_threshold"] is None


def test_strict_threshold_owner_config_and_pi_advice(admin):
    assert admin.get("/api/admin/status").json()["config"]["strict_threshold"] is None
    for invalid in (-61, 0):
        assert admin.put("/api/admin/config", json={"strict_threshold": invalid}).status_code == 422
    config(admin, strict_threshold=-25)
    assert update(admin, state="idle", title=None).json()["strict_threshold"] == -25
    assert "strict_threshold" not in admin.get("/api/live").json()
    update(admin, num=2, title="Unfiltered phone track")
    update(admin, num=3, title="Old calibration", speaker_gate=-30)
    assert admin.get("/api/live").json()["state"] == "idle"
    assert not admin.get("/api/history").json()
    update(admin, num=4, title="Loud vinyl", speaker_gate=-25)
    assert admin.get("/api/live").json()["title"] == "Loud vinyl"
    config(admin, strict_threshold=None)
    assert update(admin, num=5, state="idle", title=None).json()["strict_threshold"] is None
