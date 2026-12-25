"""A written score and how it's played: repeats, endings and jumps (D.C., D.S., coda, fine) unfolded into the bars
you actually play, in order. Guitar Pro (every version) and MusicXML files are read into this."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .core import STANDARD_TUNING, Grid, Note, Reference

MAX_BARS = 4000                            # a file with absurd repeat counts still ends


@dataclass
class ScoreNote:
    start: float                           # quarter notes from the start of its bar
    dur: float                             # in quarter notes
    pitch: int                             # as written: a bend starts here
    string: int | None = None              # 1 = highest
    fret: int | None = None
    vel: int = 95
    tie: bool = False                      # goes on from the note before it on its string
    dead: bool = False                     # muted: no pitch to grade
    bend: float = 0.0                      # semitones up
    hammer: bool = False                   # the next note on the string is hammered on or pulled off
    slide: bool = False                    # slides into the next note on the string
    grace: int | None = None               # a grace note comes just before it, from this pitch
    marks: tuple[str, ...] = ()            # "PM", "~", "harm", "ring", "tr"


@dataclass
class Bar:
    num: int = 4
    den: int = 4
    open: bool = False                     # a repeat starts here
    close: int = 0                         # how many times more it goes back from the end of this bar
    endings: frozenset[int] = frozenset()  # the passes that play it (1st and 2nd endings); empty = every pass
    marker: str = ""
    targets: frozenset[str] = frozenset()  # segno, segno2, coda, coda2, fine
    jump: str = ""                         # "dc", "ds", "ds2" and, after a space, where that pass ends: coda, coda2, fine
    to_coda: str = ""                      # "coda" or "coda2": the "To Coda" sign
    tempos: list[tuple[float, float]] = field(default_factory=list)      # (quarter notes into the bar, bpm)

    @property
    def quarters(self) -> float:
        return self.num * 4 / self.den


@dataclass
class Part:
    name: str
    bars: list[list[ScoreNote]]
    tuning: list[int] = field(default_factory=lambda: list(STANDARD_TUNING))     # string 1 first
    capo: int = 0
    program: int = 25
    drum: bool = False
    volume: int = 100                      # 0-127


@dataclass
class Score:
    bars: list[Bar]
    parts: list[Part]
    title: str = ""
    artist: str = ""
    bpm: float = 120.0
    key: tuple[int, bool] | None = None    # (sharps, or flats when negative; minor?)


def signature(num: int, den: int) -> tuple[int, int]:
    """A time signature that can be written, or 4/4 when the file says something else (0/4, 4/5)."""
    return (num, den) if 1 <= num <= 99 and den in (1, 2, 4, 8, 16, 32, 64) else (4, 4)


def sane(score: Score) -> Score:
    """Without what a damaged file can say and nobody can play: notes that aren't on any instrument, or that start or
    last for ever, and impossible tempos."""
    tempo = lambda v: 5 <= v <= 1000
    score.bpm = score.bpm if tempo(score.bpm) else 120.0
    for b in score.bars:
        b.num, b.den = signature(b.num, b.den)
        b.tempos = [(q, v) for q, v in b.tempos if tempo(v) and 0 <= q < math.inf]
    good = lambda n: 0 <= n.pitch <= n.pitch + n.bend <= 127 and 0 <= n.start < 1000 and 0 <= n.dur < 1000 \
        and (n.grace is None or 0 <= n.grace <= 127)
    for p in score.parts:
        p.bars = [[n for n in bar if good(n)] for bar in p.bars]
    return score


def _pairs(bars: list[Bar], span: list[frozenset[int]]) -> dict[int, int]:
    """Where each repeat sign goes back to: the last start still open, else the one used before, else the first bar.
    The signs of one group of endings share their start."""
    waiting, last, prev, out = [], 0, None, {}
    for i, b in enumerate(bars):
        if b.open:
            waiting.append(i)
        if b.close:
            same_group = prev is not None and span[i] and all(span[prev:i + 1])
            if waiting and not same_group:
                last = waiting.pop()
            out[i] = last
            prev = i
    return out


def play_order(bars: list[Bar]) -> list[int]:
    """The bars as played (0-based indices of the written ones), as Guitar Pro plays them: repeats can be nested, a
    D.C. or D.S. waits for the last pass of the repeats it's in, and after it the repeats aren't taken again (only
    their last ending is played) until the coda."""
    span, cur = [], frozenset()                        # an ending lasts until its repeat sign, the next ending or a new repeat
    for b in bars:
        cur = b.endings or (frozenset() if b.open else cur)
        span.append(cur)
        if b.close:
            cur = frozenset()
    back = _pairs(bars, span)
    group: list[tuple[int, int, int] | None] = []      # for a bar in an ending: (first bar, bar after the last, passes)
    for i in range(len(bars)):
        if not span[i]:
            group.append(None)
            continue
        a = next((k for k in range(i, -1, -1) if bars[k].open), 0)
        z = next((k for k in range(i + 1, len(bars)) if bars[k].open), len(bars))
        closes = [bars[k].close + 1 for k in range(a, z) if bars[k].close]
        group.append((a, z, max(closes + [max(e) for e in span[a:z] if e])) if closes else None)     # no repeat: not endings

    passes: dict[int, int] = {}                        # start of a group with endings → the pass it's on
    gone: dict[int, int] = {}                          # repeat sign → times it went back
    find = lambda sign: next((k for k, b in enumerate(bars) if sign in b.targets), None)

    def final(i: int) -> bool:
        """Every repeat bar i is in is on its last pass."""
        if group[i] and passes.get(group[i][0], 1) < group[i][2]:
            return False
        return all(passes.get(group[c][0], 1) >= group[c][2] if group[c] else gone.get(c, 0) >= bars[c].close
                   for c, a in back.items() if a <= i <= c)

    order: list[int] = []
    i, straight, until, used = 0, False, "", set()
    while i < len(bars) and len(order) < MAX_BARS:
        b, g = bars[i], group[i]
        n = passes.get(g[0], 1) if g else 1
        plays = not g or (g[2] if straight else n) in span[i]
        if straight and g and not any(g[2] in e for e in span[g[0]:g[1]]):
            plays = max(span[i]) == max(max(e) for e in span[g[0]:g[1]] if e)       # no ending for the last pass
        if plays:
            order.append(i)
        if b.close and not straight:
            if g:                                      # a sign in an ending that isn't played counts when no other is left
                go = n < g[2] and (plays or not any(n in e for e in span[i + 1:g[1]]))
                if go:
                    passes[g[0]] = n + 1
            else:
                go = gone.get(i, 0) < b.close
                if go:
                    gone[i] = gone.get(i, 0) + 1
            if go:
                for c in [c for c in back if back[i] <= c < i and not (g and group[c] and group[c][0] == g[0])]:
                    gone.pop(c, None)                  # the repeats inside start over
                    if group[c]:
                        passes.pop(group[c][0], None)
                i = back[i]
                continue
        if plays and straight and until == "fine" and "fine" in b.targets:
            break
        if plays and straight and b.to_coda and b.to_coda == until and find(until) is not None:
            i, straight, until = find(until), False, ""
            gone.clear()
            passes.clear()
            continue
        if plays and b.jump and i not in used and (straight or final(i)):
            where, _, end = b.jump.partition(" ")
            to = 0 if where == "dc" else find("segno2" if where == "ds2" else "segno")
            used.add(i)
            if to is not None:
                i, straight, until = to, True, end
                continue
        i += 1
    return order


@dataclass
class Played:
    """A score laid out in time: the written bar of each played one, and when it starts."""
    order: list[int]
    at: list[float]                        # quarter notes from the start; one more than the bars (the end)
    ticks: list[float]                     # tempo changes, in quarter notes
    bpms: list[float]
    secs: list[float]

    def sec(self, q: float) -> float:
        i = max(0, int(np.searchsorted(self.ticks, q + 1e-9, side="right")) - 1)
        return self.secs[i] + (q - self.ticks[i]) * 60 / self.bpms[i]


def lay_out(score: Score) -> Played:
    order = play_order(score.bars)
    entry, bpm = [], score.bpm                         # the tempo each written bar starts at
    for b in score.bars:
        entry.append(bpm)
        bpm = b.tempos[-1][1] if b.tempos else bpm
    at, ticks, bpms = [0.0], [], []
    for i in order:
        b = score.bars[i]
        for q, v in [(0.0, entry[i]), *sorted(b.tempos)]:
            pos = at[-1] + min(q, b.quarters)
            if ticks and abs(ticks[-1] - pos) < 1e-6:
                bpms[-1] = v
            elif not bpms or bpms[-1] != v:
                ticks.append(pos)
                bpms.append(v)
        at.append(at[-1] + b.quarters)
    ticks, bpms = ticks or [0.0], bpms or [score.bpm]
    secs = [0.0]
    for k in range(1, len(ticks)):
        secs.append(secs[-1] + (ticks[k] - ticks[k - 1]) * 60 / bpms[k - 1])
    return Played(order, at, ticks, bpms, secs)


@dataclass
class Sounding:
    """A note as played: ties joined, techniques worked out."""
    start: float                           # quarter notes from the start of the song
    end: float
    src: ScoreNote
    glide_from: int | None = None
    marks: tuple[str, ...] = ()


def sounding(part: Part, played: Played) -> list[Sounding]:
    """The part's notes in the order played. A tie only joins when the note before it really comes just before
    (going back in a repeat can break it: then it's played again)."""
    out: list[Sounding] = []
    held: dict[object, Sounding] = {}
    for k, i in enumerate(played.order):
        for n in sorted(part.bars[i] if i < len(part.bars) else [], key=lambda n: n.start):
            a = played.at[k] + n.start
            key = n.string if n.string is not None else ("p", n.pitch)
            prev = held.get(key)
            near = prev is not None and abs(prev.end - a) < 0.02
            if n.tie and near and not prev.src.dead:
                prev.end = a + n.dur
                continue
            s = Sounding(a, a + n.dur, n, marks=n.marks)
            if n.dead:
                s.marks = ("x", *s.marks)
            elif n.bend >= 0.75:
                s.glide_from = n.pitch
                s.marks = ("b", *s.marks)
            elif n.string is not None and prev is not None and near and not prev.src.dead \
                    and (prev.src.hammer or prev.src.slide) and prev.src.pitch != n.pitch:
                up = n.pitch > prev.src.pitch
                s.glide_from = prev.src.pitch
                s.marks = ((("/" if up else "\\") if prev.src.slide else "h" if up else "p"), *s.marks)
            elif n.grace is not None and n.grace != n.pitch:
                s.glide_from = n.grace
            out.append(s)
            held[key] = s
    return out


def pitch_of(s: Sounding) -> int:
    """What it sounds like once it gets there: a bend is graded at its top."""
    return s.src.pitch + (round(s.src.bend) if "b" in s.marks else 0)


def reference(score: Score, part: Part, path: str = "", fallback: str = "") -> Reference:
    """The part to practice against, in seconds, over the bars as played."""
    pl = lay_out(score)
    notes, muted = [], []
    for s in sounding(part, pl):
        n = s.src
        note = Note(pl.sec(s.start), pl.sec(s.end), pitch_of(s), n.vel / 127, n.string, n.fret,
                    glide_from=s.glide_from, marks=s.marks)
        (muted if n.dead else notes).append(note)
    notes.sort(key=lambda n: (n.start, n.pitch))
    beats, starts = [], []
    for k, i in enumerate(pl.order):
        b = score.bars[i]
        starts.append(len(beats))
        beats += [pl.sec(pl.at[k] + j * 4 / b.den) for j in range(b.num)]
    beats.append(pl.sec(pl.at[-1]))
    grid = Grid(beats, score.bars[pl.order[-1]].num if pl.order else 4, starts)
    if pl.order:
        grid.bar_nums[-1] = score.bars[pl.order[-1]].num          # it can't tell from the beats: no bar comes after
    return Reference(notes, grid, name=score.title or fallback, path=path, track=part.name, program=part.program,
                     tuning=[t + part.capo for t in part.tuning], muted=muted)


def sections(score: Score) -> list[dict]:
    """The marked sections in the bars as played: {name, key, from, to}. One that repeats right away is one section."""
    order = play_order(score.bars)
    marks: list[tuple[int, int]] = []                  # (played bar, written bar)
    for k, i in enumerate(order):
        if score.bars[i].marker and not (marks and marks[-1][1] == i):
            marks.append((k + 1, i))
    out, seen = [], {}
    for j, (bar, i) in enumerate(marks):
        name = score.bars[i].marker
        seen[name] = seen.get(name, 0) + 1
        end = marks[j + 1][0] - 1 if j + 1 < len(marks) else len(order)
        out.append({"name": name, "from": bar, "to": max(bar, end), "key": name if seen[name] == 1 else f"{name} ({seen[name]})"})
    return out


# ---------------------------------------------------------------- as MIDI (to hear the whole band)
TPQ = 960
BEND_RANGE = 12                            # semitones the pitch wheel moves


def midi(score: Score):
    """The whole score as a MIDI file, one track per part that plays (→ file, the part number of each track)."""
    import mido

    pl = lay_out(score)
    tick = lambda q: int(round(q * TPQ))
    out = mido.MidiFile(type=1, ticks_per_beat=TPQ)
    head = [(tick(q), mido.MetaMessage("set_tempo", tempo=min(0xFFFFFF, mido.bpm2tempo(v)))) for q, v in zip(pl.ticks, pl.bpms)]
    sig = None
    for k, i in enumerate(pl.order):
        b = score.bars[i]
        if (b.num, b.den) != sig:
            sig = (b.num, b.den)
            head.append((tick(pl.at[k]), mido.MetaMessage("time_signature", numerator=b.num, denominator=b.den)))
    out.tracks.append(_midi_track(head))
    numbers: list[int] = []
    melodic = [c for c in range(16) if c != 9]
    for p, part in enumerate(score.parts):
        notes = sounding(part, pl)
        if not notes:
            continue
        ch = 9 if part.drum else melodic[len(numbers) % 15]
        ev = [(0, mido.MetaMessage("track_name", name=(part.name or f"Track {p + 1}").encode("latin-1", "replace").decode("latin-1")))]
        ev.append((0, mido.Message("program_change", channel=ch, program=part.program)))
        ev.append((0, mido.Message("control_change", channel=ch, control=7, value=part.volume)))
        if any("b" in s.marks for s in notes) and not part.drum:
            ev += [(0, mido.Message("control_change", channel=ch, control=c, value=v))
                   for c, v in ((101, 0), (100, 0), (6, BEND_RANGE), (38, 0))]
        keys: list[list[int]] = []                     # [start, end, pitch, velocity]
        last: dict[int, list[int]] = {}
        for s in sorted(notes, key=lambda s: s.start):
            n = s.src
            a, z = tick(s.start), max(tick(s.start) + 30, tick(s.end) - 5)
            if n.dead and not part.drum:
                z = min(z, a + TPQ // 12)              # a click, not a note
            elif "PM" in s.marks:
                z = min(z, a + max(TPQ // 8, (z - a) // 2))
            elif "ring" in s.marks:
                z = max(z, a + TPQ * 2)
            pitch = min(127, max(0, n.pitch))
            if pitch in last and last[pitch][1] > a:   # the same key again: the one ringing stops first
                last[pitch][1] = a
            last[pitch] = [a, z, pitch, min(127, max(1, n.vel // 2 if n.dead else n.vel))]
            keys.append(last[pitch])
            if "b" in s.marks and not part.drum:
                top, rise = min(8191, int(8192 * min(n.bend, BEND_RANGE) / BEND_RANGE)), max(8, min(z - a, TPQ) // 2)
                ev += [(a + rise * j // 8, mido.Message("pitchwheel", channel=ch, pitch=top * j // 8)) for j in range(1, 9)]
                ev.append((z, mido.Message("pitchwheel", channel=ch, pitch=0)))
        for a, z, pitch, vel in keys:
            if z > a:
                ev.append((a, mido.Message("note_on", channel=ch, note=pitch, velocity=vel)))
                ev.append((z, mido.Message("note_off", channel=ch, note=pitch)))
        out.tracks.append(_midi_track(ev))
        numbers.append(p)
    return out, numbers


def _midi_track(events: list):
    import mido

    tr, at = mido.MidiTrack(), 0
    rank = lambda m: 0 if m.type == "note_off" else 2 if m.type == "note_on" else 1      # end, set up, start
    for t, m in sorted(events, key=lambda e: (e[0], rank(e[1]))):
        tr.append(m.copy(time=t - at))
        at = t
    return tr
