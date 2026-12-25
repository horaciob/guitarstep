"""Play something and have it written: a take turned into notes on a grid, with its tab, ready to be a song of yours.

Played with the click, the beats are known. Without it the tempo is worked out from the notes: the one whose beats,
halves, thirds and quarters land closest to what you played, and you can say which one it was."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from . import config, takeclick
from .core import Grid, Note, Reference
from .errors import CodedError

MAX_BARS, MAX_S = 64, 180
TOGETHER = 0.05                  # s: closer than this is one stroke
BPM = (50, 200)
USUAL = 90                       # when two tempos explain the notes as well, the one closer to this
WINDOW = 10.0                    # s
QUARTERS, THIRDS = (0, .25, .5, .75, 1), (0, 1 / 3, 2 / 3, 1)


class RiffError(CodedError):
    pass


def chart(bpm: float, beats_per_bar: int) -> dict:
    """What the session runs over: empty bars with the click."""
    return dict(id="riff", title="riff", bpm=bpm, beats_per_bar=beats_per_bar, capo=0,
                bars=[dict(chord="Em", beats=beats_per_bar, frets=[0, 2, 2, 0, 0, 0]) for _ in range(MAX_BARS)])


def ready(take: Path) -> bool:
    from .reference import _tx_cache
    return _tx_cache(Path(take), 0.5, 0.3).exists()


def heard(take: Path) -> list[Note]:
    from .reference import transcribe
    notes: list[Note] = []
    for n in transcribe(take):
        # a whisper, a blip or the note before still ringing isn't something you played (measured on real takes)
        if n.start < MAX_S and n.amp >= .45 and n.end - n.start >= .08 \
                and not any(m.pitch == n.pitch and 0 < n.start - m.start and n.start - m.end < .06 and n.amp < .8 * m.amp for m in notes[-8:]):
            notes.append(n)
    if not notes:
        raise RiffError("riff_empty", "No notes were heard in that take")
    return notes


def _strokes(notes: list[Note]) -> list[list[Note]]:
    out: list[list[Note]] = []
    for n in sorted(notes, key=lambda n: (n.start, n.pitch)):
        if out and n.start - out[-1][0].start <= TOGETHER:
            out[-1].append(n)
        else:
            out.append([n])
    return out


def _pull(t: np.ndarray, w: np.ndarray, bpm: np.ndarray) -> np.ndarray:
    """How strongly the strokes gather at 1, 2, 3 and 4 places per beat, for each tempo (4 x tempos, complex)."""
    return np.stack([(w[:, None] * np.exp(2j * np.pi * h * t[:, None] * bpm / 60)).sum(0) for h in (1, 2, 3, 4)]) / w.sum()


def _windows(t: np.ndarray) -> list[np.ndarray]:
    """Stretches of WINDOW seconds, half over each other: you don't keep the same tempo all along."""
    n = max(1, math.ceil((t[-1] - t[0] - WINDOW) / (WINDOW / 2)) + 1)
    out = [(t >= t[0] + k * WINDOW / 2 - 1e-6) & (t <= t[0] + k * WINDOW / 2 + WINDOW) for k in range(n)]
    return [m for m in out if m.sum() >= 4] or [np.ones(len(t), bool)]


def tempo(t: list[float], w: list[float] | None = None, near: float | None = None) -> float:
    """The tempo of the strokes at these seconds (as loud as `w`); with `near`, the one that fits best around it."""
    t = np.asarray(t, float)
    if len(t) < 3:
        return near or 90.0
    w = np.sqrt(np.ones(len(t)) if w is None else np.asarray(w, float))
    bpm = np.arange(near * .95, near * 1.05, .1) if near else np.arange(BPM[0], BPM[1] + .1, .25)
    parts = _windows(t)
    r = sum(np.abs(_pull(t[m], w[m], bpm)) * w[m].sum() for m in parts) / sum(w[m].sum() for m in parts)
    fit = .5 * r[0] + .6 * r[1] + np.maximum(.9 * r[2], r[3])
    if near and np.interp(near, bpm, fit) > .97 * fit.max():       # what you said is right already
        return float(near)
    return float(bpm[np.argmax(fit if near else fit - .2 * np.log2(bpm / USUAL) ** 2)])


def _beats(t: list[float], w: list[float], bpm: float) -> list[float]:
    """The beat each stroke falls on, counting from the first one's: at a steady tempo, or following you if you push or
    drag so much that it doesn't fit."""
    t, w = np.asarray(t, float), np.sqrt(np.asarray(w, float))
    steady, free = _follow(t, w, bpm, np.ones(1)), _follow(t, w, bpm, np.arange(.92, 1.0801, .005))
    off = lambda p: float(np.mean(np.minimum(np.abs(4 * p - np.round(4 * p)) / 4, np.abs(3 * p - np.round(3 * p)) / 3)))
    out = free if off(free) < .7 * off(steady) else steady
    return list(out - math.floor(out[0] + .125))


def _follow(t: np.ndarray, w: np.ndarray, bpm: float, near: np.ndarray) -> np.ndarray:
    """Every stretch has its own tempo (a factor of `near` times the one before) and place, and goes on from the last."""
    phases = np.arange(0, 1, .005)
    mid, pos, speed = [], [], []
    for m in _windows(t):
        c, prev = float(t[m].mean()), speed[-1] if speed else bpm / 60
        f = prev * near
        r = _pull(t[m] - c, w[m], f * 60)
        # the closest to the tempo it had, unless another one is clearly better
        k = int(np.argmax(.5 * np.abs(r[0]) + .6 * np.abs(r[1]) + np.abs(r[3]) - 60 * (near - 1) ** 2))
        fit = sum(x * (r[h - 1, k] * np.exp(2j * np.pi * h * phases)).real for h, x in ((1, .5), (2, .6), (4, 1.)))
        if mid:
            want = pos[-1] + (prev + f[k]) / 2 * (c - mid[-1])
            away = (phases - want + .5) % 1 - .5
            pos.append(want + float(away[np.argmax(fit - 6 * away ** 2)]))
        else:
            pos.append(float(phases[np.argmax(fit)]))
        mid.append(c)
        speed.append(float(f[k]))
    out = np.where(t < mid[0], pos[0] + (t - mid[0]) * speed[0], pos[-1] + (t - mid[-1]) * speed[-1])
    if len(mid) > 1:
        from scipy.interpolate import CubicHermiteSpline
        inside = (t >= mid[0]) & (t <= mid[-1])
        out[inside] = CubicHermiteSpline(mid, pos, speed)(t[inside])
    return out


def _snap(at: list[float]) -> list[float]:
    """Each beat is split in four or in three, whichever is closer to what's in it."""
    out = list(at)
    beats: dict[int, list[int]] = {}
    for i, p in enumerate(at):
        beats.setdefault(math.floor(p + .1), []).append(i)
    for k, idx in beats.items():
        fit = lambda slots: [min(slots, key=lambda s: abs(k + s - at[i])) for i in idx]
        err = lambda s: sum(abs(k + x - at[i]) for x, i in zip(s, idx))
        four, three = fit(QUARTERS), fit(THIRDS)
        inside = [s for s in three if 0 < s < 1]
        if inside and err(three) < .6 * err(four) and len(set(three)) >= len(set(four)):
            four = three
        for i, s in zip(idx, four):
            out[i] = k + s
    return out


def write(notes: list[Note], clicks: dict | None = None, bpm: float | None = None, beats_per_bar: int = 4, first_beat: float = 1.0, tuning: list[int] | None = None) -> dict:
    """→ {ref (a Reference on its grid), bpm, beats_per_bar, first_beat, how: click | you | heard}. `first_beat`: the beat of
    the bar your first note falls on, when you played without the click."""
    from .reference import assign_tab
    groups = _strokes(notes)
    t = [g[0].start for g in groups]
    if clicks:
        at_s = [c[0] for c in clicks["clicks"]]
        strong = [i for i, c in enumerate(clicks["clicks"]) if c[1]]
        beats_per_bar = int(np.median(np.diff(strong))) if len(strong) > 1 else beats_per_bar
        zero, how = Grid(at_s), "click"
        bpm = 60 / zero.beat_len()
        # half a beat before the count-in's bar isn't a bar of its own: a note a hair early belongs to the beat it was meant for
        origin = strong[0] if strong else 0
        pos = _snap([zero.beat_pos(x) - origin for x in t])
        lead = math.floor(pos[0] / beats_per_bar) * beats_per_bar
        pos = [p - lead for p in pos]
        first_beat = pos[0] + 1
        beat_at = lambda s: zero.beat_pos(s) - origin - lead
    else:
        how = "you" if bpm else "heard"
        loud = [sum(n.amp for n in g) for g in groups]
        bpm = tempo(t, loud, float(np.clip(bpm, 30, 300)) if bpm else None)
        first_beat = float(np.clip(first_beat, 1, beats_per_bar + .75))
        pos = _snap(_beats(t, loud, bpm))
        pos = [p - pos[0] + first_beat - 1 for p in pos]
        beat_at = lambda s: float(np.interp(s, t, pos)) if s <= t[-1] else pos[-1] + (s - t[-1]) * bpm / 60
    beat, out, last = 60 / bpm, [], None
    limit = MAX_BARS * 2 * beats_per_bar
    for i, (g, p) in enumerate(zip(groups, pos)):
        if last is not None and p <= last + 1e-6 and out:          # two strokes on the same place: one chord
            have = {n.pitch for n in out if abs(n.start - p * beat) < 1e-6}
            g = [n for n in g if n.pitch not in have]
        nxt = next((q for q in pos[i + 1:] if q > p + 1e-6), None)
        for n in g:
            rang = max(.25, round(4 * (beat_at(n.end) - p)) / 4)
            if nxt is not None:
                rang = nxt - p if rang > .6 * (nxt - p) else min(rang, nxt - p)
            if p < limit:
                out.append(Note(p * beat, (p + min(rang, 2 * beats_per_bar)) * beat, n.pitch, n.amp))
        last = p
    tuning = tuning or config.instrument_tuning()
    assign_tab(out, tuning)
    grid = Grid.from_bpm(bpm, 0.0, beats_per_bar, max(n.end for n in out) + 10)
    return dict(ref=Reference(out, grid, name="riff", path="riff", tuning=tuning), bpm=round(bpm, 1), beats_per_bar=beats_per_bar,
                first_beat=round(first_beat, 2), how=how)


def of_take(take: Path, **how) -> dict:
    return write(heard(take), takeclick.load(take), **how)


def midi(ref: Reference, bpm: float, beats_per_bar: int = 4, name: str = "Guitar") -> bytes:
    """A part as a MIDI file, with its tempo and time signature."""
    import io

    import pretty_midi
    pm = pretty_midi.PrettyMIDI(initial_tempo=max(4, bpm), resolution=480)       # a MIDI file can't say a slower one
    pm.time_signature_changes = [pretty_midi.TimeSignature(beats_per_bar, 4, 0)]
    inst = pretty_midi.Instrument(program=ref.program if ref.program is not None else 25, name=name)
    inst.notes = [pretty_midi.Note(int(np.clip(n.amp * 127, 1, 127)), int(n.pitch), max(0, n.start), n.end) for n in ref.notes if n.end > n.start]
    pm.instruments.append(inst)
    buf = io.BytesIO()
    pm.write(buf)
    return buf.getvalue()
