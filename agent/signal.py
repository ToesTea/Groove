"""In-memory mono DSP. The network-facing meters contain only 24 quantized bands."""

from collections import deque

import numpy as np


def periodic(envelope, rpm):
    # Compare many revolutions, allowing for speed error. Reject constant hum.
    x = np.array(envelope, dtype=float)
    x -= x.mean()
    lag = round(3000 / (45 if rpm == 45 else 100 / 3))
    if len(x) < lag * 4 or x.std() < 0.00015:
        return False
    for step in range(lag - 2, lag + 3):
        scores = []
        for k in (step, 2 * step, 3 * step):
            a, b = x[:-k], x[k:]
            scores.append(float(a @ b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12))
        if min(scores) > 0.67:
            return True
    return False


class Detector:
    def __init__(self, rate, seconds=8):
        self.rate = rate
        self.window = np.hanning(4096)
        self.edges = np.unique(
            np.geomspace(3, min(1800, round(15000 * 4096 / rate)), 25).astype(int)
        )
        self.audio = deque(maxlen=seconds * 4)
        self.envelope = deque(maxlen=400)
        self.votes = deque(maxlen=32)
        self.loud_votes = deque(maxlen=self.audio.maxlen)
        self.strict_votes = deque(maxlen=self.audio.maxlen)
        self.loud_trigger = False
        self.energy = deque(maxlen=16)
        self.quiet = 0
        self.frame = {"bands": [0] * 24, "level": 0}
        self.music = False
        self.active = False
        self.interrupted = False
        self.runout = False
        self.block = 0
        self.last_music = 0
        self.hold_blocks = 4 * (60 if seconds == 12 else 16)
        # Compare sustained, level-independent spectral shapes to the last
        # attempted sample. This is a recheck hint, not track identification.
        self.profiles = deque(maxlen=16)
        self.reference = None
        self.change_votes = 0
        self.changed = False

    def push(
        self, block, threshold, side_end=False, rpm=33, loud_threshold=None, strict_threshold=None
    ):
        x = block.astype(np.float32, copy=False)
        x = x - x.mean()
        rms = np.sqrt(np.mean(x * x))
        db = 20 * np.log10(1e-8 + rms)
        # Four 62.5 ms RMS envelopes per block, five bits per level.
        parts = x[: (len(x) // 4) * 4].reshape(4, -1)
        self.levels = (
            np.rint(31 * np.sqrt(np.sqrt((parts**2).mean(axis=1)))).clip(0, 31).astype(int).tolist()
        )
        y = x[:4096]
        spectrum = np.abs(np.fft.rfft(y * self.window)) / 1024
        edges = self.edges
        bands = np.maximum.reduceat(spectrum, edges)[:-1]
        bands = np.interp(np.linspace(0, 1, 24), np.linspace(0, 1, len(bands)), bands)
        quantized = np.round(np.clip((20 * np.log10(bands + 1e-8) + 72) / 60, 0, 1) * 15) / 15
        self.frame = {
            "bands": quantized.tolist(),
            "level": round(float(np.clip((db + 70) / 60, 0, 1)) * 31) / 31,
        }
        strict = strict_threshold is not None
        if strict:
            threshold = max(threshold, strict_threshold)
        loud = db >= threshold
        self.strict_votes.append(bool(loud))
        # Optional calibrated speaker-side gate. Require most of a complete
        # sample above the higher threshold, not a single loud transient.
        loud_enough = loud_threshold is not None and db >= max(threshold, loud_threshold)
        self.loud_votes.append(bool(loud_enough))
        # Sustained energy with bass, treble and tonal structure. Conservative speech gate.
        power = spectrum**2
        total = power.sum() + 1e-12
        bass = power[4 : round(200 * 4096 / self.rate)].sum() / total
        treble = power[round(3500 * 4096 / self.rate) :].sum() / total
        center = spectrum[4:500] + 1e-10
        flatness = np.exp(np.log(center).mean()) / center.mean()
        # The TM20 rolls off both ends of the spectrum. Count sustained tonal
        # frames even when the cymbals are quiet or bass is mostly harmonics.
        body = power[round(200 * 4096 / self.rate) : round(500 * 4096 / self.rate)].sum() / total
        tonal = bass > 0.008 and treble > 0.00055 and flatness < 0.72
        if self.audio.maxlen == 48:
            # The conference mic can shift nearly all of a loud record's
            # energy above 200 Hz. Require midrange structure and highs in
            # that case, still rejecting hum and spectrally flat noise.
            tonal |= body > 0.009 and treble > 0.012 and flatness < 0.81
            # Bass-heavy records can mask the highs on a conference mic.
            # Require changing dynamics and harmonics to exclude steady hum.
            self.energy.append(float(db))
            tonal |= (
                bass > 0.65
                and body > 0.0007
                and flatness < 0.48
                and max(self.energy) - min(self.energy) > 3
            )
        self.votes.append(bool(loud and tonal))
        if loud and (tonal or loud_enough):
            profile = 20 * np.log10(bands + 1e-8)
            self.profiles.append(np.clip(profile - profile.max(), -45, 0))
        else:
            self.profiles.clear()
        different = (
            self.reference is not None
            and len(self.profiles) == self.profiles.maxlen
            and np.mean(np.abs(np.mean(self.profiles, axis=0) - self.reference)) > 8
        )
        self.change_votes = self.change_votes + 1 if different else 0
        # Wait for most of a fresh recognition window, so a change check
        # isn't dominated by the previous track's audio.
        self.changed = self.change_votes >= self.audio.maxlen - 8
        self.audio.append(x)
        n = self.rate // 50
        chunks = x[: 12 * n].reshape(12, n)
        # Carry the last 10 ms into the next block to preserve the 50 Hz cadence.
        if self.block % 2 == 0:
            self.tail = x[12 * n :]
        else:
            pair = np.concatenate([self.tail, x])
            chunks = pair[: 13 * n].reshape(13, n)
        self.envelope.extend(np.sqrt((chunks**2).mean(axis=1)))
        self.block += 1
        self.quiet = 0 if loud else self.quiet + 1
        # Strict mode holds the current match through brief quiet passages,
        # but even repeated short loud transients cannot keep a quiet room alive.
        self.interrupted = self.quiet >= (16 if strict else 8)
        if strict and not loud and len(self.strict_votes) >= 20:
            self.interrupted |= sum(list(self.strict_votes)[-20:]) <= 4
        ready = len(self.audio) == self.audio.maxlen and self.quiet == 0
        if strict:
            ready = ready and sum(self.strict_votes) * 4 >= self.audio.maxlen * 3
        spectral_music = ready and sum(self.votes) >= 18
        self.loud_trigger = bool(
            ready
            and loud_enough
            and sum(self.loud_votes) * 4 >= self.audio.maxlen * 3
            and not spectral_music
        )
        self.music = spectral_music or self.loud_trigger
        if self.music:
            self.active = True
            self.last_music = self.block
        # A soft bridge can lack upper harmonics. Keep an existing match
        # through short spectral changes, still stopping after two seconds of silence.
        if self.active and self.block - self.last_music > self.hold_blocks:
            self.interrupted = True
        if self.interrupted:
            self.active = False
            self.music = False
            self.audio.clear()
            self.votes.clear()
            self.loud_votes.clear()
            self.strict_votes.clear()
            self.loud_trigger = False
            self.profiles.clear()
            self.mark_attempt()
        # A timing hint and a periodic envelope are not proof of runout:
        # the next side can contain equally periodic music. A full music-
        # gated window supersedes that hint, without waiting another second.
        if self.music or not side_end:
            self.runout = False
        elif self.block % 4 == 0:
            self.runout = periodic(self.envelope, rpm)

    def sample(self):
        if not self.music or len(self.audio) != self.audio.maxlen:
            raise ValueError("Music gate closed")
        return np.concatenate(self.audio)

    def mark_attempt(self):
        self.reference = (
            np.mean(self.profiles, axis=0) if len(self.profiles) == self.profiles.maxlen else None
        )
        self.change_votes = 0
        self.changed = False
