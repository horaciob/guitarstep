"""What the server's parts share: the static folder, errors, whether it's the web service, and the guard
that refuses requests from other sites."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import HTTPException

from .. import accounts, catalog, config, db, jobs

STATIC = Path(__file__).parent / "static"


def fail(status: int, code: str, message: str):
    raise HTTPException(status, detail=dict(code=code, message=message))


def service() -> bool:
    return db.enabled()


def session_cookie(scope: dict) -> str | None:
    """The sign-in cookie of a request or websocket (its ASGI scope)."""
    from http.cookies import SimpleCookie
    for k, v in scope.get("headers") or []:
        if k == b"cookie":
            c = SimpleCookie()
            try:
                c.load(v.decode("latin-1"))
            except Exception:
                return None
            m = c.get(accounts.COOKIE)
            return m.value if m else None
    return None


# The server only answers its own page. Any website open in the browser can send requests to
# 127.0.0.1, so a request from another origin (or, on loopback, for another host name: DNS
# rebinding) is refused before it can restore a backup, start the microphone or change settings.
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}
ALLOWED_HOSTS: set[str] | None = set(LOOPBACK_HOSTS)      # None: any host name (bound to the network)
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def host_name(host: str) -> str:
    host = host.strip().lower()
    if host.startswith("["):                               # [::1]:8765
        return host[1:host.find("]")] if "]" in host else host
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def request_allowed(scope: dict) -> bool:
    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
    host = headers.get("host", "")
    if ALLOWED_HOSTS is not None and host_name(host) not in ALLOWED_HOSTS:
        return False
    origin = headers.get("origin")
    if origin is None:                                     # not a browser page (curl, the CLI, tests)
        return True
    unsafe = scope["type"] == "websocket" or scope.get("method", "GET") not in SAFE_METHODS
    if not unsafe:
        return True
    from urllib.parse import urlsplit
    return origin != "null" and urlsplit(origin).netloc.lower() == host.lower()


class SameOriginOnly:
    def __init__(self, app_):
        self.app = app_

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket") and not request_allowed(scope):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            body = json.dumps(dict(detail=dict(code="forbidden_origin", message="Requests from other sites are not allowed"))).encode()
            await send({"type": "http.response.start", "status": 403,
                        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)


# ---------------------------------------------------------------- request helpers
def _safe_name(name: str) -> str:
    n = Path(name or "").name
    if not n or n.startswith("."):
        fail(400, "bad_filename", "Invalid file name")
    return n


def song_path(name: str) -> Path:
    p = config.SONGS_DIR / _safe_name(name)
    if p.exists():
        return p
    if service() and not jobs.in_job():  # a song kept in the browser: this process holds it while it's used
        from .. import private_songs
        kept = private_songs.path(name)
        if kept is not None:
            return kept
        fail(404, "song_not_loaded", f"Song '{name}' not found")   # the page hands it over again if it has it
    fail(404, "song_not_found", f"Song '{name}' not found")


def take_path(name: str) -> Path:
    p = config.TAKES_DIR / _safe_name(name)
    if not p.exists():
        fail(404, "take_not_found", f"Take '{name}' not found")
    return p


def _int(v):
    return int(v) if v not in (None, "", "null") else None


def _float(v):
    return float(v) if v not in (None, "", "null") else None


def _catalog(fn, *a):
    try:
        return fn(*a)
    except catalog.CatalogError as e:
        fail(400, "catalog", str(e))
