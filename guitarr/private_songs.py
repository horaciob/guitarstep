"""Songs kept in your browser (web service): scores you upload (MIDI, Guitar Pro, MusicXML, tab) stay in the
browser that has them, and the server never saves them, not in your folder, the database or a backup.

The browser hands them over when the app opens, and the server holds them in memory while you use them: a
file in a RAM folder (/dev/shm on Linux) that the readers can open like any song. They go when you haven't
used them for a while, when the server restarts, or when the browser says to forget one. If one is missing
(another replica, a restart), the API answers `song_not_loaded` and the page hands it over again.

Audio recordings aren't kept here: transcribing one is a job for a worker, a different process.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import threading
import time
from pathlib import Path

from . import config
from .errors import CodedError
from .gp import GP_EXT
from .importers import MUSICXML_EXT, TAB_EXT

EXT = {".mid", ".midi", ".txt"} | GP_EXT | MUSICXML_EXT | TAB_EXT
MAX_BYTES = 5 * 1024 * 1024           # a score is small; this keeps memory in check
MAX_SONGS = 100                        # per user
IDLE_S = 12 * 3600                     # unused this long: forgotten

_guard = threading.Lock()
_used: dict[tuple[str, str], float] = {}          # (user id, name) -> last used (monotonic)


def _root() -> Path:
    shm = Path("/dev/shm")
    base = shm if shm.is_dir() and os.access(shm, os.W_OK) else Path(tempfile.gettempdir())
    return base / f"guitarr-private-{os.getpid()}"


def _dir() -> Path:
    uid = config.user_id()
    if uid is None:
        raise CodedError("not_a_service", "Songs kept in the browser exist only in the web service")
    return _root() / uid


def _safe(name: str) -> str:
    n = Path(str(name or "")).name
    if not n or n.startswith(".") or Path(n).suffix.lower() not in EXT:
        raise CodedError("bad_format", "Keep scores in the browser: MIDI, Guitar Pro, MusicXML or a text tab")
    return n


def put(name: str, data: bytes) -> str:
    """Holds a song the browser handed over; returns its name (a .txt tab becomes .tab)."""
    name = _safe(name)
    if len(data) > MAX_BYTES:
        raise CodedError("song_too_big", "That file is too big for a score")
    if Path(name).suffix.lower() == ".txt":
        name = Path(name).stem + ".tab"
    d = _dir()
    with _guard:
        _tidy()
        mine = [k for k in _used if k[0] == config.user_id()]
        if (config.user_id(), name) not in _used and len(mine) >= MAX_SONGS:
            raise CodedError("too_many_songs", "Too many songs kept in this browser")
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / f".{name}.part"
        tmp.write_bytes(data)
        tmp.replace(d / name)
        _used[(config.user_id(), name)] = time.monotonic()
    return name


def path(name: str) -> Path | None:
    """Where a song handed over by the browser can be read now, or None if the server doesn't have it."""
    try:
        name = _safe(name)
        p = _dir() / name
    except CodedError:
        return None
    with _guard:
        if (config.user_id(), name) not in _used or not p.exists():
            return None
        _used[(config.user_id(), name)] = time.monotonic()
    return p


def names() -> list[str]:
    uid = config.user_id()
    with _guard:
        _tidy()
        return sorted(n for u, n in _used if u == uid)


def forget(name: str) -> None:
    name = _safe(name)
    with _guard:
        _used.pop((config.user_id(), name), None)
        (_dir() / name).unlink(missing_ok=True)


def forget_all() -> None:
    """Everything of the current user (signing out)."""
    uid = config.user_id()
    if uid is None:
        return
    with _guard:
        for k in [k for k in _used if k[0] == uid]:
            del _used[k]
        shutil.rmtree(_root() / uid, ignore_errors=True)


def _tidy() -> None:
    """Forgets what wasn't used for IDLE_S (holding _guard)."""
    now = time.monotonic()
    for (uid, name), at in list(_used.items()):
        if now - at > IDLE_S:
            del _used[(uid, name)]
            (_root() / uid / name).unlink(missing_ok=True)


def clear() -> None:
    """At startup and exit: nothing from before is kept."""
    with _guard:
        _used.clear()
    shutil.rmtree(_root(), ignore_errors=True)
