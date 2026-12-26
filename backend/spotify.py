"""Optional Spotify catalogue lookup. Only opaque verified IDs leave this process."""

import os
import re
import unicodedata
from collections import OrderedDict

import httpx

ID = re.compile(r"[A-Za-z0-9]{22}\Z")
CLIENT_ID = re.compile(r"[A-Za-z0-9]{32}\Z")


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


class SpotifyCatalog:
    def __init__(self):
        self.cache = OrderedDict()
        self.token = ""
        self.token_until = 0
        self.retry_after = 0

    @staticmethod
    def key(artist, title, album):
        return norm(artist), norm(title), norm(album)

    def cached(self, artist, title, album, now):
        item = self.cache.get(self.key(artist, title, album))
        return item[1] if item and item[0] > now else {}

    def overlay(self, data, now):
        cid = client_id()
        if not cid:
            return
        data["spotify_client_id"] = cid  # public OAuth app identifier, never the secret/token
        artist, title, album = (data.get(k, "") for k in ("artist", "title", "album"))
        links = dict(self.cached(artist, title, album, now))
        if data.get("next"):
            next_track = self.cached(artist, data["next"], album, now).get("track")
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

    async def lookup(self, artist, title, album, now):
        key = self.key(artist, title, album)
        if not client_id() or not all(key[:2]) or now < self.retry_after:
            return
        old = self.cache.get(key)
        if old and now < old[0]:
            return
        links = {}
        try:
            async with httpx.AsyncClient(
                timeout=6, trust_env=False, follow_redirects=False
            ) as http:
                token = await self.access(http, now)
                query = " ".join(
                    f'{field}:"{value.replace(chr(34), " ")}"'
                    for field, value in (("track", title), ("artist", artist), ("album", album))
                    if value
                )
                market = os.getenv("SPOTIFY_MARKET", "AT").upper()
                response = await http.get(
                    "https://api.spotify.com/v1/search",
                    headers={"Authorization": "Bearer " + token},
                    params={
                        "q": query,
                        "type": "track",
                        "limit": 10,
                        "market": market if re.fullmatch("[A-Z]{2}", market) else "AT",
                    },
                )
                self.check(response, now)
                links = match(
                    response.json().get("tracks", {}).get("items", []), artist, title, album
                )
        except (httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError):
            self.retry_after = max(self.retry_after, now + 60)
        self.cache[key] = (now + (3600 if links.get("track") else 120), links)
        self.cache.move_to_end(key)
        while len(self.cache) > 512:
            self.cache.popitem(last=False)
