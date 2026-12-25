import os
from collections import Counter
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from .db import Play, Record

TZ = ZoneInfo(os.getenv("GROOVE_TZ", "UTC"))


def local(ts):
    return datetime.fromtimestamp(ts, TZ)


def public():
    return select(Play).where(Play.hidden.is_(False), Play.confidence != "predicted")


def row(p, admin=False):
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
    return data


def records(db, admin=False):
    recs = db.scalars(select(Record)).all()
    rank = {
        r.id: i
        for i, r in enumerate(
            sorted(recs, key=lambda r: (r.private.get("purchased", ""), r.id), reverse=True)
        )
    }
    query = select(Play) if admin else public()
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
    all_recs = {r.id: r.public for r in db.scalars(select(Record))}
    heard = set(db.scalars(public().with_only_columns(Play.record_id).distinct()))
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
    records = set()
    matched = set()
    hour = [0] * 24
    week = [0] * 7
    rotations = 0
    for p in db.scalars(query):
        t = p.track
        d = local(p.started)
        rec = (p.session, p.record_id or (t["artist"], t["album"]))
        if rec not in records:
            albums[t["artist"] + " · " + (t["album"] or "Unknown")] += 1
            records.add(rec)
        artists[t["artist"]] += 1
        songs[t["title"] + " · " + t["artist"]] += 1
        if t.get("genre"):
            genres[t["genre"]] += 1
        sessions[p.session] += p.seconds
        if p.record_id in all_recs:
            matched.add(p.record_id)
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
        records=len(records),
        songs=sum(songs.values()),
        albums=len(albums),
        artists=len(artists),
        average=total / max(len(sessions), 1),
        longest=max(sessions.values(), default=0),
        streak=best,
        rotation=round(rotations),
        coverage=round(100 * len(matched) / max(len(all_recs), 1)),
        unplayed=[v["album"] for k, v in all_recs.items() if k not in heard],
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
