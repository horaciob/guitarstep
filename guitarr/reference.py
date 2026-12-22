"""Reference loading (MIDI, Guitar Pro, audio, chord charts) and cached audio→notes transcription."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import logging
import subprocess
import sys
import warnings
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from . import config
from .core import STANDARD_TUNING, TUNINGS, Grid, Note, Reference

MIDI_EXT = {".mid", ".midi"}
GP_EXT = {".gp3", ".gp4", ".gp5", ".gtp"}
AUDIO_EXT = {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aif", ".aiff"}
from .importers import MUSICXML_EXT, TAB_EXT, ImportError_, load_musicxml, load_tab  # noqa: E402

REFERENCE_EXT = MIDI_EXT | GP_EXT | AUDIO_EXT | TAB_EXT | MUSICXML_EXT

Log = Callable[[str], None]


class ReferenceError(Exception):
    """User-facing error while loading a reference (message ready to show)."""


@dataclass
class RefOptions:
    path: Path | None = None
    track: str | None = None
    separate: bool = False
    start_bar: int | None = None
    end_bar: int | None = None
    bpm: float | None = None
    first_beat: float = 0.0
    beats_per_bar: int = 4
    onset_threshold: float = 0.5
    frame_threshold: float = 0.3
    min_amp: float = 0.2
    chart: dict | None = None       # chord chart instead of a file
    notes: list[int] | None = None  # MIDI note sequence (course exercises)
    tab: list[dict] | None = None   # tab steps: string, fret, pitch, glide_from (licks, bends)
    timed: list[dict] | None = None  # notes with rhythm: {pitch, start, beats} in beats (melodic echo), at `bpm`

    @property
    def tx(self) -> dict:
        return dict(onset_threshold=self.onset_threshold, frame_threshold=self.frame_threshold,
                    min_amp=self.min_amp)


def file_hash(path: Path, *extra) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    h.update(repr(extra).encode())
    return h.hexdigest()[:16]


# ---------------------------------------------------------------- transcription (basic-pitch)
HARMONIC_INTERVALS = {12, 19, 24, 28, 31, 36}  # 2nd..8th harmonic, in semitones


def clean_notes(notes: list[Note], win: float = 0.05) -> list[Note]:
    """Removes the two typical guitar-transcription artifacts:

    - harmonics: a weak note starting together with a lower, stronger one at a
      harmonic interval (octave, 12th, two octaves...).
    - ringing: the previous note still sounding, re-detected as a short weak
      note right at the next attack.

    O(n·k) with k = notes in the window: binary search over the onsets.
    """
    notes = sorted(notes, key=lambda n: (n.start, n.pitch))
    starts = np.array([n.start for n in notes])
    by_pitch: dict[int, list[Note]] = {}
    for n in notes:
        by_pitch.setdefault(n.pitch, []).append(n)
    keep = []
    for i, n in enumerate(notes):
        lo = int(np.searchsorted(starts, n.start - win, side="left"))
        hi = int(np.searchsorted(starts, n.start + win, side="right"))
        stronger = [notes[j] for j in range(lo, hi) if j != i and notes[j].amp > n.amp]
        drop = any((n.pitch - m.pitch) in HARMONIC_INTERVALS and n.amp < 0.65 * m.amp for m in stronger)
        if not drop and stronger:
            drop = any(abs(p.end - n.start) < 0.08 and p.start < n.start - win for p in by_pitch[n.pitch])
        if not drop:
            keep.append(n)
    return keep


def _quiet_import_basic_pitch():
    root = logging.getLogger()
    lvl = root.level
    root.setLevel(logging.ERROR)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            from basic_pitch import ICASSP_2022_MODEL_PATH
            from basic_pitch.inference import predict
    finally:
        root.setLevel(lvl)
    return predict, ICASSP_2022_MODEL_PATH


def transcribe(path: Path, onset_threshold: float = 0.5, frame_threshold: float = 0.3,
               min_amp: float = 0.2, use_cache: bool = True) -> list[Note]:
    path = Path(path)
    cache = _tx_cache(path, onset_threshold, frame_threshold)
    raw = None
    if use_cache and cache.exists():
        try:
            raw = json.loads(cache.read_text())
        except (OSError, json.JSONDecodeError):
            raw = None
    if raw is None:
        predict, model = _quiet_import_basic_pitch()
        with contextlib.redirect_stdout(io.StringIO()), warnings.catch_warnings():  # CoreML prints debug output
            warnings.simplefilter("ignore")
            _, _, events = predict(
                str(path), model,
                onset_threshold=onset_threshold, frame_threshold=frame_threshold,
                minimum_note_length=60,       # ms
                minimum_frequency=75,         # ~D2, below the 6th string in drop D
                maximum_frequency=1400,       # ~F6, fret 24 of the 1st string
                melodia_trick=True,
            )
        raw = [[float(s), float(e), int(p), float(a)] for s, e, p, a, *_ in events]
        if use_cache:
            config.write_text_atomic(cache, json.dumps(raw))
    notes = [Note(s, e, p, a) for s, e, p, a in raw if a >= min_amp]
    return clean_notes(notes)


def _tx_cache(path: Path, onset_threshold: float, frame_threshold: float) -> Path:
    return config.CACHE_DIR / "transcriptions" / f"{file_hash(path, 'tx-v1', onset_threshold, frame_threshold)}.json"


def _separated(path: Path) -> tuple[Path, Path]:
    outdir = config.CACHE_DIR / "separated" / file_hash(path)
    return outdir, outdir / "htdemucs_6s" / path.stem / "guitar.wav"


def _beats_cache(path: Path) -> Path:
    return config.CACHE_DIR / "beats" / f"{file_hash(path, 'beats-v1')}.json"


def audio_ready(opts: RefOptions) -> bool:
    """False when loading this reference would first have to transcribe a recording (minutes of work:
    the web service does it as a job, see jobs.py)."""
    path = Path(opts.path) if opts.path else None
    if path is None or path.suffix.lower() not in AUDIO_EXT or not path.exists():
        return True
    src = _separated(path)[1] if opts.separate else path
    return src.exists() and _tx_cache(src, opts.onset_threshold, opts.frame_threshold).exists() \
        and _beats_cache(src).exists()


def separate_guitar(path: Path, log: Log = print) -> Path:
    """Isolates the guitar with Demucs (6-stem model), cached by file content."""
    outdir, out = _separated(path)
    if out.exists():
        log(f"[demucs] using cached separation: {out}")
        return out
    log(f"[demucs] separating the guitar from {path.name} (this can take a while)...")
    try:
        subprocess.run([sys.executable, "-m", "demucs", "-n", "htdemucs_6s", "--two-stems", "guitar",
                        "-o", str(outdir), str(path)], check=True)
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        raise ReferenceError("Demucs failed. Is it installed? pip install demucs") from e
    log(f"[demucs] isolated guitar: {out}")
    return out


def audio_grid(path: Path) -> Grid:
    cache = _beats_cache(path)
    beats = None
    if cache.exists():
        try:
            beats = json.loads(cache.read_text())
        except (OSError, json.JSONDecodeError):          # cut short while it was written: made again
            beats = None
    if beats is None:
        import librosa

        y, sr = librosa.load(str(path), sr=22050, mono=True)
        _, b = librosa.beat.beat_track(y=y, sr=sr, units="time")
        beats = [float(x) for x in b]
        config.write_text_atomic(cache, json.dumps(beats))
    return Grid(beats, 4)


def save_midi(notes: list[Note], path: Path) -> None:
    import pretty_midi

    pm = pretty_midi.PrettyMIDI()
    inst = pretty_midi.Instrument(program=25)
    inst.notes = [pretty_midi.Note(int(np.clip(n.amp * 127, 1, 127)), n.pitch, n.start, n.end)
                  for n in notes]
    pm.instruments.append(inst)
    pm.write(str(path))


# ---------------------------------------------------------------- tablature
def assign_tab(notes: list[Note], tuning: list[int] = STANDARD_TUNING, max_fret: int = 22,
               win: float = 0.035) -> None:
    """Picks string/fret for notes that don't have one, trying not to move the
    hand much (greedy heuristic: the highest note of each chord goes first)."""
    hand = 5.0
    i = 0
    notes_sorted = sorted(notes, key=lambda n: (n.start, -n.pitch))
    while i < len(notes_sorted):
        j = i
        while j < len(notes_sorted) and notes_sorted[j].start - notes_sorted[i].start <= win:
            j += 1
        group = notes_sorted[i:j]
        used = {n.string for n in group if n.string}
        frets = []
        for n in sorted(group, key=lambda n: -n.pitch):
            if n.string:
                if n.fret:
                    frets.append(n.fret)
                continue
            best = None
            for s, open_p in enumerate(tuning, start=1):
                f = n.pitch - open_p
                if s in used or not 0 <= f <= max_fret:
                    continue
                cost = 1.5 if f == 0 else abs(f - hand) + 0.05 * f
                if best is None or cost < best[0]:
                    best = (cost, s, f)
            if best:
                n.string, n.fret = best[1], best[2]
                used.add(best[1])
                if best[2]:
                    frets.append(best[2])
        if frets:
            hand = 0.6 * hand + 0.4 * float(np.mean(frets))
        i = j


# ---------------------------------------------------------------- MIDI
def midi_file(path: Path):
    """The MIDI file with every tempo and time signature in its first track, where readers look for them."""
    import mido

    mid = mido.MidiFile(str(path), clip=True)
    timing = ("set_tempo", "time_signature")
    if not any(m.type in timing for tr in mid.tracks[1:] for m in tr):
        return mid
    first, rest = [], []
    for k, tr in enumerate(mid.tracks):
        at, keep = 0, []
        for m in tr:
            at += m.time
            (first if k == 0 or m.type in timing else keep).append((at, m))
        rest.append(keep)
    rest[0] = [e for e in sorted(first, key=lambda e: e[0]) if e[1].type != "end_of_track"]
    mid.tracks = []
    for events in rest:
        tr, at = mido.MidiTrack(), 0
        for tick, m in events:
            tr.append(m.copy(time=tick - at))
            at = tick
        mid.tracks.append(tr)
    return mid


def _pretty(path: Path):
    import pretty_midi

    buf = io.BytesIO()
    midi_file(path).save(file=buf)
    buf.seek(0)
    return pretty_midi.PrettyMIDI(buf)


def _midi_beats(pm) -> Grid:
    beats, downs = pm.get_beats(), pm.get_downbeats()
    bar_starts = np.unique(np.clip(np.searchsorted(beats, downs - 1e-6), 0, len(beats) - 1))
    sigs = pm.time_signature_changes
    return Grid(beats, sigs[-1].numerator if sigs else 4, bar_starts)


def midi_grid(path: Path):
    """→ (the file as pretty_midi reads it, its bars and beats)."""
    pm = _pretty(path)
    return pm, _midi_beats(pm)


def bass_tuning(lowest: int) -> list[int]:
    """A bass that reaches the part's lowest note: four strings, a fifth one, or that one tuned lower."""
    four = list(TUNINGS["bass_4"])
    return four if lowest >= four[-1] else four + [min(23, lowest)]


def _midi_instruments(pm):
    return [i for i in pm.instruments if not i.is_drum and i.notes]


def _pedal(inst) -> list[tuple[float, float]]:
    """When the sustain pedal is down (controller 64), as (from, to) in seconds."""
    out, down = [], None
    for c in sorted((c for c in inst.control_changes if c.number == 64), key=lambda c: c.time):
        if c.value >= 64 and down is None:
            down = c.time
        elif c.value < 64 and down is not None:
            out.append((down, c.time))
            down = None
    return out + ([(down, float("inf"))] if down is not None else [])


def ring_ends(ref: Reference) -> list[float]:
    """When each note stops sounding: its end, or with the pedal down, when it's lifted or its string plays again.
    Only for listening: what's graded keeps the written lengths."""
    out, again = [0.0] * len(ref.notes), {}
    for i in range(len(ref.notes) - 1, -1, -1):
        n = ref.notes[i]
        key = n.string or f"pitch {n.pitch}"
        lifted = next((b for a, b in ref.pedal if a <= n.end < b), None)
        out[i] = n.end if lifted is None else max(n.end, min(lifted, again.get(key, n.end + 6), n.end + 6))
        again[key] = n.start
    return out


def string_groups(path: Path, pm=None) -> list[dict]:
    """Instruments written as tab with one MIDI channel per string (Songsterr's export): a named track opens each
    instrument and the unnamed tracks after it hold one string each, channel 0 being the highest string.
    → [{name, tuning (string 1 first), notes: [Note with string and fret]}]; [] when the file isn't laid out like that.
    The tuning starts from standard and drops a string to its lowest note when a note goes below it."""
    pm = pm or _pretty(path)
    mid = midi_file(path)
    groups: list[dict] = []
    cur: dict | None = None
    for k, tr in enumerate(mid.tracks):
        name, program, at, notes, chans, on = None, 0, 0, [], set(), {}
        for msg in tr:
            at += msg.time
            if msg.type == "track_name" and msg.name.strip():
                name = msg.name.strip()
            elif msg.type == "program_change":
                program = msg.program
            elif msg.type == "note_on" and msg.velocity > 0:
                on[(msg.channel, msg.note)] = (at, msg.velocity)
                chans.add(msg.channel)
            elif msg.type in ("note_off", "note_on"):
                start = on.pop((msg.channel, msg.note), None)
                if start:
                    notes.append((start[0], at, msg.note, start[1], msg.channel))
        if name and not notes:                           # the header track: a new instrument starts
            cur = dict(name=name, program=program, notes=[], channels=set(), tracks=[])
            groups.append(cur)
            continue
        if name and notes:                               # a named track with notes is an instrument, not a string of one
            cur = None
            continue
        if not notes or cur is None or 9 in chans or len(chans) != 1 or (chans & cur["channels"]):
            cur = None if notes else cur
            continue
        cur["channels"] |= chans
        cur["tracks"].append(k)
        cur["notes"] += notes
    out, basses = [], []
    for g in groups:
        chans = g["channels"]
        if not (4 <= len(chans) <= 8 and max(chans) < 8):
            continue
        if 32 <= g["program"] <= 39:
            basses.append(g)
            continue
        n_strings = max(6, max(chans) + 1)
        tuning = list(STANDARD_TUNING[:n_strings]) + [STANDARD_TUNING[-1] - 5 * k for k in range(1, n_strings - 5)]
        for c in chans:                                  # a string can be tuned lower than standard (drop tunings)
            low = min(n[2] for n in g["notes"] if n[4] == c)
            tuning[c] = min(tuning[c], low)
        notes = sorted((Note(pm.tick_to_time(a), pm.tick_to_time(b), pitch, vel / 127, string=c + 1, fret=pitch - tuning[c])
                        for a, b, pitch, vel, c in g["notes"]), key=lambda n: (n.start, n.pitch))
        out.append(dict(name=g["name"], program=g["program"], tuning=tuning, notes=notes, tracks=g["tracks"]))
    for g in basses if out else []:                      # after the guitars, so their numbers don't move
        tuning = bass_tuning(min(n[2] for n in g["notes"]))
        notes = sorted((Note(pm.tick_to_time(a), pm.tick_to_time(b), pitch, vel / 127) for a, b, pitch, vel, _ in g["notes"]),
                       key=lambda n: (n.start, n.pitch))
        assign_tab(notes, tuning)
        out.append(dict(name=g["name"], program=g["program"], tuning=tuning, notes=notes, tracks=g["tracks"]))
    return out


def string_tracks(path: Path) -> list[dict]:
    """The instruments of `string_groups` with the numbers of the file's tracks they take."""
    return [dict(name=g["name"], program=g["program"], tracks=g["tracks"]) for g in string_groups(path)]


def _pick(items, track: str | None, name_of, is_guitar, path: Path, log: Log):
    if track is not None:
        sel = [x for k, x in enumerate(items) if track == str(k)] \
            or [x for x in items if track.lower() in (name_of(x) or "").lower()]     # "1" is a number before a piece of a name
        if not sel:
            raise ReferenceError(f"Track '{track}' not found. List the tracks with: guitarr tracks {path}")
        return sel[0]
    if len(items) > 1:
        guitars = [x for x in items if is_guitar(x)] or items
        log(f"⚠️  The file has {len(items)} tracks; using '{name_of(guitars[0]) or 'unnamed'}'. "
            f"Pick another with --track (see: guitarr tracks {path})")
        return guitars[0]
    return items[0]


def load_midi(path: Path, track: str | None = None, log: Log = print) -> Reference:
    pm, grid = midi_grid(path)
    tabbed = string_groups(path, pm)
    insts = tabbed or _midi_instruments(pm)
    if not insts:
        raise ReferenceError("The MIDI file has no tracks with notes.")
    if tabbed:                                           # one channel per string: the tab is in the file already
        g = _pick(tabbed, track, lambda x: x["name"], lambda x: len(x["tuning"]) == 6, path, log)
        inst, notes = None, g["notes"]
    else:
        inst = _pick(insts, track, lambda i: i.name, lambda i: 24 <= i.program <= 31, path, log)
        notes = sorted((Note(n.start, n.end, n.pitch, n.velocity / 127) for n in inst.notes),
                       key=lambda n: (n.start, n.pitch))
    if tabbed:
        return Reference(notes, grid, name=path.stem, path=str(path), track=g["name"], tuning=g["tuning"][:6],
                         program=g["program"])
    tuning = config.instrument_tuning()
    if 32 <= inst.program <= 39 and len(tuning) >= 6 and notes:        # a bass part goes on a bass
        tuning = bass_tuning(min(n.pitch for n in notes))
    assign_tab(notes, tuning)
    return Reference(notes, grid, name=path.stem, path=str(path), track=inst.name or track, tuning=tuning, program=int(inst.program),
                     pedal=_pedal(inst))


# ---------------------------------------------------------------- Guitar Pro
def _gp_tracks(song):
    return [t for t in song.tracks if not t.isPercussionTrack]


def load_gp(path: Path, track: str | None = None, log: Log = print) -> Reference:
    """Guitar Pro 3-5: comes with real string and fret. Repeats are read as written
    (not unfolded)."""
    import guitarpro

    try:
        song = guitarpro.parse(str(path))
    except Exception as e:  # invalid format / unsupported version
        raise ReferenceError(f"Could not read the Guitar Pro file: {e}") from e
    tracks = _gp_tracks(song)
    if not tracks:
        raise ReferenceError("The file has no guitar tracks.")
    tr = _pick(tracks, track, lambda t: t.name, lambda t: len(t.strings) in (6, 7, 8), path, log)

    # tempo map (ticks -> seconds) built from the tempo changes of every track
    changes = {0: float(song.tempo)}
    t0 = song.measureHeaders[0].start if song.measureHeaders else 0
    for t in song.tracks:
        for m in t.measures:
            for v in m.voices:
                for b in v.beats:
                    mt = b.effect.mixTableChange
                    if mt is not None and mt.tempo is not None and mt.tempo.value > 0:
                        changes[b.start - t0] = float(mt.tempo.value)
    ticks = np.array(sorted(changes))
    bpms = np.array([changes[k] for k in ticks])
    secs = np.concatenate([[0.0], np.cumsum(np.diff(ticks) * 60 / (bpms[:-1] * 960))])

    def sec(tick: float) -> float:
        tick -= t0
        i = int(np.searchsorted(ticks, tick, side="right") - 1)
        i = max(i, 0)
        return float(secs[i] + (tick - ticks[i]) * 60 / (bpms[i] * 960))

    beats, bar_starts = [], []
    for h in song.measureHeaders:
        bar_starts.append(len(beats))
        unit = h.timeSignature.denominator.time
        for k in range(h.timeSignature.numerator):
            beats.append(sec(h.start + k * unit))
    last = song.measureHeaders[-1] if song.measureHeaders else None
    if last is not None:
        beats.append(sec(last.end))
    tuning = [s.value for s in tr.strings]
    capo = int(getattr(tr, "offset", 0) or 0)

    notes: list[Note] = []
    open_by_string: dict[int, Note] = {}
    for m in tr.measures:
        for v in m.voices:
            for b in v.beats:
                if b.start is None:
                    continue
                s_t = sec(b.start)
                for n in b.notes:
                    dur_ticks = b.duration.time * (n.durationPercent or 1.0)
                    e_t = sec(b.start + dur_ticks)
                    if n.type == guitarpro.NoteType.tie and n.string in open_by_string:
                        open_by_string[n.string].end = e_t
                        continue
                    if n.type != guitarpro.NoteType.normal:
                        continue
                    note = Note(s_t, e_t, int(n.realValue) + capo, n.velocity / 127, n.string, n.value)
                    notes.append(note)
                    open_by_string[n.string] = note
    if not notes:
        raise ReferenceError(f"Track '{tr.name}' has no notes.")
    notes.sort(key=lambda n: (n.start, n.pitch))
    bpb = last.timeSignature.numerator if last is not None else 4
    grid = Grid(beats, bpb, bar_starts)
    return Reference(notes, grid, name=song.title or path.stem, path=str(path), track=tr.name, program=int(tr.channel.instrument),
                     tuning=[t + capo for t in tuning])


# ---------------------------------------------------------------- chord charts
OPEN_STRINGS = [40, 45, 50, 55, 59, 64]  # string 6 ... string 1


def load_chart(chart: dict) -> Reference:
    """Reference from a chord chart: one strum at the start of each chord.

        {"title": "...", "bpm": 118, "beats_per_bar": 4, "capo": 2,
         "bars": [{"chord": "G", "beats": 4, "frets": [3, 2, 0, 0, 0, 3]}, ...]}

    `frets` go from the 6th to the 1st string (-1 or null = not played), relative to the capo.
    """
    try:
        bpm = float(chart.get("bpm") or 90)
        bpb = int(chart.get("beats_per_bar") or 4)
        capo = int(chart.get("capo") or 0)
        bars = chart["bars"]
    except (KeyError, TypeError, ValueError) as e:
        raise ReferenceError(f"Invalid chart: {e}") from e
    beat = 60 / bpm
    swing = float(chart.get("swing") or 0.0)            # 0.6 = the offbeat eighth sits at 60% of the beat
    t = 0.0
    notes: list[Note] = []
    for b in bars:
        dur = float(b.get("beats") or bpb) * beat
        frets = b.get("frets") or []
        frac = (t / beat) % 1
        start = t + (swing - 0.5) * beat if swing and abs(frac - 0.5) < 1e-6 else t   # a chord on an offbeat swings too
        for i, f in enumerate(frets[:6]):
            if f is None or f < 0:
                continue
            notes.append(Note(start, t + dur * 0.95, OPEN_STRINGS[i] + capo + int(f), 0.8, 6 - i, int(f), b.get("chord")))
        t += dur
    if not notes:
        raise ReferenceError("The chart has no chords with a known fingering.")
    grid = Grid.from_bpm(bpm, 0.0, bpb, t + 10)
    return Reference(sorted(notes, key=lambda n: (n.start, n.pitch)), grid, name=chart.get("title") or "chart",
                     path=f"chart:{chart.get('id') or chart.get('title') or 'chart'}", capo=capo)
    # the tab is relative to the capo, so strings keep their standard-tuning labels


def load_note_sequence(pitches: list[int], bpm: float = 60) -> Reference:
    """Single notes, one per beat (to be played in wait mode)."""
    beat = 60 / bpm
    notes = [Note(k * beat, (k + 0.9) * beat, int(p), 0.8) for k, p in enumerate(pitches)]
    if not notes:
        raise ReferenceError("The exercise has no notes.")
    assign_tab(notes)
    return Reference(notes, Grid.from_bpm(bpm, 0.0, 4, len(notes) * beat + 10), name="exercise", path="exercise")


def load_timed_sequence(items: list[dict], bpm: float = 80) -> Reference:
    """Single notes with their own rhythm (start and length in beats), to be played in tempo mode."""
    beat = 60 / bpm
    notes = [Note(float(it["start"]) * beat, (float(it["start"]) + float(it["beats"]) * 0.9) * beat, int(it["pitch"]), 0.8)
             for it in items]
    if not notes:
        raise ReferenceError("The exercise has no notes.")
    assign_tab(notes)
    end = max(n.end for n in notes)
    return Reference(notes, Grid.from_bpm(bpm, 0.0, 4, end + 10), name="echo", path="echo")


# ---------------------------------------------------------------- listings / main entry point
def load_tab_sequence(steps: list[dict], bpm: float = 60) -> Reference:
    """Tab steps, one per beat (wait or bend mode). A bend or slide keeps the fret you pick
    and expects the pitch you arrive at."""
    beat = 60 / bpm
    notes, k = [], -1
    for st in steps:
        if not st.get("together") or k < 0:      # notes "together" share the previous step's beat
            k += 1
        notes.append(Note(k * beat, (k + 0.9) * beat, int(st["pitch"]), 0.8, st["string"], st["fret"],
                          glide_from=st.get("glide_from")))
    if not notes:
        raise ReferenceError("The exercise has no notes.")
    return Reference(notes, Grid.from_bpm(bpm, 0.0, 4, (k + 1) * beat + 10), name="exercise", path="exercise")


def list_tracks(path: Path) -> list[dict]:
    path = Path(path)
    ext = path.suffix.lower()
    out = []
    if ext in MIDI_EXT:
        import pretty_midi

        pm = _pretty(path)
        tabbed = string_groups(path, pm)
        if tabbed:                                       # one channel per string: one row per instrument, not per string
            return [dict(index=k, name=g["name"], kind="Electric Bass" if 32 <= g["program"] <= 39 else "guitar", notes=len(g["notes"]))
                    for k, g in enumerate(tabbed)]
        for k, i in enumerate(_midi_instruments(pm)):
            kind = "guitar" if 24 <= i.program <= 31 else pretty_midi.program_to_instrument_name(i.program)
            out.append(dict(index=k, name=i.name or "(unnamed)", kind=kind, notes=len(i.notes)))
    elif ext in GP_EXT:
        import guitarpro

        song = guitarpro.parse(str(path))
        for k, t in enumerate(_gp_tracks(song)):
            n = sum(len(b.notes) for m in t.measures for v in m.voices for b in v.beats)
            out.append(dict(index=k, name=t.name, kind=f"{len(t.strings)} strings", notes=n))
    return out


def load_reference(opts: RefOptions, log: Log = print) -> Reference:
    if opts.chart is not None:
        return _slice(load_chart(opts.chart), opts, log)
    if opts.timed is not None:
        return load_timed_sequence(opts.timed, opts.bpm or 80)
    if opts.notes is not None:
        return load_note_sequence(opts.notes)
    if opts.tab is not None:
        return load_tab_sequence(opts.tab)
    if opts.path is None:
        raise ReferenceError("Missing reference.")
    path = Path(opts.path)
    if not path.exists():
        raise ReferenceError(f"File not found: {path}")
    ext = path.suffix.lower()
    if ext in MIDI_EXT:
        try:
            ref = load_midi(path, opts.track, log)
        except (OSError, EOFError, ValueError, KeyError, IndexError) as e:   # not a MIDI file, or a broken one
            raise ReferenceError(f"Could not read the MIDI file: {e}") from e
    elif ext in GP_EXT:
        ref = load_gp(path, opts.track, log)
    elif ext in TAB_EXT or ext in MUSICXML_EXT:
        try:
            ref = load_tab(path, opts.bpm) if ext in TAB_EXT else load_musicxml(path)
        except ImportError_ as e:
            raise ReferenceError(str(e)) from None
        except (OSError, zipfile.BadZipFile, ValueError, KeyError, TypeError, ZeroDivisionError) as e:   # a broken file
            raise ReferenceError(f"Could not read the file: {e}") from e
        if any(n.string is None for n in ref.notes):          # MusicXML without fingerings
            tuning = config.instrument_tuning()
            assign_tab(ref.notes, tuning)
            ref.tuning = tuning
    elif ext in AUDIO_EXT:
        src = separate_guitar(path, log) if opts.separate else path
        log(f"[transcribing] reference: {src.name}")
        notes = transcribe(src, **opts.tx)
        tuning = config.instrument_tuning()
        assign_tab(notes, tuning)
        ref = Reference(notes, audio_grid(src), name=path.stem, path=str(path), tuning=tuning)
    else:
        raise ReferenceError(f"Unsupported format: {ext} (use MIDI, Guitar Pro or audio)")
    if opts.bpm:
        ref.grid = Grid.from_bpm(opts.bpm, opts.first_beat, opts.beats_per_bar, ref.end + 10)
    return _slice(ref, opts, log)


def _slice(ref: Reference, opts: RefOptions, log: Log) -> Reference:
    if opts.start_bar or opts.end_bar:
        t0 = ref.grid.bar_time(opts.start_bar or 1)
        t1 = ref.grid.bar_time(opts.end_bar + 1) if opts.end_bar else np.inf
        ref.all_notes = ref.notes
        ref.notes = [n for n in ref.notes if t0 - 0.02 <= n.start < t1 - 0.02]
        log(f"Practicing bars {opts.start_bar or 1}–{opts.end_bar or 'end'} ({len(ref.notes)} notes)")
    if not ref.notes:
        raise ReferenceError("The reference has no notes (empty bar range?).")
    return ref
