"""Standard notation of a song: to draw it next to its tab, and as MusicXML for a score editor (engrave.py)."""
from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import Response

from .. import engrave, library, songfacts
from .common import _safe_name, song_path

router = APIRouter()


@router.post("/api/score")
def score(body: dict):
    from .server import ref_from
    f = songfacts.facts(song_path(body.get("song")), body.get("track"))
    return engrave.bars(ref_from(body), f["time"], engrave.fifths_of(f["key"]))


@router.get("/api/songs/{name}/score.musicxml")
def score_musicxml(name: str, track: str | None = None):
    from .server import ref_from
    p, mine = song_path(name), library.entry(f"song:{_safe_name(name)}")
    f, ref = songfacts.facts(p), ref_from(dict(song=name, track=track))
    title = mine.get("title") or f["title"]
    file = re.sub(r"[^\w\- ]+", "_", Path(name).stem) or "song"
    return Response(engrave.musicxml(ref, title, f["time"], mine.get("artist") or f["artist"] or "", engrave.fifths_of(f["key"])),
                    media_type="application/vnd.recordare.musicxml+xml", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{_quote(file)}.musicxml"})


def _quote(s: str) -> str:
    from urllib.parse import quote
    return quote(s)
