"""What you add to your songs: a title and tags of your own, favorites, named loops, corrections to the tab, and where
you left off. One document (`songs`); the files themselves are never changed, so scores and progress stay with them.

A song is "song:<file>" and a chart "chart:<id>", as in the practice plan."""
from __future__ import annotations

import uuid
from copy import deepcopy

from . import config, store
from .core import Note, Reference
from .errors import CodedError

_lock = store.Lock("songs")
MAX_TAGS, MAX_LOOPS, MAX_EDITS = 12, 60, 5000
PASS_SCORE = 90                            # a pass this good counts for a loop's record tempo
MAX_FRET = 24


class LibraryError(CodedError):
    pass


def _read() -> dict:
    d = store.read("songs") or {}
    d.setdefault("songs", {})
    return d


def _entry(d: dict, ref: str) -> dict:
    if not ref.startswith(("song:", "chart:")) or len(ref) > 400:
        raise LibraryError("bad_ref", "Pick a song or a chart")
    return d["songs"].setdefault(ref, {})


def entry(ref: str) -> dict:
    return _read()["songs"].get(ref, {})


def entries() -> dict[str, dict]:
    return _read()["songs"]


def title(ref: str) -> str | None:
    return entry(ref).get("title")


# ---------------------------------------------------------------- title, artist, tags, favorite
def set_details(ref: str, body: dict) -> dict:
    """Changes only what `body` brings; an empty title or artist goes back to the file's."""
    with _lock:
        d = _read()
        e = _entry(d, ref)
        for k in ("title", "artist"):
            if k in body:
                v = " ".join(str(body[k] or "").split())
                if len(v) > 120:
                    raise LibraryError(f"long_{k}", "Use 120 characters or fewer")
                e.pop(k, None)
                if v:
                    e[k] = v
        if "tags" in body:
            raw = body["tags"] if isinstance(body["tags"], list) else str(body["tags"] or "").split(",")
            tags = list({t.lower(): t for t in (" ".join(str(x).split())[:30] for x in raw) if t}.values())
            if len(tags) > MAX_TAGS:
                raise LibraryError("too_many_tags", f"Use {MAX_TAGS} tags or fewer")
            e["tags"] = tags
        if "favorite" in body:
            e["favorite"] = bool(body["favorite"])
        store.write("songs", d)
        return deepcopy(e)


def forget(ref: str) -> None:
    """The song was deleted: its title, loops and corrections go too."""
    with _lock:
        d = _read()
        d["songs"].pop(ref, None)
        if (d.get("last") or {}).get("ref") == ref:
            d.pop("last")
        store.write("songs", d)


def adopt(ref: str, saved: dict) -> None:
    """The song came back from the trash with what you had added to it."""
    with _lock:
        d = _read()
        _entry(d, ref)
        d["songs"][ref] = {**saved, **d["songs"][ref]}
        store.write("songs", d)


# ---------------------------------------------------------------- loops with a name
def loops(ref: str) -> list[dict]:
    return sorted(entry(ref).get("loops", []), key=lambda x: (x["start_bar"], x["end_bar"], x["name"]))


def add_loop(ref: str, name: str, start_bar: int | None, end_bar: int | None, track: str | None = None) -> list[dict]:
    name = " ".join(str(name or "").split())[:60]
    if not start_bar or not end_bar or not 1 <= start_bar <= end_bar:
        raise LibraryError("bad_bars", "Pick the bars first")
    if not name:
        raise LibraryError("empty_name", "Give it a name")
    with _lock:
        d = _read()
        ls = _entry(d, ref).setdefault("loops", [])
        if any(x["name"].lower() == name.lower() for x in ls):
            raise LibraryError("duplicate_name", "There's already a loop with that name")
        if len(ls) >= MAX_LOOPS:
            raise LibraryError("too_many_loops", f"Keep {MAX_LOOPS} loops or fewer per song")
        ls.append(dict(id=uuid.uuid4().hex[:10], name=name, start_bar=start_bar, end_bar=end_bar, track=track))
        store.write("songs", d)
    return loops(ref)


def remove_loop(ref: str, lid: str) -> list[dict]:
    with _lock:
        d = _read()
        e = d["songs"].get(ref, {})
        if e.get("loops"):
            e["loops"] = [x for x in e["loops"] if x["id"] != lid]
            store.write("songs", d)
    return loops(ref)


# ---------------------------------------------------------------- where you left off
def started(ref: str, *, track: str | None, start_bar: int | None, end_bar: int | None, mode: str, speed: float) -> None:
    with _lock:
        d = _read()
        _entry(d, ref)
        d["last"] = dict(ref=ref, track=track, start_bar=start_bar, end_bar=end_bar, mode=mode, speed=round(speed, 3),
                         at=config.now().isoformat(timespec="seconds"))
        store.write("songs", d)


def finished(ref: str, *, track: str | None, start_bar: int | None, end_bar: int | None, mode: str, report: dict) -> None:
    """After a session: the tempo it ended at, to go on from there, and the records of the loop with those bars."""
    passes = [p for p in report.get("passes") or [] if p.get("score") is not None]
    if not passes and report["summary"].get("score") is not None:
        passes = [dict(speed=report.get("speed"), score=report["summary"]["score"])]
    if not passes:
        return
    clean = [p["speed"] for p in passes if p.get("speed") and p["score"] >= PASS_SCORE]
    with _lock:
        d = _read()
        last = d.get("last")
        if last and last["ref"] == ref and passes[-1].get("speed") and mode == "tempo":
            last["speed"] = passes[-1]["speed"]
        for x in _entry(d, ref).get("loops", []):
            if (x["start_bar"], x["end_bar"]) != (start_bar, end_bar) or (x.get("track") or None) != (track or None):
                continue
            x["times"] = x.get("times", 0) + len(passes)
            x["best_score"] = max(x.get("best_score", 0), round(max(p["score"] for p in passes)))
            if mode == "tempo":
                x["speed"] = passes[-1].get("speed") or x.get("speed")
                if clean:
                    x["best_speed"] = max(x.get("best_speed", 0), *clean)
        store.write("songs", d)


def repaired(ref: str, spot: str, report: dict) -> dict:
    """After practicing one of your spots (see repair.py): the best speed it was clean at. At full speed it's done."""
    clean = [p["speed"] for p in report.get("passes") or [] if p.get("speed") and p["score"] >= PASS_SCORE]
    with _lock:
        d = _read()
        rec = _entry(d, ref).setdefault("fixed", {}).setdefault(spot, {})
        before = rec.get("best_speed") or 0
        if clean:
            rec["best_speed"] = max(before, *clean)
        store.write("songs", d)
    best = max([before, *clean])
    return dict(best_speed=best or None, done=best >= 1, record=best > before)


# ---------------------------------------------------------------- the version that grows with you
GROW_SPEED = 0.95                          # clean at (nearly) full speed: on to the next one


def level(ref: str, track: str | None) -> int:
    """The version you're on when a song grows with you: 1 easy, 2 medium, 3 the song as it is."""
    return entry(ref).get("level", {}).get(str(track or ""), 1)


def grow(ref: str, track: str | None, report: dict) -> dict:
    """After a session on a song that grows with you: {now, up}."""
    passes = [p for p in report.get("passes") or [] if p.get("score") is not None] or \
        [dict(speed=report.get("speed") if report.get("mode") == "tempo" else None, score=report["summary"].get("score") or 0)]
    whole = report["summary"]["judged"] >= 0.9 * report["summary"]["events"] or len(report.get("passes") or []) > 0
    with _lock:
        d = _read()
        levels = _entry(d, ref).setdefault("level", {})
        now = levels.get(str(track or ""), 1)
        up = now < 3 and whole and any(p["score"] >= PASS_SCORE and (p.get("speed") or 1) >= GROW_SPEED for p in passes)
        if up:
            now = levels[str(track or "")] = now + 1
            store.write("songs", d)
    return dict(now=now, up=up)


# ---------------------------------------------------------------- what you know by heart
def by_heart(ref: str, track: str | None, first_bar: int, last_bar: int, whole: bool) -> None:
    with _lock:
        d = _read()
        known = _entry(d, ref).setdefault("heart", [])
        known[:] = [k for k in known if (k["track"], k["from"], k["to"]) != (track, first_bar, last_bar)][-MAX_LOOPS:]
        known.append({"track": track, "from": first_bar, "to": last_bar, "whole": whole, "at": config.now().isoformat(timespec="seconds")})
        store.write("songs", d)


def last() -> dict | None:
    return _read().get("last")


# ---------------------------------------------------------------- corrections to the tab
def edits(ref: str, track: str | None = None) -> dict:
    """{changed: {note id: {string, fret, s, e} or None (removed)}, added: {id: {…}}, grid: {bpm, first_beat, beats_per_bar}}"""
    return entry(ref).get("edits", {}).get(str(track or ""), {})


def apply_edits(ref: Reference, ed: dict) -> None:
    """Gives every note of the reference an id and makes your corrections. The notes are the file's, before any cut."""
    seen: dict[str, int] = {}
    out: list[Note] = []
    changed = ed.get("changed") or {}
    for n in ref.notes:
        nid = f"o{round(n.start * 100)}-{n.pitch}"
        seen[nid] = seen.get(nid, 0) + 1
        n.id = nid if seen[nid] == 1 else f"{nid}-{seen[nid]}"
        if n.id in changed:
            if changed[n.id] is None:
                continue
            _change(n, changed[n.id], ref.tuning)
        out.append(n)
    for nid, x in (ed.get("added") or {}).items():
        if x["string"] <= len(ref.tuning):
            n = Note(x["s"], x["e"], 0, 0.8, id=nid)
            _change(n, x, ref.tuning)
            out.append(n)
    out.sort(key=lambda n: (n.start, n.pitch))
    ref.notes = out


def _change(n: Note, x: dict, tuning: list[int]) -> None:
    n.start, n.end = x.get("s", n.start), x.get("e", n.end)
    if x.get("string") and x["string"] <= len(tuning):
        bent = n.pitch - (n.glide_from if "b" in n.marks and n.glide_from is not None else n.pitch)
        n.string, n.fret = x["string"], x["fret"]
        fretted = tuning[n.string - 1] + n.fret
        if "harm" not in n.marks and fretted + bent != n.pitch:              # moved to another note, not only another place
            n.pitch, n.glide_from = fretted, None
            n.marks = ()


def positions(pitch: int, tuning: list[int]) -> list[tuple[int, int]]:
    """Everywhere a pitch can be played: (string, fret)."""
    return [(k + 1, pitch - t) for k, t in enumerate(tuning) if 0 <= pitch - t <= MAX_FRET]


def edit_note(ref: str, track: str | None, reference: Reference, nid: str | None, patch: dict | None) -> None:
    """Changes a note (string, fret, s, e), removes it (patch None) or, without an id, adds one. `reference` is the
    whole song as it is now."""
    note = next((n for n in reference.notes if n.id == nid), None) if nid else None
    if nid and note is None:
        raise LibraryError("no_note", "That note isn't there any more")
    if patch is not None:
        patch = _checked(patch, reference, note)
    with _lock:
        d = _read()
        ed = _entry(d, ref).setdefault("edits", {}).setdefault(str(track or ""), {})
        changed, added = ed.setdefault("changed", {}), ed.setdefault("added", {})
        if len(changed) + len(added) >= MAX_EDITS and nid not in changed and nid not in added:
            raise LibraryError("too_many_edits", "That's too many corrections for one song")
        if nid is None:
            if {"s", "e", "string", "fret"} - set(patch):
                raise LibraryError("bad_note", "Say when it plays, its string and its fret")
            added["a" + uuid.uuid4().hex[:8]] = patch
        elif nid in added:
            if patch is None:
                added.pop(nid)
            else:
                added[nid].update(patch)
        else:
            changed[nid] = None if patch is None else {**(changed.get(nid) or {}), **patch}
        store.write("songs", d)


def _checked(patch: dict, ref: Reference, note: Note | None) -> dict:
    try:
        out = {k: round(float(patch[k]), 3) for k in ("s", "e") if patch.get(k) is not None}
        out |= {k: int(patch[k]) for k in ("string", "fret") if patch.get(k) is not None}
    except (TypeError, ValueError, OverflowError):
        raise LibraryError("bad_note", "Say when it plays, its string and its fret") from None
    if ("string" in out) != ("fret" in out) or not out \
            or ("string" in out and not (1 <= out["string"] <= len(ref.tuning) and 0 <= out["fret"] <= MAX_FRET)):
        raise LibraryError("bad_note", "That string or fret doesn't exist on this guitar")
    s, e = out.get("s", note.start if note else 0), out.get("e", note.end if note else 0)
    if not 0 <= s < e <= 36_000:
        raise LibraryError("bad_time", "A note has to end after it starts")
    return out


def set_grid(ref: str, track: str | None, bpm: float | None, first_beat: float | None, beats_per_bar: int | None) -> None:
    """The beat of a recording, when the one it was heard with is wrong; without a bpm it goes back to that one."""
    if bpm is not None and not (20 <= bpm <= 400 and 0 <= (first_beat or 0) <= 600 and 1 <= (beats_per_bar or 4) <= 16):
        raise LibraryError("bad_grid", "Use 20–400 BPM and 1–16 beats per bar")
    with _lock:
        d = _read()
        ed = _entry(d, ref).setdefault("edits", {}).setdefault(str(track or ""), {})
        ed.pop("grid", None)
        if bpm is not None:
            ed["grid"] = dict(bpm=round(bpm, 3), first_beat=round(first_beat or 0, 3), beats_per_bar=int(beats_per_bar or 4))
        store.write("songs", d)


def reset_edits(ref: str, track: str | None) -> None:
    with _lock:
        d = _read()
        _entry(d, ref).get("edits", {}).pop(str(track or ""), None)
        store.write("songs", d)
