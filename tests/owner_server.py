"""Isolated browser fixture. Secrets are per run, passed by Playwright."""

import os
import sys
import tempfile

import uvicorn
from argon2 import PasswordHasher

if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        os.environ.update(
            ADMIN_HASH=PasswordHasher().hash(os.environ.pop("E2E_PASSWORD")),
            GROOVE_DATA=folder,
            GROOVE_ORIGIN="http://127.0.0.1:8120",
            GROOVE_DEMO="0",
            MUSICBRAINZ_CONTACT="",
            LASTFM_KEY="",
            DISCOGS_TOKEN="",
            SPOTIFY_CLIENT_ID="",
            SPOTIFY_CLIENT_SECRET="",
        )
        port = 8120
        if "--demo" in sys.argv:
            os.environ.update(GROOVE_DEMO="1", GROOVE_ORIGIN="http://127.0.0.1:8119")
            port = 8119
        uvicorn.run("backend.main:app", host="127.0.0.1", port=port, access_log=False)
