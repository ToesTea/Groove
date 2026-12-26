"""Recording-level provider fields; pressing and manual values stay in Record."""

import re
import unicodedata

from sqlalchemy import select

from .db import RecordingMetadata

FIELDS = ("album", "genre", "art", "year", "duration")


def canonical(value):
    # Preserve release/version words (live, remix, deluxe, acoustic, etc.).
    value = unicodedata.normalize("NFKC", value).casefold()
    value = re.sub(r"[\u2010-\u2015\u2212]", "-", value)
    value = re.sub(r"\s*[([]?\b(?:feat(?:uring)?|ft)\.?\s+[^)\]]+[)\]]?", "", value)
    value = re.sub(
        r"(?:\s*[-(\[]|\s+)(?:\d{4}\s+)?remaster(?:ed)?(?:\s+\d{4})?(?: edition)?[)\]]?\s*$",
        "",
        value,
    )
    value = re.sub(r"[\u2019'\u02bc]", "", value)
    value = re.sub(r"\b(deluxe|expanded|special|anniversary|standard) edition\b", r"\1", value)
    return re.sub(r"[\W_]+", " ", value).strip() or value.strip()


def identity(artist, title, album):
    return tuple(canonical(value) for value in (artist, title, album))


def values(row):
    return {name: item["value"] for name, item in row.fields.items()}


def recording_key(db, key, incoming):
    """Keep distinct provider IDs with identical display names in separate rows."""
    row = db.get(RecordingMetadata, key)
    if row:
        prior = values(row)
        for field in ("isrc", "apple_id"):
            if prior.get(field) and incoming.get(field):
                if prior[field] != incoming[field]:
                    return key[0], key[1] + "\x1f" + field + "=" + incoming[field], key[2]
                break
    return key


def display_key(key):
    return key[0], key[1].partition("\x1f")[0], key[2]


def remember(db, key, incoming, source, position, only_missing=False):
    row = db.get(RecordingMetadata, key)
    if row is None:
        row = RecordingMetadata(artist=key[0], title=key[1], album=key[2], fields={})
        db.add(row)
    fields = dict(row.fields)
    for name in (*FIELDS, "isrc", "apple_id"):
        value = incoming.get(name)
        if (
            value
            and (not only_missing or name not in fields)
            and (name != "duration" or position <= value + 5)
        ):
            fields[name] = {"value": value, "source": source}
    # A provider clock beyond a cached length is evidence against that estimate.
    if fields.get("duration", {}).get("value", 14400) + 5 < position:
        fields.pop("duration")
    row.fields = fields
    return row


def known_albums(db, artist, title):
    return set(
        db.scalars(
            select(RecordingMetadata.album).where(
                RecordingMetadata.artist == artist,
                RecordingMetadata.title == title,
                RecordingMetadata.album != "",
            )
        )
    )


def promote(db, row, former_key, previous, position):
    # Only a continuing play can associate an album-free observation with a
    # newly supplied album. Never migrate an ambiguous historical candidate.
    if not former_key or former_key != (row.artist, row.title, "") or not row.album:
        return
    if known_albums(db, row.artist, row.title) != {row.album}:
        return
    former = db.get(RecordingMetadata, former_key)
    if former is None:
        return
    fields = dict(row.fields)
    for name, item in former.fields.items():
        if (
            name not in fields
            and item["value"] == previous.get(name)
            and (name != "duration" or position <= item["value"] + 5)
        ):
            fields[name] = item
    row.fields = fields
    db.delete(former)


def claim_retry(row, now):
    if now < row.retry_at:
        return False
    row.attempts = min(row.attempts + 1, 8)
    row.retry_at = now + min(3600, 35 * 2 ** (row.attempts - 1))
    return True
