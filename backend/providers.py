"""Metadata-only adapters. No preview links or audio leave this module."""

import asyncio
import hashlib
import logging
import os
import re
import time

import httpx
from fastapi import HTTPException
from sqlalchemy import select

from .db import Play, Session

log = logging.getLogger("groove")
mb_lock = asyncio.Lock()
mb_last = 0.0


async def musicbrainz(path, resource="release", **params):
    global mb_last
    contact = os.getenv("MUSICBRAINZ_CONTACT", "")
    if not contact:
        raise HTTPException(503, "Set MUSICBRAINZ_CONTACT on the server first")
    async with mb_lock:
        await asyncio.sleep(max(0, 1.1 - time.monotonic() + mb_last))
        mb_last = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                r = await client.get(
                    "https://musicbrainz.org/ws/2/" + resource + path,
                    params={**params, "fmt": "json"},
                    headers={"User-Agent": "GrooveVinyl/1.0 (" + contact + ")"},
                )
                data = r.raise_for_status().json()
                # MusicBrainz can return an error object instead of usable metadata,
                # even when the response is successfully decoded.
                if not isinstance(data, dict) or "error" in data:
                    raise ValueError("MusicBrainz error response")
                return data
        except (ValueError, httpx.HTTPError) as exc:
            if os.getenv("GROOVE_METADATA_DEBUG") == "1":
                logging.getLogger("uvicorn.error").info(
                    "metadata musicbrainz resource=%s error=%s status=%s",
                    resource,
                    type(exc).__name__,
                    getattr(getattr(exc, "response", None), "status_code", None),
                )
            raise HTTPException(502, "MusicBrainz unavailable or returned an error")


def recording_fields(data, key):
    """Only use consistent metadata on exact title, artist and album matches."""
    from .metadata_cache import canonical

    matches = []
    for recording in data.get("recordings", []):
        artist = "".join(
            a.get("name", "") + a.get("joinphrase", "") for a in recording.get("artist-credit", [])
        )
        releases = [r for r in recording.get("releases", []) if canonical(r["title"]) == key[2]]
        if canonical(recording["title"]) == key[1] and canonical(artist) == key[0] and releases:
            matches.append((recording, releases))
    if not matches:
        return {}
    fields = {}
    lengths = {round(r["length"] / 1000) for r, _ in matches if r.get("length")}
    if len(lengths) == 1 and 0 < (length := lengths.pop()) <= 14400:
        fields["duration"] = length
    # A genre may be reused only when the matching recordings agree on it.
    genres = {
        r.get("genres", [{}])[0].get("name", "") if r.get("genres") else "" for r, _ in matches
    }
    if len(genres) == 1 and 0 < len(genre := genres.pop()) <= 256:
        fields["genre"] = genre
    # Album-level fallbacks, not pressing identification: require agreement on
    # dates and explicit evidence of artwork on a single matching release.
    releases = [release for _, group in matches for release in group]
    years = {str(r.get("date") or "")[:4] for r in releases}
    if len(years) == 1 and (year := years.pop()).isdigit() and 0 < int(year) <= 2200:
        fields["year"] = int(year)
    ids = {r.get("id", "") for r in releases}
    if len(ids) == 1 and all(r.get("cover-art-archive", {}).get("front") is True for r in releases):
        mbid = ids.pop()
        if re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", mbid):
            fields["art"] = f"https://coverartarchive.org/release/{mbid}/front-500"
    return fields


async def recording_metadata(track, key):
    terms = []
    for name, field in (("recording", "title"), ("artist", "artist"), ("release", "album")):
        value = track[field].replace("\\", "\\\\").replace('"', '\\"')
        terms.append(f'{name}:"{value}"')
    data = await musicbrainz("", resource="recording", query=" AND ".join(terms), limit=6)
    return recording_fields(data, key)


async def search(q):
    query = "barcode:" + q if q.isdigit() else q + " AND format:Vinyl"
    data = await musicbrainz("", query=query, limit=20)
    return [
        dict(
            id=r["id"],
            title=r["title"],
            artist="".join(
                a.get("name", "") + a.get("joinphrase", "") for a in r.get("artist-credit", [])
            ),
            date=r.get("date", ""),
            country=r.get("country", ""),
            catalog=", ".join(x.get("catalog-number") or "" for x in r.get("label-info", [])),
            format=", ".join(m.get("format", "") or "" for m in r.get("media", [])),
        )
        for r in data["releases"]
    ]


async def release(mbid):
    r = await musicbrainz("/" + mbid, inc="recordings+artist-credits+labels+genres")
    tracks = []
    uncertain = False
    size = 0
    for m in r.get("media", []):
        fmt = m.get("format") or ""
        if found := re.match(r"^(7|10|12)", fmt):
            size = int(found[1])
        for t in m.get("tracks", []):
            side = re.match(r"^([A-Z]+)\s*\d*$", str(t.get("number", "")).upper())
            if not side:
                uncertain = True
            tracks.append(
                dict(
                    title=t["title"],
                    duration=round((t.get("length") or 0) / 1000),
                    side=side[1] if side else "",
                )
            )
    label = (r.get("label-info") or [{}])[0]
    date = r.get("date") or ""
    if not tracks:
        raise HTTPException(422, "This release has no tracklist.")
    return dict(
        album=r["title"],
        artist="".join(a.get("name", "") + a.get("joinphrase", "") for a in r["artist-credit"]),
        year=int(date[:4]) if date[:4].isdigit() else 0,
        date=date,
        mbid=mbid,
        tracks=tracks,
        country=r.get("country", ""),
        label=(label.get("label") or {}).get("name", ""),
        catalog=label.get("catalog-number") or "",
        genre=(r.get("genres") or [{}])[0].get("name", ""),
        art=f"https://coverartarchive.org/release/{mbid}/front-500"
        if r.get("cover-art-archive", {}).get("front")
        else "",
        size=size,
        rpm=0,  # Require explicit sleeve confirmation instead of the form default.
        uncertain=uncertain,
    )


def lastfm_ready():
    return all(os.getenv(k) for k in ["LASTFM_KEY", "LASTFM_SECRET", "LASTFM_SESSION"])


async def scrobble():
    with Session() as db:
        plays = db.scalars(
            select(Play)
            .where(
                Play.sent.is_(False),
                Play.hidden.is_(False),
                Play.confidence != "predicted",
                Play.started > time.time() - 86400,
            )
            .order_by(Play.started)
        ).all()
        for p in plays:
            t = p.track
            if t["duration"] <= 30 or p.seconds < min(t["duration"] / 2, 240):
                continue
            params = dict(
                method="track.scrobble",
                api_key=os.environ["LASTFM_KEY"],
                sk=os.environ["LASTFM_SESSION"],
                artist=t["artist"],
                track=t["title"],
                album=t["album"],
                timestamp=str(int(p.started)),
            )
            payload = "".join(k + params[k] for k in sorted(params)) + os.environ["LASTFM_SECRET"]
            params["api_sig"] = hashlib.md5(payload.encode(), usedforsecurity=False).hexdigest()
            params["format"] = "json"
            async with httpx.AsyncClient(timeout=8) as client:
                res = await client.post("https://ws.audioscrobbler.com/2.0/", data=params)
                if not int(res.raise_for_status().json()["scrobbles"]["@attr"]["accepted"]):
                    return
            p.sent = True
            db.commit()
