import json
import os
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from hashlib import blake2b
from zoneinfo import ZoneInfo

from sqlalchemy import func, inspect, select

from .db import AlbumMetadata, Play, Record, get, put
from .metadata_cache import canonical

TZ = ZoneInfo(os.getenv("GROOVE_TZ", "UTC"))


def local(ts):
    return datetime.fromtimestamp(ts, TZ)


def public():
    return select(Play).where(Play.hidden.is_(False), Play.confidence != "predicted")


def album_key(track):
    return canonical(track.get("artist", "")), canonical(track.get("album", ""))


def collection_index(db):
    by_album = defaultdict(list)
    owned = set()
    for r in db.scalars(select(Record)):
        owned.add(r.id)
        by_album[album_key(r.public)].append(r.id)
    return owned, by_album


def collection_id(p, index):
    owned, by_album = index
    if p.record_id in owned:
        return p.record_id
    key = album_key(p.track)
    if not all(key):
        return None
    existing = by_album.get(key, [])
    if existing:
        # Album-level history may count toward a single saved album, but never
        # arbitrarily assign it to one of several different physical pressings.
        return existing[0] if len(existing) == 1 else None
    # Stable negative IDs are separate from SQLite Record IDs and JS-safe.
    return -1 - int.from_bytes(blake2b(json.dumps(key).encode(), digest_size=6).digest(), "big")


def row(p, admin=False, index=None):
    data = dict(
        id=p.id,
        **p.track,
        started=p.started,
        seconds=p.seconds,
        session=p.session,
        record_id=p.record_id,
        confidence=p.confidence,
        day=str(local(p.started).date()),
    )
    if admin:
        data.update(hidden=p.hidden)
    elif index is not None:
        data["collection_id"] = collection_id(p, index)
    return data


def completion(tracks, plays):
    heard = {canonical(p.track["title"]) for p in plays}
    expected = [canonical(t["title"]) for t in tracks]
    matched = len(heard.intersection(expected)) if expected else len(heard)
    # A repeated name in a catalogue may mean different recordings. Do not
    # pretend that one recognition establishes both positions.
    return dict(
        heard_tracks=matched,
        total_tracks=len(expected) or None,
        complete=bool(expected) and matched == len(expected),
    )


def heard_digest(titles):
    return blake2b(json.dumps(sorted(titles)).encode(), digest_size=16).hexdigest()


def verify_transient_completion(db, track, tracks):
    """Remember that the user's observed titles covered a verified transient album.

    Store only a digest of the local listening evidence, not provider tracklists.
    A later history correction/hide invalidates it unless the same titles remain.
    """
    if not tracks:
        return False
    key = album_key(track)
    if not all(key):
        return False
    expected = [canonical(t["title"]) for t in tracks]
    if len(set(expected)) != len(expected):
        return False
    heard = {canonical(p.track["title"]) for p in db.scalars(public()) if album_key(p.track) == key}
    if heard != set(expected):
        return False
    proofs = dict(get(db, "collection_completion", {}))
    identity = blake2b(json.dumps(key).encode(), digest_size=16).hexdigest()
    digest = heard_digest(heard)
    if proofs.get(identity) == digest:
        return False
    proofs[identity] = digest
    put(db, "collection_completion", proofs)
    return True


def public_collection(db, recs, rank):
    index = collection_index(db)
    groups = defaultdict(list)
    for p in db.scalars(public().order_by(Play.started, Play.id)):
        key = collection_id(p, index)
        if key is not None:
            groups[key].append(p)

    def totals(plays):
        return dict(
            plays=len({p.session for p in plays}),
            first=plays[0].started if plays else 0,
            last=plays[-1].started if plays else 0,
            seconds=sum(p.seconds for p in plays),
        )

    out = [
        dict(
            id=r.id,
            **r.public,
            acquired_rank=rank[r.id],
            **totals(groups[r.id]),
            **completion(r.public["tracks"], groups[r.id]),
        )
        for r in recs
    ]
    automatic = sorted(
        ((id, plays) for id, plays in groups.items() if id < 0),
        key=lambda item: item[1][0].started,
        reverse=True,
    )
    # The listening log also survives rollback to the schema before album_metadata.
    has_catalog = bool(automatic) and inspect(db.connection()).has_table(
        AlbumMetadata.__tablename__
    )
    proofs = get(db, "collection_completion", {})
    for rank_offset, (id, plays) in enumerate(automatic):
        first = plays[0].track
        fields = {
            k: first.get(k, default)
            for k, default in (
                ("artist", ""),
                ("album", ""),
                ("year", 0),
                ("genre", ""),
                ("art", ""),
            )
        }
        heard = {}
        for p in plays:
            t = p.track
            for name in fields:
                if not fields[name] and t.get(name):
                    fields[name] = t[name]
            title = canonical(t["title"])
            song = heard.setdefault(title, dict(side="", title=t["title"], duration=0))
            if not song["duration"] and t.get("duration"):
                song["duration"] = t["duration"]
        cached = db.get(AlbumMetadata, album_key(first)) if has_catalog else None
        catalog = cached.fields.get("tracks", []) if cached else []
        if not catalog and cached:
            releases = cached.fields.get("vinyl_mb", {}).get("releases", [])
            sequences = {tuple(canonical(t["title"]) for t in r["tracks"]) for r in releases}
            if len(sequences) == 1 and releases:
                catalog = [dict(t, position=i) for i, t in enumerate(releases[0]["tracks"], 1)]
        # Only use a complete compatible digital catalogue sequence. Missing
        # catalogue information falls back to actual public recognized titles.
        use_catalog = (
            bool(catalog)
            and all(t.get("position") == i for i, t in enumerate(catalog, 1))
            and set(heard).issubset({canonical(t["title"]) for t in catalog})
        )
        tracks = (
            [
                dict(
                    side="",
                    title=t["title"],
                    duration=t.get("duration", 0)
                    or heard.get(canonical(t["title"]), {}).get("duration", 0),
                )
                for t in catalog
            ]
            if use_catalog
            else list(heard.values())
        )
        progress = completion(tracks if use_catalog else [], plays)
        if (
            not catalog
            and heard
            and proofs.get(
                blake2b(json.dumps(album_key(first)).encode(), digest_size=16).hexdigest()
            )
            == heard_digest(heard)
        ):
            progress.update(complete=True, total_tracks=len(heard))
        out.append(
            dict(
                id=id,
                **fields,
                date="",
                label="",
                catalog="",
                country="",
                color="",
                size=0,
                rpm=0,
                tracks=tracks,
                automatic=True,
                tracklist_source="catalogue" if use_catalog else "heard",
                acquired_rank=len(recs) + rank_offset,
                **totals(plays),
                **progress,
            )
        )
    return out


def records(db, admin=False, include_hidden=False):
    recs = db.scalars(select(Record)).all()
    rank = {
        r.id: i
        for i, r in enumerate(
            sorted(recs, key=lambda r: (r.private.get("purchased", ""), r.id), reverse=True)
        )
    }
    if not admin:
        entries = public_collection(db, recs, rank)
        hidden = set(get(db, "collection_hidden", []))
        if include_hidden:
            return [dict(a, hidden=a["id"] in hidden) for a in entries]
        return [a for a in entries if a["complete"] and a["id"] not in hidden]
    query = select(Play)
    totals = query.with_only_columns(
        Play.record_id,
        func.count(func.distinct(Play.session)),
        func.min(Play.started),
        func.max(Play.started),
        func.sum(Play.seconds),
    ).group_by(Play.record_id)
    by = {key: values for key, *values in db.execute(totals)}
    out = []
    for r in recs:
        plays, first, last, seconds = by.get(r.id, (0, 0, 0, 0))
        out.append(
            dict(
                id=r.id,
                **r.public,
                **(r.private if admin else {}),
                acquired_rank=rank[r.id],
                plays=plays,
                first=first,
                last=last,
                seconds=seconds,
            )
        )
    return out


def stats(db, period, start, end):
    today = datetime.now(TZ).date()
    until = end or today
    since = start or {
        "Today": today,
        "Last 7 days": today - timedelta(days=6),
        "Last 30 days": today - timedelta(days=29),
        "This month": today.replace(day=1),
        "This year": today.replace(month=1, day=1),
    }.get(period)
    all_recs = {r["id"]: r for r in records(db)}
    index = collection_index(db)
    query = public().where(
        Play.started
        < datetime.combine(until + timedelta(days=1), datetime.min.time(), TZ).timestamp()
    )
    if since:
        query = query.where(
            Play.started >= datetime.combine(since, datetime.min.time(), TZ).timestamp()
        )
    days = Counter()
    months = Counter()
    sessions = Counter()
    albums = Counter()
    artists = Counter()
    songs = Counter()
    genres = Counter()
    played_records = set()
    matched = set()
    hour = [0] * 24
    week = [0] * 7
    rotations = 0
    for p in db.scalars(query):
        t = p.track
        d = local(p.started)
        id = collection_id(p, index)
        rec = (p.session, id if id is not None else album_key(t))
        if rec not in played_records:
            albums[t["artist"] + " · " + (t["album"] or "Unknown")] += 1
            played_records.add(rec)
        artists[t["artist"]] += 1
        songs[t["title"] + " · " + t["artist"]] += 1
        if t.get("genre"):
            genres[t["genre"]] += 1
        sessions[p.session] += p.seconds
        if id in all_recs:
            matched.add(id)
        rotations += p.seconds * (45 if t.get("rpm") == 45 else 100 / 3) / 60
        hour[d.hour] += p.seconds
        week[d.weekday()] += p.seconds
        days[d.date()] += p.seconds
        months[d.strftime("%Y-%m")] += p.seconds
    total = sum(sessions.values())
    best = run = 0
    last = None
    for d in sorted(days):
        run = run + 1 if last and d - last == timedelta(days=1) else 1
        best = max(run, best)
        last = d
    dates = [
        until - timedelta(days=i)
        for i in reversed(range(min(364, max(1, (until - since).days + 1)) if since else 364))
    ]
    trend = []
    m = until.replace(day=1)
    for _ in range(12):
        if since and m < since.replace(day=1):
            break
        k = m.strftime("%Y-%m")
        trend.append((k, round(months[k] / 60, 1)))
        m = (m - timedelta(days=1)).replace(day=1)
    year_start = datetime(until.year, 1, 1, tzinfo=TZ).timestamp()
    year_end = datetime(until.year + 1, 1, 1, tzinfo=TZ).timestamp()
    annual = sum(
        db.scalars(
            public()
            .with_only_columns(Play.seconds)
            .where(Play.started >= year_start, Play.started < year_end)
        )
    )
    return dict(
        seconds=total,
        records=len(played_records),
        songs=sum(songs.values()),
        albums=len(albums),
        artists=len(artists),
        average=total / max(len(sessions), 1),
        longest=max(sessions.values(), default=0),
        streak=best,
        rotation=round(rotations),
        coverage=round(100 * len(matched) / max(len(all_recs), 1)),
        unplayed=[v["album"] for v in all_recs.values() if not v["plays"]],
        top_albums=albums.most_common(8),
        top_artists=artists.most_common(8),
        top_songs=songs.most_common(8),
        genres=genres.most_common(8),
        hours=hour,
        weekdays=list(zip("Mon Tue Wed Thu Fri Sat Sun".split(), [round(v / 60, 1) for v in week])),
        months=trend[::-1],
        days=[(str(d), days[d]) for d in dates],
        year=until.year,
        annual=annual,
    )
