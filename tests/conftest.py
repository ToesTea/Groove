import os
import secrets
import tempfile

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

root = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
PASSWORD = secrets.token_urlsafe(24)
TOKEN = secrets.token_urlsafe(32)
ORIGIN = "http://127.0.0.1:8000"
os.environ.update(
    DISCOGS_TOKEN="",
    SPOTIFY_CLIENT_ID="",
    SPOTIFY_CLIENT_SECRET="",
    MUSICBRAINZ_CONTACT="",
    GROOVE_DEMO="0",
    GROOVE_ITUNES="0",
    GROOVE_DATA=root.name,
    GROOVE_ORIGIN=ORIGIN,
    DEVICE_TOKEN=TOKEN,
    ADMIN_HASH=PasswordHasher().hash(PASSWORD),
    GROOVE_TZ="UTC",
)
from backend import main, security
from backend.db import DATA, Base, engine, migrate
from backend.playback import Playback


@pytest.fixture
def client():
    if str(DATA) != os.path.realpath(root.name):
        raise RuntimeError("Tests require an isolated database")
    migrate()
    with engine.begin() as conn:
        for t in reversed(Base.metadata.sorted_tables):
            conn.execute(t.delete())
    main.player = Playback()
    security.sessions.clear()
    security.limits.clear()
    with TestClient(main.app, base_url=ORIGIN, headers={"x-groove": "1"}) as c:
        yield c


@pytest.fixture
def admin(client):
    assert client.post("/api/admin/login", json={"password": PASSWORD}).status_code == 200
    return client


@pytest.fixture
def rec():
    return dict(
        album="Side Test",
        artist="Artist",
        genre="Funk",
        rpm=45,
        notes="private note",
        price="private price",
        purchased="2020-05-01",
        tracks=[
            dict(side="A", title="One", duration=100),
            dict(side="A", title="Two", duration=200),
            dict(side="B", title="Three", duration=300),
        ],
    )
