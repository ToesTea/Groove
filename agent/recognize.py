"""AudD adapter. The provider has no numeric score on the standard endpoint."""

import io
import json
import time
import wave
from pathlib import Path

import numpy as np


def parse_match(result, latency):
    apple = result.get("apple_music") or {}
    stamp = result.get("timecode", "0:00")
    offset = 0
    for part in stamp.split(":"):
        offset = 60 * offset + float(part)
    date = str(result.get("release_date") or "")[:4]
    return dict(
        title=result["title"][:200],
        artist=result["artist"][:200],
        album=(result.get("album") or "")[:200],
        position=offset + latency,
        duration=round((apple.get("durationInMillis") or 0) / 1000),
        year=int(date) if date.isdigit() else 0,
        genre=(apple.get("genreNames") or [""])[0][:200],
    )


async def audd(client, token, x, rate):
    started = time.monotonic()
    with io.BytesIO() as data:
        with wave.open(data, "wb") as wav:
            wav.setparams((1, 2, rate, 0, "NONE", ""))
            wav.writeframes(np.clip(x * 32767, -32768, 32767).astype("<i2").tobytes())
        response = await client.post(
            "https://api.audd.io/",
            data={"api_token": token, "return": "apple_music"},
            files={"file": ("sample.wav", data.getvalue(), "audio/wav")},
            timeout=12,
        )
        response.raise_for_status()
        payload = response.json()
    if payload.get("status") != "success":
        raise ValueError("Provider returned an error")
    return (
        parse_match(payload["result"], time.monotonic() - started)
        if payload.get("result")
        else None
    )


class Budget:
    def __init__(self, directory):
        self.path = Path(directory) / "usage.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @property
    def month(self):
        return time.strftime("%Y-%m", time.gmtime())

    def used(self):
        if not self.path.exists():
            return 0
        return json.loads(self.path.read_text()).get(self.month, 0)

    def reserve(self, limit):
        n = self.used()
        if n >= limit:
            return False
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({self.month: n + 1}))
        tmp.replace(self.path)
        return True
