"""Fingerprint an in-memory sample locally. No fallbacks to audio-upload APIs."""

import asyncio
import io
import re
import time
import wave

import numpy as np

from .recognize import identifiers


class Throttled(Exception):
    """The provider requested a pause before another fingerprint."""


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
    position = None
    try:
        offset = float(matches[0]["offset"])
        if 0 <= offset and 0 <= offset + elapsed <= 14400:
            position = offset + elapsed
    except (KeyError, TypeError, ValueError):
        pass
    return dict(
        title=track["title"][:200],
        artist=track["subtitle"][:200],
        album=(tags.get("Album") or "")[:200],
        art=cover,
        year=int(year) if year.isdigit() and int(year) <= 2200 else 0,
        genre=((track.get("genres") or {}).get("primary") or "")[:200],
        position=position,
        **identifiers({"isrc": track.get("isrc"), "id": track.get("adamid")}),
        duration=0,
    )


async def fingerprint(x, rate):
    from aiohttp_retry import ExponentialRetry
    from shazamio import Shazam
    from shazamio.client import HTTPClient
    from shazamio.exceptions import RateLimited

    start = time.monotonic()
    # Suppress table vibration when low frequencies dominate the microphone.
    # This affects fingerprinting alone. The meter uses the original levels.
    spectrum = np.fft.rfft(x)
    low = round(155 * len(x) / rate)
    if np.sum(abs(spectrum[:low]) ** 2) > 0.7 * np.sum(abs(spectrum) ** 2):
        spectrum[:low] *= 0.08
        x = np.fft.irfft(spectrum, n=len(x))
        x = x * (0.95 / max(float(abs(x).max()), 0.001))
    with io.BytesIO() as data:
        with wave.open(data, "wb") as wav:
            wav.setparams((1, 2, rate, 0, "NONE", ""))
            wav.writeframes(np.clip(x * 32767, -32768, 32767).astype("<i2").tobytes())
        # The listener owns retries and accounts for each attempt in its budget.
        # Disable the SDK's internal retries, including retries on 429.
        async with (
            HTTPClient(retry_options=ExponentialRetry(attempts=1)) as http,
            Shazam(http_client=http) as recognizer,
            asyncio.timeout(25),
        ):
            try:
                # ShazamIO decodes locally and submits the signature only.
                result = await recognizer.recognize(data.getvalue())
            except RateLimited as exc:
                raise Throttled from exc
    if not isinstance(result, dict) or "matches" not in result:
        raise ValueError("Unexpected recognition response")
    return parse_shazam(result, len(x) / rate + time.monotonic() - start)
