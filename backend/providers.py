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


async def musicbrainz(path, **params):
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
                    "https://musicbrainz.org/ws/2/release" + path,
                    params={**params, "fmt": "json"},
                    headers={"User-Agent": "GrooveVinyl/1.0 (" + contact + ")"},
                )
                return r.raise_for_status().json()
        except (ValueError, httpx.HTTPError):
            raise HTTPException(502, "MusicBrainz unavailable or returned an error")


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
    size = 12
    for i, m in enumerate(r.get("media", [])):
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
                    side=side[1] if side else chr(65 + i * 2),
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
