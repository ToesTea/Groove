"""Optional Spotify catalogue lookup. Factual metadata and verified IDs only."""

import logging
import os
import re
import unicodedata
from collections import OrderedDict

import httpx

ID = re.compile(r"[A-Za-z0-9]{22}\Z")
CLIENT_ID = re.compile(r"[A-Za-z0-9]{32}\Z")
log = logging.getLogger("groove.spotify")


def client_id():
    value = os.getenv("SPOTIFY_CLIENT_ID", "").strip()
    return value if CLIENT_ID.fullmatch(value) and os.getenv("SPOTIFY_CLIENT_SECRET") else ""


def norm(value):
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def valid_id(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def match(items, artist, title, album):
    """Strict title, artist and (when known) album agreement; never pick a tie."""
    found = {"track": set(), "artist": set(), "album": set()}
    for item in items:
        if not isinstance(item, dict) or norm(item.get("name")) != norm(title):
            continue
        artists = item.get("artists") or []
        exact = [a for a in artists if isinstance(a, dict) and norm(a.get("name")) == norm(artist)]
        if not exact:
            continue
        release = item.get("album") or {}
        if not isinstance(release, dict) or (album and norm(release.get("name")) != norm(album)):
            continue
        if valid_id(item.get("id")):
            found["track"].add(item["id"])
        for a in exact:
            if valid_id(a.get("id")):
                found["artist"].add(a["id"])
        if album and valid_id(release.get("id")):
            found["album"].add(release["id"])
    return {name: next(iter(ids)) for name, ids in found.items() if len(ids) == 1}


def match_album(items, artist, album, year=0, artist_id=None):
    """Resolve exact album/artist independently of the current recording.

    Among editions of the same named album by the same verified artist,
    prefer the known release year and full album, then Spotify result order.
    Never choose between different artists with identical display names.
    """
    candidates = []
    for item in items:
        if (
            not isinstance(item, dict)
            or norm(item.get("name")) != norm(album)
            or not valid_id(item.get("id"))
        ):
            continue
        for a in item.get("artists") or []:
            if (
                not isinstance(a, dict)
                or norm(a.get("name")) != norm(artist)
                or not valid_id(a.get("id"))
            ):
                continue
            if artist_id and a["id"] != artist_id:
                continue
            candidates.append((item, a["id"]))
    if not candidates or len({aid for _, aid in candidates}) != 1:
        return {}

    def rank(candidate):
        item, _ = candidate
        return (
            bool(year and str(item.get("release_date", ""))[:4] == str(year)),
            item.get("album_type") == "album",
        )

    item, aid = max(candidates, key=rank)
    return {"album": item["id"], "artist": aid}


class SpotifyCatalog:
    def __init__(self):
        self.cache = OrderedDict()
        self.album_cache = OrderedDict()
        self.tracks_cache = OrderedDict()
        self.token = ""
        self.token_until = 0
        self.retry_after = 0

    @staticmethod
    def key(artist, title, album):
        return norm(artist), norm(title), norm(album)

    def cached(self, artist, title, album, now):
        item = self.cache.get(self.key(artist, title, album))
        return item[1] if item and item[0] > now else {}

    @staticmethod
    def album_key(artist, album, year):
        return norm(artist), norm(album), year or 0

    def cached_album(self, artist, album, year, now):
        item = self.album_cache.get(self.album_key(artist, album, year))
        return item[1] if item and item[0] > now else {}

    def links(self, data, now):
        artist, title, album = (data.get(k, "") for k in ("artist", "title", "album"))
        links = dict(self.cached(artist, title, album, now))
        resolved = self.cached_album(artist, album, data.get("year"), now)
        if resolved.get("album") and (
            not links.get("artist") or resolved.get("artist") == links["artist"]
        ):
            links["album"] = resolved["album"]
            if resolved.get("artist"):
                links.setdefault("artist", resolved["artist"])
        return links

    def album_tracks(self, data, now):
        links = self.links(data, now)
        item = self.tracks_cache.get(links.get("album"))
        return item[1] if client_id() and item and item[0] > now else []

    def track_match(self, data, title, now):
        links = self.links(data, now)
        hits = [
            t
            for t in self.album_tracks(data, now)
            if norm(t["title"]) == norm(title)
            and any(
                norm(a["name"]) == norm(data.get("artist"))
                and (not links.get("artist") or a["id"] == links["artist"])
                for a in t["artists"]
            )
        ]
        return hits[0] if len(hits) == 1 else None

    def reference_album(self, data, now):
        """Transient digital evidence for matching physical catalogue releases."""
        if not self.track_match(data, data.get("title"), now):
            return {}, 0
        album_id = self.links(data, now)["album"]
        expiry, tracks = self.tracks_cache[album_id]
        return {
            "tracks": [{k: t[k] for k in ("title", "position", "duration")} for t in tracks]
        }, expiry

    def apply_metadata(self, data, now):
        """Use a verified digital album as a fallback, never as physical side evidence."""
        if not client_id() or data.get("record_id") or data.get("estimated"):
            return
        track = self.track_match(data, data.get("title"), now)
        if not track:
            return
        if not data.get("duration") and (
            not data.get("position_known") or track["duration"] >= data.get("position", 0)
        ):
            data["duration"] = track["duration"]
        if not data.get("index"):
            tracks = self.album_tracks(data, now)
            n = track["position"]
            data.update(
                index=n,
                count=len(tracks),
                order_source="digital",
                next=tracks[n]["title"] if n < len(tracks) else "",
            )

    def overlay(self, data, now):
        cid = client_id()
        if not cid:
            return
        data["spotify_client_id"] = cid  # public OAuth app identifier, never the secret/token
        links = self.links(data, now)
        artist, _, album = (data.get(k, "") for k in ("artist", "title", "album"))
        track = self.track_match(data, data.get("title"), now)
        if track:
            links.setdefault("track", track["id"])
        if data.get("next"):
            next_track = self.cached(artist, data["next"], album, now).get("track")
            if not next_track:
                next_item = self.track_match(data, data["next"], now)
                next_track = next_item["id"] if next_item else None
            if next_track:
                links["next"] = next_track
        if links:
            data["spotify"] = links

    async def access(self, http, now):
        if self.token and now < self.token_until:
            return self.token
        response = await http.post(
            "https://accounts.spotify.com/api/token",
            auth=(client_id(), os.environ["SPOTIFY_CLIENT_SECRET"]),
            data={"grant_type": "client_credentials"},
        )
        self.check(response, now)
        body = response.json()
        self.token = body["access_token"]
        self.token_until = now + min(3600, float(body["expires_in"])) - 30
        return self.token

    def check(self, response, now):
        if response.status_code == 429:
            try:
                wait = int(response.headers.get("Retry-After", "60"))
            except ValueError:
                wait = 60
            self.retry_after = now + max(60, wait)
        if response.status_code == 401:
            self.token = ""
            self.token_until = 0
        response.raise_for_status()

    def failure(self, kind, exc, now):
        status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
        # Query-specific 400 errors must not block an independent album search.
        query_error = (
            status == 400
            and isinstance(exc, httpx.HTTPStatusError)
            and exc.request.url.path == "/v1/search"
        )
        if not query_error:
            self.retry_after = max(self.retry_after, now + 60)
        log.warning(
            "spotify_catalog_error kind=%s status=%s error=%s", kind, status, type(exc).__name__
        )

    async def search(self, kind, fields, now):
        async with httpx.AsyncClient(timeout=6, trust_env=False, follow_redirects=False) as http:
            token = await self.access(http, now)
            query = " ".join(
                f'{field}:"{value.replace(chr(34), " ")}"' for field, value in fields if value
            )
            market = os.getenv("SPOTIFY_MARKET", "AT").upper()
            response = await http.get(
                "https://api.spotify.com/v1/search",
                headers={"Authorization": "Bearer " + token},
                params={
                    "q": query,
                    "type": kind,
                    "limit": 10,
                    "market": market if re.fullmatch("[A-Z]{2}", market) else "AT",
                },
            )
            self.check(response, now)
            return response.json().get(kind + "s", {}).get("items", [])

    @staticmethod
    def remember(cache, key, links, now, success):
        cache[key] = (now + (3600 if success else 120), links)
        cache.move_to_end(key)
        while len(cache) > 512:
            cache.popitem(last=False)

    async def lookup(self, artist, title, album, now):
        key = self.key(artist, title, album)
        if not client_id() or not all(key[:2]) or now < self.retry_after:
            return
        old = self.cache.get(key)
        if old and now < old[0]:
            return
        links = {}
        try:
            items = await self.search(
                "track", (("track", title), ("artist", artist), ("album", album)), now
            )
            links = match(items, artist, title, album)
        except (httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError) as exc:
            self.failure("track", exc, now)
        self.remember(self.cache, key, links, now, links.get("track"))

    async def lookup_album(self, artist, title, album, year, now):
        key = self.album_key(artist, album, year)
        if not client_id() or not all(key[:2]):
            return
        track = self.cached(artist, title, album, now)
        old = self.album_cache.get(key)
        if (
            old
            and old[1].get("album")
            and track.get("artist")
            and old[1].get("artist") != track["artist"]
        ):
            old = None  # The current track identifies a different same-name artist.
        if old and old[0] > now and old[1].get("album"):
            return
        if track.get("album"):
            links = {k: track[k] for k in ("album", "artist") if k in track}
            self.remember(self.album_cache, key, links, now, True)
            return
        if now < self.retry_after or (old and old[0] > now):
            return
        links = {}
        try:
            items = await self.search("album", (("album", album), ("artist", artist)), now)
            links = match_album(items, artist, album, year, track.get("artist"))
        except (httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError) as exc:
            self.failure("album", exc, now)
        self.remember(self.album_cache, key, links, now, links.get("album"))

    async def lookup_tracks(self, data, now):
        album_id = self.links(data, now).get("album")
        if not client_id() or not valid_id(album_id) or now < self.retry_after:
            return
        old = self.tracks_cache.get(album_id)
        if old and old[0] > now:
            return
        tracks = []
        try:
            async with httpx.AsyncClient(
                timeout=6, trust_env=False, follow_redirects=False
            ) as http:
                token = await self.access(http, now)
                market = os.getenv("SPOTIFY_MARKET", "AT").upper()
                total = None
                while total is None or len(tracks) < total:
                    response = await http.get(
                        f"https://api.spotify.com/v1/albums/{album_id}/tracks",
                        headers={"Authorization": "Bearer " + token},
                        params={
                            "market": market if re.fullmatch("[A-Z]{2}", market) else "AT",
                            "limit": 50,
                            "offset": len(tracks),
                        },
                    )
                    self.check(response, now)
                    body = response.json()
                    if total is None:
                        total = body["total"]
                    items = body["items"]
                    if (
                        type(total) is not int
                        or not 1 <= total <= 200
                        or body["total"] != total
                        or body["offset"] != len(tracks)
                        or not isinstance(items, list)
                        or not 1 <= len(items) <= 50
                        or len(tracks) + len(items) > total
                    ):
                        raise ValueError("invalid album page")
                    for item in items:
                        disc, number, ms = (
                            item[k] for k in ("disc_number", "track_number", "duration_ms")
                        )
                        artists = item["artists"]
                        if (
                            not valid_id(item.get("id"))
                            or not isinstance(item.get("name"), str)
                            or not norm(item["name"])
                            or len(item["name"]) > 512
                            or type(disc) is not int
                            or type(number) is not int
                            or not artists
                            or not isinstance(artists, list)
                            or not all(
                                valid_id(a.get("id")) and isinstance(a.get("name"), str)
                                for a in artists
                            )
                            or type(ms) is not int
                            or not 0 < ms <= 14400000
                        ):
                            raise ValueError("invalid album track")
                        previous = tracks[-1] if tracks else {"disc": 1, "number": 0}
                        if (disc, number) not in (
                            (previous["disc"], previous["number"] + 1),
                            (previous["disc"] + 1, 1),
                        ) or (not tracks and disc != 1):
                            raise ValueError("missing album track position")
                        tracks.append(
                            dict(
                                title=item["name"],
                                id=item["id"],
                                artists=[{"id": a["id"], "name": a["name"]} for a in artists],
                                disc=disc,
                                number=number,
                                position=len(tracks) + 1,
                                duration=max(1, round(ms / 1000)),
                            )
                        )
        except (httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError) as exc:
            self.failure("album_tracks", exc, now)
            tracks = []
        self.remember(self.tracks_cache, album_id, tracks, now, bool(tracks))
