"""Exercise the actual Pi control loop against the application, without opening hardware."""

import asyncio

import httpx
import numpy as np

from agent.main import Agent
from backend import main, providers
from backend.db import Session
from tests.conftest import ORIGIN, TOKEN
from tests.test_system import config, update


class Stream:
    def __init__(self, **options):
        self.options = options

    def start(self):
        pass

    def abort(self):
        pass

    def close(self):
        pass


class Card:
    InputStream = Stream

    def query_devices(self, *args):
        if args:
            return {"default_samplerate": 48000}
        return [{"name": "USB Test Mic", "max_input_channels": 1}]


def test_pipeline(admin, monkeypatch, tmp_path, rec):
    monkeypatch.setenv("GROOVE_STATE", str(tmp_path))
    monkeypatch.setenv("AUDD_TOKEN", "test-only")
    admin.post("/api/admin/records", json=rec)
    agent = Agent(ORIGIN, TOKEN, Card())
    calls = []

    def provider(req):
        assert "authorization" not in req.headers
        assert b"RIFF" in req.content
        calls.append(req.url.host)
        return httpx.Response(
            200,
            json={
                "status": "success",
                "result": {
                    "artist": "Artist",
                    "title": "One",
                    "album": "Side Test",
                    "timecode": "00:12",
                },
            },
        )

    async def flow():
        async with (
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=main.app), base_url=ORIGIN
            ) as cloud,
            httpx.AsyncClient(transport=httpx.MockTransport(provider)) as external,
        ):
            await agent.heartbeat(cloud)
            assert agent.stream is None
            config(admin, visual=True)
            await agent.heartbeat(cloud)
            assert agent.stream.options["device"] == 0
            spectrum = np.zeros(6001, dtype=complex)
            spectrum[[22, 45, 68, 124, 1500]] = 100
            block = np.fft.irfft(spectrum).reshape(-1, 1)
            for _ in range(34):
                agent.stream.options["callback"](block, len(block), None, None)
                await agent.step(cloud, external)
                await asyncio.sleep(0)
            assert calls == ["api.audd.io"]
            assert agent.budget.used() == 1
            assert agent.cfg["visual"]
            data = admin.get("/api/live").json()
            assert data["album"] == "Side Test"
            assert data["index"] == 1
            assert "USB" not in str(data)
            assert "sample" not in str(data)
            assert "bands" not in str(data)
            assert admin.put("/api/admin/config", json={}).is_success
            await agent.heartbeat(cloud)
            assert agent.detector is None and agent.stream is None
            assert agent.samples.empty()

    asyncio.run(flow())


def test_heartbeat_does_not_repeat_scrobble(admin, rec, monkeypatch):
    config(admin)
    admin.post("/api/admin/records", json=rec)
    update(admin)
    p = main.player
    p.stamp -= 55
    update(admin, 2, pos=67)
    for name in ("LASTFM_KEY", "LASTFM_SECRET", "LASTFM_SESSION"):
        monkeypatch.setenv(name, "test")
    sent = []

    async def fake(self, url, **kwargs):
        sent.append(kwargs["data"]["track"])
        return httpx.Response(
            200, request=httpx.Request("POST", url), json={"scrobbles": {"@attr": {"accepted": 1}}}
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake)
    asyncio.run(providers.scrobble())
    update(admin, 3, pos=68)
    asyncio.run(providers.scrobble())
    assert sent == ["One"]


def test_offline_timeout(admin, rec):
    config(admin)
    admin.post("/api/admin/records", json=rec)
    update(admin)
    p = main.player
    with Session.begin() as db:
        p.tick(db, p.last_seen + 40)
    assert admin.get("/api/live").json()["state"] == "offline"
    assert admin.get("/api/history").json()[0]["seconds"] <= 10


def test_runout_state(admin, rec):
    config(admin)
    admin.post("/api/admin/records", json=rec)
    update(admin, title="Three", pos=299)
    update(admin, 2, "runout", None)
    d = admin.get("/api/live").json()
    assert d["state"] == "finished" and d["runout"]


def test_short_dropout_continuity(admin):
    config(admin)
    update(admin, 1, pos=80)
    update(admin, 2, state="idle", title=None)
    update(admin, 3, pos=81)
    assert admin.get("/api/live").json()["state"] == "playing"
    assert len(admin.get("/api/history").json()) == 1
    update(admin, 4, state="idle", title=None)
    update(admin, 5, pos=3)
    assert len(admin.get("/api/history").json()) == 2


def test_lp_timing_and_levels(admin):
    import json
    from pathlib import Path

    record = json.loads(Path("ops/koi-no-yokan.json").read_text())
    assert admin.post("/api/admin/records", json=record).is_success
    config(admin, visual=True)
    wave = [1, 8, 24, 5] * 80
    response = admin.post(
        "/api/pi/update",
        headers={"Authorization": "Bearer " + TOKEN},
        json=dict(
            state="playing",
            boot="a" * 32,
            seq=1,
            status={},
            wave=wave,
            wave_end=320,
            result="match",
            match=dict(title="Romantic Dreams", artist="Deftones", position=60),
        ),
    )
    assert response.is_success
    live = admin.get("/api/live").json()
    assert live["wave"] == wave
    assert live["wave_end"] == 320
    assert (live["side"], live["index"], live["count"], live["rpm"]) == ("A", 2, 6, 33)
    assert live["duration"] == 278
    assert abs(live["flip"] - (218 + 248 + 211 + 299 + 271)) < 2
    config(admin, public=False)
    assert "wave" not in admin.get("/api/live").json()
    assert "wave_end" not in admin.get("/api/live").json()
