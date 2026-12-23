"""How you play each note, beyond which one it is: how loud, whether a palm mute mutes, which open strings are left
sounding, and whether a chart's strumming pattern is all there. Measured on the recording once a session ends.

The thresholds come from real guitar (24 takes of GuitarSet, clean pickup, with what each string plays written down).
Whether a strum goes down or up can't be told from the sound (66% at best, when guessing gives 50): it isn't graded."""
from __future__ import annotations

import numpy as np

from . import groove
from .core import NOTE_NAMES, Grid, note_name

NFFT = 16384
RINGS_DB = -23.0                 # a string this loud against the note you play is sounding (95 of 100 are)
MIN_TIMES, MIN_SHARE = 4, 0.25   # …and it's told when it keeps happening, under more than one note
FALL_DB_S = 38.0                 # what rings falls slower than this (95 of 100 notes); a palm mute, much faster
MIN_NOTES = 8
MAX_STROKES = 800
OUT_DB = 6.0                     # this far from the notes around it, a note sticks out
ACCENT_DB = 2.0                  # an accent this much louder is heard as one


def _hz(p: float) -> float:
    return 440.0 * 2 ** ((p - 69) / 12)


def _peak(s: np.ndarray, sr: int, f: float, width: float) -> float:
    k = NFFT / sr
    a, b = int(f * 2 ** (-width / 12) * k), int(np.ceil(f * 2 ** (width / 12) * k)) + 1
    return float(s[a:b].max()) if b < len(s) else 0.0


def spectrum(x: np.ndarray) -> np.ndarray:
    return np.abs(np.fft.rfft(x * np.hanning(len(x)), NFFT))


def sounding(s: np.ndarray, sr: int, played: list[float], string: float, apart: float = 16.0) -> float | None:
    """How loud `string` (its pitch) is in a spectrum under what you `played`, in dB against its strongest partial: the second
    clearest of its partials that the notes don't have. None when they can't be told apart (partials closer than `apart` Hz are one)."""
    top = max(_peak(s, sr, _hz(p) * h, .35) for p in played for h in range(1, 6)) + 1e-12
    found = []
    for h in (1, 2, 3, 4):
        f = _hz(string) * h
        if any(abs(12 * np.log2(f / (_hz(p) * k))) < .9 or abs(f - _hz(p) * k) < apart for p in played for k in range(1, 14)):
            continue
        p = _peak(s, sr, f, .3)
        around = float(np.median(s[int(f * .94 * NFFT / sr):int(f * 1.06 * NFFT / sr) + 1])) + 1e-12
        found.append(20 * np.log10(p / top + 1e-9) if p >= 4 * around else -99.0)           # a peak of its own, not a slope
    return sorted(found)[-2] if len(found) >= 2 else None


def _level(x: np.ndarray) -> float:
    return 20 * float(np.log10(np.sqrt(np.mean(x ** 2)) + 1e-9)) if len(x) else -120.0


def ringing(strokes: list[dict], audio: np.ndarray, sr: int, tuning: list[int]) -> list[dict]:
    """Open strings left sounding: [{string, note, times, of, bars}]. strokes: [{at (second of the audio), next, pitches,
    open (strings of the tab played open now), bar}] of the notes you got right."""
    got: dict[int, list] = {}
    for k in strokes:
        a, z = int((k["at"] + .05) * sr), int(min(k["at"] + .05 + 8192 / sr, k["next"] - .01) * sr)
        if z - a < 4096 or z > len(audio):
            continue
        s = spectrum(audio[a:z])
        silent = []
        for i, p in enumerate(tuning):
            if any(abs(p - q) < .6 for q in k["pitches"]) or i + 1 in k["open"]:
                continue
            silent.append((i, p))
        # the clearest one first: what it explains isn't another string
        heard, wide = list(k["pitches"]), 3 * sr / (z - a)
        while silent:
            said = [(db, i, p) for i, p in silent if (db := sounding(s, sr, heard, p, wide)) is not None]
            if not said:
                break
            db, i, p = max(said)
            if db <= RINGS_DB:
                for _, j, _ in said:
                    got.setdefault(j + 1, []).append((False, k))
                break
            got.setdefault(i + 1, []).append((True, k))
            heard.append(p)
            silent.remove((i, p))
    out = []
    for string, seen in sorted(got.items()):
        yes = [k for on, k in seen if on]
        if len(yes) >= MIN_TIMES and len(yes) >= MIN_SHARE * len(seen) and len({tuple(k["pitches"]) for k in yes}) > 1:
            out.append(dict(string=string, note=NOTE_NAMES[tuning[string - 1] % 12], times=len(yes), of=len(seen), bars=sorted({k["bar"] for k in yes})[:8]))
    return out


def muting(strokes: list[dict], audio: np.ndarray, sr: int) -> dict | None:
    """The palm mutes the tab asks for: {n, muted, bars (where they rang)}."""
    n, rang = 0, []
    for k in strokes:
        gap = min(k["next"] - k["at"] - .02, .26)
        if not k["mute"] or gap < .14:
            continue
        cut = lambda a, b: audio[int((k["at"] + a) * sr):int((k["at"] + b) * sr)]
        if int((k["at"] + gap) * sr) > len(audio):
            continue
        n += 1
        if (_level(cut(.02, .06)) - _level(cut(gap - .05, gap))) / (gap - .025 - .04) < FALL_DB_S:
            rang.append(k["bar"])
    return dict(n=n, muted=n - len(rang), bars=sorted(set(rang))[:8]) if n >= 4 else None


def loudness(strokes: list[dict], audio: np.ndarray, sr: int, grid: Grid) -> dict | None:
    """How even you play, the notes that stick out, and whether the accents the song has are heard."""
    rows = [(k, _level(audio[int((k["at"] + .015) * sr):int((k["at"] + .075) * sr)])) for k in strokes if int((k["at"] + .075) * sr) <= len(audio)]
    if len(rows) < MIN_NOTES:
        return None
    lv, amp = np.array([db for _, db in rows]), np.array([k["amp"] for k, _ in rows])
    pitch, size = np.array([min(k["pitches"]) for k, _ in rows], float), np.array([min(len(k["pitches"]), 4) for k, _ in rows], float)
    typical = float(np.median(amp))
    accent = amp >= typical * 1.12
    if accent.sum() < 4 or (~accent).sum() < 4:
        accent = np.zeros(len(rows), bool)
    # thick strings and chords sound louder without you playing harder: that, and the accents, are taken off
    X = np.stack([np.ones(len(rows)), (pitch - pitch.mean()) / 12, size - size.mean(), accent], axis=1).astype(float)
    ridge = np.diag([1e-6, 2.0, 2.0, 1e-6])
    fit = np.linalg.solve(X.T @ X + ridge, X.T @ lv)
    off = lv - X @ fit
    off -= np.median(off)
    out = [dict(bar=k["bar"], beat=k["beat"], label=k["label"], db=round(float(d))) for (k, _), d in zip(rows, off) if abs(d) >= OUT_DB]
    out.sort(key=lambda x: -abs(x["db"]))
    g = groove.dynamics(grid, [(k["time"], 10 ** (d / 20)) for (k, _), d in zip(rows, off)])
    return dict(n=len(rows), spread_db=round(float(np.std(off)), 1), out=out[:6], beat=g,
                accents=dict(n=int(accent.sum()), db=round(float(fit[3]), 1), ok=bool(fit[3] >= ACCENT_DB)) if accent.any() else None)


def strokes_of(events, grid: Grid, notes, at) -> list[dict]:
    """What the functions above need of each event you got right; at(event) → second of the audio it was played at."""
    amp, mute = {}, set()
    for n in notes:
        amp[round(n.start, 3)] = max(amp.get(round(n.start, 3), 0), n.amp)
        if "PM" in n.marks:
            mute.add(round(n.start, 3))
    out = []
    for e in events:
        if e.status not in ("ok", "octave", "fixed"):
            continue
        t = at(e)
        if t is None:
            continue
        bar, beat = grid.bar_of(e.time)
        k = round(e.time, 3)
        out.append(dict(at=t, time=e.time, pitches=sorted(e.pitches), open=[s for s, f in e.tab if s and f == 0], bar=bar, beat=round(beat, 2),
                        label=e.name or "+".join(note_name(p) for p in sorted(e.pitches)), amp=amp.get(k, 1.0), mute=k in mute))
    out.sort(key=lambda k: k["at"])
    for a, b in zip(out, out[1:] + [None]):
        a["next"] = b["at"] if b else a["at"] + 1.0
    return out


def report(events, passes: list[list[dict]], grid: Grid, notes, audio: np.ndarray, sr: int, tuning: list[int], shift: int = 0,
           latency: float = 0.0) -> dict | None:
    """Everything above for a session. `passes`: the events of each one (follow.snapshot_events). `shift`: how far what
    you play is from the tab (−transpose); `tuning`: how the open strings sound."""
    class _One:
        pass
    found = []
    for p in passes:
        for e, x in zip(events, p):
            o = _One()
            o.__dict__.update(x, pitches=[q + shift for q in e.pitches], tab=e.tab, name=e.name)
            found.append(o)
    at = lambda e: (e.heard[0] if e.heard else e.due + e.dt if e.dt is not None else None)
    strokes = strokes_of(found, grid, notes, lambda e: None if at(e) is None else at(e) + latency)[-MAX_STROKES:]
    if not strokes:
        return None
    out = dict(loudness=loudness(strokes, audio, sr, grid), muting=muting(strokes, audio, sr), ringing=ringing(strokes, audio, sr, tuning))
    return out if any(out.values()) else None


# ---------------------------------------------------------------- the strumming pattern
def slots_of(strum: str | None) -> list[str]:
    """"D.DU.UDU" → what the hand does in each part of the bar: D, U, or "." (it passes without touching)."""
    return ["." if c in "._" else c for c in str(strum or "") if c in "DU._"]


def strumming(hits: list[list[float]], grid: Grid, strum: str | None, swing: float = 0.0) -> dict | None:
    """Which strokes of the pattern you played. hits: seconds of the song at which a stroke was heard, one list for
    each pass. → {bars, slots: [{sign, beat, part, played, of}], missed: [index], added: [index]}"""
    signs = slots_of(strum)
    bpb = grid.bpb
    if not signs or len(signs) % bpb or not hits or not any(hits):
        return None
    per = len(signs) // bpb
    place = lambda i: i // per + (swing if swing and per == 2 and i % 2 else (i % per) / per)
    played, bars = np.zeros(len(signs), int), 0
    for one in hits:
        by_bar: dict[int, set] = {}
        for t in one:
            bar, beat = grid.bar_of(t)
            x = beat - 1
            d = [abs(x - place(i)) for i in range(len(signs))] + [abs(x - bpb)]
            i = int(np.argmin(d))
            if d[i] <= .4 / per:
                by_bar.setdefault(bar + (i == len(signs)), set()).add(i % len(signs))
        full = [b for b in by_bar if len(by_bar[b]) >= 2]
        bars += len(full)
        for b in full:
            for i in by_bar[b]:
                played[i] += 1
    if bars < 2:
        return None
    rows = [dict(sign=s, beat=i // per + 1, part=i % per, per=per, played=int(played[i])) for i, s in enumerate(signs)]
    return dict(bars=bars, slots=rows, missed=[i for i, r in enumerate(rows) if r["sign"] != "." and r["played"] < .7 * bars],
                added=[i for i, r in enumerate(rows) if r["sign"] == "." and r["played"] > .3 * bars])
