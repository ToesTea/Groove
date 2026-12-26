"""Single writer. Event receipt times are cloud time, track positions are estimates."""

import uuid

from sqlalchemy import func, select, update

from . import albums, metadata_cache, spotify, vinyl
from .db import DEMO, Play, Record, get, put
from .library import public
from .schema import Config, Device


def normalized(text):
    return metadata_cache.canonical(text)


def match_record(db, match, preferred):
    hits = []
    for r in db.scalars(select(Record)):
        a = r.public
        if normalized(a["artist"]) != normalized(match.artist):
            continue
        for i, t in enumerate(a["tracks"]):
            if normalized(t["title"]) == normalized(match.title):
                hits.append(
                    (r.id == preferred, normalized(a["album"]) == normalized(match.album), r, i)
                )
    # Preference resolves ties within an album, never a conflicting release.
    if match.album:
        hits = [h for h in hits if h[1]]
    if not hits:
        return None, None
    best = max(h[:2] for h in hits)
    hits = [h for h in hits if h[:2] == best]
    return hits[0][2:] if len(hits) == 1 else (None, None)


def metadata(a, i):
    t = a["tracks"][i]
    return dict(**{k: a[k] for k in ("artist", "album", "genre", "art", "year", "rpm")}, **t)


def same_identity(a, b):
    return all(
        metadata_cache.canonical(a[k]) == metadata_cache.canonical(b[k])
        for k in ("title", "artist")
    ) and (
        not a["album"]
        or not b["album"]
        or metadata_cache.canonical(a["album"]) == metadata_cache.canonical(b["album"])
    )


def fill_missing(track, fallback):
    # RPM and side are pressing facts, not recognition metadata.
    for k in ("album", "genre", "art", "year", "duration"):
        if not track[k] and fallback.get(k):
            track[k] = fallback[k]


def recognized_metadata(db, match, preferred, source, previous=None, previous_key=None):
    incoming = dict(**match.model_dump(exclude={"position"}), rpm=0, side="")
    supplied = [k for k in metadata_cache.FIELDS if incoming[k]]
    lookup = match
    if previous and not match.album and same_identity(incoming, previous.track):
        lookup = match.model_copy(update={"album": previous.track["album"]})
    record, idx = match_record(db, lookup, preferred)
    # Album-free responses may use an unambiguous remembered album for metadata,
    # but never to choose among physical pressings.
    artist, title, album = metadata_cache.identity(match.artist, match.title, match.album)
    ambiguous_album = False
    if (
        not album
        and previous
        and (artist, title)
        == metadata_cache.identity(previous.track["artist"], previous.track["title"], "")[:2]
    ):
        album = metadata_cache.canonical(lookup.album)
    if not album:
        if record:
            album = metadata_cache.canonical(record.public["album"])
        else:
            names = metadata_cache.known_albums(db, artist, title)
            for candidate in db.scalars(select(Record)):
                a = candidate.public
                if normalized(a["artist"]) == normalized(match.artist) and any(
                    normalized(t["title"]) == normalized(match.title) for t in a["tracks"]
                ):
                    names.add(metadata_cache.canonical(a["album"]))
            if len(names) == 1:
                album = names.pop()
            elif len(names) > 1:
                ambiguous_album = True
    key = artist, title, album
    digital = {} if ambiguous_album else albums.read(db, key, match.title, incoming)
    if digital and not album:
        key = artist, title, metadata_cache.canonical(digital["album"])
        incoming["album"] = digital["album"]
    # An absent offset is not evidence against any stored duration.
    position = match.position if match.position is not None else 0
    # Phase 02 stored literal punctuation. Reuse an exact legacy observation
    # without deleting its original row or merging unrelated version keys.
    legacy = tuple(" ".join(v.casefold().split()) for v in (match.artist, match.title, match.album))
    if legacy != key and match.album and not db.get(metadata_cache.RecordingMetadata, key):
        former = db.get(metadata_cache.RecordingMetadata, legacy)
        if former:
            metadata_cache.remember(db, key, metadata_cache.values(former), "legacy", position)
    key = metadata_cache.recording_key(db, key, incoming)
    cached = metadata_cache.remember(db, key, incoming, source, position)
    if (
        previous
        and not previous.track["album"]
        and match.album
        and same_identity(incoming, previous.track)
    ):
        metadata_cache.promote(db, cached, previous_key, previous.track, position)
    if incoming["duration"] and position > incoming["duration"] + 5:
        incoming["duration"] = 0
    if not ambiguous_album:
        fill_missing(incoming, metadata_cache.values(cached))
    ids = metadata_cache.values(cached)
    incoming.pop("apple_id")
    incoming.pop("isrc")
    if key[2] and not ambiguous_album:
        shared = {k: incoming[k] for k in albums.ALBUM_FIELDS if incoming[k]}
        parent = albums.store(db, key, shared)
        albums.fill_recording(parent, match.title, ids)
        digital = parent.fields
    order = albums.apply(incoming, digital, ids, position)
    albums.trace(
        "recognition",
        provider=source,
        track=match.title,
        album=incoming["album"],
        supplied=supplied,
        cache="hit" if digital.get("tracks") else "miss",
        matched=bool(order),
        pressing=record.id if record else None,
        missing=[k for k in metadata_cache.FIELDS if not incoming[k]],
    )
    if not record:
        return incoming, record, idx, key, order
    track = metadata(record.public, idx)
    fill_missing(track, incoming)
    return track, record, idx, key, {}


class Playback:
    def __init__(self):
        self.config = Config()
        self.vinyl = vinyl.Vinyl()
        self.spotify = spotify.SpotifyCatalog()
        self.device = Device()
        self.last_seen = 0
        self.wave = []
        self.wave_end = None
        self.state = "offline"
        self.current = None
        self.record = None
        self.idx = None
        self.stamp = 0
        self.anchor = 0
        self.timed = False
        self.last_offset = None
        self.last_confirmed = 0
        self.session = ""
        self.since = 0
        self.end = 0
        self.runout = False
        self.revision = 1
        self.sequence = {}
        self.side_end = 0
        self.last_result = ""
        self.misses = 0
        self.metadata_key = None
        self.digital_order = {}

    def load(self, db):
        self.config = Config(**get(db, "config", {}))
        self.sequence = get(db, "sequence", {})

    def change(self, db, new, now):
        if (
            self.config.public != new.public
            or not new.mic
            or not new.recognize
            or self.config.preferred != new.preferred
            or self.config.speaker_gate() != new.speaker_gate()
        ):
            self.close(db, now)
            self.session = ""
            self.runout = False
            self.side_end = 0
            self.state = "idle" if new.mic else "muted"
        self.config = new
        put(db, "config", new.model_dump())
        put(db, "resume", {})
        self.revision += 1

    def position(self, now):
        return max(0, now - self.anchor)

    def save(self, db, now, track=None):
        if not self.current:
            return
        p = self.current
        track = track or p.track
        p.seconds = max(0, min(now - self.stamp, track["duration"] or 14400))
        # A separate worker may have marked this play as scrobbled since the last heartbeat.
        db.execute(
            update(Play)
            .where(Play.id == p.id)
            .values(seconds=p.seconds, track=track, confidence=p.confidence, record_id=p.record_id)
        )
        if p.confidence in ("provider", "pressing"):
            put(db, "resume", dict(id=p.id, anchor=self.anchor, ended=now, allowed=self.timed))

    def close(self, db, now, resumable=False, boundary=False):
        self.metadata_key = None
        self.digital_order = {}
        if self.current:
            self.save(db, now)
            if not resumable:
                self.disallow_resume(db)
            elif boundary and self.timed:
                resume = get(db, "resume", {})
                put(db, "resume", {**resume, "boundary": True})
            self.current = None
            self.revision += 1
            self.end = now

    def disallow_resume(self, db):
        resume = get(db, "resume", {})
        if resume and resume.get("allowed", True):
            put(db, "resume", {**resume, "allowed": False})

    def start(self, db, track, record, idx, position, now, confidence):
        self.close(db, now)
        if not self.session or now - self.end > 720:
            self.session = uuid.uuid4().hex
            self.since = now
        self.record = record
        self.idx = idx
        self.stamp = now
        self.anchor = now - (position or 0)
        self.timed = position is not None
        self.last_offset = position if confidence != "predicted" else None
        self.last_confirmed = now
        self.state = "playing"
        self.side_end = 0
        p = Play(
            started=now,
            seconds=0,
            session=self.session,
            record_id=record.id if record else None,
            track=track,
            confidence=confidence,
            hidden=not self.config.public,
        )
        db.add(p)
        db.flush()
        self.current = p
        self.revision += 1

    def identify(self, db, m, now):
        # Recognition is itself a device receipt, including direct playback callers.
        self.last_seen = max(self.last_seen, now)
        p = self.current
        offset = m.position
        replay = (
            p
            and self.last_offset is not None
            and offset is not None
            and offset < min(15, self.last_offset)
            and self.position(now) - offset > 25
        )
        t, record, idx, key, order = recognized_metadata(
            db,
            m,
            self.config.preferred,
            self.device.provider,
            None if replay else p,
            None if replay else self.metadata_key,
        )
        if (
            (not p or p.confidence == "predicted")
            and key == metadata_cache.display_key(key)
            and offset is not None
            and (offset > 25 or (offset >= 5 and self.end and 0 <= now - self.end < 90))
        ):
            # Resume a brief dropout only when both the identity and the provider
            # clock agree. A replay, a visibility change or a new track starts a play.
            resume = get(db, "resume", {})
            if resume and resume.get("allowed", True) and abs(now - resume["anchor"] - offset) <= 9:
                previous = db.get(Play, resume["id"])
                ended = resume.get("ended", previous.started + previous.seconds if previous else 0)
                boundary = resume.get("boundary", False)
                if (
                    previous
                    and previous.confidence in ("provider", "pressing")
                    and previous.hidden == (not self.config.public)
                    and 0 <= now - ended < (15 if p or boundary else 90)
                    and offset >= ended - resume["anchor"] - 3
                    and (
                        boundary
                        or not previous.track["duration"]
                        or offset <= previous.track["duration"] + 5
                    )
                    and same_identity(t, previous.track)
                    and not (record and previous.record_id and previous.record_id != record.id)
                ):
                    t, record, idx, key, order = recognized_metadata(
                        db, m, self.config.preferred, self.device.provider, previous
                    )
                    self.session = previous.session
                    self.since = db.scalar(
                        select(func.min(Play.started)).where(Play.session == self.session)
                    )
                    self.state = "playing"
                    # A mistaken prediction is not a second confirmed play.
                    # During ordinary dropout, do not count the silent interval.
                    predicted_gap = now - ended if p else 0
                    if p:
                        db.delete(p)
                    self.current = p = previous
                    self.stamp = now - previous.seconds - predicted_gap
                    self.anchor = now - offset
                    self.timed = True
                    self.last_offset = offset
                    self.side_end = 0
                    self.revision += 1
        same = (
            p
            and same_identity(t, p.track)
            and (not self.metadata_key or self.metadata_key[:2] == key[:2])
            and not (record and p.record_id and record.id != p.record_id)
        )
        if same and not replay:
            fill_missing(t, p.track)
        if offset is not None and t["duration"] and offset > t["duration"] + 5:
            t["duration"] = m.duration if m.duration >= offset else 0
        pos = min(offset, t["duration"] or 14400) if offset is not None else None
        confidence = "pressing" if record else "provider"
        if same and not replay:
            # Only a new, advancing provider offset can correct the clock.
            # Missing, repeated or out-of-order offsets must not reset progress.
            if pos is not None and (self.last_offset is None or offset > self.last_offset):
                if not self.timed or abs(self.position(now) - pos) > 1:
                    # The remote publisher sends changes in revision promptly.
                    self.revision += 1
                self.anchor = now - pos
                self.timed = True
                self.last_offset = offset
            if p.confidence != confidence or p.track != t or order != self.digital_order:
                self.revision += 1
            p.confidence = confidence
            p.track = t
            p.record_id = record.id if record else None
            self.record, self.idx = record, idx
        else:
            self.start(db, t, record, idx, pos, now, confidence)
            self.last_offset = offset
        self.digital_order = order
        self.metadata_key = key
        self.vinyl.refresh(self, db, now)
        self.last_confirmed = now
        self.save(db, now)
        self.misses = 0
        self.runout = False

    def process(self, db, e, now):
        if e.seq <= self.sequence.get(e.boot, -1):
            return False
        self.sequence[e.boot] = e.seq
        self.sequence = dict(list(self.sequence.items())[-8:])
        put(db, "sequence", self.sequence)
        if now - self.last_seen > 32:
            self.tick(db, now)
        self.last_seen = now
        self.device = e.status
        if e.speaker_gate != self.config.speaker_gate():
            # Old listeners and results from a previous calibration must not
            # create history while the new strict gate is being applied.
            self.close(db, now)
            self.disallow_resume(db)
            self.session = ""
            self.side_end = 0
            self.runout = False
            self.wave = []
            self.wave_end = None
            self.state = "idle" if self.config.mic else "muted"
            return True
        self.wave = e.wave if self.config.visual and self.config.public else []
        self.wave_end = e.wave_end if self.wave else None
        if e.result:
            self.last_result = e.result
            log = get(db, "log", {"entries": []})["entries"]
            put(
                db,
                "log",
                {
                    "entries": (
                        [
                            {
                                "time": now,
                                "result": e.result,
                                "track": e.match.title if e.match else "",
                            }
                        ]
                        + log
                    )[:80]
                },
            )
        if e.state != "runout":
            self.runout = False
        if not self.config.mic or e.state == "muted":
            self.close(db, now)
            self.disallow_resume(db)
            self.side_end = 0
            self.runout = False
            self.state = "muted"
        elif e.match and self.config.recognize:
            self.identify(db, e.match, now)
            return True
        elif e.state in ("idle", "no_input", "runout") or not self.config.recognize:
            self.runout = e.state == "runout"
            side_context = self.current or self.side_end
            self.close(db, now, resumable=not self.runout and self.config.recognize)
            if self.runout or not self.config.recognize:
                self.disallow_resume(db)
            if self.runout and self.record and side_context:
                tracks = self.record.public["tracks"]
                self.state = (
                    "flip"
                    if any(t["side"] != tracks[self.idx]["side"] for t in tracks[self.idx + 1 :])
                    else "finished"
                )
                self.side_end = self.side_end or now
            elif e.state == "no_input":
                self.state = "unavailable"
                self.side_end = 0
            elif not self.side_end or now - self.side_end > 180:
                self.state = "idle"
                self.side_end = 0
        elif e.state in ("unknown", "unavailable"):
            if e.result == "miss":
                self.misses += 1
            if not self.current or (
                self.misses >= 2 and not (self.record and self.current.track["duration"])
            ):
                self.close(db, now, resumable=True)
                self.state = e.state
        elif not self.current and (
            e.state == "recognizing" or not self.side_end or now - self.side_end > 60
        ):
            # An actual new provider attempt supersedes the old flip hint.
            # A stale playing heartbeat alone still cannot do this.
            self.state = "recognizing"
            self.side_end = 0
        self.save(db, now)
        return True

    def tick(self, db, now):
        if now - self.last_seen > 32:
            end = min(now, self.last_seen + 10)
            if self.current and self.timed and self.current.track["duration"]:
                end = min(end, self.anchor + self.current.track["duration"])
            self.close(db, end, resumable=True)
            self.state = "offline"
            self.runout = False
            self.side_end = 0
            return
        # A late heartbeat may still confirm continuity, but do not predict a
        # new track while the connection has already missed two heartbeats.
        if now - self.last_seen > 10:
            return
        p = self.current
        if not p:
            return
        dur = p.track["duration"]
        if not dur:
            if now - self.last_confirmed > (60 if p.confidence == "predicted" else 360):
                self.close(db, now)
                self.state = "unknown"
            return
        if self.position(now) < dur:
            return
        end = self.anchor + dur
        if not self.record or not self.timed or p.confidence == "predicted":
            confirmed_end = self.timed and p.confidence != "predicted"
            self.close(db, end, resumable=confirmed_end, boundary=confirmed_end)
            self.state = "recognizing"
            return
        a = self.record.public
        i = self.idx + 1
        if i < len(a["tracks"]) and a["tracks"][i]["side"] == p.track["side"]:
            self.close(db, end, resumable=True, boundary=True)
            self.start(db, metadata(a, i), self.record, i, 0, end, "predicted")
        else:
            # A timing estimate is not physical proof of runout. Permit a
            # compatible late correction; explicit runout invalidates it.
            self.close(db, end, resumable=True, boundary=True)
            self.state = "flip" if i < len(a["tracks"]) else "finished"
            self.side_end = end

    def advice(self, now):
        # Only the Pi sees timing hints. No credentials or library content.
        cfg = self.config.model_dump(
            include={
                "mic",
                "recognize",
                "threshold",
                "loud_threshold",
                "strict_threshold",
                "device",
                "interval",
                "budget",
                "visual",
            }
        )
        cfg["visual"] = cfg["visual"] and self.config.public and self.state == "playing"
        p = self.current
        remaining = (
            max(0, p.track["duration"] - self.position(now))
            if p and p.track["duration"] and self.timed
            else None
        )
        cfg["remaining"] = remaining
        cfg["verify"] = bool(
            (p and (p.confidence == "predicted" or not self.timed))
            or (not p and self.state == "recognizing")
        )
        cfg["rpm"] = p.track["rpm"] if p else self.record.public["rpm"] if self.record else 0
        cfg["side_end"] = bool(
            self.side_end
            or (
                p
                and remaining is not None
                and remaining <= 8
                and self.record
                and not self.following()
            )
        )
        return cfg

    def following(self):
        if not self.current or not self.record:
            return []
        return [
            t
            for t in self.record.public["tracks"][self.idx + 1 :]
            if t["side"] == self.current.track["side"]
        ]

    def snapshot(self, db, now):
        c = self.config
        data = dict(
            demo=DEMO,
            revision=self.revision,
            mono=c.mono,
            visual=c.visual and c.public and self.state == "playing",
            alerts=c.alerts if c.public else [],
            state=self.state if c.public else "private",
            runout=c.public and self.runout,
        )
        if not c.public:
            data["revision"] = 0
            return data
        if self.current:
            p = self.current
            after = self.following()
            side = (
                [t for t in self.record.public["tracks"] if t["side"] == p.track["side"]]
                if self.record
                else []
            )
            pos = self.position(now)
            flip = (
                max(0, p.track["duration"] - pos) + sum(t["duration"] for t in after)
                if self.timed and side and p.track["duration"] and all(t["duration"] for t in after)
                else None
            )
            data.update(
                **p.track,
                wave=self.wave if data["visual"] else [],
                wave_end=self.wave_end if data["visual"] and self.wave else None,
                record_id=p.record_id,
                collection_removed=p.record_id in get(db, "collection_hidden", []),
                estimated=p.confidence == "predicted",
                session=now - self.since,
                position=min(pos, p.track["duration"] or 14400),
                position_known=self.timed,
                flip=flip,
                index=len(side) - len(after),
                count=len(side),
                next=after[0]["title"] if after else "",
            )
            if not self.record:
                data.update(self.digital_order)
                data["vinyl_confidence"] = "unknown"
                self.vinyl.overlay(data, self.metadata_key, now, pos, self.timed)
                if not DEMO and data["state"] == "playing":
                    self.spotify.apply_metadata(data, now)
            else:
                data["vinyl_confidence"] = (
                    "confirmed" if p.confidence != "predicted" else "estimated"
                )
            if not DEMO and data["state"] == "playing":
                self.spotify.overlay(data, now)
        else:
            last = db.scalar(public().order_by(Play.started.desc()).limit(1))
            if last:
                resume = get(db, "resume", {})
                ended = (
                    resume.get("ended", last.started + last.seconds)
                    if resume.get("id") == last.id
                    else last.started + last.seconds
                )
                length = db.scalar(
                    public()
                    .with_only_columns(func.sum(Play.seconds))
                    .where(Play.session == last.session)
                )
                data["last"] = dict(
                    album=last.track["album"],
                    art=last.track["art"],
                    session=length,
                    ago=max(0, now - ended),
                )
        return data
