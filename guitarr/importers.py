"""Importers for text tablature (ASCII tab) and MusicXML, turned into a Reference.

ASCII tab ("e|---0---2---|"): one block of string lines per system. String names at the
start of each line give the tuning (e B G D A E, D A D G B E, 7 strings, bass…). Tabs
rarely say the rhythm, so each `|`-delimited bar is spread evenly over 4 beats at the given
tempo (or each column is an eighth note when there are no bar lines). h, p, /, \\, b, r, ~
are read as legato marks and ignored.

MusicXML (.musicxml, .xml, .mxl): the first part with notes; pitches, durations, chords,
ties, backup/forward, time signatures, tempo changes, pickups, grace notes and techniques; <string>/<fret> fingerings
when present. Repeats, endings and jumps (D.C., D.S., coda, fine) are played out.
Files that declare XML entities are rejected (entity-expansion attacks).
"""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from . import score
from .core import NOTE_NAMES, STANDARD_TUNING, Grid, Note, Reference
from .score import Bar, Part, Score, ScoreNote

TAB_EXT = {".tab"}
MUSICXML_EXT = {".musicxml", ".xml", ".mxl"}
DEFAULT_BPM = 80.0
MAX_BYTES = 10 * 1024 * 1024
MAX_FRET = 36


class ImportError_(ValueError):
    """The file can't be read (message ready to show)."""

    def __init__(self, message: str, code: str = "song_unreadable"):
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------- ASCII tab
_LINE = re.compile(r"^\s*([A-Ga-g][#b]?)\s*[|:]\s*(.*?)\s*$")
_PC = {n: i for i, n in enumerate(NOTE_NAMES)} | {"Db": 1, "Eb": 3, "Gb": 6, "Ab": 8, "Bb": 10}
# open strings, low to high, for the usual string counts (when names alone are ambiguous)
_BASE = {4: [28, 33, 38, 43], 5: [23, 28, 33, 38, 43], 6: [40, 45, 50, 55, 59, 64], 7: [35, 40, 45, 50, 55, 59, 64]}


def _digit(ch: str) -> bool:
    return "0" <= ch <= "9"                       # str.isdigit also takes "²"


def _two(row: str, c: int) -> bool:
    """A two-digit fret here: "12", and not "99" (two notes written with no space between them)."""
    return _digit(row[c]) and _digit(row[c + 1]) and int(row[c:c + 2]) <= MAX_FRET


def looks_like_tab(text: str) -> bool:
    lines = [ln for ln in text.splitlines() if _LINE.match(ln) and "-" in ln]
    return len(lines) >= 4


def _tuning_from_names(names: list[str]) -> list[int]:
    """Names from the highest string down → MIDI, low string first (octaves from the usual
    string ranges)."""
    low_first = list(reversed(names))
    base = _BASE.get(len(low_first))
    if base is None:
        raise ImportError_(f"A tab with {len(low_first)} strings isn't supported")
    out = []
    for name, ref in zip(low_first, base):
        pc = _PC.get(name[0].upper() + name[1:])
        if pc is None:
            raise ImportError_(f"Unknown string name: {name}")
        cand = [ref + d for d in range(-6, 7) if (ref + d) % 12 == pc]
        out.append(min(cand, key=lambda p: abs(p - ref)))
    return out


def _low_string_on_top(names: list[str]) -> bool:
    """Tab is usually written with the 1st string on top, but some (and guitarr, by default) put the 6th string
    there. Guitar strings go up by fourths (and one third) from low to high: read the names both ways and keep the
    order where that holds. A lowercase "e" marks the high string either way."""
    if names[0] == "e" or names[-1] == "e":
        return names[-1] == "e"
    pcs = [_PC.get(n[0].upper() + n[1:]) for n in names]
    if None in pcs:
        return False
    up = lambda seq: sum((b - a) % 12 in (3, 4, 5) for a, b in zip(seq, seq[1:]))
    return up(pcs) > up(pcs[::-1])


def parse_tab(text: str, bpm: float = DEFAULT_BPM, name: str = "tab") -> Reference:
    blocks, cur = [], []
    for ln in text.splitlines():
        m = _LINE.match(ln)
        if m and "-" in m.group(2):
            cur.append((m.group(1), m.group(2)))
        elif cur:
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    blocks = [b for b in blocks if len(b) >= 4]
    if not blocks:
        raise ImportError_("No tablature found (lines like e|---0---|)", "no_tab_lines")
    if _low_string_on_top([s for s, _ in blocks[0]]):
        blocks = [list(reversed(b)) for b in blocks]
    names = [s for s, _ in blocks[0]]
    tuning_low_first = _tuning_from_names(names)
    nstr = len(names)
    beat = 60.0 / bpm
    notes: list[Note] = []
    t = 0.0
    for block in blocks:
        if len(block) != nstr:
            continue
        rows = [body for _, body in block]
        width = max(len(r) for r in rows)
        rows = [r.ljust(width, "-") for r in rows]
        # bar lines: columns where every string has '|'
        bars = [c for c in range(width) if all(r[c] == "|" for r in rows)]
        edges = [-1] + bars + ([width] if not bars or bars[-1] != width - 1 else [])
        segments = [(a + 1, b) for a, b in zip(edges, edges[1:]) if b - a > 1]
        for a, b in segments:
            cols = b - a
            col_len = (4 * beat / cols) if bars else beat / 2
            c = a
            while c < b:
                wide = any(c + 1 < b and _two(r, c) for r in rows)
                for si, r in enumerate(rows):
                    # beside a two-digit fret, a one-digit one may be written in either column: the same moment
                    k = c + 1 if wide and not _digit(r[c]) and _digit(r[c + 1]) \
                        and not (c + 2 < b and _digit(r[c + 2])) else c
                    if _digit(r[k]):
                        j = k + 1 if k == c and c + 1 < b and _two(r, c) else k
                        fret = int(r[k:j + 1])
                        string_no = si + 1                       # first line = highest string = 1
                        open_p = tuning_low_first[nstr - 1 - si]
                        start = t + (c - a) * col_len
                        notes.append(Note(start, start + 2 * col_len, open_p + fret, 0.8, string_no, fret))
                c += 2 if wide else 1
            t += cols * col_len
    if not notes:
        raise ImportError_("The tablature has no notes", "song_no_notes")
    notes.sort(key=lambda n: (n.start, n.pitch))
    grid = Grid.from_bpm(bpm, 0.0, 4, t + 10)
    return Reference(notes, grid, name=name, path=name, tuning=list(reversed(tuning_low_first)))


def load_tab(path: Path, bpm: float | None = None) -> Reference:
    path = Path(path)
    if path.stat().st_size > MAX_BYTES:
        raise ImportError_("The file is too big", "song_too_big")
    ref = parse_tab(path.read_text(encoding="utf-8", errors="replace"), bpm or DEFAULT_BPM, path.stem)
    ref.path = str(path)
    return ref


# ---------------------------------------------------------------- MusicXML
_STEP = dict(C=0, D=2, E=4, F=5, G=7, A=9, B=11)


def _xml_bytes(path: Path) -> bytes:
    if path.stat().st_size > MAX_BYTES:
        raise ImportError_("The file is too big", "song_too_big")
    data = path.read_bytes()
    if path.suffix.lower() == ".mxl" or data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            root = None
            if "META-INF/container.xml" in z.namelist():
                c = _parse(z.read("META-INF/container.xml"))
                rf = next((e for e in c.iter() if e.tag.endswith("rootfile")), None)
                root = rf.get("full-path") if rf is not None else None
            root = root or next((n for n in z.namelist() if n.endswith((".xml", ".musicxml")) and not n.startswith("META-INF")), None)
            if not root:
                raise ImportError_("No score inside the .mxl file")
            info = z.getinfo(root)
            if info.file_size > MAX_BYTES:
                raise ImportError_("The file is too big", "song_too_big")
            data = z.read(root)
    return data


def _parse(data: bytes):
    if b"<!ENTITY" in data:
        raise ImportError_("Files that declare XML entities aren't accepted")
    try:
        return ET.fromstring(data)
    except ET.ParseError as e:
        raise ImportError_(f"Not a valid MusicXML file: {e}") from None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def load_musicxml(path: Path) -> Reference:
    path = Path(path)
    root = _parse(_xml_bytes(path))
    if _local(root.tag) != "score-partwise":
        raise ImportError_("Only partwise MusicXML scores are supported")
    for el in root.iter():
        el.tag = _local(el.tag)
    title = (root.findtext("work/work-title") or root.findtext("movement-title") or path.stem).strip()
    for part in root.findall("part"):
        ref = _part(part, title, path)
        if ref is not None:
            return ref
    raise ImportError_("The score has no notes", "song_no_notes")


def _quarters(el, divisions: float) -> float:
    """How long an element lasts, in quarter notes (nothing, when the file says something impossible)."""
    v = float(el.findtext("duration") or 0) / divisions
    return v if 0 <= v < 1000 else 0.0


def _part(part, title: str, path: Path) -> Reference | None:
    bars: list[Bar] = []
    lines: list[list[ScoreNote]] = []
    divisions, num, den, ending = 1.0, 4, 4, frozenset()
    tuning, capo, key, strings = {}, 0, None, 6
    graces: dict[object, int] = {}                   # string (or None) → the grace note waiting for its main note
    for measure in part.findall("measure"):
        bar, notes = Bar(num, den), []
        t = last_start = longest = 0.0               # in quarter notes from the bar line
        stop = False
        for el in measure:
            if el.tag == "attributes":
                d = float(el.findtext("divisions") or 0)
                divisions = d if 0 < d < 1e9 else divisions
                beats, unit = el.findtext("time/beats") or "", el.findtext("time/beat-type") or ""
                if beats and unit.isdigit() and all(x.strip().isdigit() for x in beats.split("+")):
                    num, den = score.signature(sum(int(x) for x in beats.split("+")), int(unit))          # "3+2" is five
                    bar.num, bar.den = num, den
                if key is None and (fifths := el.findtext("key/fifths")):
                    key = (int(fifths), (el.findtext("key/mode") or "") == "minor")
                strings = int(el.findtext("staff-details/staff-lines") or strings)
                for st in el.findall("staff-details/staff-tuning"):
                    step = _STEP[st.findtext("tuning-step")] + int(float(st.findtext("tuning-alter") or 0))
                    tuning[int(st.get("line"))] = 12 * (int(st.findtext("tuning-octave")) + 1) + step
                capo = int(el.findtext("staff-details/capo") or capo)
            elif el.tag in ("sound", "direction"):
                _direction(el, bar, t)
            elif el.tag == "barline":
                rep, end = el.find("repeat"), el.find("ending")
                if end is not None and end.get("type") == "start":
                    ending = frozenset(int(x) for x in re.findall(r"\d+", end.get("number") or "")) or frozenset({1})
                elif end is not None:
                    stop = True
                if rep is not None and rep.get("direction") == "forward":
                    bar.open = True
                elif rep is not None:
                    bar.close = max(1, int(rep.get("times") or 2) - 1)
            elif el.tag == "backup":
                t = max(0.0, t - _quarters(el, divisions))
            elif el.tag == "forward":
                t += _quarters(el, divisions)
            elif el.tag == "note":
                dur = _quarters(el, divisions)
                is_chord = el.find("chord") is not None
                start = last_start if is_chord else t
                if not is_chord:
                    t += dur
                    last_start = start
                longest = max(longest, t)
                if el.find("rest") is not None or el.find("pitch") is None:
                    continue
                n = _xml_note(el, start, dur)
                if el.find("grace") is not None:     # takes no time: it's how the next note is reached
                    graces[n.string] = n.pitch
                    continue
                n.grace = graces.get(n.string)
                graces = {} if not is_chord else graces
                notes.append(n)
        bar.endings = ending
        if stop:
            ending = frozenset()
        if measure.get("implicit") == "yes" and 0 < longest < bar.quarters and (longest * bar.den / 4).is_integer():
            bar.num = int(longest * bar.den / 4)     # a pickup: only the beats written
        bars.append(bar)
        lines.append(notes)
    if not any(lines):
        return None
    open_ = [tuning[k] for k in sorted(tuning, reverse=True)] if len(tuning) == strings else list(STANDARD_TUNING)
    first = bars[0].tempos[0][1] if bars[0].tempos else next((b.tempos[0][1] for b in bars if b.tempos), DEFAULT_BPM)
    sc = score.sane(Score(bars, [Part(part.get("id") or "", lines, open_, capo)], title, bpm=first, key=key))
    ref = score.reference(sc, sc.parts[0], str(path), title)
    ref.program = None
    return ref if ref.notes else None


def _direction(el, bar: Bar, at: float) -> None:
    """Tempo changes and jumps: <sound> says how to play what the words on the page say."""
    snd = el if el.tag == "sound" else el.find("sound")
    if el.find("direction-type/segno") is not None:
        bar.targets |= {"segno"}
    if el.find("direction-type/coda") is not None and (snd is None or not snd.get("tocoda")):
        bar.targets |= {"coda"}
    words = " ".join(w.text or "" for w in el.findall("direction-type/words")).lower()
    if snd is None:
        return
    if float(snd.get("tempo") or 0) > 0:
        bar.tempos.append((at, float(snd.get("tempo"))))
    if snd.get("segno"):
        bar.targets |= {"segno"}
    if snd.get("coda"):
        bar.targets |= {"coda"}
    if snd.get("fine"):
        bar.targets |= {"fine"}
    if snd.get("tocoda"):
        bar.to_coda = "coda"
    if snd.get("dacapo") == "yes" or snd.get("dalsegno"):
        end = " coda" if "coda" in words else " fine" if "fine" in words else ""
        bar.jump = ("dc" if snd.get("dacapo") == "yes" else "ds") + end


def _xml_note(el, start: float, dur: float) -> ScoreNote:
    pitch = 12 * (int(el.findtext("pitch/octave")) + 1) + _STEP[el.findtext("pitch/step")] + int(float(el.findtext("pitch/alter") or 0))
    tech = "notations/technical"
    s, f = el.findtext(f"{tech}/string"), el.findtext(f"{tech}/fret")
    starts = lambda *paths: any(x.get("type") == "start" for p in paths for x in el.findall(p))
    n = ScoreNote(start, dur, pitch, int(s) if s else None, int(f) if f else None, 102,
                  tie=any(x.get("type") == "stop" for x in el.findall("tie")), dead=(el.findtext("notehead") or "") == "x",
                  hammer=starts(f"{tech}/hammer-on", f"{tech}/pull-off"), slide=starts("notations/slide", "notations/glissando"),
                  bend=max((float(b.text or 0) for b in el.findall(f"{tech}/bend/bend-alter")), default=0.0))
    marks = []
    if el.find(f"{tech}/harmonic") is not None:
        marks.append("harm")
    if el.find("notations/ornaments/wavy-line") is not None:
        marks.append("~")
    n.marks = tuple(marks)
    return n
