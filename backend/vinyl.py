"""Physical catalogue evidence. Never turn a search hit into an owned Record."""

import asyncio
import os
import re
import time
import unicodedata

import httpx
from fastapi import HTTPException

from . import albums, providers
from .db import AlbumMetadata, RecordingMetadata, Session
from .metadata_cache import canonical, values

discogs_after = 0.0
LIMIT = 6


async def discogs(path, **params):
    global discogs_after
    if discogs_after - time.monotonic() > 2:
        raise ValueError("provider cooling down")
    await asyncio.sleep(max(0, discogs_after - time.monotonic()))
    discogs_after = time.monotonic() + 1.2
    headers = {
        "User-Agent": "GrooveVinyl/1.0 +https://github.com/ToesTea/Groove",
        "Authorization": "Discogs token=" + os.environ["DISCOGS_TOKEN"],
    }
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.get(
            "https://api.discogs.com" + path, params=params, headers=headers
        )
        if (
            response.status_code == 429
            or response.headers.get("X-Discogs-Ratelimit-Remaining") == "0"
        ):
            discogs_after = time.monotonic() + max(60, int(response.headers.get("Retry-After", 60)))
        return response.raise_for_status().json()


def duration(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{1,3}:[0-5]\d", value):
        return 0
    seconds = int(value[:-3]) * 60 + int(value[-2:])
    return seconds if seconds <= 14400 else 0


def discogs_speeds(descriptions):
    # Discogs format guidelines §6: bare LP encodes a 33 1/3 RPM record.
    # An explicit RPM is stronger evidence, including an unsupported speed.
    tags = {
        re.sub(r"\s+", "", unicodedata.normalize("NFKC", value).casefold().replace("\u2044", "/"))
        for value in descriptions
    }
    explicit = {tag for tag in tags if "rpm" in tag}
    if explicit:
        speeds = {"33rpm": 33, "331/3rpm": 33, "33.3rpm": 33, "33.33rpm": 33, "45rpm": 45}
        return {speeds.get(tag, 0) for tag in explicit}
    return {33} if "lp" in tags else {0}


def parse(source, release, track):
    mb = source == "musicbrainz"
    tracks = []
    speeds = set()
    if mb:
        artist = albums.credit(release)
        media = sorted(release["media"], key=lambda m: m["position"])
        formats = [m["format"] for m in media]
        discs = len(media)
        labels = release.get("label-info", [])
        year = albums.year(release.get("date"))
        for medium in media:
            if len(medium["tracks"]) != medium.get("track-count", len(medium["tracks"])):
                return None
            for t in sorted(medium["tracks"], key=lambda t: t["position"]):
                rec = t.get("recording") or {}
                tracks.append(
                    dict(
                        title=t["title"],
                        number=t["number"],
                        mbid=rec.get("id", ""),
                        codes=rec.get("isrcs", []),
                        duration=albums.seconds(t.get("length"))
                        or albums.seconds(rec.get("length")),
                    )
                )
    else:
        artist = " ".join(re.sub(r" \(\d+\)$", "", a["name"]) for a in release["artists"])
        formats = [f["name"] for f in release["formats"]]
        discs = sum(int(f["qty"]) for f in release["formats"])
        labels = release.get("labels", [])
        year = albums.year(release.get("year"))
        for f in release["formats"]:
            speeds.update(discogs_speeds(f.get("descriptions", [])))
        for t in release["tracklist"]:
            if t.get("type_") != "heading":
                tracks.append(
                    dict(
                        title=t["title"], number=t["position"], duration=duration(t.get("duration"))
                    )
                )
    if (
        not albums.compatible(track, artist, release["title"])
        or not tracks
        or not discs
        or not all("vinyl" in f.lower() for f in formats)
        or release.get("status", "Official") not in ("Official", "Accepted")
    ):
        return None
    # Reject missing sides, repeated A/B numbering on multi-disc sets and holes.
    sides = {}
    for t in tracks:
        hit = re.fullmatch(r"([A-Z])\s*(\d{1,2})?", t["number"].strip().upper())
        if not hit or not t["title"].strip() or len(t["title"]) > 512:
            return None
        side = hit[1]
        sides[side] = sides.get(side, 0) + 1
        if int(hit[2] or 1) != sides[side] or side != chr(64 + len(sides)):
            return None
        t["side"] = side
    if len(sides) != 2 * discs:
        return None
    return dict(
        id=str(release["id"]),
        source=source,
        year=year,
        formats=formats,
        discs=discs,
        catalogues=[
            a.get("catalog-number") or a.get("catno")
            for a in labels
            if a.get("catalog-number") or a.get("catno")
        ],
        rpm=next(iter(speeds)) if len(speeds) == 1 else 0,
        mixed_speed=len(speeds) > 1,
        tracks=tracks,
    )


async def search(source, track):
    artist, album = track["artist"], track["album"]
    if source == "musicbrainz":

        def quote(s):
            return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'

        formats = ("Vinyl", '12" Vinyl', '10" Vinyl', '7" Vinyl')
        media = " OR ".join("format:" + quote(name) for name in formats)
        query = f"release:{quote(album)} AND artist:{quote(artist)} AND ({media})"
        data = await providers.musicbrainz("", query=query, limit=50)
        hits = [
            r
            for r in data["releases"]
            if re.fullmatch("[a-f0-9-]{36}", r["id"])
            and albums.compatible(track, albums.credit(r), r["title"])
            and r.get("status", "Official") == "Official"
        ]
    else:
        data = await discogs(
            "/database/search",
            type="release",
            artist=artist,
            release_title=album,
            format="Vinyl",
            per_page=50,
        )
        hits = [r for r in data["results"] if re.fullmatch("[1-9][0-9]{0,11}", str(r["id"]))]
    # Year prioritizes lookups. A digital release date cannot rule out a repress.
    hits.sort(key=lambda r: albums.year(r.get("date") or r.get("year")) != track.get("year"))
    return list(dict.fromkeys(str(r["id"]) for r in hits))[:LIMIT]


ERRORS = (
    HTTPException,
    httpx.HTTPError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    IndexError,
    OverflowError,
)


async def fetch(source, track, old):
    releases = {r["id"]: r for r in old.get("releases", [])}
    failed = False
    try:
        albums.trace("vinyl_search", provider=source)
        ids = await search(source, track)
        if not ids:
            failed = True
        for rid in ids:
            try:
                albums.trace("vinyl_detail", provider=source, release=rid)
                if source == "musicbrainz":
                    data = await providers.musicbrainz(
                        "/" + rid, inc="recordings+artist-credits+labels+isrcs"
                    )
                else:
                    data = await discogs("/releases/" + rid)
                candidate = parse(source, data, track)
                if candidate and candidate["id"] == rid:
                    previous = releases.get(rid)
                    if previous:
                        if layout(previous) != layout(candidate):
                            failed = True
                            continue
                        for field in ("rpm", "catalogues", "year"):
                            if previous[field]:
                                candidate[field] = previous[field]
                        for a, b in zip(previous["tracks"], candidate["tracks"]):
                            b.update({k: v for k, v in a.items() if v})
                    releases[rid] = candidate
                else:
                    failed = True
            except ERRORS as exc:
                failed = True
                albums.trace("vinyl_error", provider=source, error=type(exc).__name__)
                if isinstance(exc, (HTTPException, httpx.HTTPError)):
                    break
    except ERRORS as exc:
        failed = True
        albums.trace("vinyl_error", provider=source, error=type(exc).__name__)
    attempts = min(8, old.get("attempts", 0) + 1)
    incomplete = (
        failed
        or (source == "discogs" and any(not r["rpm"] for r in releases.values()))
        or not releases
        or any(not t["duration"] for r in releases.values() for t in r["tracks"])
    )
    delay = min(3600, 60 * 2 ** (attempts - 1)) if incomplete else 86400
    albums.trace("vinyl_candidates", provider=source, count=len(releases), retry=delay)
    return dict(
        releases=list(releases.values()),
        attempts=attempts if incomplete else 0,
        retry=time.time() + delay,
    )


def layout(r):
    return [(t["side"], canonical(t["title"])) for t in r["tracks"]]


def resolve(track, album, ids, releases):
    reference = albums.match(album, track["title"], ids)
    if album.get("tracks") and not reference:
        return {}
    code = ids.get("isrc") or (reference or {}).get("isrc")
    found = []
    digital_titles = {canonical(t["title"]) for t in album.get("tracks", [])}
    for r in releases:
        # Ignore unrelated same-name releases. Allow reordering and bonus tracks.
        titles = {name for _, name in layout(r)}
        if 2 * len(titles & digital_titles) < min(len(titles), len(digital_titles)):
            continue
        hits = [
            t
            for t in r["tracks"]
            if canonical(t["title"]) == canonical(track["title"])
            and not (code and t.get("codes") and code not in t["codes"])
        ]
        if len(hits) != 1:
            continue
        t = hits[0]
        if reference and reference.get("mbid") and t.get("mbid") and reference["mbid"] != t["mbid"]:
            continue
        side = [v for v in r["tracks"] if v["side"] == t["side"]]
        found.append((r, side, side.index(t)))
    if not found:
        return {}
    conflicts = []

    def unique(name, items):
        choices = set(items) - {0, None, ""}
        if len(choices) > 1:
            conflicts.append(name)
        return next(iter(choices)) if len(choices) == 1 else None

    rpm = unique("rpm", [r["rpm"] for r, _, _ in found])
    if any(r.get("mixed_speed") for r, _, _ in found):
        rpm = None
        if "rpm" not in conflicts:
            conflicts.append("rpm")
    discs = unique("discs", [r["discs"] for r, _, _ in found])
    side = unique("side", [s[i]["side"] for _, s, i in found])
    result = dict(
        rpm=rpm or 0,
        side=side or "",
        discs=discs,
        conflicts=conflicts,
        discogs_ids=[r["id"] for r, _, _ in found if r["source"] == "discogs"],
    )
    sequence = unique("layout", [(i, tuple(canonical(t["title"]) for t in s)) for _, s, i in found])
    # When editions differ, a reference layout can be chosen only from actual
    # physical catalogue releases sharing the complete digital album order and
    # known album year. This is NOT a claim about the record on the turntable.
    if not (side and sequence) and reference and (album.get("year") or track.get("year")):
        year = track.get("year") or album["year"]
        ordered = [canonical(t["title"]) for t in album["tracks"]]
        candidates = [
            (r, s, i)
            for r, s, i in found
            if r["year"] == year and [name for _, name in layout(r)] == ordered
        ]
        if candidates and len({tuple(layout(r)) for r, _, _ in candidates}) == 1:
            found = candidates
            _, s, i = found[0]
            side = s[i]["side"]
            sequence = (i, tuple(canonical(t["title"]) for t in s))
            result.update(side=side, layout_reference=True)
    if not (side and sequence):
        # A conflicting side layout is no reason to discard a known recording length.
        result["duration"] = (
            track["duration"]
            or (reference or {}).get("duration")
            or unique("duration", [s[i]["duration"] for _, s, i in found])
            or 0
        )
    if side and sequence:
        _, tracks, i = found[0]
        lengths = []
        for j, t in enumerate(tracks):
            times = [s[j]["duration"] for _, s, _ in found if s[j]["duration"]]
            digital = albums.match(album, t["title"], {})
            if (
                not times
                and digital
                and not any(
                    v.get("codes")
                    and digital.get("isrc")
                    and digital["isrc"] not in v["codes"]
                    or v.get("mbid")
                    and digital.get("mbid")
                    and digital["mbid"] != v["mbid"]
                    for _, s, _ in found
                    for v in [s[j]]
                )
            ):
                times = [digital["duration"]]
            lengths.append(unique("duration_" + str(j + 1), times) or 0)
        lengths[i] = track["duration"] or lengths[i]
        result.update(
            index=i + 1,
            count=len(tracks),
            next=tracks[i + 1]["title"] if i + 1 < len(tracks) else "",
            track_position=tracks[i]["number"],
            side_duration=sum(lengths) if all(lengths) else None,
            duration=lengths[i],
            tail=sum(lengths[i + 1 :]) if all(lengths[i + 1 :]) else None,
        )

    return result


class Vinyl:
    def __init__(self):
        self.transient = {}
        self.result = {}
        self.expires = 0
        self.key = None

    def prune(self, now):
        if self.expires and self.expires <= now:
            self.result = {}
            self.expires = 0
        self.transient = {k: v for k, v in self.transient.items() if v["expires"] > now}

    def refresh(self, player, db, now):
        key = player.metadata_key
        p = player.current
        self.prune(now)
        previous_key = self.key
        before = self.result
        self.result = {}
        self.key = key
        self.expires = 0
        if (
            key
            and key[2]
            and p
            and not player.record
            and p.confidence != "predicted"
            and player.config.public
        ):
            identity = (key[0], key[2])
            row = db.get(AlbumMetadata, identity)
            album = row.fields if row else {}
            cached = self.transient.get(identity, {})
            releases = album.get("vinyl_mb", {}).get("releases", []) + cached.get("releases", [])
            if key != previous_key:
                albums.trace("vinyl_cache", hit=bool(releases), candidates=len(releases))
            if releases:
                recording = db.get(RecordingMetadata, key)
                try:
                    reference, reference_expiry = player.spotify.reference_album(p.track, now)
                    if reference:
                        album = albums.merge(album, reference)
                    self.result = resolve(
                        p.track, album, values(recording) if recording else {}, releases
                    )
                    if self.result.get("discogs_ids"):
                        self.expires = cached["expires"]
                    if reference_expiry:
                        self.expires = min(self.expires or reference_expiry, reference_expiry)
                except ERRORS as exc:
                    albums.trace("vinyl_invalid", error=type(exc).__name__)
        if before != self.result or key != previous_key:
            albums.trace(
                "vinyl_match",
                confidence="estimated"
                if self.result.get("side") or self.result.get("rpm")
                else "unknown",
                conflicts=self.result.get("conflicts", []),
                missing=[
                    k for k in ("side", "rpm", "index", "side_duration") if not self.result.get(k)
                ],
            )
        if before != self.result:
            player.revision += 1
            return True
        return False

    async def lookup(self, source, identity, track, old):
        if time.time() < old.get("retry", 0):
            return False
        started = time.time()
        new = await fetch(source, track, old)
        if source == "discogs":
            # Never renew a stale release's lifetime on an incomplete refresh.
            expiry = old.get("expires", started + 5 * 3600)
            self.transient[identity] = dict(new, expires=expiry, retry=min(new["retry"], expiry))
        else:
            with Session.begin() as db:
                row = db.get(AlbumMetadata, identity)
                if not row or row.fields.get("vinyl_mb", {}) != old:
                    return False
                row.fields = {**row.fields, "vinyl_mb": new}
        return True

    def overlay(self, data, key, now, pos, timed):
        result = self.result
        if key != self.key or not result or (self.expires and now >= self.expires):
            return
        original_duration = data["duration"]
        data.update({k: v for k, v in result.items() if k not in ("tail", "duration")})
        if (
            not data["duration"]
            and result.get("duration")
            and (not timed or result["duration"] >= pos)
        ):
            data["duration"] = result["duration"]
        if (
            timed
            and result.get("tail") is not None
            and data["duration"]
            and pos <= data["duration"]
        ):
            data["flip"] = data["duration"] - pos + result["tail"]
        if result.get("discogs_ids"):
            data["discogs_expires"] = self.expires
            data["discogs_duration"] = bool(not original_duration and data["duration"])
        if data["side"] or data["rpm"]:
            data["vinyl_confidence"] = "estimated"
        data["order_source"] = (
            "vinyl" if result.get("index") else "digital" if data.get("index") else "unknown"
        )
