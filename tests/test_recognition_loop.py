"""Recognition-loop regressions with fake monotonic time and numerical fixtures."""

import asyncio
from types import SimpleNamespace

import httpx
import numpy as np
import pytest

from agent import main
from agent.shazam import Throttled
from backend.playback import Playback
from backend.schema import Config
from tests.test_pipeline import Card, Stream


class Clock:
    now = 100.0

    def monotonic(self):
        return self.now


class LostInput(Exception):
    pass


class FakeCard(Card):
    PortAudioError = LostInput
    available = True

    def query_devices(self, *args):
        if not self.available:
            raise LostInput()
        return super().query_devices(*args)


class Cloud:
    def __init__(self):
        player = Playback()
        player.config = Config(mic=True, recognize=True)
        self.cfg = player.advice(0)
        self.events = []

    async def post(self, url, json, headers):
        if url.endswith("update"):
            self.events.append(json)
        return httpx.Response(200, json=self.cfg, request=httpx.Request("POST", url))


def tone(indices):
    spectrum = np.zeros(6001, dtype=complex)
    spectrum[indices] = 100
    return np.fft.irfft(spectrum).reshape(-1, 1)


TONE_A = tone([22, 45, 68, 124, 1500])
TONE_B = tone([36, 92, 250, 480, 2100])
SILENCE = np.zeros_like(TONE_A)


@pytest.fixture
def rig(monkeypatch, tmp_path):
    clock = Clock()
    monkeypatch.setattr(main, "time", clock)
    monkeypatch.setenv("GROOVE_STATE", str(tmp_path))
    monkeypatch.setenv("GROOVE_PROVIDER", "shazamio")
    agent = main.Agent("http://fake", "test", FakeCard())
    cloud = Cloud()
    calls = []
    outcomes = []

    async def recognize(sample, rate):
        calls.append(clock.now)
        assert len(sample) == 12 * rate
        outcome = outcomes.pop(0) if outcomes else dict(title="Track", artist="Artist", position=12)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(main, "fingerprint", recognize)

    async def drive(seconds, block=TONE_A):
        for _ in range(round(seconds * 4)):
            clock.now += 0.25
            if block is not None and agent.stream and agent.sd.available:
                agent.stream.options["callback"](block, len(block), None, None)
            await agent.step(cloud, None)
            await asyncio.sleep(0)

    return SimpleNamespace(
        agent=agent, cloud=cloud, clock=clock, calls=calls, outcomes=outcomes, drive=drive
    )


def test_change_latency_and_stable_calls(rig):
    async def flow():
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(90, SILENCE)
        assert not rig.calls
        start = rig.clock.now
        await rig.drive(60)
        assert len(rig.calls) == 1
        assert rig.calls[0] - start == 12
        change = rig.clock.now
        await rig.drive(15, TONE_B)
        assert len(rig.calls) == 2, rig.calls
        assert 10 <= rig.calls[-1] - change <= 13
        await rig.drive(50, TONE_B)
        assert len(rig.calls) == 2
        assert rig.agent.budget.used() == 2
        print(f"onset={rig.calls[0] - start}s change={rig.calls[-1] - change}s calls={rig.calls}")

    asyncio.run(flow())


def test_stable_volume_and_brief_shift(rig):
    async def flow():
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(50)
        await rig.drive(20, TONE_A * 0.5)
        await rig.drive(4, TONE_B)
        await rig.drive(50)
        assert len(rig.calls) == 1
        await rig.drive(50)
        assert len(rig.calls) == 2
        assert 160 <= rig.calls[1] - rig.calls[0] <= 161

    asyncio.run(flow())


def test_new_evidence_after_miss(rig):
    async def flow():
        rig.outcomes.extend([None, None])
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(44)
        assert len(rig.calls) == 2
        await rig.drive(20, TONE_B)
        assert len(rig.calls) == 3
        assert 20 <= rig.calls[2] - rig.calls[1] < 60
        await rig.drive(1, TONE_B)
        assert rig.agent.state == "playing"

    asyncio.run(flow())


def test_throttle_and_budget_survive_silence(rig):
    async def flow():
        rig.cloud.cfg["budget"] = 2
        rig.outcomes.append(Throttled())
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(13)
        await rig.drive(100, SILENCE)
        await rig.drive(190, TONE_B)
        assert len(rig.calls) == 1
        await rig.drive(10, TONE_B)
        assert len(rig.calls) == 2
        assert rig.calls[1] - rig.calls[0] >= 300
        await rig.drive(30, SILENCE)
        await rig.drive(90)
        assert len(rig.calls) == rig.agent.budget.used() == 2
        assert any(e["result"] == "limit" for e in rig.cloud.events)

    asyncio.run(flow())


def test_consent_cancellation_no_overlap(rig, monkeypatch):
    async def flow():
        release = asyncio.Event()
        cancelled = asyncio.Event()
        active = 0
        peak = 0
        calls = []

        async def resistant(sample, rate):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            calls.append(rig.clock.now)
            try:
                if len(calls) == 1:
                    try:
                        await asyncio.Future()
                    except asyncio.CancelledError:
                        cancelled.set()
                        await release.wait()
                    return dict(title="Discard me", artist="Artist", position=12)
                return dict(title="New track", artist="Artist", position=12)
            finally:
                active -= 1

        monkeypatch.setattr(main, "fingerprint", resistant)
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(13)
        assert len(calls) == 1
        rig.cloud.cfg["recognize"] = False
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(40)
        assert cancelled.is_set()
        assert len(calls) == 1
        rig.cloud.cfg["recognize"] = True
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(20)
        assert len(calls) == 1  # still waiting for the old task to finish
        release.set()
        await rig.drive(2)
        assert len(calls) == 2 and peak == 1
        matches = [e["match"]["title"] for e in rig.cloud.events if e["match"]]
        assert matches == ["New track"]
        rig.cloud.cfg["mic"] = False
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(30)
        assert rig.agent.stream is None and len(calls) == 2

    asyncio.run(flow())


def test_hung_provider_is_bounded(rig, monkeypatch):
    async def flow():
        cancelled = asyncio.Event()

        async def hung(sample, rate):
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        monkeypatch.setattr(main, "fingerprint", hung)
        monkeypatch.setattr(main, "PROVIDER_TIMEOUT", 0)
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(13)
        assert cancelled.is_set() and rig.agent.upload is None
        assert any(e["result"] == "error" for e in rig.cloud.events)

    asyncio.run(flow())


def test_timeout_backoff_and_fresh_session(rig):
    async def flow():
        await rig.agent.heartbeat(rig.cloud)
        rig.outcomes.extend([TimeoutError(), TimeoutError(), TimeoutError()])
        await rig.drive(13)
        assert len(rig.calls) == 1
        # Verification hints must not bypass a retry, even if the backend predicts a track.
        rig.cloud.cfg["verify"] = True
        rig.cloud.cfg["remaining"] = -20
        await rig.drive(29, TONE_B)
        assert len(rig.calls) == 1, rig.calls
        await rig.drive(2, TONE_B)
        assert len(rig.calls) == 2
        rig.cloud.cfg["verify"] = False
        rig.cloud.cfg["remaining"] = None
        await rig.drive(100, SILENCE)
        resumed = rig.clock.now
        await rig.drive(13)
        assert rig.calls[-1] - resumed == 12
        await rig.drive(31)
        assert len(rig.calls) == 4, rig.calls
        assert rig.agent.state == "playing"

    asyncio.run(flow())


def test_device_loss_and_recovery(rig, monkeypatch):
    def abort(self):
        if not rig.agent.sd.available:
            raise LostInput("disconnected")

    monkeypatch.setattr(Stream, "abort", abort)

    async def flow():
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(13)
        assert len(rig.calls) == 1
        rig.agent.sd.available = False
        await rig.drive(20, None)
        assert rig.agent.stream is None
        assert rig.agent.state == "no_input"
        assert len(rig.calls) == 1
        rig.agent.sd.available = True
        await rig.drive(19)
        assert rig.agent.stream is not None
        assert len(rig.calls) == 2
        assert rig.agent.state == "playing"

    asyncio.run(flow())
