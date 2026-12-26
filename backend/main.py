import asyncio
import io
import json
import logging
import os
import tempfile
import time
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import (
    FastAPI,
    HTTPException,
    Query,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from starlette.background import BackgroundTask
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import albums, demo, library, metadata_cache, providers, security, spotify
from .db import (
    DATA,
    DEMO,
    ROOT,
    AlbumMetadata,
    Play,
    Record,
    RecordingMetadata,
    Session,
    backup,
    get,
    migrate,
    put,
)
from .db import Image as Art
from .playback import Playback
from .schema import CollectionVisibility, Config, Correction, Event, Frame, Maintenance, RecordInput

player = Playback()
listeners = set()
log = logging.getLogger("groove")


def broadcast(data):
    for q in list(listeners):
        if q.full():
            if "bands" in data:
                continue
            while not q.empty():
                q.get_nowait()
        q.put_nowait(data)


def publish():
    with Session() as db:
        broadcast(player.snapshot(db, time.time()))


def rotate():
    dest = DATA / "backups"
    backup(dest / datetime.now().strftime("%Y%m%d.sqlite3"))
    for old in sorted(dest.glob("????????.sqlite3"))[:-14]:
        old.unlink()


async def housekeeping():
    last = None
    while True:
        try:
            if not DEMO and last != date.today():
                await asyncio.to_thread(rotate)
                last = date.today()
            if not DEMO and player.config.scrobble and providers.lastfm_ready():
                await providers.scrobble()
        except Exception as exc:
            log.error(json.dumps({"event": "maintenance_failed", "type": type(exc).__name__}))
        await asyncio.sleep(60)


async def enrich_current():
    # Never block recognition or hold a database transaction during network I/O.
    # Like the former publisher lookup, only send public, confirmed metadata.
    p = player.current
    key = player.metadata_key
    if (
        DEMO
        or not player.config.public
        or not p
        or not key
        or p.confidence == "predicted"
        or metadata_cache.display_key(key)
        != metadata_cache.identity(p.track["artist"], p.track["title"], p.track["album"])
        or not (os.getenv("MUSICBRAINZ_CONTACT") or os.getenv("GROOVE_ITUNES", "1") == "1")
    ):
        return
    track = dict(p.track)
    now = time.time()
    with Session.begin() as db:
        row = db.get(RecordingMetadata, key)
        if not row:
            return
        ids = metadata_cache.values(row)
        parent = db.get(AlbumMetadata, (key[0], key[2])) if key[2] else None
        cached = parent.fields if parent else {}
        item = albums.match(cached, track["title"], ids)
        # A lookup started during the previous track may just have completed.
        local = track.copy()
        local_order = albums.apply(local, cached, ids, player.position(now) if player.timed else 0)
        if player.record:
            local_order = {}
        refresh = local != track or local_order != player.digital_order
        fetch_album = not item or not albums.complete(cached)
        if not refresh:
            if not fetch_album and (
                all(track[k] for k in metadata_cache.FIELDS) or not os.getenv("MUSICBRAINZ_CONTACT")
            ):
                return
            if parent and now < parent.retry_at:
                return
            if not metadata_cache.claim_retry(row, now):
                return
            if parent:
                metadata_cache.claim_retry(parent, now)
    requested_position = player.position(now) if player.timed else 0
    album = await albums.lookup(track, ids, cached) if fetch_album and not refresh else cached
    fields = {}
    available = track.copy()
    albums.apply(available, album, ids, requested_position)
    if (
        key[2]
        and key == metadata_cache.display_key(key)
        and not refresh
        and os.getenv("MUSICBRAINZ_CONTACT")
        and not all(available[k] for k in metadata_cache.FIELDS)
    ):
        try:
            fields = await providers.recording_metadata(track, key)
            albums.trace("recording_fallback", provider="musicbrainz", fields=list(fields))
        except (HTTPException, KeyError, TypeError, ValueError, AttributeError) as exc:
            albums.trace("provider_error", provider="recording", error=type(exc).__name__)
    now = time.time()
    active = player.current is p and player.metadata_key == key and player.config.public
    position = player.position(now) if active and player.timed else requested_position
    resolved = key if key[2] or not album else (*key[:2], metadata_cache.canonical(album["album"]))
    with Session.begin() as db:
        if resolved != key:
            metadata_cache.remember(
                db,
                resolved,
                {**ids, "album": album["album"]},
                "catalogue",
                position,
                only_missing=True,
            )
        row = metadata_cache.remember(
            db, resolved, fields, "musicbrainz", position, only_missing=True
        )
        if resolved[2]:
            shared = {k: v for k, v in fields.items() if k in albums.ALBUM_FIELDS}
            parent = albums.store(db, resolved, albums.merge(album, shared))
            albums.fill_recording(parent, track["title"], metadata_cache.values(row))
            album = parent.fields
        if not active:
            albums.trace("cache_only", track=track["title"])
            return
        updated = dict(p.track)
        for name, value in metadata_cache.values(row).items():
            if (
                name in metadata_cache.FIELDS
                and not updated.get(name)
                and (name != "duration" or position <= value)
            ):
                updated[name] = value
        order = albums.apply(updated, album, ids, position)
        if player.record:
            order = {}
        missing = [k for k in metadata_cache.FIELDS if not updated[k]]
        albums.trace(
            "snapshot",
            track=updated["title"],
            album=updated["album"],
            order=order,
            missing=missing,
            available=[k for k in metadata_cache.FIELDS if k not in missing],
            manual_pressing=bool(player.record),
        )
        changed = updated != p.track or order != player.digital_order
        if changed:
            player.save(db, now, track=updated)
    if changed:
        p.track = updated
        player.metadata_key = resolved
        player.digital_order = order
        player.revision += 1
        publish()


async def enrich_vinyl():
    p, key = player.current, player.metadata_key
    now = time.time()
    cache = player.vinyl
    cache.prune(now)
    if (
        DEMO
        or not player.config.public
        or not p
        or not key
        or not key[2]
        or player.record
        or p.confidence == "predicted"
        or metadata_cache.display_key(key)
        != metadata_cache.identity(p.track["artist"], p.track["title"], p.track["album"])
    ):
        return
    identity = (key[0], key[2])
    with Session() as db:
        row = db.get(AlbumMetadata, identity)
        if not row:
            return
        saved = row.fields.get("vinyl_mb", {})
        changed = cache.refresh(player, db, now)
    if changed:
        publish()
    pending = []
    for source, env, old in (
        ("musicbrainz", "MUSICBRAINZ_CONTACT", saved),
        ("discogs", "DISCOGS_TOKEN", cache.transient.get(identity, {})),
    ):
        if os.getenv(env) and now >= old.get("retry", 0):
            pending.append(cache.lookup(source, identity, dict(p.track), old))
    if not pending:
        return
    albums.trace("vinyl_cache", persistent=len(saved.get("releases", [])), requests=len(pending))
    async with asyncio.TaskGroup() as group:
        tasks = [group.create_task(request) for request in pending]
        for request in asyncio.as_completed(tasks):
            if (
                await request
                and player.current is p
                and player.metadata_key == key
                and player.config.public
            ):
                with Session() as db:
                    changed = cache.refresh(player, db, time.time())
                if changed:
                    publish()


async def enrich_spotify():
    p = player.current
    if (
        DEMO
        or not spotify.client_id()
        or not player.config.public
        or not p
        or player.state != "playing"
        or p.confidence == "predicted"
    ):
        return
    now = time.time()
    with Session() as db:
        data = player.snapshot(db, now)
    artist, title, album = (data.get(k, "") for k in ("artist", "title", "album"))
    await player.spotify.lookup(artist, title, album, now)
    # Never look up a next track from a session that changed during the request.
    if player.current is not p or not player.config.public or player.state != "playing":
        return
    await player.spotify.lookup_album(artist, title, album, data.get("year"), time.time())
    if player.current is not p or not player.config.public or player.state != "playing":
        return
    # Even with complete live timing, an unregistered album requires the full
    # verified tracklist for collection completion. The lookup is cached.
    if not data.get("record_id"):
        await player.spotify.lookup_tracks(data, time.time())
    if player.current is not p or not player.config.public or player.state != "playing":
        return
    if data.get("next") and not player.spotify.track_match(data, data["next"], time.time()):
        await player.spotify.lookup(artist, data["next"], album, time.time())
    if player.current is p and player.config.public and player.state == "playing":
        with Session.begin() as db:
            vinyl_changed = player.vinyl.refresh(player, db, time.time())
            catalogue, _ = player.spotify.reference_album(p.track, time.time())
            collection_changed = not player.record and library.verify_transient_completion(
                db, p.track, catalogue.get("tracks", [])
            )
            fresh = player.snapshot(db, time.time())
        if (
            collection_changed
            or vinyl_changed
            or any(
                fresh.get(k) != data.get(k)
                for k in ("spotify", "duration", "index", "count", "next", "order_source")
            )
        ):
            player.revision += 1
            publish()


async def metadata_worker(enrich=enrich_current):
    while True:
        await asyncio.sleep(5)
        try:
            await enrich()
        except SQLAlchemyError as exc:
            albums.trace("database_error", error=type(exc).__name__)
        except Exception as exc:
            log.error(json.dumps({"event": "metadata_failed", "type": type(exc).__name__}))


async def ticker():
    n = 0
    while True:
        await asyncio.sleep(0.2 if DEMO else 1)
        n += 1
        now = time.time()
        if DEMO and player.state == "playing" and listeners:
            broadcast(demo.frame(now))
        if DEMO and n % 5:
            continue
        old = (player.state, player.revision)
        try:
            with Session.begin() as db:
                if DEMO:
                    demo.advance(db, player, now)
                else:
                    player.tick(db, now)
            if old != (player.state, player.revision) or n % (25 if DEMO else 8) == 0:
                publish()
        except Exception as exc:
            log.error(json.dumps({"event": "tick_failed", "type": type(exc).__name__}))


@asynccontextmanager
async def lifespan(app):
    security.check()
    migrate()
    with Session.begin() as db:
        player.load(db)
        if DEMO:
            demo.seed(db, player, time.time())
    tasks = [asyncio.create_task(f()) for f in (ticker, housekeeping, metadata_worker)]
    tasks.append(asyncio.create_task(metadata_worker(enrich_vinyl)))
    tasks.append(asyncio.create_task(metadata_worker(enrich_spotify)))
    yield
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title="GROOVE", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.middleware("http")(security.guard)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=[urlsplit(security.ORIGIN).hostname])
app.post("/api/admin/login")(security.login)
app.post("/api/admin/logout")(security.logout)


@app.get("/api/live")
async def live():
    with Session() as db:
        return player.snapshot(db, time.time())


@app.websocket("/api/ws")
async def websocket(ws: WebSocket):
    if (
        ws.headers.get("origin") != security.ORIGIN
        or len(listeners) >= 500
        or security.limited((ws.client.host, "ws"), 45)
    ):
        return await ws.close(code=1008)
    await ws.accept()
    q = asyncio.Queue(6)
    listeners.add(q)
    try:
        await ws.send_json(await live())
        while True:
            await asyncio.wait_for(ws.send_json(await q.get()), 5)
    except (TimeoutError, WebSocketDisconnect, OSError):
        pass
    finally:
        listeners.discard(q)


@app.post("/api/pi/update")
async def receive(e: Event):
    now = time.time()
    try:
        with Session.begin() as db:
            changed = player.process(db, e, now)
    except SQLAlchemyError as exc:
        albums.trace("database_error", stage="recognition", error=type(exc).__name__)
        raise
    if changed:
        publish()
    return player.advice(now)


@app.post("/api/pi/frame")
async def telemetry(f: Frame):
    if player.advice(time.time())["visual"]:
        broadcast(f.model_dump())
    return {"ok": True}


@app.get("/api/records")
def records():
    with Session() as db:
        return collection_links(library.records(db))


@app.get("/api/records/{id}")
def record(id: int):
    with Session() as db:
        # A registered pressing can still be inspected from Now Playing, even
        # before it qualifies for the completed public collection.
        for a in library.records(db, include_hidden=True):
            if a["id"] == id and not a["hidden"] and (a["complete"] or id > 0):
                del a["hidden"]
                return collection_links([a])[0]
    raise HTTPException(404, "Record not found")


def collection_links(entries):
    # Use already verified catalogue IDs; no public request triggers network I/O.
    if not spotify.client_id():
        return entries
    now = time.time()
    for a in entries:
        tracks = []
        for t in a["tracks"]:
            data = {
                "artist": a["artist"],
                "album": a["album"],
                "year": a["year"],
                "title": t["title"],
            }
            match = player.spotify.track_match(data, t["title"], now)
            tid = (
                match["id"]
                if match
                else player.spotify.cached(a["artist"], t["title"], a["album"], now).get("track")
            )
            tracks.append(dict(t, spotify_id=tid) if spotify.valid_id(tid) else t)
        a["tracks"] = tracks
    return entries


@app.get("/api/history")
def history(limit: int = Query(100, ge=1, le=5000), offset: int = Query(0, ge=0)):
    with Session() as db:
        index = library.collection_index(db)
        visible = {a["id"] for a in library.records(db)}
        rows = [
            library.row(p, index=index)
            for p in db.scalars(
                library.public().order_by(Play.started.desc()).offset(offset).limit(limit)
            )
        ]
        for row in rows:
            if row["collection_id"] not in visible:
                row["collection_id"] = None
        return rows


@app.get("/api/stats")
def stats(period: str = "All time", start: date | None = None, end: date | None = None):
    if (
        (start and start.year < 1900)
        or (end and not 1900 <= end.year <= 2200)
        or (start and end and start > end)
    ):
        raise HTTPException(422, "Invalid dates")
    with Session() as db:
        return library.stats(db, period, start, end)


@app.get("/api/art/{key}")
def art(key: str):
    with Session() as db:
        x = db.get(Art, key)
        if not x:
            raise HTTPException(404)
        return Response(
            x.content, media_type="image/jpeg", headers={"Cache-Control": "public,max-age=86400"}
        )


@app.post("/api/admin/art")
def upload(file: UploadFile):
    try:
        im = Image.open(file.file, formats=["JPEG", "PNG", "WEBP"])
        if im.width * im.height > 20000000:
            raise ValueError()
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((1800, 1800))
        out = io.BytesIO()
        im.save(out, "JPEG", quality=92)
    except (OSError, ValueError, Image.DecompressionBombError, UnidentifiedImageError):
        raise HTTPException(422, "Choose a JPEG, PNG or WebP under 20 MP and 6 MB")
    key = uuid.uuid4().hex
    with Session.begin() as db:
        db.add(Art(id=key, content=out.getvalue()))
    return {"art": "/api/art/" + key}


@app.get("/api/admin/status")
async def status():
    with Session() as db:
        return dict(
            config=player.config.model_dump(),
            device=player.device.model_dump(),
            state=player.state,
            last_seen=player.last_seen,
            log=get(db, "log", {}).get("entries", []),
            lastfm=providers.lastfm_ready(),
            musicbrainz=bool(os.getenv("MUSICBRAINZ_CONTACT")),
        )


@app.put("/api/admin/config")
async def configure(body: Config):
    with Session.begin() as db:
        player.change(db, body, time.time())
    publish()
    return body


@app.get("/api/admin/records")
def all_records():
    with Session() as db:
        return library.records(db, True)


@app.get("/api/admin/collection")
def admin_collection():
    with Session() as db:
        return library.records(db, include_hidden=True)


@app.put("/api/admin/collection/{id}")
async def change_collection(id: int, body: CollectionVisibility):
    with Session.begin() as db:
        if not any(a["id"] == id for a in library.records(db, include_hidden=True)):
            raise HTTPException(404, "Unknown collection entry")
        hidden = set(get(db, "collection_hidden", []))
        if body.hidden:
            hidden.add(id)
        else:
            hidden.discard(id)
        put(db, "collection_hidden", sorted(hidden))
    player.revision += 1
    publish()
    return {"ok": True}


@app.post("/api/admin/records")
@app.put("/api/admin/records/{id}")
async def save(body: RecordInput, id: int | None = None):
    public, private = body.split()
    with Session.begin() as db:
        r = db.get(Record, id) if id else Record()
        if not r:
            raise HTTPException(404, "Unknown record")
        r.public, r.private = public, private
        db.add(r)
        db.flush()
        key = r.id
    player.revision += 1
    publish()
    return {"id": key}


@app.get("/api/admin/search")
async def search(q: str = Query(min_length=2, max_length=150)):
    return await providers.search(q)


@app.get("/api/admin/release/{mbid}")
async def release(mbid: uuid.UUID):
    return await providers.release(str(mbid))


@app.get("/api/admin/history")
def admin_history(offset: int = Query(0, ge=0)):
    with Session() as db:
        return [
            library.row(p, True)
            for p in db.scalars(select(Play).order_by(Play.started.desc()).offset(offset).limit(50))
        ]


@app.put("/api/admin/history/{id}")
async def correct(id: int, body: Correction):
    if player.current and player.current.id == id:
        raise HTTPException(409, "Wait until this track ends")
    with Session.begin() as db:
        p = db.get(Play, id)
        if not p:
            raise HTTPException(404)
        p.track = {**p.track, **body.model_dump(include={"title", "artist", "album", "side"})}
        p.record_id = body.record_id
        if p.record_id:
            r = db.get(Record, p.record_id)
            if not r:
                raise HTTPException(404, "Record not found")
            p.track.update({k: r.public[k] for k in ("art", "genre", "rpm", "year")})
        p.seconds, p.hidden, p.confidence = body.seconds, body.hidden, "manual"
    player.revision += 1
    publish()
    return {"ok": True}


@app.put("/api/admin/maintenance")
def save_maintenance(body: Maintenance):
    try:
        dates = [date.fromisoformat(x.installed) for x in body.styli]
    except ValueError:
        raise HTTPException(422, "Invalid installation date")
    if dates != sorted(dates) or any(x > datetime.now(library.TZ).date() for x in dates):
        raise HTTPException(422, "Use past or current installation dates in order")
    with Session.begin() as db:
        put(db, "care", body.model_dump())
    return body


@app.get("/api/admin/maintenance")
def maintenance():
    with Session() as db:
        care = get(db, "care", Maintenance(styli=[]).model_dump())
        usage = []
        dates = [
            datetime.fromisoformat(x["installed"]).replace(tzinfo=library.TZ).timestamp()
            for x in care["styli"]
        ] + [time.time()]
        for i, s in enumerate(care["styli"]):
            seconds = (
                db.scalar(
                    select(func.sum(Play.seconds)).where(
                        Play.started >= dates[i], Play.started < dates[i + 1]
                    )
                )
                or 0
            )
            hours = max(0, seconds / 3600 + s["offset"])
            usage.append(
                dict(
                    hours=round(hours, 2),
                    remaining=round(max(0, s["lifetime"] - hours), 2),
                    daily=round(hours / max(1, (dates[i + 1] - dates[i]) / 86400), 2),
                )
            )
        return dict(**care, usage=usage)


@app.get("/api/admin/backup")
def download():
    with tempfile.NamedTemporaryFile(delete=False, suffix=".sqlite3") as tmp:
        path = Path(tmp.name)
    backup(path)
    return FileResponse(
        path,
        filename="groove-" + str(date.today()) + ".sqlite3",
        background=BackgroundTask(path.unlink),
    )


@app.get("/api/admin/openapi.json")
def schema():
    return app.openapi()


app.mount("/", StaticFiles(directory=ROOT / "frontend" / "dist", html=True, check_dir=False))
