"""The song library: your titles, tags and favorites, deleting, named loops, where you left off, and corrections to
the tab. (Uploading and reading songs is in server.py.)"""
from __future__ import annotations

import functools
import threading
import uuid
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile

from .. import catalog, config, history, library, progress, recording, trash
from ..reference import GP_EXT, MIDI_EXT
from .common import _float, _int, _safe_name, fail, kept_name, song_path

router = APIRouter()
_importing = threading.Lock()


@functools.lru_cache(maxsize=1000)
def _file_facts(path: str, _mtime: int) -> dict:
    from .. import songfacts
    f = songfacts.facts(Path(path))
    return {k: f[k] for k in ("title", "artist", "bpm", "key", "tuning")}


def file_facts(p: Path) -> dict:
    return _file_facts(str(p), p.stat().st_mtime_ns)


@router.get("/api/library")
def library_all():
    """Every song with what you added to it and how it's going."""
    from .server import songs

    mine, played = library.entries(), {}
    for s in history.songs():                          # newest first; a song's tracks count together
        name = Path(s["path"] or "").name
        x = played.setdefault(name, dict(sessions=0, last_date=s["last_date"], last_score=s["last_score"]))
        x["sessions"] += s["sessions"]
    out = []
    for s in songs():
        try:
            p = song_path(s["name"])
            f, added = file_facts(p), p.stat().st_mtime
        except (HTTPException, FileNotFoundError):         # deleted meanwhile
            continue
        e, h = mine.get(f"song:{s['name']}", {}), played.get(s["name"], {})
        ready = s["readiness"]
        out.append(dict(name=s["name"], ext=s["ext"], private=s.get("private", False), readiness=ready,
                        title=e.get("title") or f["title"], artist=e.get("artist") or f["artist"], bpm=f["bpm"], key=f["key"],
                        tags=e.get("tags", []), favorite=e.get("favorite", False), loops=len(e.get("loops", [])),
                        added=added, sessions=h.get("sessions", 0), last_date=h.get("last_date"), last_score=h.get("last_score"),
                        status="ready" if ready == 100 else "learning" if ready or h.get("sessions") else "new"))
    return dict(songs=out, tags=sorted({t for s in out for t in s["tags"]}, key=str.lower))


@router.put("/api/songs/{name}/details")
def song_details(name: str, body: dict):
    """Your title, artist, tags or favorite for a song; the file keeps its name, and so do its scores."""
    song_path(name)
    return library.set_details(f"song:{_safe_name(name)}", body)


@router.delete("/api/songs/{name}")
def song_delete(name: str):
    """The file and what you added to it go to the trash. Your scores stay in History."""
    p, name = song_path(name), _safe_name(name)
    ref, private = f"song:{name}", p.parent != config.SONGS_DIR
    entry = library.entry(ref)
    try:
        tid = trash.put("song", entry.get("title") or file_facts(p)["title"], ([] if private else [p]) + recording.files(name), name=name,
                        entry=entry, private=private, preset=config.load()["songs"].get(name))
    except FileNotFoundError:
        fail(404, "song_not_found", f"Song '{name}' not found")
    recording.remove(name)
    if private:
        from .. import private_songs
        private_songs.forget(name)
    with config.editing():
        data = config.load()
        if data["songs"].pop(name, None) is not None:
            config.save(data)
    progress.queue_remove(ref)
    library.forget(ref)
    return dict(ok=True, trash=tid)


@router.post("/api/songs/import")
def song_import(file: UploadFile = File(...)):
    """One of a folder's songs. It never replaces one you have: the same file again is skipped, and another one with
    the same name gets a number. → {name, status: added | same}"""
    from ..reference import REFERENCE_EXT, list_tracks
    from .server import _save_upload

    name, folder = kept_name(file.filename), config.SONGS_DIR
    if Path(name).suffix.lower() not in REFERENCE_EXT:
        fail(400, "bad_format", "Unsupported format: upload MIDI, Guitar Pro, MusicXML, a text tab or audio")
    part = folder / f".{uuid.uuid4().hex}{Path(name).suffix.lower()}"
    _save_upload(file, part)
    try:
        if part.suffix in MIDI_EXT | GP_EXT:
            try:
                readable = bool(list_tracks(part))
            except Exception:                       # whatever is wrong inside the file
                readable = False
            if not readable:
                fail(400, "unreadable", "That file can't be read, or has no notes")
        with _importing:                            # the page sends several at once
            data = part.read_bytes()
            for p in folder.iterdir():
                if not p.name.startswith(".") and p.suffix.lower() == part.suffix and p.stat().st_size == len(data) and p.read_bytes() == data:
                    return dict(name=p.name, status="same")
            name = trash.free_name(folder, name)
            part.rename(folder / name)
    finally:
        part.unlink(missing_ok=True)
    return dict(name=name, status="added")


# ---------------------------------------------------------------- the trash
@router.get("/api/trash")
def trash_view():
    return trash.view()


@router.post("/api/trash/{tid}/restore")
def trash_restore(tid: str, name: str | None = None):
    return trash.restore(tid, name and kept_name(name))


@router.delete("/api/trash/{tid}")
def trash_remove(tid: str):
    trash.remove(tid)
    return trash.view()


@router.delete("/api/trash")
def trash_empty():
    trash.empty()
    return trash.view()


# ---------------------------------------------------------------- loops and where you left off
def _known(ref: str) -> str:
    """The ref, if that song or chart exists."""
    kind, _, name = str(ref or "").partition(":")
    if kind == "song":
        song_path(name)
    elif kind == "chart":
        try:
            catalog.get_chart(name)
        except catalog.CatalogError as e:
            fail(404, e.code, str(e), e.params)
    else:
        fail(400, "bad_ref", "Pick a song or a chart")
    return ref


@router.get("/api/loops")
def loops(ref: str):
    return library.loops(ref)


@router.post("/api/loops")
def loop_add(body: dict):
    return library.add_loop(_known(body.get("ref")), body.get("name"), _int(body.get("start_bar")), _int(body.get("end_bar")),
                            str(body.get("track") or "") or None)


@router.delete("/api/loops/{lid}")
def loop_remove(lid: str, ref: str):
    return library.remove_loop(ref, lid)


@router.get("/api/resume")
def resume():
    """What you practiced last, to go on with it: null when there's nothing, or when it was deleted."""
    last = library.last()
    if not last:
        return None
    kind, _, name = last["ref"].partition(":")
    if kind == "chart":
        try:
            c = catalog.get_chart(name)
        except catalog.CatalogError:
            return None
        return dict(last, chart=name, title=c["title"])
    from fastapi import HTTPException
    try:
        p = song_path(name)
    except HTTPException:
        return None
    return dict(last, song=name, title=library.title(last["ref"]) or file_facts(p)["title"])


@router.get("/api/spots")
def spots(ref: str):
    """The changes and passages of a song or chart you keep missing, to practice each one on its own."""
    from .. import repair
    return repair.spots(_known(ref))


# ---------------------------------------------------------------- corrections to the tab
def _whole(name: str, track: str | None):
    from .server import ref_from
    return ref_from(dict(song=name, track=track))


def _edited(name: str, track: str | None) -> dict:
    ed = library.edits(f"song:{name}", track)
    return dict(count=len(ed.get("changed", {})) + len(ed.get("added", {})), grid=ed.get("grid"))


@router.get("/api/songs/{name}/edits")
def edits_get(name: str, track: str | None = None):
    from ..reference import AUDIO_EXT
    p, ref = song_path(name), _whole(name, track)
    return dict(_edited(_safe_name(name), track), audio=p.suffix.lower() in AUDIO_EXT,
                now=dict(bpm=round(60 / ref.grid.beat_len(), 1), first_beat=round(ref.grid.bar_time(1), 3), beats_per_bar=ref.grid.bpb))


@router.post("/api/songs/{name}/edits")
def edits_set(name: str, body: dict):
    """op: change (id and string+fret, or beats: how much later it plays, or length in beats), remove (id),
    add (bar, beat, string, fret, length), grid (bpm, first_beat, beats_per_bar) or reset."""
    from ..reference import AUDIO_EXT
    p, name, track, op = song_path(name), _safe_name(name), str(body.get("track") or "") or None, body.get("op")
    key = f"song:{name}"
    if op == "reset":
        library.reset_edits(key, track)
        return _edited(name, track)
    if op == "grid":
        if p.suffix.lower() not in AUDIO_EXT:
            fail(400, "not_audio", f"'{name}' is not a recording")
        try:
            library.set_grid(key, track, _float(body.get("bpm")), _float(body.get("first_beat")), _int(body.get("beats_per_bar")))
        except (TypeError, ValueError) as e:
            if isinstance(e, library.LibraryError):
                raise
            fail(400, "bad_grid", "Use 20–400 BPM and 1–16 beats per bar")
        return _edited(name, track)
    if op not in ("change", "remove", "add"):
        fail(400, "bad_note", "Unknown correction")
    ref = _whole(name, track)
    nid = body.get("id") if op != "add" else None
    if op == "remove":
        library.edit_note(key, track, ref, str(nid), None)
        return _edited(name, track)
    g = ref.grid
    try:
        patch = {k: body[k] for k in ("string", "fret") if body.get(k) is not None}
        if op == "add":
            bar, beat = int(body.get("bar") or 0), float(body.get("beat") or 1)
            if bar < 1 or not 1 <= beat < g.beats_in_bar(bar) + 1:
                fail(400, "bad_time", "That bar doesn't have that beat")
            at = g.beat_pos(g.bar_time(bar)) + beat - 1
            patch |= dict(s=g.beat_time(at), e=g.beat_time(at + max(0.05, float(body.get("length") or 1))))
        else:
            n = next((x for x in ref.notes if x.id == nid), None)
            if n is None:
                fail(404, "no_note", "That note isn't there any more")
            a, z = g.beat_pos(n.start), g.beat_pos(n.end)
            if body.get("beats"):
                d = float(body["beats"])
                patch |= dict(s=max(0.0, g.beat_time(a + d)), e=g.beat_time(z + d))
            if body.get("length"):
                patch |= dict(s=n.start, e=g.beat_time(a + float(body["length"])))
    except (TypeError, ValueError, OverflowError):
        fail(400, "bad_note", "Say when it plays, its string and its fret")
    library.edit_note(key, track, ref, nid, patch)
    return _edited(name, track)
