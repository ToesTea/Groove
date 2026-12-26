import asyncio

import httpx
import numpy as np
import pytest

from agent.main import choose
from agent.recognize import Budget, audd, parse_match
from agent.signal import Detector, periodic
from backend import providers


def test_gate():
    d = Detector(48000)
    rng = np.random.default_rng(42)
    for _ in range(36):
        d.push(np.zeros(12000), -45)
    assert not d.music and not d.audio
    for _ in range(40):
        d.push(rng.normal(0, 0.1, 12000), -45)
    assert not d.music
    # Numerical spectral fixture, never played or persisted.
    spectrum = np.zeros(6001, dtype=complex)
    spectrum[[22, 45, 68, 124, 1500]] = 100
    block = np.fft.irfft(spectrum)
    for _ in range(35):
        d.push(block, -50)
    assert d.music
    assert len(d.sample()) == 8 * 48000
    assert len(d.frame["bands"]) == 24
    assert 0 < d.frame["level"] <= 1
    for _ in range(8):
        d.push(np.zeros(12000), -45)
    assert not d.active
    with pytest.raises(ValueError):
        d.sample()


def test_runout():
    rng = np.random.default_rng(1)
    for lag, rpm in [(90, 33), (67, 45)]:
        assert periodic(np.tile(rng.random(lag), 5)[:400], rpm)
        assert not periodic(rng.random(400), rpm)
        assert not periodic(np.ones(400), rpm)


def test_conference_mic_with_weak_bass():
    d = Detector(48000, seconds=12)
    rng = np.random.default_rng(128)
    for _ in range(52):
        d.push(rng.normal(0, 0.1, 12000), -48)
    assert not d.music
    for _ in range(9):
        d.push(np.zeros(12000), -48)
    spectrum = np.zeros(6001, dtype=complex)
    spectrum[[80, 175, 450, 1100]] = [20, 100, 75, 50]
    block = np.fft.irfft(spectrum)
    for _ in range(47):
        d.push(block, -48)
    assert not d.music
    d.push(block, -48)
    assert d.music and len(d.sample()) == 12 * 48000
    for _ in range(8):
        d.push(np.zeros(12000), -48)
    assert d.interrupted and not d.audio


def test_budget(tmp_path):
    b = Budget(tmp_path)
    assert b.reserve(1)
    assert not Budget(tmp_path).reserve(1)
    assert not b.reserve(0)


def test_bass_heavy_record_and_steady_hum():
    d = Detector(48000, seconds=12)
    spectrum = np.zeros(6001, dtype=complex)
    spectrum[[23, 46, 92, 178]] = [2200, 250, 210, 80]
    block = np.fft.irfft(spectrum)
    for _ in range(52):
        d.push(block, -48)
    assert not d.music
    for index in range(52):
        d.push(block * (0.35 if index % 3 else 1), -48)
    assert d.music
    assert len(d.levels) == 4 and all(0 <= v <= 31 for v in d.levels)


def test_selection():
    inputs = {"default": 0, "USB Mic": 1}
    assert choose(inputs, "") == 1
    assert choose(inputs, "default") == 0
    with pytest.raises(KeyError):
        choose(inputs, "missing")


def test_adapter():
    result = {
        "title": "Track",
        "artist": "Artist",
        "timecode": "01:37",
        "apple_music": {"durationInMillis": 199800, "genreNames": ["Jazz"]},
    }
    assert parse_match(result, 2.4)["position"] == pytest.approx(99.4)

    def respond(request):
        assert request.url.host == "api.audd.io"
        assert b"RIFF" in request.content
        return httpx.Response(200, json={"status": "success", "result": result})

    async def send():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            return await audd(http, "local-test", np.zeros(48000), 48000)

    assert asyncio.run(send())["duration"] == 200


def test_import(monkeypatch):
    async def adapter(*args, **kwargs):
        return {
            "title": "Album",
            "artist-credit": [{"name": "Group"}],
            "media": [
                {
                    "format": '7" Vinyl',
                    "tracks": [{"number": "B1", "title": "Song", "length": 164000}],
                }
            ],
        }

    monkeypatch.setattr(providers, "musicbrainz", adapter)
    item = asyncio.run(providers.release("abc"))
    assert item["size"] == 7 and item["tracks"][0]["side"] == "B"


def test_periodic_noise_still_detected_as_runout():
    d = Detector(48000, seconds=12)
    for i in range(64):
        t = (np.arange(12000) + i * 12000) / 48000
        # Low-frequency non-musical test signal with a 33 1/3 RPM envelope.
        hum = 0.1 * np.sin(t * 2 * np.pi * 60)
        envelope = 0.72 + 0.28 * np.sin(t * 2 * np.pi / 1.8)
        d.push(hum * envelope, -43, side_end=True, rpm=33)
    assert periodic(d.envelope, 33)
    assert not d.music and d.runout
