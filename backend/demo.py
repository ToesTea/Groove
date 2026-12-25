"""Seed only the isolated demonstration database. No audio or external APIs."""

import math
import random

from sqlalchemy import select

from .db import Play, Record
from .playback import metadata
from .schema import Config, RecordInput

albums = [
    (
        "Kaito Mori",
        "Solar Drift",
        "Ambient",
        1984,
        [
            "Daybreak",
            "Low Tide",
            "Afterglow",
            "Silent Current",
            "Nightfall",
            "Wind Lines",
            "Westward",
            "First Light",
        ],
    ),
    ("Elena Voss", "Meridian", "Electronic", 2018, ["Pulse", "North", "Outer", "Inside"]),
    (
        "Søren Lund",
        "Open Interval",
        "Jazz",
        1974,
        ["Waves", "After Hours", "On Air", "Out of Time"],
    ),
    ("Atlas Park", "Heat Index", "Funk", 1981, ["Streetlight", "Turn", "In Season", "Above"]),
    ("Kaito Mori", "Strata", "Ambient", 1987, ["Quiet Weather", "Inland", "Cove", "Frost"]),
    ("Maris Blue", "Cobalt", "Soul", 1979, ["On My Way", "Keep It", "Just Us", "The Last Train"]),
    ("Inlet", "Fieldwork", "Electronic", 2023, ["Ridge", "Shadow", "Tension", "Grain"]),
    ("Aster Lake", "Slow Motion", "Indie", 2008, ["Sky", "In Transit", "For Now", "Garden"]),
]


def seed(db, player, now):
    player.config = Config(mic=True, recognize=True, visual=True)
    rng = random.Random(67)
    if not db.scalar(select(Record)):
        for k, (artist, album, genre, year, titles) in enumerate(albums):
            tracks = [
                dict(
                    side="A" if i < (5 if k == 0 else 2) else "B",
                    title=t,
                    duration=[288, 216, 312, 268, 237, 389, 412, 488][i]
                    if not k
                    else rng.randint(157, 421),
                )
                for i, t in enumerate(titles)
            ]
            a = RecordInput(
                artist=artist,
                album=album,
                genre=genre,
                year=year,
                art=f"/sleeve{k}.svg" if k else "/solar.png",
                label="Phase Records",
                catalog=f"PH–{k + 34}",
                country="Japan" if k in (0, 4) else "UK",
                color="Black",
                rpm=45 if k in (1, 3) else 33,
                size=10 if k == 1 else 12,
                tracks=tracks,
            )
            r = Record(public=a.split()[0], private=a.split()[1])
            db.add(r)
            db.flush()
            if k == 7:
                continue
            for j in range(20 - k * 2):
                started = now - rng.randint(4000, 15500000)
                for i in range(rng.randint(2, len(tracks))):
                    t = metadata(r.public, i)
                    db.add(
                        Play(
                            started=started,
                            seconds=t["duration"],
                            track=t,
                            confidence="pressing",
                            record_id=r.id,
                            session=f"sample{k}-{j}",
                        )
                    )
                    started += t["duration"]
        db.flush()
    player.demo_start = now
    player.last_seen = now
    r = db.get(Record, 1)
    player.start(db, metadata(r.public, 2), r, 2, 111, now, "pressing")
    player.since = now - 615


def advance(db, player, now):
    player.last_seen = now
    player.tick(db, now)
    if player.current and player.current.confidence == "predicted":
        player.current.confidence = "pressing"
    if player.current and int(now - player.stamp) % 5 == 0:
        player.save(db, now)
    if not player.current and now - player.side_end > 12:
        r = db.get(Record, 1)
        i = (player.idx + 1) % len(r.public["tracks"])
        player.start(db, metadata(r.public, i), r, i, 0, now, "pressing")


def frame(t):
    bands = [
        (0.55 + 0.44 * math.sin(4 * t + i * 0.71) ** 2)
        * (0.72 + 0.28 * math.sin(t * 2 + i / 3))
        * (1 - i / 32)
        for i in range(24)
    ]
    return dict(bands=bands, level=sum(bands) / 14)
