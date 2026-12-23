"""Standard notation: durations, ties, triplets, spelling, and the MusicXML a score editor opens."""
import numpy as np
import pytest

from guitarr import engrave
from guitarr.core import Grid, Note, Reference
from guitarr.importers import load_musicxml


def _ref(items, bars=2, bpb=4, bpm=120):
    """items: (beat, beats long, pitch…)."""
    s = 60 / bpm
    return Reference([Note(b * s, (b + d) * s, p, string=1, fret=0) for b, d, *ps in items for p in ps], Grid(np.arange(bars * bpb + 1) * s, bpb))


def _written(ref, **kw):
    """Per bar: "q e e r-h q.~" (~ tied to the next, 3 triplet)."""
    out = []
    for b in engrave.bars(ref, **kw)["bars"]:
        assert sum(e["dur"] for e in b["events"]) == b["ticks"], b
        assert [e["at"] for e in b["events"]] == list(np.cumsum([0] + [e["dur"] for e in b["events"]])[:-1])
        out.append(" ".join(("r-" if e["rest"] else "") + e["fig"] + "." * e["dots"] + ("3" if e["trip"] else "") + ("~" if e["tie"] else "") for e in b["events"]))
    return out


@pytest.mark.parametrize("items,want", [
    ([(0, 1, 60), (1, .5, 62), (1.5, .5, 64), (2, 2, 65)], ["q e e h"]),
    ([(0, .5, 60), (.5, 1, 62), (1.5, .5, 64), (2, .9, 65)], ["e q e q r-q"]),
    ([(0, 1 / 3, 60), (1 / 3, 1 / 3, 62), (2 / 3, 1 / 3, 64), (1, 3, 65)], ["e3 e3 e3 h."]),
    ([(0, .66, 60), (2 / 3, .33, 62), (1, .66, 60), (5 / 3, .33, 62), (2, 2, 60)], ["q3 e3 q3 e3 h"]),        # swing
    ([(0, .25, 60), (.25, .25, 62), (.5, .25, 64), (.75, .25, 65), (1, .75, 67), (1.75, .25, 65), (2, 2, 64)], ["s s s s e. s h"]),
    ([(3, 2, 60), (5, 3, 62)], ["r-h. q~", "q h."]),                                                                  # over the bar line
    ([(4, 4, 60)], ["r-w", "w"]),
    ([(0, 2.5, 60), (2.5, 1.5, 62)], ["h~ e e~ q"]),
])
def test_durations(items, want):
    assert _written(_ref(items)) == want


def test_a_human_take_reads_the_same():
    """Played ±15 ms and with the notes cut a little short: written as it was meant."""
    rng = np.random.default_rng(2)
    items = [(k / 2 + rng.normal() * .02, .4, 60 + k % 5) for k in range(16)]
    assert _written(_ref([(max(0, b), d, p) for b, d, p in items])) == ["e e e e e e e e"] * 2


def test_other_times():
    assert _written(_ref([(0, 1, 60), (1, 1, 62), (2, 1, 64)], bars=1, bpb=3)) == ["q q q"]
    # 6/8 counted in two: a beat is a dotted quarter
    six = _ref([(k / 3, 1 / 3, 60) for k in range(3)] + [(1, 1, 64)], bars=1, bpb=2)
    assert _written(six, time="6/8") == ["e e e q."]
    # counted in six, with a bar of 3/8 after it and a triplet inside an eighth
    r = _ref([(k, 1, 60) for k in range(5)] + [(5 + k / 3, 1 / 3, 62) for k in range(3)] + [(6, 3, 64)], bpb=6)
    r.grid = Grid(r.grid.beats[:10], 6, [0, 6, 9])
    r.grid.bar_nums = [6, 3, 6]
    assert _written(r, time="6/8") == ["e e e e e s3 s3 s3", "q."] and engrave.bars(r, "6/8")["bars"][1]["time"] == "3/8"


def test_spelling_follows_the_key():
    name = lambda p, f: "".join(str(x) for x in engrave.spell(p, f))
    assert name(66, 1) == "F15" and name(66, -5) == "G-15" and name(70, -1) == "B-15" and name(60, 0) == "C05"
    assert name(71, -6) == "C-16"                                     # C flat is in the octave of the C
    r = _ref([(0, 1, 66), (1, 1, 65), (2, 1, 65), (3, 1, 66)])        # in G: F sharp is in the key; F natural is marked once
    b = engrave.bars(r, fifths=1)["bars"][0]
    assert [e["notes"][0]["acc"] for e in b["events"]] == ["", "♮", "", "♯"]


def test_musicxml_comes_back_the_same(tmp_path):
    items = [(0, 1, 40, 47, 52), (1, .5, 61), (1.5, 1, 63), (2.5, .5, 64), (3, 1 / 3, 65), (10 / 3, 1 / 3, 66), (11 / 3, 1 / 3, 67), (4, 3, 68), (7, 1, 60)]
    ref = _ref(items)
    p = tmp_path / "a.musicxml"
    p.write_bytes(engrave.musicxml(ref, "A & B", "4/4", "Me"))
    back = load_musicxml(p)
    assert back.name == "A & B" and back.tuning == ref.tuning
    key = lambda n: (round(n.start, 2), n.pitch, n.string, n.fret)
    assert sorted(map(key, back.notes)) == sorted(map(key, ref.notes))
    for a, b in zip(sorted(ref.notes, key=key), sorted(back.notes, key=key)):
        assert b.end == pytest.approx(a.end, abs=0.02)
