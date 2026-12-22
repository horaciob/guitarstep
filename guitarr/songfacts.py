"""What a song file says about itself: title, artist, tempo, key, time signature, tuning and sections.

Guitar Pro files carry most of it (the sections come from their markers). Other formats give what they
can (at least the name). Used to pre-fill a song's sections and to warn when a setlist changes tuning.
"""
from __future__ import annotations

from pathlib import Path

from . import gp, score
from .core import NOTE_NAMES, TUNINGS
from .gp import GP_EXT

MAJORS = ["Cb", "Gb", "Db", "Ab", "Eb", "Bb", "F", "C", "G", "D", "A", "E", "B", "F#", "C#"]   # by sharps: -7 … +7
MINORS = ["Abm", "Ebm", "Bbm", "Fm", "Cm", "Gm", "Dm", "Am", "Em", "Bm", "F#m", "C#m", "G#m", "D#m", "A#m"]


def tuning_id(pitches_low_to_high: list[int]) -> str | None:
    """The name of a known tuning (6 strings, low to high), or None when it's something else."""
    by_high = list(reversed(pitches_low_to_high))
    for name, t in TUNINGS.items():
        if list(t) == by_high:
            return name
    return None


def facts(path: Path, track: str | None = None) -> dict:
    out = dict(title=path.stem, artist=None, bpm=None, key=None, time=None, tuning=None, tuning_notes=None,
               capo=0, sections=[])
    if path.suffix.lower() in GP_EXT:
        try:
            out.update(_gp(path, track))
        except Exception as e:                     # a file we can't read still has a name
            out["error"] = str(e)
    return out


def _gp(path: Path, track: str | None) -> dict:
    sc = gp.load(path)
    parts = [p for p in sc.parts if not p.drum]
    part = next((p for p in parts if p.name == track), parts[0] if parts else None)
    out: dict = dict(title=sc.title or path.stem, artist=sc.artist or None, bpm=sc.bpm or None)
    if sc.key and -7 <= sc.key[0] <= 7:
        out["key"] = (MINORS if sc.key[1] else MAJORS)[sc.key[0] + 7]
    if sc.bars:
        out["time"] = f"{sc.bars[0].num}/{sc.bars[0].den}"
    if part is not None and len(part.tuning) == 6:
        low_to_high = sorted(part.tuning)
        out["tuning"] = tuning_id(low_to_high) or "custom"
        out["tuning_notes"] = " ".join(NOTE_NAMES[p % 12] for p in low_to_high)
        out["capo"] = part.capo
    out["sections"] = score.sections(sc)               # from the markers, in the bars as played
    return out
