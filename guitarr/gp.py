"""Guitar Pro files, every version, as a `score.Score`: 3 to 5 through PyGuitarPro; 6 (.gpx), 7 and 8 (.gp) from the
XML score (score.gpif) they hold."""
from __future__ import annotations

import functools
import io
import struct
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from .core import STANDARD_TUNING
from .score import Bar, Part, Score, ScoreNote, sane, signature

GP_EXT = {".gp3", ".gp4", ".gp5", ".gtp", ".gpx", ".gp"}
MAX_XML = 200_000_000                      # bytes of score inside the file: a zip bomb stops here
HARMONICS = {12: 12, 7: 19, 19: 19, 5: 24, 24: 24, 4: 28, 9: 28, 16: 28, 3: 31}      # fret touched → semitones over the open string


class GpError(ValueError):
    """The file can't be read (message ready to show)."""

    def __init__(self, message: str, code: str = "song_unreadable"):
        super().__init__(message)
        self.code = code


def load(path: Path) -> Score:
    """The score in the file. Don't change it: the last few read are kept, since a page asks for the same song several times."""
    st = Path(path).stat()
    return _load(str(path), st.st_mtime_ns, st.st_size)


@functools.lru_cache(maxsize=4)
def _load(path: str, _mtime: int, _size: int) -> Score:
    data = Path(path).read_bytes()
    try:
        if data[:4] in (b"PK\x03\x04", b"BCFZ", b"BCFS"):         # what's inside counts, not the extension
            return sane(_gpif(_xml(_container(data))))
        return sane(_classic(data))
    except GpError:
        raise
    except Exception as e:                                        # readers fail in many ways on a broken file
        raise GpError(f"Could not read the Guitar Pro file: {e}") from e


# ---------------------------------------------------------------- Guitar Pro 3-5
SIGNS = {"Segno": "segno", "Segno Segno": "segno2", "Coda": "coda", "Double Coda": "coda2", "Fine": "fine"}


def _jump(name: str) -> tuple[str, str]:
    """"Da Segno al Coda" → (jump "ds coda", ""); "Da Coda" → ("", "coda")."""
    if name in ("Da Coda", "Da Double Coda"):
        return "", "coda2" if "Double" in name else "coda"
    where, _, end = name.partition(" al ")
    where = {"Da Capo": "dc", "Da Segno": "ds", "Da Segno Segno": "ds2"}.get(where, "")
    return f"{where} {SIGNS.get(end, '')}".strip() if where else "", ""


def _classic(data: bytes) -> Score:
    import guitarpro

    song = guitarpro.parse(io.BytesIO(data))
    bars = []
    for h in song.measureHeaders:
        b = Bar(h.timeSignature.numerator, h.timeSignature.denominator.value, h.isRepeatOpen, max(0, h.repeatClose),
                frozenset(k + 1 for k in range(8) if h.repeatAlternative >> k & 1),
                h.marker.title.strip() if h.marker else "")
        if h.direction is not None:
            b.targets = frozenset({SIGNS[h.direction.name]} if h.direction.name in SIGNS else ())
        if h.fromDirection is not None:
            b.jump, b.to_coda = _jump(h.fromDirection.name)
        bars.append(b)
    parts = []
    for tr in song.tracks:
        tuning, capo, drum = [s.value for s in tr.strings], int(tr.offset or 0), tr.isPercussionTrack
        out = []
        for k, m in enumerate(tr.measures):
            notes = []
            for v in m.voices:
                for beat in v.beats:
                    if beat.start is None:
                        continue
                    at = (beat.start - m.header.start) / 960
                    mix = beat.effect.mixTableChange
                    if mix is not None and mix.tempo is not None and mix.tempo.value > 0:
                        bars[k].tempos.append((at, float(mix.tempo.value)))
                    notes += [_classic_note(n, at, beat, tuning, capo, drum) for n in beat.notes
                              if n.type.name in ("normal", "tie", "dead")]
            out.append(notes)
        ch = tr.channel
        parts.append(Part(tr.name.strip(), out, tuning, capo, max(0, min(127, int(ch.instrument))), drum, max(0, min(127, int(ch.volume)))))
    for b in bars:
        b.tempos = sorted(set(b.tempos))
    key = song.key.value if isinstance(song.key.value, tuple) else None
    if song.measureHeaders and isinstance(song.measureHeaders[0].keySignature.value, tuple) and key in (None, (0, 0)):
        key = song.measureHeaders[0].keySignature.value           # version 5 keeps it in the first bar
    return Score(bars, parts, song.title.strip(), song.artist.strip(), float(song.tempo or 120), (int(key[0]), bool(key[1])) if key else None)


def _classic_note(n, at: float, beat, tuning: list[int], capo: int, drum: bool) -> ScoreNote:
    e = n.effect
    open_ = 0 if drum else tuning[n.string - 1] + capo
    out = ScoreNote(at, beat.duration.time * (n.durationPercent or 1.0) / 960, n.value + open_, n.string, n.value, int(n.velocity),
                    tie=n.type.name == "tie", dead=n.type.name == "dead")
    marks = []
    if e.bend is not None and e.bend.points:
        out.bend = max(p.value for p in e.bend.points) / 2        # its points count quarter tones
    out.hammer = bool(e.hammer)
    out.slide = any(s.name in ("shiftSlideTo", "legatoSlideTo") for s in e.slides)
    if e.grace is not None and not e.grace.isDead:
        out.grace = open_ + e.grace.fret
    if e.harmonic is not None:
        marks.append("harm")
        kind = type(e.harmonic).__name__
        if kind == "NaturalHarmonic":
            out.pitch = open_ + HARMONICS.get(n.value, n.value)
        elif kind in ("ArtificialHarmonic", "TappedHarmonic"):
            out.pitch += 12
    if e.palmMute:
        marks.append("PM")
    if e.vibrato or beat.effect.vibrato:
        marks.append("~")
    if e.letRing:
        marks.append("ring")
    if e.trill is not None:
        marks.append("tr")
    out.marks = tuple(marks)
    return out


# ---------------------------------------------------------------- the containers of 6 (BCFZ / BCFS) and 7-8 (zip)
def _container(data: bytes) -> bytes:
    """The score.gpif inside the file."""
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            name = next((n for n in z.namelist() if n.lower().endswith("score.gpif")), None)
            if name is None:
                raise GpError("The Guitar Pro file has no score inside.")
            if z.getinfo(name).file_size > MAX_XML:
                raise GpError("The score inside the file is too big.", "song_too_big")
            return z.read(name)
    raw = _inflate(data) if data[:4] == b"BCFZ" else data
    if raw[:4] != b"BCFS":
        raise GpError("The Guitar Pro 6 file is damaged.")
    return _bcfs(raw[4:])


def _inflate(data: bytes) -> bytes:
    """BCFZ: a bit stream of runs copied from what's already out, and of literal bytes."""
    size = struct.unpack_from("<I", data, 4)[0]
    if size > MAX_XML:
        raise GpError("The score inside the file is too big.", "song_too_big")
    src, pos, end = data[8:], 0, (len(data) - 8) * 8
    out = bytearray()

    def bits(n: int) -> int:                                      # most significant bit first
        nonlocal pos
        v = 0
        for _ in range(n):
            v = v << 1 | (src[pos >> 3] >> (7 - (pos & 7)) & 1)
            pos += 1
        return v

    def flipped(n: int) -> int:                                   # least significant bit first
        nonlocal pos
        v = 0
        for k in range(n):
            v |= (src[pos >> 3] >> (7 - (pos & 7)) & 1) << k
            pos += 1
        return v

    while len(out) < size and pos < end:
        try:
            if bits(1):
                word = bits(4)
                back, n = flipped(word), flipped(word)
                at = len(out) - back
                if at < 0:
                    raise GpError("The Guitar Pro 6 file is damaged.")
                out += out[at:at + min(back, n)]
            else:
                for _ in range(flipped(2)):
                    out.append(bits(8))
        except IndexError:                                        # the last bits only fill up a byte
            break
    return bytes(out[:size])


def _bcfs(data: bytes) -> bytes:
    """BCFS: a small file system in sectors of 4 KB."""
    sector = 0x1000
    for at in range(sector, len(data) - 3, sector):
        if struct.unpack_from("<I", data, at)[0] != 2:            # 2: a file's entry
            continue
        name = data[at + 4:at + 131].split(b"\0")[0]
        if name.lower() != b"score.gpif":
            continue
        size = struct.unpack_from("<I", data, at + 0x8C)[0]
        out, k = b"", at + 0x94
        while k + 4 <= len(data) and (block := struct.unpack_from("<I", data, k)[0]):
            out += data[block * sector:(block + 1) * sector]
            k += 4
        return out[:size]
    raise GpError("The Guitar Pro file has no score inside.")


# ---------------------------------------------------------------- score.gpif
VALUES = {"Whole": 4, "Half": 2, "Quarter": 1, "Eighth": 1 / 2, "16th": 1 / 4, "32nd": 1 / 8, "64th": 1 / 16, "128th": 1 / 32, "256th": 1 / 64}
DYNAMICS = {"PPP": 15, "PP": 31, "P": 47, "MP": 63, "MF": 79, "F": 95, "FF": 111, "FFF": 127}
TEMPO_UNIT = {1: 0.5, 2: 1.0, 3: 1.5, 4: 2.0, 5: 3.0}            # what the bpm counts, in quarter notes
TARGETS = {"Segno": "segno", "SegnoSegno": "segno2", "Coda": "coda", "DoubleCoda": "coda2", "Fine": "fine"}
# version 6 writes a drum as element + variation → General MIDI
DRUMS_6 = [(36, 36, 36), (38, 38, 37), (56, 56, 56), (56, 56, 56), (56, 56, 56), (41, 41, 41), (43, 43, 43), (45, 45, 45), (47, 47, 47),
           (48, 50, 50), (42, 46, 46), (44, 44, 44), (57, 57, 57), (49, 49, 49), (55, 55, 55), (52, 52, 52), (51, 53, 59)]


def _xml(data: bytes) -> ET.Element:
    if b"<!ENTITY" in data:
        raise GpError("The score inside the file isn't valid.")
    return ET.fromstring(data)


def _ids(el: ET.Element | None, tag: str) -> list[str]:
    return ((el.findtext(tag) or "") if el is not None else "").split()


def _by_id(root: ET.Element, group: str) -> dict[str, ET.Element]:
    return {e.get("id"): e for e in root.findall(f"{group}/*")}


def _props(el: ET.Element) -> dict[str, ET.Element]:
    return {p.get("name"): p for p in el.findall("Properties/Property")}


def _gpif(root: ET.Element) -> Score:
    bars, bar_ids = [], []
    for mb in root.findall("MasterBars/MasterBar"):
        num, _, den = (mb.findtext("Time") or "4/4").partition("/")
        rep, dirs = mb.find("Repeat"), mb.find("Directions")
        b = Bar(*signature(int(num), int(den or 4)), marker=(mb.findtext("Section/Text") or mb.findtext("Section/Letter") or "").strip(),
                endings=frozenset(int(x) for x in _ids(mb, "AlternateEndings")))
        if rep is not None:
            b.open = rep.get("start") == "true"
            b.close = max(1, int(rep.get("count") or 2) - 1) if rep.get("end") == "true" else 0
        for d in dirs if dirs is not None else ():
            word = (d.text or "").strip()
            if d.tag == "Target" and word in TARGETS:
                b.targets |= {TARGETS[word]}
            elif d.tag == "Jump":
                if word in ("DaCoda", "DaDoubleCoda"):
                    b.to_coda = "coda2" if "Double" in word else "coda"
                else:
                    where, _, end = word.partition("Al")
                    where = {"DaCapo": "dc", "DaSegno": "ds", "DaSegnoSegno": "ds2"}.get(where, "")
                    b.jump = f"{where} {TARGETS.get(end, '')}".strip() if where else b.jump
        bars.append(b)
        bar_ids.append(_ids(mb, "Bars"))
    if not bars:
        raise GpError("The Guitar Pro file has no bars.")
    for a in root.findall("MasterTrack/Automations/Automation"):
        if a.findtext("Type") != "Tempo":
            continue
        k, v = int(a.findtext("Bar") or 0), (a.findtext("Value") or "120 2").split()
        bpm = float(v[0]) * TEMPO_UNIT.get(int(v[1]) if len(v) > 1 else 2, 1.0)
        if 0 <= k < len(bars) and bpm > 0:
            bars[k].tempos.append((float(a.findtext("Position") or 0) * bars[k].quarters, bpm))
    for b in bars:
        b.tempos.sort()

    store = {g: _by_id(root, g) for g in ("Bars", "Voices", "Beats", "Notes", "Rhythms")}
    lengths = {k: _length(r) for k, r in store["Rhythms"].items()}
    order = _ids(root.find("MasterTrack"), "Tracks")
    tracks = _by_id(root, "Tracks")
    parts, col = [], 0
    for tid in order or list(tracks):
        tr = tracks[tid]
        part, staves = _track(tr)
        kit = [int(x.text or 0) for x in tr.findall("InstrumentSet/Elements/Element/Articulations/Articulation/OutputMidiNumber")]
        for ids in bar_ids:
            notes: list[ScoreNote] = []
            for bid in ids[col:col + staves]:
                for vid in _ids(store["Bars"].get(bid), "Voices"):
                    if vid in store["Voices"]:
                        notes += _voice(store["Voices"][vid], store, lengths, part, kit)
            if staves > 1:                                        # two staves share no strings: the app finds where to play it
                for n in notes:
                    n.string = n.fret = None
            part.bars.append(notes)
        parts.append(part)
        col += staves
    ks = root.find("MasterBars/MasterBar/Key")
    key = (int(ks.findtext("AccidentalCount") or 0), (ks.findtext("Mode") or "").lower() == "minor") if ks is not None else None
    text = lambda tag: (root.findtext(f"Score/{tag}") or "").strip()
    return Score(bars, parts, text("Title"), text("Artist"), bars[0].tempos[0][1] if bars[0].tempos else 120.0, key)


def _length(r: ET.Element) -> float:
    q = VALUES.get(r.findtext("NoteValue") or "Quarter", 1)
    dot, tup = r.find("AugmentationDot"), r.find("PrimaryTuplet")
    if dot is not None:
        q *= 2 - 0.5 ** int(dot.get("count") or 1)
    if tup is not None:
        q *= int(tup.get("den") or 1) / int(tup.get("num") or 1)
    return q


def _track(tr: ET.Element) -> tuple[Part, int]:
    staves = tr.findall("Staves/Staff")
    props = {**_props(tr), **(_props(staves[0]) if staves else {})}
    pitches = (props["Tuning"].findtext("Pitches") or "").split() if "Tuning" in props else []
    capo = int(props["CapoFret"].findtext("Fret") or 0) if "CapoFret" in props else 0
    gm = tr.find("GeneralMidi")
    drum = (gm is not None and gm.get("table") == "Percussion") or (tr.findtext("InstrumentSet/Type") or "") == "drumKit" \
        or tr.findtext("MidiConnection/PrimaryChannel") == "9"
    program = tr.findtext("Sounds/Sound/MIDI/Program") or (gm.findtext("Program") if gm is not None else None) or "25"
    count = len(staves)
    if not count:                                                 # version 6: two clefs in the part system, one bar column each
        count = 1
    return Part((tr.findtext("Name") or "").strip(), [], [int(p) for p in reversed(pitches)] or list(STANDARD_TUNING), capo,
                max(0, min(127, int(program))), drum), count


def _voice(voice: ET.Element, store: dict, lengths: dict[str, float], part: Part, kit: list[int]) -> list[ScoreNote]:
    out: list[ScoreNote] = []
    at, graces = 0.0, {}                                          # graces: string → pitch of the grace note just played
    for bid in _ids(voice, "Beats"):
        beat = store["Beats"].get(bid)
        if beat is None:
            continue
        ref = beat.find("Rhythm")
        q = lengths.get(ref.get("ref"), 1.0) if ref is not None else 1.0
        notes = [_note(store["Notes"][n], at, q, beat, part, kit) for n in _ids(beat, "Notes") if n in store["Notes"]]
        notes = [n for n in notes if n is not None]
        if beat.find("GraceNotes") is not None:                   # takes no time of its own
            graces.update({n.string: n.pitch for n in notes if not n.dead})
            continue
        for n in notes:
            n.grace = graces.get(n.string)
        graces = {}
        out += notes
        at += q
    return out


def _note(el: ET.Element, at: float, q: float, beat: ET.Element, part: Part, kit: list[int]) -> ScoreNote | None:
    p = _props(el)
    num = lambda name, tag: int(float(p[name].findtext(tag) or 0)) if name in p else None
    on = lambda name: name in p and p[name].find("Enable") is not None
    string, fret, pitch = num("String", "String"), num("Fret", "Fret"), None
    open_ = None
    if part.drum:
        art = el.findtext("InstrumentArticulation")
        if num("Element", "Element") is not None:
            row = DRUMS_6[min(num("Element", "Element"), len(DRUMS_6) - 1)]
            pitch = row[min(num("Variation", "Variation") or 0, 2)]
        elif art is not None and 0 <= int(art) < len(kit):
            pitch = kit[int(art)]
        else:
            pitch = num("Midi", "Number") or fret
        string = fret = None
    elif string is not None and fret is not None and string < len(part.tuning):
        string = len(part.tuning) - string                        # the file counts from the lowest one, from 0
        open_ = part.tuning[string - 1] + part.capo
        pitch = open_ + fret
    elif "Midi" in p:
        pitch, string, fret = num("Midi", "Number"), None, None
    elif "Tone" in p and "Octave" in p:
        pitch, string, fret = num("Tone", "Step") + 12 * num("Octave", "Number"), None, None
    if pitch is None:
        return None
    tie = el.find("Tie")
    out = ScoreNote(at, q, pitch, string, fret, DYNAMICS.get(beat.findtext("Dynamic") or "F", 95),
                    tie=tie is not None and tie.get("destination") == "true", dead=on("Muted") and not part.drum)
    if on("Bended"):
        out.bend = max(float(p[k].findtext("Float") or 0) for k in p if k in ("BendOriginValue", "BendMiddleValue", "BendDestinationValue")) / 50 \
            if any(k in p for k in ("BendOriginValue", "BendMiddleValue", "BendDestinationValue")) else 0.0
    out.hammer = on("HopoOrigin")
    out.slide = bool((num("Slide", "Flags") or 0) & 3)            # 1 shift, 2 legato: into the next note
    marks = []
    kind = (p["HarmonicType"].findtext("HType") or "") if "HarmonicType" in p else ""
    if kind and kind != "NoHarmonic":
        marks.append("harm")
        if kind == "Natural" and open_ is not None:
            touched = round(float(p["HarmonicFret"].findtext("HFret") or fret)) if "HarmonicFret" in p else fret
            out.pitch = open_ + HARMONICS.get(touched or fret, fret)
        elif kind in ("Artificial", "Tap"):
            out.pitch += 12
    if on("PalmMuted"):
        marks.append("PM")
    if el.find("Vibrato") is not None:
        marks.append("~")
    if el.find("LetRing") is not None:
        marks.append("ring")
    if el.find("Trill") is not None:
        marks.append("tr")
    out.marks = tuple(marks)
    return out
