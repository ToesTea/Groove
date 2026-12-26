"""One outbound agent per GROOVE installation. No listening sockets."""

import asyncio
import json
import logging
import os
import queue
import time
import uuid
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import psutil

from .recognize import Budget, audd
from .shazam import Throttled, fingerprint
from .signal import Detector

logging.basicConfig(level=logging.INFO, format="%(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

MIN_ATTEMPT_GAP = 20
CHANGE_COOLDOWN = 45
MUSIC_GAP = 8
PROVIDER_TIMEOUT = 30


def log(event, **fields):
    logging.getLogger("groove.agent").info(json.dumps(dict(event=event, **fields)))


def inputs(sd):
    return {
        str(i) + " · " + d["name"]: i
        for i, d in enumerate(sd.query_devices())
        if d["max_input_channels"] > 0
    }


def choose(devices, selected):
    if selected:
        return devices[selected]
    for name, i in devices.items():
        if any(k in name.lower() for k in ("tonor", "usb", "conference", "speakerphone")):
            return i
    if not devices:
        raise ValueError("Missing input")
    return None


def system(devices, level, budget, opened):
    temp = Path("/sys/class/thermal/thermal_zone0/temp")
    return dict(
        cpu=psutil.cpu_percent(),
        ram=psutil.virtual_memory().percent,
        disk=psutil.disk_usage("/").percent,
        temp=round(int(temp.read_text()) / 1000, 1) if temp.exists() else None,
        devices=list(devices)[:100],
        level=level,
        provider=os.getenv("GROOVE_PROVIDER", "audd"),
        key=bool(os.getenv("AUDD_TOKEN")),
        calls=budget.used(),
        mic=opened,
    )


class Agent:
    def __init__(self, url, token, sd):
        self.provider = os.getenv("GROOVE_PROVIDER", "audd")
        if self.provider not in {"audd", "shazamio"}:
            raise ValueError("Unknown recognition provider")
        self.url = url + "/api/pi/"
        self.auth = {"Authorization": "Bearer " + token}
        self.sd = sd
        self.budget = Budget(os.getenv("GROOVE_STATE", "data/agent"))
        self.boot = uuid.uuid4().hex
        self.seq = 0
        self.cfg = {"mic": False, "device": ""}
        self.stream = None
        self.detector = None
        self.devices = {}
        self.state = "muted"
        self.samples = queue.Queue(maxsize=5)
        self.result = ""
        self.match = None
        self.next_check = 0
        self.music_gap_since = None
        self.upload = None
        self.discard_upload = False
        self.touch = 0
        self.sent = 0
        self.deadline = None
        self.last_audio = 0
        self.backoff = 30
        self.retry_at = 0
        self.missed = False
        self.last_attempt = -100
        self.cooldown = 0
        self.change_cooldown = 0
        self.wave = deque(maxlen=320)
        self.wave_end = 0

    def cancel_upload(self):
        # Retain the task until it is actually finished: cancellation is
        # cooperative, and a new request must never overlap the old one.
        if self.upload and not self.discard_upload:
            self.discard_upload = True
            self.upload.cancel()

    def reap_discarded(self):
        if self.discard_upload and self.upload.done():
            if not self.upload.cancelled():
                # Discard stale recognition, but still respect a rate limit
                # returned before the sample was invalidated.
                self.note_throttle(self.upload.exception(), time.monotonic())
            self.upload = None
            self.discard_upload = False

    def note_throttle(self, exc, now):
        if isinstance(exc, Throttled) or (
            isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429
        ):
            self.cooldown = now + 300

    def reset_schedule(self):
        self.backoff = 30
        self.retry_at = 0
        self.missed = False
        self.next_check = 0
        self.music_gap_since = None
        self.deadline = None

    def stop(self):
        self.wave.clear()
        self.cancel_upload()
        self.match = None
        self.result = ""
        self.reset_schedule()
        self.detector = None
        if self.stream:
            stream = self.stream
            self.stream = None
            for operation in (stream.abort, stream.close):
                try:
                    operation()
                except self.sd.PortAudioError as exc:
                    log("input_cleanup_error", kind=type(exc).__name__)
        self.samples = queue.Queue(maxsize=5)
        self.state = "muted"

    def open(self):
        dev = choose(self.devices, self.cfg["device"])
        rate = int(self.sd.query_devices(dev, "input")["default_samplerate"])
        if self.provider == "shazamio" and rate != 48000:
            try:
                self.sd.check_input_settings(
                    device=dev, samplerate=48000, channels=1, dtype="float32"
                )
                rate = 48000
            except self.sd.PortAudioError:
                pass
        if rate not in (32000, 44100, 48000, 96000):
            rate = 48000
        q = self.samples

        def callback(data, frames, timing, status):
            if q.full():
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
            q.put_nowait((time.monotonic(), data[:, 0].copy()))

        self.stream = self.sd.InputStream(
            device=dev,
            samplerate=rate,
            channels=1,
            dtype="float32",
            blocksize=rate // 4,
            callback=callback,
        )
        self.stream.start()
        self.detector = Detector(rate, seconds=12 if self.provider == "shazamio" else 8)
        self.state = "idle"
        self.reset_schedule()
        self.last_audio = time.monotonic()
        log("input_open", rate=rate)

    async def heartbeat(self, cloud):
        now = time.monotonic()
        self.sent = now
        self.seq += 1
        try:
            self.devices = inputs(self.sd)
        except self.sd.PortAudioError:
            self.devices = {}
        event = dict(
            boot=self.boot,
            wave=list(self.wave) if self.cfg.get("visual") else [],
            wave_end=self.wave_end if self.cfg.get("visual") else None,
            seq=self.seq,
            state=self.state,
            result=self.result,
            match=self.match,
            status=system(
                self.devices,
                self.detector.frame["level"] if self.detector else 0,
                self.budget,
                bool(self.stream),
            ),
        )
        if self.cfg.get("strict_threshold") is not None:
            event["speaker_gate"] = max(self.cfg["threshold"], self.cfg["strict_threshold"])
        res = await cloud.post(self.url + "update", json=event, headers=self.auth)
        res.raise_for_status()
        cfg = res.json()
        self.touch = time.monotonic()
        # Changing the opt-in threshold invalidates buffered samples and any
        # in-flight request. Never use the volume-only gate with raw AudD uploads.
        loud_changed = self.provider == "shazamio" and cfg.get("loud_threshold") != self.cfg.get(
            "loud_threshold"
        )
        strict_changed = cfg.get("strict_threshold") != self.cfg.get("strict_threshold") or (
            cfg.get("strict_threshold") is not None
            and cfg["threshold"] != self.cfg.get("threshold")
        )
        if (
            not cfg["mic"]
            or loud_changed
            or strict_changed
            or any(cfg[k] != self.cfg.get(k) for k in ["device", "recognize"])
        ):
            self.stop()
        if not cfg["visual"]:
            self.wave.clear()
        new_boundary = (
            cfg["side_end"]
            and cfg["remaining"] is None
            and not (self.cfg.get("side_end") and self.cfg.get("remaining") is None)
        )
        self.cfg = cfg
        self.result = ""
        self.match = None
        self.deadline = now + cfg["remaining"] if cfg["remaining"] is not None else None
        if new_boundary and self.detector:
            # A completed side is new scheduling evidence, even if a quick
            # flip or room noise never triggered two seconds of silence.
            # Allow a fresh window; all retry, consent and budget gates remain.
            self.next_check = min(self.next_check, now + self.detector.audio.maxlen / 4)
            log("side_recognition_rearmed")
        if cfg["verify"] and now - self.last_attempt >= MIN_ATTEMPT_GAP:
            self.next_check = min(self.next_check, now + 4)
        if cfg["mic"] and not self.stream:
            try:
                self.open()
            except (ValueError, KeyError, self.sd.PortAudioError) as e:
                self.stop()
                self.state = "no_input"
                log("input_unavailable", kind=type(e).__name__)

    async def recognize(self, provider, token, sample, rate):
        # Bound the entire provider call, not just individual HTTP reads.
        async with asyncio.timeout(PROVIDER_TIMEOUT):
            if self.provider == "shazamio":
                return await fingerprint(sample, rate)
            return await audd(provider, token, sample, rate)

    async def step(self, cloud, provider):
        now = time.monotonic()
        if now - self.touch > 15 and self.stream:
            self.stop()
        if now - self.sent >= (1 if self.cfg.get("visual") else 5):
            await self.heartbeat(cloud)
        now = time.monotonic()
        self.reap_discarded()
        if not self.stream:
            return
        if now - self.last_audio > 6:
            self.stop()
            self.state = "no_input"
            return
        try:
            stamp, x = self.samples.get_nowait()
        except queue.Empty:
            x = None
        cfg = self.cfg
        dsp = self.detector
        if x is not None:
            self.last_audio = stamp
            was_music = dsp.music
            dsp.push(
                x,
                cfg["threshold"],
                cfg["side_end"],
                cfg["rpm"],
                loud_threshold=cfg.get("loud_threshold") if self.provider == "shazamio" else None,
                strict_threshold=cfg.get("strict_threshold"),
            )
            if was_music and not dsp.music:
                self.music_gap_since = now
            elif dsp.music and self.music_gap_since is not None:
                if now - self.music_gap_since >= MUSIC_GAP:
                    # Even when loud room noise prevents the silence gate
                    # from firing, a sustained loss and return of musical
                    # evidence warrants a fresh check for an untracked side.
                    self.next_check = min(self.next_check, now + dsp.audio.maxlen / 4)
                    log("music_recognition_rearmed")
                self.music_gap_since = None
            if cfg["visual"]:
                self.wave.extend(dsp.levels)
                self.wave_end += len(dsp.levels)
        prev = self.state
        change_due = dsp.changed and now >= self.change_cooldown
        if not cfg["recognize"] or dsp.interrupted or dsp.runout:
            self.state = "runout" if dsp.runout else "idle"
            self.cancel_upload()
            self.match = None
            self.reset_schedule()
        elif (
            self.upload
            and self.upload.done()
            and not self.discard_upload
            and (cfg.get("strict_threshold") is None or dsp.music)
        ):
            try:
                self.match = self.upload.result()
                self.result = "match" if self.match else "miss"
                self.state = "playing" if self.match else "unknown"
                log("recognition_result", result=self.result)
            except Exception as exc:
                # Provider libraries raise several transport and decoder exceptions.
                # Never log payloads, signature data or credentials.
                self.note_throttle(exc, now)
                log("provider_error", kind=type(exc).__name__)
                self.result = "error"
                self.state = "unavailable"
            self.upload = None
            self.missed = self.result == "miss"
            if self.match:
                self.backoff = 30
                self.retry_at = 0
                self.next_check = now + cfg["interval"]
            else:
                # The first transient failure should not cost a whole song.
                self.next_check = now + self.backoff
                self.retry_at = self.next_check
                self.backoff = min(300, self.backoff * 2)
            self.deadline = None
        elif (
            x is not None
            and dsp.music
            and not self.upload
            and now >= self.cooldown
            and (now >= self.retry_at or (self.missed and change_due))
            and now - self.last_attempt >= MIN_ATTEMPT_GAP
            and (
                now >= self.next_check
                or (self.deadline is not None and now >= self.deadline + 8)
                or change_due
            )
        ):
            token = os.getenv("AUDD_TOKEN")
            self.last_attempt = now
            self.deadline = None
            signature = self.provider == "shazamio"
            if (signature or token) and self.budget.reserve(cfg["budget"]):
                self.state = "recognizing"
                log(
                    "recognition_attempt",
                    provider=self.provider,
                    trigger="strict"
                    if cfg.get("strict_threshold") is not None
                    else "level"
                    if dsp.loud_trigger
                    else "music",
                )
                if change_due:
                    self.change_cooldown = now + CHANGE_COOLDOWN
                    if self.missed:
                        self.backoff = 30
                dsp.mark_attempt()
                self.upload = asyncio.create_task(
                    self.recognize(provider, token, dsp.sample(), dsp.rate)
                )
            else:
                self.missed = False
                self.state = "unavailable"
                self.result = "limit" if signature or token else "disabled"
                self.next_check = now + 60
                self.retry_at = self.next_check
        if prev != self.state or self.result:
            await self.heartbeat(cloud)
        if x is not None and self.cfg["visual"] and self.detector and dsp.active:
            await cloud.post(self.url + "frame", json=dsp.frame, headers=self.auth)

    async def run(self):
        async with (
            # The heartbeat cadence matches Uvicorn's idle timeout. Retire
            # pooled connections earlier so a new event never races a close.
            httpx.AsyncClient(
                timeout=4, trust_env=False, limits=httpx.Limits(keepalive_expiry=2)
            ) as cloud,
            httpx.AsyncClient(timeout=12, trust_env=False) as provider,
        ):
            try:
                while True:
                    try:
                        await self.step(cloud, provider)
                    except httpx.HTTPError as e:
                        log("backend_unavailable", kind=type(e).__name__)
                        self.stop()
                        await asyncio.sleep(5)
                    await asyncio.sleep(0.035)
            finally:
                self.stop()
                if self.upload:
                    await asyncio.gather(self.upload, return_exceptions=True)


def main():
    import sounddevice as sd

    url = os.environ["GROOVE_URL"].rstrip("/")
    token = os.environ["DEVICE_TOKEN"]
    p = urlsplit(url)
    if (
        (p.scheme != "https" and not (p.scheme == "http" and p.hostname == "127.0.0.1"))
        or not p.hostname
        or p.username
        or p.path
        or len(token) < 32
    ):
        raise SystemExit("Set a valid HTTPS origin and device token")
    asyncio.run(Agent(url, token, sd).run())


if __name__ == "__main__":
    main()
