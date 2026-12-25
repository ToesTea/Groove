"""Push only the public, read-only view of the local application to Netlify."""

import gzip
import hashlib
import json
import os
import re
import time
from urllib.parse import urlsplit

import httpx

LOCAL = "http://127.0.0.1:8125/api/"
ART = re.compile(r"^/api/art/([a-f0-9]{32})$")


class Publisher:
    def __init__(self, http, origin, token, zone):
        url = urlsplit(origin)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username
            or url.path
            or url.query
            or url.fragment
        ):
            raise ValueError("Set the exact Netlify HTTPS origin")
        if not re.fullmatch(r"[A-Za-z0-9_-]{64}", token):
            raise ValueError("Invalid publish token")
        self.http = http
        self.api = origin + "/api/"
        self.verifier = hashlib.sha256(token.encode()).hexdigest()
        self.headers = {
            "Authorization": "Bearer " + token,
            "Content-Type": "application/octet-stream",
        }
        self.zone = zone
        self.paired = False
        self.last = self.revision = None
        self.sent = 0
        self.images = set()
        self.synced = 0
        self.lengths = {}
        self.contact = os.getenv("MUSICBRAINZ_CONTACT", "")

    @staticmethod
    def duration(data, key):
        # Only accept unambiguous exact matches. Never infer a vinyl pressing.
        lengths = set()
        for recording in data.get("recordings", []):
            artist = "".join(
                a.get("name", "") + a.get("joinphrase", "")
                for a in recording.get("artist-credit", [])
            )
            albums = {r["title"].casefold() for r in recording.get("releases", [])}
            if (
                recording["title"].casefold() == key[0].casefold()
                and artist.casefold() == key[1].casefold()
                and key[2].casefold() in albums
                and recording.get("length")
            ):
                lengths.add(round(recording["length"] / 1000))
        return lengths.pop() if len(lengths) == 1 else 0

    def enrich(self, live):
        if not self.contact or live.get("duration") or live["state"] != "playing":
            return
        key = tuple(live.get(field) for field in ("title", "artist", "album"))
        if not all(key):
            return
        length, retry = self.lengths.get(key, (0, 0))
        if not length and time.monotonic() >= retry:
            terms = []
            for name, value in zip(("recording", "artist", "release"), key):
                value = value.replace("\\", "\\\\").replace('"', '\\"')
                terms.append(f'{name}:"{value}"')
            try:
                response = self.http.get(
                    "https://musicbrainz.org/ws/2/recording",
                    params={"fmt": "json", "limit": 6, "query": " AND ".join(terms)},
                    headers={"User-Agent": f"GrooveVinyl/1.0 ({self.contact})"},
                    timeout=3,
                )
                length = self.duration(response.raise_for_status().json(), key)
            except (httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError):
                length = 0
            self.lengths[key] = (length, time.monotonic() + 35)
            if len(self.lengths) > 5000:
                self.lengths.pop(next(iter(self.lengths)))
        if live["position"] <= length <= 14400:
            live["duration"] = length

    def post(self, key, data):
        if not self.paired:
            pairing = self.http.get(self.api + "pair").raise_for_status().json()
            if pairing.get("verifier") != self.verifier:
                raise ValueError("Site is not paired with this device")
            self.paired = True
        if not isinstance(data, bytes):
            data = gzip.compress(json.dumps(data, separators=(",", ":")).encode(), compresslevel=3)
        response = self.http.post(self.api + "publish/" + key, headers=self.headers, content=data)
        if response.raise_for_status().json().get("ok") is not True:
            raise ValueError("Unexpected publish response")

    def get(self, path):
        return self.http.get(LOCAL + path).raise_for_status().json()

    def library(self):
        # Both endpoints omit private fields, hidden sessions and predicted tracks.
        records = self.get("records")
        history = self.get("history?limit=5000")
        for item in records + history:
            m = ART.fullmatch(item.get("art", ""))
            if m and m[1] not in self.images:
                key = "art/" + m[1]
                image = self.http.get(LOCAL + key).raise_for_status()
                if image.headers.get("content-type") == "image/jpeg":
                    self.post(key, image.content)
                    self.images.add(m[1])
        for row in history:
            key = tuple(row.get(field) for field in ("title", "artist", "album"))
            seconds = self.lengths.get(key, (0, 0))[0]
            if not row.get("duration") and row["seconds"] <= seconds <= 14400:
                row["duration"] = seconds
        self.post("library", {"records": records, "history": history, "zone": self.zone})

    def tick(self):
        live = self.get("live")
        if live.get("demo") is not False:
            raise ValueError("Demo publishing disabled")
        live["visual"] = False
        stamp = live["state"], live["revision"]
        interval = (6 if live.get("wave") else 40) if live["state"] == "playing" else 120
        if self.last != stamp or time.monotonic() - self.sent >= interval:
            self.enrich(live)
            self.post("live", live)
            self.sent = time.monotonic()
            if self.last != stamp:
                print("publish live", live["state"], flush=True)
            self.last = stamp
        refresh = stamp[0] == "playing" and time.monotonic() - self.synced >= 60
        if (self.revision != stamp[1] or refresh) and stamp[0] != "private":
            self.library()
            self.synced = time.monotonic()
            self.revision = stamp[1]
            print("publish library synced", flush=True)


def main():
    with httpx.Client(timeout=14, trust_env=False, follow_redirects=False) as http:
        pub = Publisher(
            http, os.environ["GROOVE_SITE"], os.environ["PUBLISH_TOKEN"], os.environ["GROOVE_TZ"]
        )
        delay = 2
        while True:
            try:
                pub.tick()
                delay = 2
            except (ValueError, KeyError, TypeError, httpx.HTTPError) as exc:
                delay = min(90, delay * 2)
                pub.paired = False
                status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else ""
                print("publish retry", type(exc).__name__, status, flush=True)
            time.sleep(delay)


if __name__ == "__main__":
    main()
