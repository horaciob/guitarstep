"""Studying over the weeks: what comes back, songs ready by a date, the monthly checkup, and dictation."""
from __future__ import annotations

from fastapi import APIRouter

from .. import checkup, comeback, dictation, goals, progress
from .common import _int, _safe_name, fail

router = APIRouter()


def _ref(body: dict) -> str:
    if body.get("chart"):
        return f"chart:{body['chart']}"
    if body.get("song"):
        return f"song:{_safe_name(body['song'])}"
    fail(400, "no_song", "Pick a song")


@router.get("/api/reviews")
def reviews():
    return comeback.view()


@router.delete("/api/reviews")
def review_drop(key: str):
    comeback.drop(key)
    return comeback.view()


@router.get("/api/goals")
def goals_view():
    return goals.view()


@router.post("/api/goals")
def goal_add(body: dict):
    """{song | chart, track, by (a date)}"""
    from .server import ref_from
    what = {k: body[k] for k in ("song", "chart", "track") if body.get(k)}
    ref = ref_from(what)
    bars = sorted({ref.grid.bar_index(n.start) for n in ref.notes})
    first = ref.notes[0].start if ref.notes else 0
    goals.add(_ref(body), body.get("track") or None, ref.track, ref.name, body.get("by"), bars, ref.grid.beat_len(first) * ref.grid.bpb)
    return goals.view()


@router.delete("/api/goals")
def goal_remove(ref: str, track: str | None = None):
    goals.remove(ref, track or None)
    return goals.view()


@router.get("/api/checkup")
def checkup_view():
    return checkup.view(progress.get())


@router.post("/api/dictation/draw")
def dictation_draw(body: dict):
    """{level} for a made-up phrase, or {song, track} for a few notes of one of yours."""
    from .. import quiz
    if body.get("song"):
        from .server import ref_from
        phrase = dictation.from_song(ref_from(dict(song=body["song"], track=body.get("track"))))
        if phrase is None:
            fail(400, "no_line", "That song has no stretch of single notes")
    else:
        level = _int(body.get("level")) or 1
        if level not in dictation.LEVELS:
            fail(400, "bad_level", "Unknown level")
        phrase = dictation.draw(level)
    quiz.keep_phrase("dictation", phrase)
    return dict(phrase=phrase, bpm=dictation.BPM)
