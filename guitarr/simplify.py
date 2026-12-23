"""A song with fewer notes, to play it whole from the first day: 1 (easy) keeps one stroke per beat and turns chords
into their open shape; 2 (medium) keeps two per beat. Both leave out bends, slides and other ornaments. What's left
is where the song has it, so it fits the band, the recording and the full tab."""
from __future__ import annotations

from .core import STANDARD_TUNING, Note, Reference
from .follow import group_events

LEVELS = {"easy": 1, "medium": 2, "full": 3}
NAMES = {v: k for k, v in LEVELS.items()}


def simplify(ref: Reference, level: int) -> Reference:
    """Changes `ref` (nothing at level 3)."""
    if level >= 3 or not ref.notes:
        return ref
    g, per_beat = ref.grid, level
    notes = sorted(ref.notes, key=lambda n: (n.start, n.pitch))
    strokes: list[list[Note]] = []
    for n in notes:
        if strokes and n.start - strokes[-1][0].start <= 0.035:
            strokes[-1].append(n)
        else:
            strokes.append([n])
    kept, slots = [], {}
    for x in strokes:
        p = g.beat_pos(x[0].start) + 0.04
        slot = int(p * per_beat // 1)
        off = p * per_beat - slot
        best = slots.get(slot)
        # the one on the beat; if there's none, the fullest and then the first
        rank = (off < 0.15, len(x), -off)
        if best is None or rank > best[0]:
            slots[slot] = (rank, x)
    kept = [slots[k][1] for k in sorted(slots)]
    out = []
    for i, x in enumerate(kept):
        nxt = kept[i + 1][0].start if i + 1 < len(kept) else float("inf")
        # it rings over the ones left out after it
        until = max([n.end for n in notes if x[0].start - 1e-6 <= n.start < nxt - 1e-6] + [n.end for n in x])
        x = _shape(x, ref, level)
        for n in x:
            n.end, n.glide_from, n.marks = min(max(n.end, until), nxt), None, tuple(m for m in n.marks if m in ("PM", "harm"))
        out += x
    ref.notes = sorted(out, key=lambda n: (n.start, n.pitch))
    ref.muted = []
    return ref


def _shape(x: list[Note], ref: Reference, level: int) -> list[Note]:
    """A chord of three or more notes as its open shape (easy), when the song is in standard tuning."""
    from . import catalog, theory
    if len({n.pitch % 12 for n in x}) < 3:
        return x[:1] if len(x) == 2 and level == 1 and (x[1].pitch - x[0].pitch) % 12 in (0, 7) else x        # a power chord: its root
    if level > 1 or list(ref.tuning) != list(STANDARD_TUNING) or ref.capo:
        return x
    for name in theory.name_chord([n.pitch for n in x]):
        c = catalog.get_chord(name.split("/")[0])
        if c and "barre" not in c and max(c["frets"]) <= 4:
            first = x[0]
            return [Note(first.start, first.end, ref.tuning[5 - k] + f, first.amp, 6 - k, f, None, id=first.id)
                    for k, f in enumerate(c["frets"]) if f >= 0]
    return x


def count(ref: Reference) -> int:
    return len(group_events(ref.notes))
