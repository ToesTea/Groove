"""Single writer. Event receipt times are cloud time, track positions are estimates."""

import re
import uuid

from sqlalchemy import func, select, update

from .db import DEMO, Play, Record, get, put
from .library import public
from .schema import Config, Device


def normalized(text):
    return re.sub(r"[\W_]+", "", re.split(r"\s*[\[(]|\s+-\s+(?:remaster|live)", text.lower())[0])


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
    if not hits:
        return None, None
    best = max(h[:2] for h in hits)
    hits = [h for h in hits if h[:2] == best]
    return hits[0][2:] if len(hits) == 1 else (None, None)


def metadata(a, i):
    t = a["tracks"][i]
    return dict(**{k: a[k] for k in ("artist", "album", "genre", "art", "year", "rpm")}, **t)


class Playback:
    def __init__(self):
        self.config = Config()
        self.device = Device()
        self.last_seen = 0
        self.wave = []
        self.state = "offline"
        self.current = None
        self.record = None
        self.idx = None
        self.stamp = 0
        self.anchor = 0
        self.session = ""
        self.since = 0
        self.end = 0
        self.runout = False
        self.revision = 1
        self.sequence = {}
        self.side_end = 0
        self.last_result = ""
        self.misses = 0

    def load(self, db):
        self.config = Config(**get(db, "config", {}))
        self.sequence = get(db, "sequence", {})

    def change(self, db, new, now):
        if (
            self.config.public != new.public
            or not new.mic
            or not new.recognize
            or self.config.preferred != new.preferred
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

    def save(self, db, now):
        if not self.current:
            return
        p = self.current
        p.seconds = max(0, min(now - self.stamp, p.track["duration"] or 14400))
        # A separate worker may have marked this play as scrobbled since the last heartbeat.
        db.execute(
            update(Play)
            .where(Play.id == p.id)
            .values(
                seconds=p.seconds, track=p.track, confidence=p.confidence, record_id=p.record_id
            )
        )

    def close(self, db, now):
        if self.current:
            self.save(db, now)
            self.current = None
            self.revision += 1
            self.end = now

    def start(self, db, track, record, idx, position, now, confidence):
        self.close(db, now)
        if not self.session or now - self.end > 720:
            self.session = uuid.uuid4().hex
            self.since = now
        self.record = record
        self.idx = idx
        self.stamp = now
        self.anchor = now - position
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
        record, idx = match_record(db, m, self.config.preferred)
        t = (
            metadata(record.public, idx)
            if record
            else dict(**m.model_dump(exclude={"position"}), rpm=0, side="")
        )
        if not t["duration"]:
            t["duration"] = m.duration
        if t["duration"] and m.position > t["duration"] + 5:
            t["duration"] = m.duration if m.duration >= m.position else 0
        pos = min(m.position, t["duration"] or 14400)
        confidence = "pressing" if record else "provider"
        p = self.current
        if not p and pos > 25:
            # Resume a brief dropout only when both the identity and the provider
            # clock agree. A replay, a visibility change or a new track starts a play.
            resume = get(db, "resume", {})
            if resume and abs(now - resume["anchor"] - pos) <= 9:
                previous = db.scalar(
                    select(Play).order_by(Play.started.desc(), Play.id.desc()).limit(1)
                )
                if (
                    previous
                    and previous.id == resume["id"]
                    and previous.confidence in ("provider", "pressing")
                    and previous.hidden == (not self.config.public)
                    and 0 <= now - previous.started - previous.seconds < 90
                    and all(
                        normalized(t[k]) == normalized(previous.track[k])
                        for k in ("title", "artist", "album")
                    )
                ):
                    self.session = previous.session
                    self.since = db.scalar(
                        select(func.min(Play.started)).where(Play.session == self.session)
                    )
                    self.state = "playing"
                    self.current = p = previous
                    self.stamp = p.started
                    self.anchor = now - pos
                    self.side_end = 0
                    self.revision += 1
        same = p and all(normalized(t[k]) == normalized(p.track[k]) for k in ("title", "artist"))
        if same and not (self.position(now) > 55 and pos < 15 and self.position(now) - pos > 45):
            if not t["duration"] and p.track["duration"] >= pos and p.track["album"] == t["album"]:
                t["duration"] = p.track["duration"]
            self.anchor = now - pos
            if p.confidence != confidence or p.track != t:
                self.revision += 1
            p.confidence = confidence
            p.track = t
            p.record_id = record.id if record else None
            self.record, self.idx = record, idx
            self.save(db, now)
        else:
            self.start(db, t, record, idx, pos, now, confidence)
        put(db, "resume", {"anchor": self.anchor, "id": self.current.id})
        self.misses = 0
        self.runout = False

    def process(self, db, e, now):
        if e.seq <= self.sequence.get(e.boot, -1):
            return False
        self.sequence[e.boot] = e.seq
        self.sequence = dict(list(self.sequence.items())[-8:])
        put(db, "sequence", self.sequence)
        self.last_seen = now
        self.device = e.status
        self.wave = e.wave if self.config.visual and self.config.public else []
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
            self.state = "muted"
        elif e.match and self.config.recognize:
            self.identify(db, e.match, now)
        elif e.state in ("idle", "no_input", "runout") or not self.config.recognize:
            self.runout = e.state == "runout"
            self.close(db, now)
            if self.runout and self.record:
                self.state = (
                    "flip" if self.idx + 1 < len(self.record.public["tracks"]) else "finished"
                )
                self.side_end = now
            elif not self.side_end or now - self.side_end > 180:
                self.state = "unavailable" if e.state == "no_input" else "idle"
        elif e.state in ("unknown", "unavailable"):
            if e.result:
                self.misses += 1
            if not self.current or (
                self.misses >= 2 and not (self.record and self.current.track["duration"])
            ):
                self.close(db, now)
                self.state = e.state
        elif not self.current and (not self.side_end or now - self.side_end > 60):
            self.state = "recognizing"
        self.save(db, now)
        return True

    def tick(self, db, now):
        if now - self.last_seen > 32:
            self.close(db, min(now, self.last_seen + 10))
            self.state = "offline"
            self.runout = False
            return
        p = self.current
        if not p:
            return
        dur = p.track["duration"]
        if not dur:
            if now - self.stamp > (60 if p.confidence == "predicted" else 360):
                self.close(db, now)
                self.state = "unknown"
            return
        if self.position(now) < dur:
            return
        end = self.anchor + dur
        self.close(db, end)
        if not self.record:
            self.state = "recognizing"
            return
        a = self.record.public
        i = self.idx + 1
        if i < len(a["tracks"]) and a["tracks"][i]["side"] == p.track["side"]:
            self.start(db, metadata(a, i), self.record, i, 0, end, "predicted")
        else:
            self.state = "flip" if i < len(a["tracks"]) else "finished"
            self.side_end = now

    def advice(self, now):
        # Only the Pi sees timing hints. No credentials or library content.
        cfg = self.config.model_dump(
            include={"mic", "recognize", "threshold", "device", "interval", "budget", "visual"}
        )
        cfg["visual"] = cfg["visual"] and self.config.public and self.state == "playing"
        p = self.current
        remaining = p.track["duration"] - self.position(now) if p and p.track["duration"] else None
        cfg["remaining"] = remaining
        cfg["verify"] = bool(
            (p and p.confidence == "predicted") or (not p and self.state == "recognizing")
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
                if side and p.track["duration"] and all(t["duration"] for t in after)
                else None
            )
            data.update(
                **p.track,
                wave=self.wave if data["visual"] else [],
                record_id=p.record_id,
                estimated=p.confidence == "predicted",
                session=now - self.since,
                position=pos,
                flip=flip,
                index=len(side) - len(after),
                count=len(side),
                next=after[0]["title"] if after else "",
            )
        else:
            last = db.scalar(public().order_by(Play.started.desc()).limit(1))
            if last:
                length = db.scalar(
                    public()
                    .with_only_columns(func.sum(Play.seconds))
                    .where(Play.session == last.session)
                )
                data["last"] = dict(
                    album=last.track["album"],
                    art=last.track["art"],
                    session=length,
                    ago=max(0, now - last.started - last.seconds),
                )
        return data
