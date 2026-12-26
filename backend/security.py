import asyncio
import os
import secrets
import time
from collections import defaultdict, deque
from urllib.parse import urlsplit

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from .db import DEMO
from .schema import Login

ORIGIN = os.getenv("GROOVE_ORIGIN", "http://127.0.0.1:8000").rstrip("/")
SECURE = ORIGIN.startswith("https://")
COOKIE = "__Host-groove" if SECURE else "groove_local"
TOKEN = os.getenv("DEVICE_TOKEN", "")
HASH = os.getenv("ADMIN_HASH", "")
sessions = {}
limits = defaultdict(deque)
login_lock = asyncio.Lock()


def check():
    parsed = urlsplit(ORIGIN)
    if not parsed.hostname or parsed.username or parsed.path or parsed.query or parsed.fragment:
        raise RuntimeError("Set the exact site origin without a path or credentials")
    if not SECURE and not (
        parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost")
    ):
        raise RuntimeError("HTTPS is required outside loopback")
    if DEMO and SECURE:
        raise RuntimeError("Demo mode is local only")
    if not DEMO and (len(TOKEN) < 32 or not HASH.startswith("$argon2id$")):
        raise RuntimeError("Run python -m ops.configure and load the environment file")


def limited(key, count, period=60):
    now = time.monotonic()
    q = limits[key]
    while q and q[0] < now - period:
        q.popleft()
    if len(q) >= count:
        return True
    q.append(now)
    if len(limits) > 4096:
        for k in list(limits):
            if not limits[k] or limits[k][-1] < now - 600:
                limits.pop(k)
    return False


def authorized(req):
    return not DEMO and sessions.get(req.cookies.get(COOKIE, ""), 0) > time.monotonic()


async def guard(req: Request, call):
    path = req.url.path
    ip = req.client.host if req.client else "unknown"
    private = path.startswith("/api/admin")
    pi = path.startswith("/api/pi/")
    if path.startswith("/api/"):
        if req.headers.get("origin") not in (None, ORIGIN):
            return JSONResponse({"detail": "Origin denied"}, 403)
        if limited((ip, "pi" if pi else "public"), 600 if pi else 240):
            return JSONResponse({"detail": "Rate limited"}, 429)
        if pi and (
            DEMO
            or not secrets.compare_digest(
                req.headers.get("authorization", "").encode(), ("Bearer " + TOKEN).encode()
            )
        ):
            return JSONResponse({"detail": "Unauthorized"}, 401)
        if private:
            if path != "/api/admin/login" and not authorized(req):
                return JSONResponse({"detail": "Sign in required"}, 401)
            if req.method != "GET" and req.headers.get("x-groove") != "1":
                return JSONResponse({"detail": "Missing request header"}, 403)
        if req.method not in ("GET", "HEAD"):
            limit = 6100000 if path == "/api/admin/art" else 150000
            length = req.headers.get("content-length", "")
            if not length.isdecimal() or len(length) > 10 or int(length) > limit:
                return JSONResponse({"detail": "Invalid body size"}, 413)
    response = await call(req)
    if path.startswith("/api/") and not path.startswith("/api/art/"):
        response.headers["Cache-Control"] = "no-store"
    response.headers.update(
        {
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
            "Permissions-Policy": "microphone=(), camera=(self)",
            "Content-Security-Policy": "default-src 'self'; img-src 'self' https://coverartarchive.org https://*.archive.org https://*.mzstatic.com data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; media-src 'self' blob:; connect-src 'self' https://accounts.spotify.com https://api.spotify.com "
            + ORIGIN.replace("http", "ws", 1),
        }
    )
    return response


async def login(req: Request, body: Login):
    if DEMO:
        raise HTTPException(403, "Admin is disabled in demo mode")
    if limited((req.client.host, "login"), 6, 300):
        raise HTTPException(429, "Too many attempts. Try again in five minutes.")
    async with login_lock:
        try:
            await asyncio.to_thread(PasswordHasher().verify, HASH, body.password)
        except (VerificationError, InvalidHashError):
            raise HTTPException(401, "Invalid password")
    now = time.monotonic()
    key = secrets.token_urlsafe(48)
    for old, expiry in list(sessions.items()):
        if expiry <= now:
            sessions.pop(old)
    sessions[key] = now + 43200
    res = JSONResponse({"ok": True})
    res.set_cookie(COOKIE, key, secure=SECURE, httponly=True, samesite="strict", max_age=43200)
    return res


def logout(req: Request):
    sessions.pop(req.cookies.get(COOKIE, ""), None)
    res = JSONResponse({"ok": True})
    res.delete_cookie(COOKIE, secure=SECURE, httponly=True, samesite="strict")
    return res
