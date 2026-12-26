"""AudD adapter. The provider has no numeric score on the standard endpoint."""

import io
import json
import math
import re
import time
import wave
from pathlib import Path

import numpy as np


def identifiers(data):
    code = str(data.get("isrc") or "").upper().replace("-", "")
    song = str(data.get("id") or "")
    return dict(
        isrc=code if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}[0-9]{7}", code) else "",
        apple_id=song if re.fullmatch("[0-9]{1,20}", song) else "",
    )


def parse_match(result, latency):
    apple = result.get("apple_music") or {}
    if not isinstance(apple, dict):
        apple = {}
    position = None
    try:
        parts = [float(part) for part in result["timecode"].split(":")]
        if all(math.isfinite(part) and part >= 0 for part in parts):
            offset = 0
            for part in parts:
                offset = 60 * offset + part
            if 0 <= offset + latency <= 14400:
                position = offset + latency
    except (KeyError, AttributeError, TypeError, ValueError):
        pass
    date = str(result.get("release_date") or apple.get("releaseDate") or "")[:4]
    ms = apple.get("durationInMillis")
    return dict(
        title=result["title"][:200],
        artist=result["artist"][:200],
        album=(result.get("album") or apple.get("albumName") or "")[:200],
        **identifiers(apple),
        position=position,
        duration=round(ms / 1000) if isinstance(ms, (float, int)) and 0 < ms <= 14400000 else 0,
        year=int(date) if date.isdecimal() and int(date) <= 2200 else 0,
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
