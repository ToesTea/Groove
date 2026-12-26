"""Digital catalogues. Never infer a physical pressing from catalogue order."""

import json
import logging
import os
import re
import time

import httpx
from fastapi import HTTPException
from sqlalchemy import select

from . import providers
from .db import AlbumMetadata
from .metadata_cache import canonical

log = logging.getLogger("uvicorn.error")
ALBUM_FIELDS = ("artist", "album", "year", "genre", "art")
itunes_after = 0.0


def trace(reason, **fields):
    if os.getenv("GROOVE_METADATA_DEBUG") == "1":
        log.info(json.dumps(dict(event="metadata", reason=reason, **fields)))


def match(album, title, ids):
    tracks = album.get("tracks", [])
    hits = [t for t in tracks if canonical(t["title"]) == canonical(title)]
    for key in ("isrc", "apple_id"):
        if ids.get(key):
            exact = [t for t in tracks if t.get(key) == ids[key]]
            if exact:
                return exact[0] if len(exact) == 1 else None
            hits = [t for t in hits if not t.get(key)]
    return hits[0] if len(hits) == 1 else None


def read(db, key, title, ids):
    artist, _, name = key
    if name:
        row = db.get(AlbumMetadata, (artist, name))
        return row.fields if row else {}
    hits = [
        r.fields
        for r in db.scalars(select(AlbumMetadata).where(AlbumMetadata.artist == artist))
        if match(r.fields, title, ids)
    ]
    return hits[0] if len(hits) == 1 else {}


def merge(old, new):
    # Combine only compatible sequences. Do not mix editions by position alone.
    result = dict(old)
    tracks = new.get("tracks", [])
    existing = old.get("tracks", [])
    if existing and tracks:
        if len(existing) != len(tracks) or any(
            canonical(a["title"]) != canonical(b["title"])
            or any(a.get(k) and b.get(k) and a[k] != b[k] for k in ("mbid", "apple_id", "isrc"))
            for a, b in zip(existing, tracks)
        ):
            trace("conflicting_sequence")
            return result
    for k, v in new.items():
        if v and k != "tracks" and not result.get(k):
            result[k] = v
    if not existing:
        if tracks:
            result["tracks"] = tracks
    elif tracks:
        result["tracks"] = [
            {**b, **{k: v for k, v in a.items() if v}} for a, b in zip(existing, tracks)
        ]
    return result


def store(db, key, fields):
    identity = (key[0], key[2])
    row = db.get(AlbumMetadata, identity)
    if row is None:
        row = AlbumMetadata(
            artist=identity[0], album=identity[1], fields={}, attempts=0, retry_at=0
        )
        db.add(row)
    row.fields = merge(row.fields, fields)
    return row


def fill_recording(row, title, values):
    """Fill catalogue gaps only from a matched digital recording, never a pressing."""
    item = match(row.fields, title, values)
    if not item:
        return
    additions = {
        k: values[k] for k in ("duration", "isrc", "apple_id") if values.get(k) and not item.get(k)
    }
    if additions:
        tracks = [{**t, **additions} if t is item else t for t in row.fields["tracks"]]
        row.fields = {**row.fields, "tracks": tracks}


def apply(track, album, ids, position):
    item = match(album, track["title"], ids)
    if not item and (
        album.get("tracks")
        or re.search(r"\b(live|acoustic|remix|demo|instrumental)\b", canonical(track["title"]))
    ):
        return {}
    for k in ALBUM_FIELDS:
        if not track.get(k) and album.get(k):
            track[k] = album[k]
    if not item:
        return {}
    if not track["duration"] and item["duration"] >= position:
        track["duration"] = item["duration"]
    n = item["position"]
    tracks = album["tracks"]
    return dict(index=n, count=len(tracks), next=tracks[n]["title"] if n < len(tracks) else "")


def complete(album):
    return bool(album.get("tracks")) and all(t["duration"] for t in album["tracks"])


def seconds(ms):
    return round(ms / 1000) if isinstance(ms, (float, int)) and 0 < ms <= 14400000 else 0


def year(value):
    prefix = str(value)[:4]
    return int(prefix) if prefix.isdecimal() and 0 < int(prefix) <= 2200 else 0


def credit(r):
    return "".join(a.get("name", "") + a.get("joinphrase", "") for a in r["artist-credit"])


def compatible(track, artist, album):
    return (
        canonical(artist) == canonical(track["artist"])
        and album.strip()
        and (not track["album"] or canonical(album) == canonical(track["album"]))
    )


async def brainz(track, ids):
    def quoted(value):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

    query = f"release:{quoted(track['album'])} AND artist:{quoted(track['artist'])}"
    data = await providers.musicbrainz("", query=query, limit=12)
    candidates = [
        r
        for r in data["releases"]
        if compatible(track, credit(r), r["title"])
        and r.get("status", "Official") == "Official"
        and re.fullmatch(r"[a-f0-9-]{36}", r["id"])
    ]
    groups = {r.get("release-group", {}).get("id", r["id"]) for r in candidates}
    if len(groups) != 1:
        trace("ambiguous_release" if groups else "release_not_found", provider="brainz")
        return {}
    # Use one official reference sequence, preferring digital over physical media.
    release = min(
        candidates,
        key=lambda r: (
            not any(m.get("format") == "Digital Media" for m in r.get("media", [])),
            r["id"],
        ),
    )
    mbid = release["id"]
    r = await providers.musicbrainz("/" + mbid, inc="recordings+artist-credits+genres+isrcs")
    if r["id"] != mbid or not compatible(track, credit(r), r["title"]):
        return {}
    tracks = []
    for medium in sorted(r["media"], key=lambda m: m.get("position", 1)):
        if len(medium["tracks"]) != medium.get("track-count", len(medium["tracks"])):
            return {}
        for t in sorted(medium["tracks"], key=lambda t: t.get("position", 1)):
            rec = t.get("recording") or {}
            codes = rec.get("isrcs") or []
            tracks.append(
                dict(
                    title=t["title"],
                    position=len(tracks) + 1,
                    mbid=rec.get("id", ""),
                    isrc=codes[0] if len(codes) == 1 else "",
                    duration=seconds(t.get("length")) or seconds(rec.get("length")),
                )
            )
    return dict(
        artist=credit(r),
        album=r["title"],
        mbid=mbid,
        tracks=tracks,
        release_group=release.get("release-group", {}).get("id", ""),
        year=year(r.get("date")),
        genre=(r.get("genres") or [{}])[0].get("name", "")[:256],
        art=f"https://coverartarchive.org/release/{mbid}/front-500"
        if (r.get("cover-art-archive") or {}).get("front")
        else "",
    )


async def itunes(track, ids):
    # Factual library mappings only. No artwork, store assets, preview URLs or audio.
    global itunes_after
    if time.monotonic() < itunes_after:
        trace("cooldown", provider="itunes")
        return {}
    itunes_after = time.monotonic() + 7
    async with httpx.AsyncClient(timeout=8) as client:

        async def fetch(path, **params):
            res = await client.get("https://itunes.apple.com/" + path, params=params)
            return res.raise_for_status().json()["results"]

        if ids.get("apple_id"):
            rows = await fetch("lookup", id=ids["apple_id"])
        else:
            rows = await fetch(
                "search",
                term=track["artist"] + " " + (track["album"] or track["title"]),
                entity="album" if track["album"] else "song",
                limit=20,
            )
        choices = {
            a["collectionId"]
            for a in rows
            if compatible(track, a["artistName"], a["collectionName"])
            and (track["album"] or canonical(a["trackName"]) == canonical(track["title"]))
        }
        if len(choices) != 1:
            trace("ambiguous_release" if choices else "release_not_found", provider="itunes")
            return {}
        cid = choices.pop()
        rows = await fetch("lookup", id=cid, entity="song", limit=200)
        a = rows[0]
        if a["collectionId"] != cid or not compatible(track, a["artistName"], a["collectionName"]):
            return {}
        songs = [t for t in rows if t.get("kind") == "song" and t["collectionId"] == cid]
        songs.sort(key=lambda t: (t.get("discNumber", 1), t["trackNumber"]))
        if len(songs) != a["trackCount"] or len(
            {(t.get("discNumber", 1), t["trackNumber"]) for t in songs}
        ) != len(songs):
            return {}
        tracks = [
            dict(
                title=t["trackName"],
                apple_id=str(t["trackId"]),
                position=i,
                duration=seconds(t.get("trackTimeMillis")),
            )
            for i, t in enumerate(songs, 1)
        ]
        return dict(
            artist=a["artistName"],
            album=a["collectionName"],
            itunes_id=str(cid),
            tracks=tracks,
            year=year(a.get("releaseDate")),
            genre=(a.get("primaryGenreName") or "")[:256],
        )


async def lookup(track, ids, cached):
    album = cached
    sources = []
    if track["album"] and os.getenv("MUSICBRAINZ_CONTACT"):
        sources.append(brainz)
    if os.getenv("GROOVE_ITUNES", "1") == "1":
        sources.append(itunes)
    for source in sources:
        trace("attempt", provider=source.__name__, track=track["title"], album=track["album"])
        name = source.__name__
        try:
            candidate = await source(track, ids)
            if not candidate:
                trace("no_usable_album", provider=name)
                continue
            if not match(candidate, track["title"], ids):
                trace("no_unique_track_or_release", provider=name)
                continue
            if len(candidate["album"]) > 256 or any(
                not t["title"].strip() or len(t["title"]) > 256 for t in candidate["tracks"]
            ):
                raise ValueError()
            album = merge(album, candidate)
            trace(
                "matched",
                provider=name,
                album=album["album"],
                tracks=len(album["tracks"]),
                missing_lengths=sum(not t["duration"] for t in album["tracks"]),
            )
            if complete(album) and album.get("genre") and album.get("year"):
                break
        except (
            HTTPException,
            httpx.HTTPError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            IndexError,
        ) as exc:
            trace(
                "provider_error",
                provider=name,
                error=type(exc).__name__,
                status=getattr(getattr(exc, "response", exc), "status_code", None),
            )
    return album
