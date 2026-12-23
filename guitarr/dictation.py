"""Dictation: you hear a phrase and look for it on the guitar, with no metronome and in your own time. What you play is
lined up with it and corrected note by note: right, how far too high or too low, missing or one too many."""
from __future__ import annotations

import random

from . import theory as th

# level → (notes, the furthest step between them in scale degrees, scales, frets)
LEVELS = {1: (3, 1, ("minor_pentatonic",), (5, 8)), 2: (4, 1, ("minor_pentatonic", "major_pentatonic"), (5, 8)),
          3: (5, 2, ("minor_pentatonic", "major"), (4, 8)), 4: (6, 3, ("major", "natural_minor"), (3, 9)), 5: (8, 4, ("major", "natural_minor", "dorian"), (2, 10))}
KEYS = ("A", "C", "D", "E", "G")
BPM, PASS = 80, 75
SONG_NOTES = (4, 8)


def draw(level: int, rng: random.Random | None = None) -> list[dict]:
    """A phrase made up on the spot: [{pitch, start, beats}] in beats. It ends at home."""
    rng = rng or random.Random()
    n, leap, scales, (lo, hi) = LEVELS[level]
    key, scale = rng.choice(KEYS), rng.choice([s for s in scales if s in th.SCALES] or ["minor_pentatonic"])
    pcs = {s["pc"] for s in th.scale(key, scale)}
    ok = sorted({p for p in th._playable(lo, hi) if p % 12 in pcs})
    homes = [i for i, p in enumerate(ok) if p % 12 == th.pc(key)]
    end = rng.choice(homes)
    path = [end]
    while len(path) < n:                                # walked backwards from home, never twice the same note in a row
        path.append(rng.choice([j for j in range(path[-1] - leap, path[-1] + leap + 1) if 0 <= j < len(ok) and j != path[-1]]))
    t, out = 0.0, []
    for k, i in enumerate(reversed(path)):
        beats = 2.0 if k == n - 1 else rng.choice([1.0, 1.0, 0.5] if level > 2 else [1.0])
        out.append(dict(pitch=ok[i], start=t, beats=beats))
        t += beats
    return out


def from_song(ref, rng: random.Random | None = None) -> list[dict] | None:
    """A few notes in a row of a song of yours, or None when it has no single-note line."""
    rng = rng or random.Random()
    starts: dict[float, list] = {}
    for n in ref.notes:
        starts.setdefault(round(n.start, 3), []).append(n)
    runs, run = [], []
    for t in sorted(starts):
        n, beat = starts[t], ref.grid.beat_len(t)
        if len(n) > 1 or run and t - run[-1].start > 2.5 * beat:
            runs.append(run)
            run = []
        if len(n) == 1:
            run.append(n[0])
    runs = [r for r in [*runs, run] if len(r) >= SONG_NOTES[0] and len({x.pitch for x in r}) > 1]
    if not runs:
        return None
    r = rng.choice(runs)
    size = rng.randint(SONG_NOTES[0], min(SONG_NOTES[1], len(r)))
    k = rng.randint(0, len(r) - size)
    cut, t0 = r[k:k + size], r[k].start
    beat = max(ref.grid.beat_len(t0), 0.4)              # never faster than 150: it's to be heard
    return [dict(pitch=n.pitch, start=round((n.start - t0) / beat, 3), beats=round(max(0.25, min(2.0, (n.end - n.start) / beat)), 3)) for n in cut]


def grade(want: list[int], heard: list[int]) -> dict:
    """Lines up what you played with the phrase: {score, right, notes: [{pitch, heard, what, off}], extra}.
    what: ok | octave | high | low | missing. The whole phrase in another octave is right."""
    shift = 0
    if heard and want:
        by = [h - w for h, w in zip(heard, want)] if len(heard) == len(want) else []
        if by and len(set(by)) == 1 and by[0] % 12 == 0:
            shift = by[0]
    cost = lambda w, h: 0 if h - shift == w else 0.3 if (h - w) % 12 == 0 else 0.9 + min(abs(h - shift - w), 12) / 60
    n, m = len(want), len(heard)
    D = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        for j in range(m + 1):
            if i or j:
                D[i][j] = min(D[i - 1][j - 1] + cost(want[i - 1], heard[j - 1]) if i and j else 1e9, D[i - 1][j] + 1 if i else 1e9, D[i][j - 1] + 1 if j else 1e9)
    i, j, rows, extra = n, m, [], []
    while i or j:
        if i and j and abs(D[i][j] - D[i - 1][j - 1] - cost(want[i - 1], heard[j - 1])) < 1e-9:
            i, j = i - 1, j - 1
            off = heard[j] - shift - want[i]
            rows.append(dict(pitch=want[i], heard=heard[j], off=off, what="ok" if not off else "octave" if off % 12 == 0 else "high" if off > 0 else "low"))
        elif i and abs(D[i][j] - D[i - 1][j] - 1) < 1e-9:
            i -= 1
            rows.append(dict(pitch=want[i], heard=None, off=None, what="missing"))
        else:
            j -= 1
            extra.append(heard[j])
    rows.reverse()
    right = sum(r["what"] in ("ok", "octave") for r in rows)
    return dict(score=round(100 * right / max(1, n + len(extra))), right=right, notes=rows, extra=extra[::-1])
