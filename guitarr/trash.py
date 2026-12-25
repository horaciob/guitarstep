"""What you delete waits here for 30 days: songs (with their title, loops and corrections), charts and takes. One folder
per deletion, trash/<id>/, with its files and item.json. Bringing something back never replaces what's there now.

A score kept in the browser (web service) was never on the server: here goes only what you added to it, and the
browser keeps the file (lib/private-songs.js)."""
from __future__ import annotations

import json
import re
import shutil
import time
import uuid
from pathlib import Path

from . import catalog, config, library, recording, store, takeclick
from .errors import CodedError

_lock = store.Lock("trash")
DAYS = 30
ITEM = "item.json"


def _root() -> Path:
    return config.HOME / "trash"


def _dir(tid: str) -> Path:
    d = _root() / tid
    if not re.fullmatch(r"[0-9a-f]{12}", tid) or not (d / ITEM).is_file():
        raise CodedError("not_in_trash", "That isn't in the trash any more")
    return d


def free_name(folder: Path, name: str) -> str:
    """`name`, or "name (2)", "name (3)"… when there's already one."""
    p, k = Path(name), 2
    while (folder / name).exists():
        name = f"{p.stem} ({k}){p.suffix}"
        k += 1
    return name


def put(kind: str, title: str, files: list[Path] = (), **data) -> str:
    """Moves `files` here; returns the id to bring them back with. FileNotFoundError when the first one is gone
    (deleted twice at once: a double click, two tabs)."""
    purge()
    tid = uuid.uuid4().hex[:12]
    d = _root() / tid
    with _lock:
        if files:
            files[0].stat()
        files = [p for p in files if p.exists()]
        size = sum(p.stat().st_size for p in files)
        d.mkdir(parents=True)
        config.write_json(d / ITEM, dict(id=tid, kind=kind, title=title, at=time.time(), bytes=size, files=[p.name for p in files], **data))
        for p in files:
            p.rename(d / p.name)
    return tid


def _items() -> list[dict]:
    out = []
    for p in _root().glob(f"*/{ITEM}"):
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return sorted(out, key=lambda x: -x["at"])


def purge(now: float | None = None) -> None:
    for x in _items():
        if (now or time.time()) - x["at"] > DAYS * 86400:
            shutil.rmtree(_root() / x["id"], ignore_errors=True)


def view() -> dict:
    purge()
    items = _items()
    return dict(days=DAYS, bytes=sum(x["bytes"] for x in items), items=[
        dict(id=x["id"], kind=x["kind"], name=x.get("name"), title=x["title"], at=x["at"], bytes=x["bytes"], private=x.get("private", False), count=x.get("count", 1),
             days_left=max(0, int(DAYS - (time.time() - x["at"]) / 86400))) for x in items])


def restore(tid: str, name: str | None = None) -> dict:
    """`name`: the one a score kept in the browser gets there (only the browser knows which are taken)."""
    with _lock:
        d = _dir(tid)
        x = json.loads((d / ITEM).read_text(encoding="utf-8"))
        name = x.get("private") and name or x.get("name")
        if x["kind"] == "chart":
            with catalog.saving:
                name = catalog.free_id(name)
                catalog.restore_chart(name, x["text"])
        elif x["kind"] == "song":
            if not x.get("private"):
                name = free_name(config.SONGS_DIR, name)
                config.SONGS_DIR.mkdir(parents=True, exist_ok=True)
                (d / x["files"].pop(0)).rename(config.SONGS_DIR / name)
            if x["files"] and not recording.files(name):      # its recording
                to = recording.folder(name)
                to.mkdir(parents=True, exist_ok=True)
                for f in x["files"]:
                    (d / f).replace(to / f)
            library.adopt(f"song:{name}", x.get("entry") or {})
            if x.get("preset"):
                with config.editing():
                    data = config.load()
                    data["songs"].setdefault(name, x["preset"])
                    config.save(data)
        else:
            config.TAKES_DIR.mkdir(parents=True, exist_ok=True)
            for f in (d / f for f in x["files"] if not f.endswith(takeclick.SUFFIX)):
                if f.is_file():
                    to = config.TAKES_DIR / free_name(config.TAKES_DIR, f.name)
                    if takeclick.click_path(f).is_file():
                        takeclick.click_path(f).rename(takeclick.click_path(to))
                    f.rename(to)
        shutil.rmtree(d, ignore_errors=True)
    return dict(kind=x["kind"], name=name, private=x.get("private", False))


def remove(tid: str) -> None:
    with _lock:
        shutil.rmtree(_dir(tid))


def empty() -> None:
    with _lock:
        for x in _items():
            shutil.rmtree(_root() / x["id"], ignore_errors=True)
