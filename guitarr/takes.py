"""Recorded takes in ~/.guitarr/takes: how much room they use, and clearing old ones.

Every listening session keeps what you played as a WAV, so the folder only grows. Nothing is
deleted on its own: you choose to clear takes older than some days from Settings, and they wait in the trash.
"""
from __future__ import annotations

import contextlib
import time

from . import config, takeclick, trash
from .errors import CodedError
from .reference import AUDIO_EXT

DAY = 86400
AGES = (7, 30, 90, 0)          # days; 0 means every take


def files():
    """The takes: recorded here (WAV) or uploaded (any audio format)."""
    d = config.TAKES_DIR
    return sorted(p for p in d.iterdir() if p.suffix.lower() in AUDIO_EXT and not p.name.startswith(".")) if d.is_dir() else []


def _stats():
    for p in files():
        with contextlib.suppress(FileNotFoundError):              # deleted meanwhile
            yield p, p.stat()


def usage(now: float | None = None) -> dict:
    now = time.time() if now is None else now
    rows = [(st.st_mtime, st.st_size) for _, st in _stats()]
    older = {str(days): dict(count=sum(1 for m, _ in rows if now - m > days * DAY),
                             bytes=sum(s for m, s in rows if now - m > days * DAY)) for days in AGES}
    return dict(count=len(rows), bytes=sum(s for _, s in rows), older=older)


def cleanup(days, now: float | None = None) -> dict:
    """Takes (and their click files) older than `days` go to the trash; 0 means all of them."""
    try:
        days = int(days)
    except (TypeError, ValueError, OverflowError):
        days = None
    if days not in AGES:
        raise CodedError("bad_days", "Choose how old the takes to delete are")
    now = time.time() if now is None else now
    gone, freed = [], 0
    for p, st in _stats():
        if now - st.st_mtime <= days * DAY:
            continue
        freed += st.st_size
        gone.append(p)
    if gone:
        clicks = [c for c in map(takeclick.click_path, gone) if c.exists()]
        try:
            trash.put("takes", gone[0].name, gone + clicks, count=len(gone))
        except FileNotFoundError:                                 # another request is doing it
            gone, freed = [], 0
    return dict(deleted=len(gone), freed=freed, **usage(now))
