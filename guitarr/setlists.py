"""Setlists: songs and charts in the order you'll play them, stored in ~/.guitarr/setlists.json.

Each item is a chart (by id) or an uploaded song (by file name). When two items in a row need different
tunings, the setlist says so, so you can reorder or plan a retune.
"""
from __future__ import annotations

import uuid
from pathlib import Path

from . import catalog, config, store

_lock = store.Lock("setlists")   # one read-modify-write at a time (across processes as a web service)
MAX_ITEMS = 60


class SetlistError(ValueError):
    pass


def path():
    return store.path("setlists")


def _read() -> list[dict]:
    d = store.read("setlists")
    return d if isinstance(d, list) else []


def _write(data: list[dict]) -> None:
    store.write("setlists", data)


def all_lists() -> list[dict]:
    with _lock:
        return _read()


def _name(data: list[dict], name, but: str | None = None) -> str:
    name = str(name or "").strip()
    if not name:
        raise SetlistError("empty_name")
    if len(name) > 80:
        raise SetlistError("long_name")
    if any(s["name"].casefold() == name.casefold() and s["id"] != but for s in data):
        raise SetlistError("duplicate_name")
    return name


def create(name: str) -> dict:
    with _lock:
        data = _read()
        name = _name(data, name)
        s = dict(id=uuid.uuid4().hex[:10], name=name, items=[])
        data.append(s)
        _write(data)
        return s


def get(sid: str) -> dict:
    with _lock:
        s = next((x for x in _read() if x["id"] == sid), None)
    if s is None:
        raise SetlistError("no_setlist")
    return s


def update(sid: str, items: list[dict] | None = None, name: str | None = None, note: str | None = None) -> dict:
    """Replaces the items (in order), the name and/or the note (a teacher's words for an assignment)."""
    with _lock:
        data = _read()
        s = next((x for x in data if x["id"] == sid), None)
        if s is None:
            raise SetlistError("no_setlist")
        if name is not None:
            s["name"] = _name(data, name, sid)
        if note is not None:
            s["note"] = str(note).strip()[:2000]
        if items is not None:
            clean = []
            for it in items[:MAX_ITEMS] if isinstance(items, list) else [None]:
                kind, ref = (it.get("kind"), str(it.get("id") or "")) if isinstance(it, dict) else (None, "")
                if kind not in ("chart", "song") or not ref or len(ref) > 300 or kind == "song" and (ref != Path(ref).name or ref.startswith(".")):
                    raise SetlistError("bad_item")
                clean.append(dict(kind=kind, id=ref))
            s["items"] = clean
        _write(data)
        return s


def delete(sid: str) -> None:
    with _lock:
        data = _read()
        if not any(x["id"] == sid for x in data):
            raise SetlistError("no_setlist")
        _write([x for x in data if x["id"] != sid])


def tuning_of(item: dict) -> str:
    """The tuning an item needs: a chart's `tuning:` header, a song file's own tuning, or standard."""
    if item["kind"] == "chart":
        try:
            return catalog.get_chart(item["id"]).get("tuning") or "standard"
        except catalog.CatalogError:
            return "standard"
    from . import private_songs, songfacts

    name = Path(item["id"]).name
    p = config.SONGS_DIR / name
    if not p.is_file():
        p = private_songs.path(name)              # as a web service: kept in your browser, handed over
    return (songfacts.facts(p).get("tuning") if p else None) or "standard"


def warnings(items: list[dict]) -> list[dict]:
    """[{index, from, to}] for every item whose tuning differs from the one before it."""
    out, prev = [], None
    for i, it in enumerate(items):
        tun = tuning_of(it)
        if prev is not None and tun != prev:
            out.append(dict(index=i, **{"from": prev, "to": tun}))
        prev = tun
    return out
