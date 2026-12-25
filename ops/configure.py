"""Generate secrets locally. Never print keys, passwords or environment contents."""

import getpass
import os
import re
import secrets
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

from argon2 import PasswordHasher


def configure():
    if any(Path(p).exists() for p in (".env", ".env.pi")):
        sys.exit("Existing .env or .env.pi found. No secrets changed.")
    host = input("Public domain (blank for local 127.0.0.1:8000): ").strip().lower()
    if host and not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", host):
        sys.exit("Enter a bare DNS name")
    url = "https://" + host if host else "http://127.0.0.1:8000"
    tz = input("IANA time zone [UTC]: ").strip() or "UTC"
    ZoneInfo(tz)
    email = input("MusicBrainz contact email (blank disables lookup): ").strip()
    if email and not re.fullmatch(r"[\w.+-]+@[\w.-]+", email):
        sys.exit("Invalid contact")
    password = getpass.getpass("Owner password (16–128 characters): ")
    if (
        not 16 <= len(password) <= 128
        or password != password.strip()
        or password != getpass.getpass("Confirm password: ")
    ):
        sys.exit("Check password length, surrounding spaces and confirmation")
    token = secrets.token_urlsafe(48)
    os.umask(0o077)
    with open(".env", "x", encoding="utf8", newline="\n") as f:
        f.write(f"""GROOVE_DOMAIN={host}
GROOVE_ORIGIN={url}
GROOVE_TZ={tz}
ADMIN_HASH='{PasswordHasher().hash(password)}'
DEVICE_TOKEN={token}
MUSICBRAINZ_CONTACT={email}
LASTFM_KEY=
LASTFM_SECRET=
LASTFM_SESSION=
""")
    with open(".env.pi", "x", encoding="utf8", newline="\n") as f:
        f.write(f"GROOVE_URL={url}\nDEVICE_TOKEN={token}\nAUDD_TOKEN=\n")
    print("Saved .env for the server and .env.pi for the Pi. Keep both private.")


if __name__ == "__main__":
    configure()
