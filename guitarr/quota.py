"""How much each user of the web service can keep: the files in their folder (songs, takes, impulse
responses, backups' safety copies). The local app has no limit.

    GUITARR_QUOTA_MB (1000)
"""
from __future__ import annotations

import contextlib
import os
import stat
import threading
import time
from pathlib import Path

from . import config, store
from .errors import CodedError

MB = 1024 * 1024


def limit_bytes() -> int:
    return int(float(os.environ.get("GUITARR_QUOTA_MB") or 1000) * MB)


SHOWN_FOR_S = 60          # a folder's size shown on a page may be this old; the check on keeping a file never is
_sizes: dict[str, tuple[float, int]] = {}
_guard = threading.Lock()


def folder_bytes(home: Path, fresh: bool = True) -> int:
    """The bytes of the files in a folder (walked: exact), or a size walked less than SHOWN_FOR_S ago."""
    key = str(home)
    if not fresh:
        with _guard:
            hit = _sizes.get(key)
        if hit and time.monotonic() - hit[0] < SHOWN_FOR_S:
            return hit[1]
    n = 0
    for folder, _, files in os.walk(home):
        for f in files:
            with contextlib.suppress(OSError):                  # another request deleted or renamed it meanwhile
                st = os.lstat(os.path.join(folder, f))
                n += st.st_size if stat.S_ISREG(st.st_mode) else 0
    with _guard:
        _sizes[key] = (time.monotonic(), n)
    return n


def used_bytes() -> int:
    return folder_bytes(config.HOME)


def usage() -> dict | None:
    """{used_mb, quota_mb} as a web service, else None (for showing: it may be a minute old)."""
    if not store.in_db():
        return None
    return dict(used_mb=round(folder_bytes(config.HOME, fresh=False) / MB, 1), quota_mb=round(limit_bytes() / MB))


def check(adding: int = 0) -> None:
    """Refuses to keep `adding` more bytes over the quota (web service only)."""
    if store.in_db() and used_bytes() + max(0, adding) > limit_bytes():
        raise CodedError("quota_exceeded", f"Your space is full ({round(limit_bytes() / MB)} MB): "
                                           "delete takes or songs you don't need, and empty the trash")
