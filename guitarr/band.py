"""A MIDI or Guitar Pro file as a band: its instruments, when each one plays, and the file rewritten so that every instrument has
a channel of its own (to play it whole and to mute, solo or change the sound of one)."""
from __future__ import annotations

import contextlib
import io
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import mido

from . import gp, score
from .reference import ReferenceError, midi_file, midi_grid, string_tracks

DRUMS = 9                                  # the General MIDI drum channel (0-based)
PORT = 16                                  # channels in a MIDI port: more instruments go to the next port
# what "listen to my part with" plays: the General MIDI program and the controllers that shape it
SOUNDS = {"acoustic": (25, {}), "electro": (25, {74: 86, 91: 8}), "classical": (24, {}), "clean": (27, {}), "distorted": (30, {})}


@dataclass
class Line:
    """The notes of one track, channel and program: what gets an output channel."""
    track: int
    channel: int
    program: int                           # the one that sounds
    name: str
    out: int = 0                           # port * 16 + channel in the rewritten file
    notes: list[tuple[int, int, int, int]] = field(default_factory=list)      # start tick, end tick, pitch, velocity


def _lines(mid: mido.MidiFile) -> list[Line]:
    """Same split and order as pretty_midi (so list numbers match reference.list_tracks), but a program set from
    another track counts too, as in any player."""
    changes: dict[int, list[tuple[int, int]]] = {}                 # channel → (tick, program), from every track
    for tr in mid.tracks:
        at = 0
        for m in tr:
            at += m.time
            if m.type == "program_change":
                changes.setdefault(m.channel, []).append((at, m.program))
    for c in changes.values():
        c.sort(key=lambda x: x[0])
    lines: dict[tuple[int, int, int], Line] = {}
    for k, tr in enumerate(mid.tracks):
        at, name, program, on = 0, "", {}, {}
        for m in tr:
            at += m.time
            if m.type == "track_name":
                name = m.name.strip()
            elif m.type == "program_change":
                program[m.channel] = m.program
            elif m.type == "note_on" and m.velocity > 0:
                on.setdefault((m.channel, m.note), []).append((at, m.velocity))
            elif m.type in ("note_off", "note_on"):
                held = on.pop((m.channel, m.note), [])
                closing = [x for x in held if x[0] != at]
                if closing and len(closing) < len(held):
                    on[(m.channel, m.note)] = [x for x in held if x[0] == at]
                for start, vel in closing:
                    p = program.get(m.channel, 0)
                    line = lines.get((k, m.channel, p))
                    if line is None:
                        real = p
                        if m.channel not in program and changes.get(m.channel):
                            before = [x for x in changes[m.channel] if x[0] <= start]
                            real = (before[-1] if before else changes[m.channel][0])[1]
                        line = lines[(k, m.channel, p)] = Line(k, m.channel, real, name)
                    line.notes.append((start, at, m.note, vel))
    return list(lines.values())


def _place(lines: list[Line]) -> None:
    """Gives every line a channel: all the drums share the drum channel, the rest get one each."""
    free = (c for c in range(10_000) if c % PORT != DRUMS)
    for ln in lines:
        ln.out = DRUMS if ln.channel == DRUMS else next(free)


def _rows(path: Path, mid: mido.MidiFile, lines: list[Line]) -> list[dict]:
    """The instruments people see, numbered like reference.list_tracks (index None: only to listen to)."""
    rows, used = [], set()
    groups = string_tracks(path)
    for k, g in enumerate(groups):                                # one channel per string: they are one instrument
        own = [ln for ln in lines if ln.track in g["tracks"]]
        used |= {id(ln) for ln in own}
        for ln in own:
            ln.program = g["program"]
        rows.append(dict(index=k, name=g["name"], program=g["program"], lines=own))
    k = 0
    drums = [ln for ln in lines if ln.channel == DRUMS]
    for ln in lines:
        if ln.channel == DRUMS or id(ln) in used:
            continue
        rows.append(dict(index=None if groups else k, name=ln.name, program=ln.program, lines=[ln]))
        k += 1
    if drums:
        rows.append(dict(index=None, name=drums[0].name, program=drums[0].program, drum=True, lines=drums))
    return rows


def _load(path: Path) -> tuple[mido.MidiFile, list[Line], list[dict]]:
    try:
        mid = midi_file(path)
        lines = _lines(mid)
    except (OSError, EOFError, ValueError, KeyError, IndexError) as e:
        raise ReferenceError(f"Could not read the MIDI file: {e}") from e
    if not lines:
        raise ReferenceError("The MIDI file has no tracks with notes.", "song_no_notes")
    _place(lines)
    return mid, lines, _rows(path, mid, lines)


def _spans(notes: list[tuple[float, float]], gap: float) -> list[list[float]]:
    """When an instrument plays: its notes joined while the silence between them is shorter than `gap`."""
    out: list[list[float]] = []
    for a, b in sorted(notes):
        if out and a - out[-1][1] < gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [[round(a, 2), round(b, 2)] for a, b in out]


def _boost(mid: mido.MidiFile, lines: list[Line]) -> float:
    """What brings a file to a usual loudness: some are written very soft. From the loudest instrument's velocity
    and channel volume (both squared, as a General MIDI synthesizer does)."""
    volume: dict[int, int] = {}
    for tr in mid.tracks:
        for m in tr:
            if m.type == "control_change" and m.control == 7:
                volume[m.channel] = max(m.value, volume.get(m.channel, 0))
    loud = 0.0
    for ln in lines:
        vel = sorted(n[3] for n in ln.notes)[int(len(ln.notes) * 0.9)]
        loud = max(loud, (vel / 127 * (volume.get(ln.channel, 100) or 100) / 127) ** 2)
    return round(min(5.0, max(0.7, 0.5 / loud)), 2)


@contextlib.contextmanager
def _as_midi(path: Path):
    """→ (the song as a MIDI file, the numbers list_tracks gives its tracks or None when they're the MIDI's own).
    A Guitar Pro file is written out as MIDI, with its repeats played, only while it's read."""
    if Path(path).suffix.lower() not in gp.GP_EXT:
        yield path, None
        return
    try:
        sc = gp.load(path)
    except gp.GpError as e:
        raise ReferenceError(str(e), e.code) from e
    mid, parts = score.midi(sc)
    listed = [k for k, p in enumerate(sc.parts) if not p.drum]
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "band.mid"
        mid.save(str(out))
        yield out, {k + 1: listed.index(p) if p in listed else None for k, p in enumerate(parts)}


def _load_song(path: Path, numbers: dict | None) -> tuple[mido.MidiFile, list[Line], list[dict]]:
    mid, lines, rows = _load(path)
    if numbers is not None:                                       # tracks without notes keep their number there
        for r in rows:
            r["index"] = None if r.get("drum") else numbers[r["lines"][0].track]
    return mid, lines, rows


def describe(path: Path) -> dict:
    """The instruments with their General MIDI sound, their channels in `whole_midi` and when each one plays."""
    with _as_midi(path) as (midi, numbers):
        return _describe(midi, numbers)


def _describe(path: Path, numbers: dict | None) -> dict:
    pm, grid = midi_grid(path)
    mid, lines, rows = _load_song(path, numbers)
    sec = pm.tick_to_time
    end = max(sec(n[1]) for r in rows for ln in r["lines"] for n in ln.notes)
    bar = grid.bar_time(2) - grid.bar_time(1)
    tracks = [dict(index=r["index"], name=r["name"], program=r["program"], drum=bool(r.get("drum")),
                   channels=sorted({ln.out for ln in r["lines"]}), notes=sum(len(ln.notes) for ln in r["lines"]),
                   spans=_spans([(sec(n[0]), sec(n[1])) for ln in r["lines"] for n in ln.notes], bar)) for r in rows]
    last = grid.bar_index(max(0.0, end - 0.02))
    return dict(duration=round(end, 2), boost=_boost(mid, lines), tracks=tracks, bars=[round(grid.bar_time(b), 3) for b in range(1, last + 2)])


def whole_midi(path: Path, track: int | None = None, sound: str | None = None, without: int | None = None, speed: float = 1.0) -> bytes:
    """The song rewritten with one channel per instrument. `sound` (one of SOUNDS) changes what instrument `track` plays;
    `without` leaves one out and `speed` changes the tempo (to mix your take with the rest)."""
    with _as_midi(path) as (midi, numbers):
        mid, lines, rows = _load_song(midi, numbers)
    swap = SOUNDS.get(sound or "") if track is not None else None
    swapped = {id(ln) for r in rows if r["index"] == track for ln in r["lines"]} if swap else set()
    head: list[tuple[int, int, object]] = []                      # tick, order, message
    parts: dict[int, list[tuple[int, int, object]]] = {id(ln): [] for ln in lines}
    of_track = {}
    of_channel = {}
    for ln in lines:
        of_track.setdefault((ln.track, ln.channel), []).append(ln)
        of_channel.setdefault(ln.channel, []).append(ln)
    if without is not None:
        out_of = {id(ln) for r in rows if r["index"] == without for ln in r["lines"]}
        lines = [ln for ln in lines if id(ln) not in out_of]
    end, order = 0, 0
    if speed != 1:
        head.append((0, -1, mido.MetaMessage("set_tempo", tempo=round(500_000 / speed))))      # what a file that says nothing plays at
    for k, tr in enumerate(mid.tracks):
        at = 0
        for m in tr:
            at += m.time
            order += 1
            end = max(end, at)
            if m.type in ("set_tempo", "time_signature", "key_signature", "sysex"):
                head.append((at, order, m.copy(tempo=min(0xFFFFFF, round(m.tempo / speed))) if m.type == "set_tempo" else m))
            elif not m.is_meta and hasattr(m, "channel") and m.type not in ("note_on", "note_off"):
                for ln in of_track.get((k, m.channel)) or of_channel.get(m.channel, []):     # set up from another track
                    if m.type == "program_change" and (id(ln) in swapped or m.program != ln.program):
                        continue                                  # each line keeps its own instrument
                    if m.type == "control_change" and id(ln) in swapped and m.control in (0, 32, *swap[1]):
                        continue                                  # its bank and the shape of the new sound
                    parts.get(id(ln), []).append((at, order, m.copy(channel=ln.out % PORT, time=0)))
    out = mido.MidiFile(type=1, ticks_per_beat=mid.ticks_per_beat)
    out.tracks.append(_track(head, end))
    for ln in lines:
        ch, ev = ln.out % PORT, parts[id(ln)]
        program, controls = (swap if id(ln) in swapped else (ln.program, {}))
        ev.append((0, -2, mido.Message("program_change", channel=ch, program=program)))
        ev += [(0, -1, mido.Message("control_change", channel=ch, control=c, value=v)) for c, v in controls.items()]
        for a, b, pitch, vel in ln.notes:                         # at the same tick: notes end, controllers move, notes start
            ev.append((b, 0, mido.Message("note_off", channel=ch, note=pitch)))
            ev.append((a, order + 1, mido.Message("note_on", channel=ch, note=pitch, velocity=vel)))
        out.tracks.append(_track(ev, end, port=ln.out // PORT))
    buf = io.BytesIO()
    out.save(file=buf)
    return buf.getvalue()


def _track(events: list[tuple[int, int, object]], end: int, port: int = 0) -> mido.MidiTrack:
    tr = mido.MidiTrack([mido.MetaMessage("midi_port", port=port, time=0)])
    at = 0
    for tick, _, m in sorted(events, key=lambda e: e[:2]):
        tr.append(m.copy(time=tick - at))
        at = tick
    tr.append(mido.MetaMessage("end_of_track", time=max(0, end - at)))
    return tr
