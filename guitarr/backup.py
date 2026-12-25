"""Backup and restore of your guitarr data (~/.guitarr) as a zip file.

What goes in: settings, progress, practice plan, tone rig presets, history, your songs and
charts, the strums recorded to fit the judge to your guitars, the recordings you attached to your songs, your layered recordings, and the impulse responses you uploaded. Recorded takes are optional (they can be big).
The transcription cache is never included: it is rebuilt when needed.

Restoring replaces the files that are in the backup and keeps a copy of what was there
first, in ~/.guitarr/backups/. The zip is the same for the local app and the web service (where
settings, progress, history and charts are in the database), so a backup moves between them.
"""
from __future__ import annotations

import io
import json
import shutil
import tomllib
import uuid
import zipfile
import zlib
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from . import __version__, catalog, config, history, store
from .errors import CodedError

FILES = tuple(store.FILES.values())       # documents (store.py)
LISTS = ("setlists.json", "layers.json")  # these are lists; the rest, objects
DIRS = ("history", "songs", "charts", "irs", "strums", "recordings", "layers")
DISK_DIRS = ("songs", "irs", "strums", "recordings", "layers")    # files in your folder either way
OPTIONAL_DIRS = ("takes",)
MANIFEST = "guitarr-backup.json"
MAX_ENTRIES = 1_000_000            # one per practice session and take: years of them
MAX_DOC = 64 * 1024 ** 2           # the biggest document, session or chart: these are read in memory


class BackupError(CodedError):
    pass


def _dump(data, toml: bool = False) -> bytes:
    return (config.to_toml(data) if toml else json.dumps(data, ensure_ascii=False, indent=1)).encode()


def _members(takes: bool):
    """(name in the zip, bytes or a file)."""
    for name, file in store.FILES.items():
        data = store.read(name)
        if data is not None:
            yield file, _dump(data, file.endswith(".toml"))
    for sid, name, data in history.export():
        yield f"history/{sid}/{name}", _dump(data)
    for cid, text in catalog.user_charts().items():
        yield f"charts/{cid}.txt", text.encode()
    home = config.HOME
    for d in DISK_DIRS + (OPTIONAL_DIRS if takes else ()):
        root = home / d
        if root.is_dir():
            for p in sorted(root.rglob("*")):
                if p.is_file() and not p.is_symlink() and not p.name.startswith("."):      # nor one on its way in
                    yield p.relative_to(home).as_posix(), p


def create(takes: bool = False) -> bytes:
    buf = io.BytesIO()
    write(buf, takes)
    return buf.getvalue()


def write(target: Path | BinaryIO, takes: bool = False) -> None:
    """The backup straight to a file: with years of takes it doesn't fit in memory."""
    # not strict: a zip can't say a file is from before 1980, and some songs are (copied from an old disk)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as z:
        names = []
        for arc, src in _members(takes):
            if isinstance(src, bytes):
                z.writestr(arc, src)
            else:
                try:
                    z.write(src, arc)
                except FileNotFoundError:                 # deleted meanwhile
                    continue
            names.append(arc)
        z.writestr(MANIFEST, json.dumps(dict(app="guitarr", version=__version__, takes=takes,
                                             created=datetime.now().isoformat(timespec="seconds"),
                                             files=len(names)), indent=1))


KEEP_SAFETY = 3


def filename() -> str:
    return f"guitarr-backup-{datetime.now():%Y-%m-%d}.zip"


def _allowed(name: str) -> bool:
    p = PurePosixPath(name)
    if p.is_absolute() or ".." in p.parts or not p.parts or "\\" in name:
        return False
    if len(p.parts) == 1:
        return p.name in FILES
    return p.parts[0] in DIRS + OPTIONAL_DIRS


def _open(src: bytes | BinaryIO) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(src) if isinstance(src, bytes) else src)


def unpacked_size(src: bytes | BinaryIO) -> int:
    """The bytes a backup's files take once restored (0 when it isn't a zip: restore says why)."""
    try:
        with _open(src) as z:
            return sum(i.file_size for i in z.infolist() if not i.is_dir())
    except zipfile.BadZipFile:
        return 0


def restore(src: bytes | BinaryIO) -> dict:
    """`src`: the zip, or a file open on it. All of it is read once first: a damaged one is refused with nothing changed."""
    try:
        z = _open(src)
    except zipfile.BadZipFile:
        raise BackupError("bad_backup", "That file is not a guitarr backup") from None
    with z:
        if MANIFEST not in z.namelist():
            raise BackupError("bad_backup", "That file is not a guitarr backup")
        entries = [i for i in z.infolist() if not i.is_dir() and i.filename != MANIFEST]
        bad = [i.filename for i in entries if not _allowed(i.filename)]
        if bad:
            raise BackupError("bad_backup", f"Unexpected file in the backup: {bad[0]}")
        home = config.HOME
        home.mkdir(parents=True, exist_ok=True)
        if len(entries) > MAX_ENTRIES or sum(i.file_size for i in entries) > shutil.disk_usage(home).free:
            raise BackupError("backup_too_big", "The backup is too big")
        for info in entries:
            try:
                _read(z, info)
            except (ValueError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError) as e:
                raise BackupError("bad_backup", f"Unreadable file in the backup: {info.filename}") from e
        safety = _safety_copy(takes=any(i.filename.startswith("takes/") for i in entries))
        docs = {file: name for name, file in store.FILES.items()}
        for info in entries:
            parts, value = PurePosixPath(info.filename).parts, _read(z, info, check=False)
            if len(parts) == 1:
                store.write(docs[parts[0]], value)
            elif parts[0] == "history":
                history.restore_session(parts[1], parts[2], value)
            elif parts[0] == "charts":
                catalog.restore_chart(parts[1][:-4], value)
            else:
                target = home / Path(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.with_name(f".{uuid.uuid4().hex}.part")
                try:
                    with z.open(info) as f, open(tmp, "wb") as dst:
                        shutil.copyfileobj(f, dst, 1 << 20)
                    tmp.replace(target)
                finally:
                    tmp.unlink(missing_ok=True)
    return dict(restored=len(entries), safety_copy=safety.name if safety else None)


def _read(z: zipfile.ZipFile, info: zipfile.ZipInfo, check: bool = True):
    """A document, session or chart of the backup (ValueError when it isn't what it should be). Any other file is only read
    to the end, which says if it's whole."""
    parts = PurePosixPath(info.filename).parts
    if parts[0] in DISK_DIRS + OPTIONAL_DIRS:
        if check:
            with z.open(info) as f:
                while f.read(1 << 20):
                    pass
        return None
    if info.file_size > MAX_DOC:
        raise ValueError(info.filename)
    text = z.read(info).decode("utf-8")
    if parts[0] == "charts" and len(parts) == 2 and parts[1].endswith(".txt"):
        return text
    if len(parts) != 1 and not (parts[0] == "history" and len(parts) == 3):
        raise ValueError(info.filename)
    value = tomllib.loads(text) if parts[0].endswith(".toml") else json.loads(text)
    if not isinstance(value, list if parts[0] in LISTS else dict):
        raise ValueError(info.filename)
    return value


def _safety_copy(takes: bool) -> Path | None:
    """What you had before restoring, in ~/.guitarr/backups/ (your takes too when the backup brings some)."""
    if not any(True for _ in _members(takes)):
        return None
    folder = config.HOME / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"before-restore-{datetime.now():%Y-%m-%d-%H%M%S}.zip"
    part = path.with_suffix(".part")
    try:
        write(part, takes)
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)
    for old in sorted(folder.glob("before-restore-*.zip"))[:-KEEP_SAFETY]:   # they hold every take: keep the last few
        old.unlink(missing_ok=True)
    return path
