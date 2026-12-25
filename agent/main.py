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
        self.upload = None
        self.touch = 0
        self.sent = 0
        self.deadline = None
        self.last_audio = 0
        self.backoff = 30
        self.last_attempt = -100
        self.cooldown = 0
        self.wave = deque(maxlen=150)

    def stop(self):
        self.wave.clear()
        if self.upload:
            self.upload.cancel()
        self.upload = None
        self.match = None
        self.next_check = 0
        self.detector = None
        if self.stream:
            self.stream.abort()
            self.stream.close()
            self.stream = None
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
        self.backoff = 30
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
        res = await cloud.post(self.url + "update", json=event, headers=self.auth)
        res.raise_for_status()
        cfg = res.json()
        self.touch = time.monotonic()
        if not cfg["mic"] or any(cfg[k] != self.cfg.get(k) for k in ["device", "recognize"]):
            self.stop()
        if not cfg["visual"]:
            self.wave.clear()
        self.cfg = cfg
        self.result = ""
        self.match = None
        self.deadline = now + cfg["remaining"] if cfg["remaining"] is not None else None
        if cfg["verify"] and now - self.last_attempt > 20:
            self.next_check = min(self.next_check, now + 4)
        if cfg["mic"] and not self.stream:
            try:
                self.open()
            except (ValueError, KeyError, self.sd.PortAudioError) as e:
                self.stop()
                self.state = "no_input"
                log("input_unavailable", kind=type(e).__name__)

    async def step(self, cloud, provider):
        now = time.monotonic()
        if now - self.touch > 15 and self.stream:
            self.stop()
        if now - self.sent >= (1 if self.cfg.get("visual") else 5):
            await self.heartbeat(cloud)
        if not self.stream:
            return
        if now - self.last_audio > 6:
            self.stop()
            self.state = "no_input"
            return
        try:
            stamp, x = self.samples.get_nowait()
        except queue.Empty:
            return
        self.last_audio = stamp
        cfg = self.cfg
        dsp = self.detector
        dsp.push(x, cfg["threshold"], cfg["side_end"], cfg["rpm"])
        if cfg["visual"]:
            self.wave.extend(dsp.levels)
        prev = self.state
        if not cfg["recognize"] or dsp.interrupted or dsp.runout:
            self.state = "runout" if dsp.runout else "idle"
            if self.upload:
                self.upload.cancel()
            self.upload = None
            self.match = None
            self.next_check = 0
        elif self.upload and self.upload.done():
            try:
                self.match = self.upload.result()
                self.result = "match" if self.match else "miss"
                self.state = "playing" if self.match else "unknown"
            except Exception as exc:
                # Provider libraries raise several transport and decoder exceptions.
                # Never log payloads, signature data or credentials.
                if isinstance(exc, Throttled):
                    self.cooldown = now + 300
                log("provider_error", kind=type(exc).__name__)
                self.result = "error"
                self.state = "unavailable"
            self.upload = None
            if self.match:
                self.backoff = 30
                self.next_check = now + cfg["interval"]
            else:
                # The first transient failure should not cost a whole song.
                self.next_check = now + self.backoff
                self.backoff = min(300, self.backoff * 2)
            self.deadline = None
        elif (
            dsp.music
            and not self.upload
            and now >= self.cooldown
            and now - self.last_attempt >= 20
            and (now >= self.next_check or (self.deadline and now >= self.deadline + 8))
        ):
            token = os.getenv("AUDD_TOKEN")
            self.last_attempt = now
            self.deadline = None
            signature = self.provider == "shazamio"
            if (signature or token) and self.budget.reserve(cfg["budget"]):
                self.state = "recognizing"
                task = (
                    fingerprint(dsp.sample(), dsp.rate)
                    if signature
                    else audd(provider, token, dsp.sample(), dsp.rate)
                )
                self.upload = asyncio.create_task(task)
            else:
                self.state = "unavailable"
                self.result = "limit" if signature or token else "disabled"
                self.next_check = now + 60
        if prev != self.state or self.result:
            await self.heartbeat(cloud)
        if self.cfg["visual"] and self.detector and dsp.active:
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
