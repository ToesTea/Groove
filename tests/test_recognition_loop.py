"""Recognition-loop regressions with fake monotonic time and numerical fixtures."""

import asyncio
from types import SimpleNamespace

import httpx
import numpy as np
import pytest

from agent import main
from agent.shazam import Throttled
from agent.signal import periodic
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
                sample = block(clock.now) if callable(block) else block
                agent.stream.options["callback"](sample, len(sample), None, None)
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


def test_first_track_after_side_end_without_two_seconds_of_silence(rig):
    async def flow():
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(60)
        assert len(rig.calls) == 1
        # A quick transition or room noise can prevent the silence/spectral
        # change gates from resetting the old 160-second verification interval.
        rig.cloud.cfg["side_end"] = True
        rig.cloud.cfg["remaining"] = None
        await rig.drive(1, SILENCE)
        start = rig.clock.now
        await rig.drive(18, TONE_A)
        assert len(rig.calls) == 2, rig.calls
        assert rig.calls[-1] - start <= 17
        # Repeated side-end advice is not a request on every heartbeat.
        await rig.drive(35, TONE_A)
        assert len(rig.calls) == 2

    asyncio.run(flow())


def test_new_music_not_blocked_by_periodic_runout_hint(rig):
    async def flow():
        # A synthetic tonal signal with a 1.8 s amplitude cycle has the same
        # periodic envelope as a 33 1/3 RPM runout. It is not a recording.
        def patterned(now):
            t = now + np.arange(len(TONE_A)) / 48000
            envelope = 0.72 + 0.28 * np.sin(t * 2 * np.pi / 1.8)
            return TONE_A * envelope[:, None]

        rig.cloud.cfg["side_end"] = True
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(12, SILENCE)
        assert not rig.calls
        start = rig.clock.now
        await rig.drive(14, patterned)
        assert len(rig.calls) == 1, rig.calls
        assert rig.calls[0] - start <= 12
        assert periodic(rig.agent.detector.envelope, 33)
        assert rig.agent.state == "playing"

    asyncio.run(flow())


def test_side_end_rearm_respects_provider_retry(rig):
    async def flow():
        rig.outcomes.append(TimeoutError())
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(13)
        assert len(rig.calls) == 1
        rig.cloud.cfg["side_end"] = True
        rig.cloud.cfg["remaining"] = None
        await rig.drive(29)
        assert len(rig.calls) == 1
        await rig.drive(2)
        assert len(rig.calls) == 2
        assert rig.calls[1] - rig.calls[0] >= 30

    asyncio.run(flow())


def test_first_track_after_noisy_flip_without_side_metadata(rig):
    async def flow():
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(60)
        assert len(rig.calls) == 1
        # No known pressing, no side-end hint and no below-threshold silence:
        # the microphone hears room noise while the record is changed.
        noise = np.random.default_rng(42).normal(0, 0.1, TONE_A.shape)
        # A short dip in musical evidence within a song must not rearm.
        await rig.drive(5, noise)
        await rig.drive(25, TONE_A)
        assert len(rig.calls) == 1
        await rig.drive(16, noise)
        assert len(rig.calls) == 1
        assert not rig.agent.detector.music and not rig.agent.detector.interrupted
        start = rig.clock.now
        await rig.drive(24, TONE_A)
        assert len(rig.calls) == 2, rig.calls
        assert rig.calls[-1] - start <= 20
        await rig.drive(40, TONE_A)
        assert len(rig.calls) == 2

    asyncio.run(flow())


def test_loud_speaker_mode_recognizes_sustained_signal_above_calibrated_level(rig):
    async def flow():
        # Flat-spectrum numerical fixture: deliberately rejected by the normal
        # tonal gate. Nothing is recorded, played, or sent to a real provider.
        loud = np.random.default_rng(42).normal(0, 0.1, TONE_A.shape)
        rig.cloud.cfg["loud_threshold"] = -25
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(20, loud * 0.1)
        assert not rig.calls
        await rig.drive(0.5, loud)
        await rig.drive(12, SILENCE)
        assert not rig.calls
        start = rig.clock.now
        await rig.drive(13, loud)
        assert len(rig.calls) == 1, rig.calls
        assert rig.calls[0] - start == 12
        await rig.drive(40, loud)
        assert len(rig.calls) == 1

    asyncio.run(flow())


def test_strict_speaker_gate_rejects_quiet_music_and_recovers_after_gap(rig):
    async def flow():
        rig.cloud.cfg["strict_threshold"] = -25
        await rig.agent.heartbeat(rig.cloud)
        # TONE_A normally qualifies for recognition, but is below -25 dBFS.
        await rig.drive(30, TONE_A)
        assert not rig.calls
        await rig.drive(1, TONE_A * 4)
        await rig.drive(15, TONE_A)
        assert not rig.calls
        await rig.drive(13, TONE_A * 4)
        assert len(rig.calls) == 1 and rig.agent.state == "playing"
        await rig.drive(2, SILENCE)
        assert rig.agent.state == "playing"
        await rig.drive(10, TONE_A * 4)
        assert rig.agent.state == "playing"
        await rig.drive(5, TONE_B)
        assert rig.agent.state == "idle"
        # Occasional loud spikes from other sources cannot reopen the gate.
        await rig.drive(45, lambda now: TONE_B * 4 if now % 3 == 0 else TONE_B)
        assert len(rig.calls) == 1
        await rig.drive(13, TONE_B * 4)
        assert len(rig.calls) == 2 and rig.agent.state == "playing"

    asyncio.run(flow())


def test_strict_speaker_discards_pending_match_when_speakers_stop(rig, monkeypatch):
    async def flow():
        release = asyncio.Event()

        async def pending(sample, rate):
            await release.wait()
            return dict(title="Old track", artist="Artist", position=12)

        monkeypatch.setattr(main, "fingerprint", pending)
        rig.cloud.cfg["strict_threshold"] = -25
        rig.cloud.cfg["loud_threshold"] = -25
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(12, TONE_A * 4)
        assert rig.agent.upload is not None
        await rig.drive(1, TONE_B)
        release.set()
        await rig.drive(5, TONE_B)
        assert rig.agent.state == "idle" and rig.agent.upload is None
        assert all(not e.get("match") for e in rig.cloud.events)

    asyncio.run(flow())


def test_strict_gate_applies_to_audd_without_enabling_loud_override(rig, monkeypatch):
    async def flow():
        rig.agent.provider = "audd"
        monkeypatch.setenv("AUDD_TOKEN", "test-only")
        called = []

        async def fake_audd(*args):
            called.append(True)
            return dict(title="Track", artist="Artist", position=8)

        monkeypatch.setattr(main, "audd", fake_audd)
        rig.cloud.cfg.update(strict_threshold=-25, loud_threshold=-25)
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(20, TONE_A)
        await rig.drive(20, np.random.default_rng(42).normal(0, 0.1, TONE_A.shape))
        assert not called
        await rig.drive(12, TONE_A * 4)
        assert called == [True]

    asyncio.run(flow())


def test_enabling_strict_gate_cancels_unfiltered_request(rig, monkeypatch):
    async def flow():
        cancelled = asyncio.Event()

        async def pending(sample, rate):
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        monkeypatch.setattr(main, "fingerprint", pending)
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(13, TONE_A)
        assert rig.agent.upload is not None
        rig.cloud.cfg["strict_threshold"] = -25
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(30, TONE_A)
        assert cancelled.is_set() and rig.agent.upload is None
        assert rig.agent.budget.used() == 1
        assert any(e.get("speaker_gate") == -25 for e in rig.cloud.events)

    asyncio.run(flow())


def test_loud_override_ignored_for_audd(rig, monkeypatch):
    async def flow():
        rig.agent.provider = "audd"
        monkeypatch.setenv("GROOVE_PROVIDER", "audd")
        monkeypatch.setenv("AUDD_TOKEN", "test-only")
        rig.cloud.cfg["loud_threshold"] = -25
        called = []

        async def fake_audd(*args):
            called.append(True)
            return dict(title="Track", artist="Artist", position=8)

        monkeypatch.setattr(main, "audd", fake_audd)
        loud = np.random.default_rng(42).normal(0, 0.1, TONE_A.shape)
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(20, loud)
        assert not called
        await rig.drive(12, TONE_A)
        assert called == [True]

    asyncio.run(flow())


def test_loud_mode_can_be_disabled_and_cannot_exceed_budget(rig):
    async def flow():
        loud = np.random.default_rng(42).normal(0, 0.1, TONE_A.shape)
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(20, loud)
        assert not rig.calls  # default is the original spectral gate
        rig.cloud.cfg["loud_threshold"] = -25
        rig.cloud.cfg["budget"] = 1
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(13, loud)
        assert len(rig.calls) == 1
        await rig.drive(165, loud)
        assert len(rig.calls) == 1 and rig.agent.budget.used() == 1
        assert any(e["result"] == "limit" for e in rig.cloud.events)
        rig.cloud.cfg["loud_threshold"] = None
        rig.cloud.cfg["budget"] = 20
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(30, loud)
        assert len(rig.calls) == 1
        await rig.drive(15, TONE_A)
        assert len(rig.calls) == 2

    asyncio.run(flow())


def test_disabling_loud_mode_cancels_pending_fingerprint(rig, monkeypatch):
    async def flow():
        cancelled = asyncio.Event()
        started = asyncio.Event()

        async def pending(sample, rate):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        monkeypatch.setattr(main, "fingerprint", pending)
        loud = np.random.default_rng(42).normal(0, 0.1, TONE_A.shape)
        rig.cloud.cfg["loud_threshold"] = -25
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(13, loud)
        assert started.is_set() and rig.agent.upload is not None
        rig.cloud.cfg["loud_threshold"] = None
        await rig.agent.heartbeat(rig.cloud)
        await rig.drive(25, loud)
        assert cancelled.is_set() and rig.agent.upload is None
        assert rig.agent.budget.used() == 1
        assert all(not e.get("match") for e in rig.cloud.events)

    asyncio.run(flow())
