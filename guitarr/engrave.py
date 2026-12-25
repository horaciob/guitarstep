"""Standard notation: the notes of a reference with written durations, bar by bar, to draw them (lib/score.js) or to
export them as MusicXML. One voice: notes that start together share a stem, and what rings under the next note is cut
there, as a guitar part is usually written.

Times are in ticks of the bar, 24 to a quarter note: thirty-seconds (3), triplets (16, 8, 4) and dots are whole numbers."""
from __future__ import annotations

from bisect import bisect_right
from xml.sax.saxutils import escape

from . import theory
from .core import Reference

Q = 24
PLAIN = [(96, "w", 0), (72, "h", 1), (48, "h", 0), (36, "q", 1), (24, "q", 0), (18, "e", 1), (12, "e", 0), (9, "s", 1), (6, "s", 0), (3, "t", 0)]
TRIPLET = [(24, "q", 0), (16, "q", 0), (8, "e", 0), (4, "s", 0)]
TOGETHER_S = 0.035                      # notes closer than this are a chord
LETTERS = "FCGDAEB"                     # by fifths


def spell(pitch: int, fifths: int) -> tuple[str, int, int]:
    """(letter, alteration, octave) as written (an octave above how a guitar sounds) in a key with `fifths` sharps
    (+) or flats (−)."""
    p = pitch + 12
    k = next(x for x in range(fifths - 3, fifths + 9) if (x * 7) % 12 == p % 12)        # C is 0, G 1, F −1…
    letter, alter = LETTERS[(k + 1) % 7], (k + 1) // 7
    return letter, alter, (p - alter) // 12 - 1


def key_of(ref: Reference) -> int:
    """The key signature: how many sharps (+) or flats (−)."""
    from .songtheory import analyze
    a = analyze(ref)
    if a.get("empty"):
        return 0
    k = a["key"]
    major = (theory.pc(k["root"]) + (3 if k["mode"] == "minor" else 0)) % 12
    f = major * 7 % 12
    return f if f <= 6 else f - 12


def _beat_ticks(counts: list[int], time: str | None) -> int:
    """Ticks in a beat of the grid: in 6/8 one may count two beats in a bar, or six. `counts`: the beats of each bar;
    `time`: the signature the piece starts with."""
    try:
        n, d = (int(x) for x in str(time).split("/"))
    except ValueError:
        return Q
    ticks = Q * 4 * n / d / (n if n in counts else max(set(counts), key=counts.count))
    return int(ticks) if ticks in (12, 24, 36, 48) else Q


def _signature(beats: int, ticks: int) -> str:
    return f"{beats * 3}/8" if ticks == 36 else f"{beats}/{96 // ticks}"


def _slots(at: list[float], ticks: int) -> int:
    """How finely this beat is written: the coarsest division its notes fall on. `at`: 0–1 inside the beat."""
    # (division, what it costs: a simpler reading wins unless the notes clearly say otherwise)
    options = {12: [(2, 0), (4, .015), (3, .02)], 24: [(4, 0), (3, .02), (6, .05), (8, .05)], 36: [(6, 0), (12, .05)], 48: [(8, 0), (6, .03), (16, .05)]}[ticks]

    def cost(d, c):
        places = [round(x * d) for x in at]
        return sum(abs(x - p / d) for x, p in zip(at, places)) / len(at) + c + 0.15 * (len(places) - len(set(places)))
    return min(options, key=lambda o: cost(*o))[0]


def _pieces(a: int, z: int, bar_len: int, beat: int, thirds: set[int]) -> list[tuple[int, int, str, int, bool]]:
    """A length written with notes tied together: (start, ticks, figure, dots, triplet)."""
    out = []
    while a < z:
        k, inside = a // beat, a % beat
        room = z - a
        if k in thirds and (inside or room < beat):
            v, fig, dots = next(((v, f, d) for v, f, d in TRIPLET if v <= min(room, beat - inside)), (min(room, beat - inside), "s", 0))
            out.append((a, v, fig, dots, v != Q))
        else:
            stop = room if not inside else min(room, beat - inside)
            if inside and beat == Q and inside == 12 and room == Q and k + 1 not in thirds:
                stop = Q                                      # an off-beat quarter reads better than two tied eighths
            nxt = next((j for j in range(k + 1, bar_len // beat + 1) if j in thirds), None)
            if nxt is not None and not (a + stop) % beat == 0:
                stop = min(stop, max(nxt * beat - a, beat - inside))
            v, fig, dots = next(((v, f, d) for v, f, d in PLAIN if v <= stop), (stop, "t", 0))
            out.append((a, v, fig, dots, False))
        a += out[-1][1]
    return out


def fifths_of(name: str | None) -> int | None:
    """The signature of a key as a file names it ("F", "Dm", "Bb"); C says nothing: it's what files bring when nobody
    chose one."""
    minor = str(name or "").endswith("m")
    root = str(name or "").removesuffix("m")
    try:
        k = theory.pc(root) + (3 if minor else 0)
    except (KeyError, ValueError, IndexError):
        return None
    f = k * 7 % 12
    return None if not f else f if f <= 6 else f - 12


def bars(ref: Reference, time: str | None = None, fifths: int | None = None) -> dict:
    """{fifths, bars: [{bar, time, ticks, events: [{at, dur, fig, dots, trip, rest, tie, notes: [{step, letter, alter, octave,
    acc, pitch, string, fret}]}]}]}. `acc` is the sign to write (♯ ♭ ♮), or none; `tie`: it goes on in the next one."""
    g = ref.grid
    fifths = key_of(ref) if fifths is None else fifths
    groups: list[list] = []
    for n in sorted(ref.notes, key=lambda n: (n.start, -n.pitch)):
        if groups and n.start - groups[-1][0].start <= TOGETHER_S:
            groups[-1].append(n)
        else:
            groups.append([n])
    if not groups:
        return dict(fifths=fifths, bars=[])
    first, last = min(1, g.bar_index(groups[0][0].start)), g.bar_index(groups[-1][0].start + 0.02)
    info, start = {}, {}
    beat = _beat_ticks([g.beats_in_bar(b) for b in range(first, last + 1)], time)
    for b in range(first, last + 2):
        beats = g.beats_in_bar(b)
        info[b] = dict(beat=beat, beats=beats, time=_signature(beats, beat), ticks=beat * beats, k0=round(g.beat_pos(g.bar_time(b))), thirds=set())
    t = 0
    for b in range(first, last + 2):
        start[b] = t
        t += info[b]["ticks"]
    total = t
    k0 = info[first]["k0"]
    where = []                                              # grid beat → (bar, beat in it)
    for b in range(first, last + 2):
        where += [(b, k) for k in range(info[b]["beats"])]

    # each beat is written at its own division
    pos = [max(0.0, g.beat_pos(x[0].start) - k0) for x in groups]
    by_beat: dict[int, list[int]] = {}
    for i, p in enumerate(pos):
        by_beat.setdefault(int(p + 0.06), []).append(i)      # a hair before the beat is the beat
    ticks, division = {}, {}
    for k, idx in by_beat.items():
        if k >= len(where):
            continue
        b, j = where[k]
        d = _slots([max(0.0, pos[i] - k) for i in idx], info[b]["beat"])
        division[k] = d
        if info[b]["beat"] in (Q // 2, Q, 2 * Q) and d % 3 == 0 and any(round(max(0.0, pos[i] - k) * d) % (d // 2 if d % 2 == 0 else d) for i in idx):
            info[b]["thirds"].add(j)
        for i in idx:
            ticks[i] = start[b] + j * info[b]["beat"] + round(max(0.0, pos[i] - k) * d) * info[b]["beat"] // d
    written: dict[int, list] = {}                            # ticks → notes; what falls on the same place is one chord
    for i, x in enumerate(groups):
        if i in ticks:
            have = written.setdefault(ticks[i], [])
            have += [n for n in x if n.pitch not in {h.pitch for h in have}]
    at = sorted(written)

    def to_ticks(sec: float) -> float:
        p = min(max(0.0, g.beat_pos(sec) - k0), len(where) - 1e-6)
        b, j = where[int(p)]
        return start[b] + (j + p - int(p)) * info[b]["beat"]

    events: dict[int, list] = {b: [] for b in range(first, last + 1)}
    firsts = list(start.values())                            # where each bar starts, in order
    bar_at = lambda tick: first + bisect_right(firsts, tick) - 1
    stop_at = start[last + 1] if last + 1 in start else total

    def put(a: int, z: int, notes: list | None) -> None:
        z = min(z, stop_at)
        while a < z:
            b = bar_at(a)
            x, end = info[b], min(z, start[b] + info[b]["ticks"])
            whole = notes is None and a == start[b] and end == start[b] + x["ticks"]
            parts = [(0, x["ticks"], "w", 0, False)] if whole else _pieces(a - start[b], end - start[b], x["ticks"], x["beat"], x["thirds"])
            for p, v, fig, dots, trip in parts:
                more = notes is not None and start[b] + p + v < z
                events[b].append(dict(at=p, dur=v, fig=fig, dots=dots, trip=trip, rest=notes is None, tie=more, notes=[_note(n, fifths) for n in notes or []],
                                      cont=start[b] + p > a0 if notes else False))
            a = end
    here = 0
    for i, tick in enumerate(at):
        if tick > here:
            put(here, tick, None)
        a0, nxt = tick, at[i + 1] if i + 1 < len(at) else stop_at
        ring = max(to_ticks(n.end) for n in written[tick])
        gap = nxt - tick
        b = bar_at(tick)
        # held for most of the way to the next note: written up to it (nobody writes the breath between two notes)
        if i + 1 < len(at) and (ring - tick >= 0.6 * gap or gap <= 6):
            z = nxt
        else:
            unit = info[b]["beat"] // 2 if info[b]["beat"] != 36 else 12
            z = min(nxt, max(tick + min(gap, 6), round(ring / unit) * unit))
            if (tick - start[b]) // info[b]["beat"] in info[b]["thirds"] and z < nxt:
                z = min(nxt, start[b] + ((tick - start[b]) // info[b]["beat"] + 1) * info[b]["beat"])
            z = z if z > tick else nxt
        put(tick, z, written[tick])
        here = z
    if here < stop_at:
        put(here, stop_at, None)
    out = []
    for b in range(first, last + 1):
        _accidentals(events[b], fifths)
        x = info[b]
        out.append(dict(bar=b, time=x["time"], ticks=x["ticks"], beat=x["beat"], events=events[b]))
    return dict(fifths=fifths, bars=out)


def _note(n, fifths: int) -> dict:
    letter, alter, octave = spell(n.pitch, fifths)
    step = theory.LETTERS.index(letter) + 7 * octave - theory.STAFF_MIDDLE
    return dict(step=step, letter=letter, alter=alter, octave=octave, pitch=n.pitch, string=n.string, fret=n.fret)


def _accidentals(events: list[dict], fifths: int) -> None:
    """The signs to write: what the key says holds, and a sign holds until the end of its bar."""
    signature = {LETTERS[k % 7]: 1 for k in range(fifths)} | {LETTERS[6 - k]: -1 for k in range(-fifths)}
    now: dict[tuple, int] = {}
    for e in events:
        for n in e["notes"]:
            place = (n["letter"], n["octave"])
            before = now.get(place, signature.get(n["letter"], 0))
            n["acc"] = "" if n["alter"] == before or e.get("cont") else {0: "♮", 1: "♯", -1: "♭", 2: "𝄪", -2: "𝄫"}[n["alter"]]
            now[place] = n["alter"]


# ---------------------------------------------------------------- MusicXML
_TYPE = dict(w="whole", h="half", q="quarter", e="eighth", s="16th", t="32nd")
_SIGN = {"♮": "natural", "♯": "sharp", "♭": "flat", "𝄪": "double-sharp", "𝄫": "flat-flat"}


def musicxml(ref: Reference, title: str = "", time: str | None = None, artist: str = "", fifths: int | None = None) -> bytes:
    """The part for a score editor: notation with the string and fret of each note."""
    score = bars(ref, time, fifths)
    g, out, now = ref.grid, [], None
    bpm = round(60 / g.beat_len(ref.notes[0].start)) if ref.notes else 100
    tuning = list(reversed(ref.tuning))                       # lowest string first
    for i, b in enumerate(score["bars"]):
        x = [f'<measure number="{b["bar"]}">']
        if i == 0 or b["time"] != now:
            n, d = b["time"].split("/")
            x.append("<attributes>" + (f"<divisions>{Q}</divisions><key><fifths>{score['fifths']}</fifths></key>" if i == 0 else "")
                     + f"<time><beats>{n}</beats><beat-type>{d}</beat-type></time>")
            if i == 0:
                x.append("<clef><sign>G</sign><line>2</line><clef-octave-change>-1</clef-octave-change></clef>"
                         f"<staff-details><staff-lines>{len(tuning)}</staff-lines>")
                for k, p in enumerate(tuning):
                    letter, alter, octave = spell(p - 12, 0)
                    x.append(f'<staff-tuning line="{k + 1}"><tuning-step>{letter}</tuning-step>'
                             + (f"<tuning-alter>{alter}</tuning-alter>" if alter else "") + f"<tuning-octave>{octave}</tuning-octave></staff-tuning>")
                x.append((f"<capo>{ref.capo}</capo>" if ref.capo else "") + "</staff-details>")
            x.append("</attributes>")
            now = b["time"]
        if i == 0:
            x.append(f'<direction><direction-type><metronome><beat-unit>quarter</beat-unit><per-minute>{round(bpm * b["beat"] / Q)}</per-minute></metronome></direction-type><sound tempo="{round(bpm * b["beat"] / Q)}"/></direction>')
        for e in b["events"]:
            tail = (f"<voice>1</voice><type>{_TYPE[e['fig']]}</type>" + "<dot/>" * e["dots"])
            mod = "<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>" if e["trip"] else ""
            if e["rest"]:
                whole = e["dur"] == b["ticks"]
                x.append(f'<note><rest{" measure=" + chr(34) + "yes" + chr(34) if whole else ""}/><duration>{e["dur"]}</duration>' + ("<voice>1</voice>" if whole else tail + mod) + "</note>")
                continue
            for j, n in enumerate(e["notes"]):
                ties = ("<tie type='stop'/>" if e["cont"] else "") + ("<tie type='start'/>" if e["tie"] else "")
                tied = ("<tied type='stop'/>" if e["cont"] else "") + ("<tied type='start'/>" if e["tie"] else "")
                tech = f"<technical><string>{n['string']}</string><fret>{n['fret']}</fret></technical>" if n["string"] else ""
                # with the clef's 8 below, MusicXML gives the pitch as it sounds
                x.append("<note>" + ("<chord/>" if j else "") + f"<pitch><step>{n['letter']}</step>" + (f"<alter>{n['alter']}</alter>" if n["alter"] else "")
                         + f"<octave>{n['octave'] - 1}</octave></pitch><duration>{e['dur']}</duration>{ties}{tail}"
                         + (f"<accidental>{_SIGN[n['acc']]}</accidental>" if n["acc"] else "") + mod
                         + (f"<notations>{tied}{tech}</notations>" if tied or tech else "") + "</note>")
        out.append("".join(x) + "</measure>")
    who = f'<identification><creator type="composer">{escape(artist)}</creator></identification>' if artist else ""
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">\n'
            f'<score-partwise version="4.0"><work><work-title>{escape(title or ref.name)}</work-title></work>{who}<part-list><score-part id="P1"><part-name>Guitar</part-name></score-part></part-list>'
            '<part id="P1">' + "\n".join(out) + "</part></score-partwise>\n").encode()
