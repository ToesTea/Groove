"""Fingerprint an in-memory sample locally. No fallbacks to audio-upload APIs."""

import asyncio
import io
import re
import time
import wave

import numpy as np


def parse_shazam(data, elapsed):
    track = data.get("track")
    matches = data.get("matches")
    if not track or not matches:
        return None
    tags = {
        item.get("title", ""): item.get("text", "")
        for section in track.get("sections", [])
        for item in section.get("metadata", [])
    }
    year = str(tags.get("Released", ""))[:4]
    cover = (track.get("images") or {}).get("coverart") or ""
    if not re.fullmatch(r"https://[a-z0-9-]+\.mzstatic\.com/image/[A-Za-z0-9_./%~-]{1,420}", cover):
        cover = ""
    return dict(
        title=track["title"][:200],
        artist=track["subtitle"][:200],
        album=(tags.get("Album") or "")[:200],
        art=cover,
        year=int(year) if year.isdigit() and int(year) <= 2200 else 0,
        genre=((track.get("genres") or {}).get("primary") or "")[:200],
        position=max(0, min(14400, float(matches[0].get("offset") or 0) + elapsed)),
        duration=0,
    )


async def fingerprint(x, rate):
    from shazamio import Shazam

    start = time.monotonic()
    with io.BytesIO() as data:
        with wave.open(data, "wb") as wav:
            wav.setparams((1, 2, rate, 0, "NONE", ""))
            wav.writeframes(np.clip(x * 32767, -32768, 32767).astype("<i2").tobytes())
        async with Shazam() as recognizer, asyncio.timeout(15):
            # recognize(bytes) uses shazamio-core on the Pi, then submits its signature.
            result = await recognizer.recognize(data.getvalue())
    return parse_shazam(result, len(x) / rate + time.monotonic() - start)
