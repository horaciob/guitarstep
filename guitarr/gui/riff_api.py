"""Play it and have it written: a take as notes on a grid, saved as a song of yours; and any part as a MIDI file."""
from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import Response

from .. import config, engrave, jobs, library, quota, riff, trash
from .common import _float, _int, _safe_name, fail, service, song_path, take_path
from .score_api import _quote

router = APIRouter()


@jobs.handler("riff")
def _hear(args: dict) -> dict:
    riff.heard(take_path(args["take"]))
    return dict(take=args["take"])


def _written(body: dict) -> dict:
    p = take_path(body.get("take") or "")
    if service() and not jobs.in_job() and not riff.ready(p):          # transcribing takes a while
        raise jobs.JobPending(jobs.enqueue("riff", dict(take=p.name)), retry=True)
    bpm, bpb = _float(body.get("bpm")), _int(body.get("beats_per_bar")) or 4
    if bpm and not 30 <= bpm <= 300 or not 2 <= bpb <= 7:
        fail(400, "bad_bpm", "Between 30 and 300 BPM, and 2 to 7 beats per bar")
    return riff.of_take(p, bpm=bpm, beats_per_bar=bpb, first_beat=_float(body.get("first_beat")) or 1.0)


@router.post("/api/riff")
def riff_write(body: dict):
    """{take, bpm, beats_per_bar, first_beat} → how it would be written, without saving it."""
    from .server import lane
    w = _written(body)
    ref = w.pop("ref")
    return dict(w, notes=len(ref.notes), lane=lane(ref), score=engrave.bars(ref, f"{w['beats_per_bar']}/4"))


@router.post("/api/riff/save")
def riff_save(body: dict):
    """The same, kept as a song. → {name}"""
    title = " ".join(str(body.get("title") or "").split())[:80]
    if not title:
        fail(400, "riff_title", "Give it a name")
    w = _written(body)
    data = riff.midi(w["ref"], w["bpm"], w["beats_per_bar"])
    quota.check(len(data))
    config.SONGS_DIR.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^\w\- ]+", "_", title).strip(" _.") or "riff"
    name = trash.free_name(config.SONGS_DIR, _safe_name(f"{stem}.mid"))
    (config.SONGS_DIR / name).write_bytes(data)
    library.set_details(f"song:{name}", dict(title=title))
    return dict(name=name)


@router.get("/api/songs/{name}/part.mid")
def part_midi(name: str, track: str | None = None):
    """A track of a song as MIDI, with your corrections."""
    from .server import ref_from
    song_path(name)
    ref = ref_from(dict(song=name, track=track))
    g = ref.grid
    data = riff.midi(ref, 60 / g.beat_len(ref.notes[0].start), g.bpb, str(ref.track or "Guitar"))
    return Response(data, media_type="audio/midi", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{_quote(Path(name).stem)}.mid"})
