"""Charts in another key, capos, and chords beyond the dictionary."""
import pytest
from fastapi.testclient import TestClient

from guitarr import catalog, theory, transpose
from guitarr.gui.server import app

c = TestClient(app)
SRC = """title: Song in F
bpm: 80   # not a chord: G
time: 4/4

[Verse]
F | Bb C | Dm | %   # F again
> one | two | A Bb C | four
# F | C
- | Gm
"""


def test_the_text_keeps_everything_but_the_chords():
    out = transpose.text(SRC, 2)
    assert "G | C D | Em | %   # F again" in out and "> one | two | A Bb C | four" in out and "# F | C" in out and "- | Am" in out
    assert "title: Song in F" in out and "bpm: 80   # not a chord: G" in out
    assert transpose.text(out, -2) == SRC
    assert transpose.text(SRC, 0) == SRC


def test_names_follow_the_dictionary():
    assert [transpose.chord("Bm", k) for k in (0, 2, 3)] == ["Bm", "C#m", "Dm"]
    assert transpose.chord("Dsus4", -5) == "Asus4" and transpose.chord("Cadd9", 0) == "Cadd9" and transpose.chord("E5", 5) == "A5"
    assert transpose.chord("Am7", -3) == "F#m7" and transpose.chord("Fmaj7", 7) == "Cmaj7"


def test_a_capo_with_easier_chords():
    rows = transpose.capos(SRC)
    assert rows[0]["barres"] == 1 and not rows[0]["current"] and rows[-1]["current"] and rows[-1]["barres"] >= 3
    best = catalog.parse_chart(rows[0]["text"])
    was = catalog.parse_chart(SRC)
    assert best["capo"] == rows[0]["capo"] > 0
    for a, b in zip(was["bars"], best["bars"]):                                   # it sounds the same
        if a["chord"]:
            assert {p % 12 for p in catalog.chord_pitches(a, 0)} == {p % 12 for p in catalog.chord_pitches(b, best["capo"])}
    again = transpose.capos(rows[0]["text"])
    assert again[0]["current"] and len(again) == 1                                # nothing easier
    assert "capo:" not in transpose.text(rows[0]["text"], 0, 0)


@pytest.mark.parametrize("name", ["Eb", "G#m", "Db7", "Ebm7", "Abmaj7", "F#sus4", "Esus4", "Ebsus2", "C#5", "Bdim", "F#m7b5", "C9", "A#", "Db"])
def test_chords_beyond_the_dictionary(name):
    ch = catalog.find_chord(name)
    want = {x["pc"] for x in theory.chord(name)["tones"]} if name != "C#5" else {1, 8}
    got = {p % 12 for p in catalog.chord_pitches(ch)}
    assert all(-1 <= f <= 14 for f in ch["frets"])
    assert got <= want and len(got) >= min(3, len(want))
    assert min(catalog.chord_pitches(ch)) % 12 == theory.pc(name[:2] if name[1:2] in ("#", "b") else name[0])


def test_through_the_api():
    r = c.post("/api/charts/transpose", json=dict(text=SRC, semitones=1)).json()["text"]
    assert "F# | B C# | Ebm" in r or "Gb" in r
    assert c.post("/api/charts/validate", json=dict(text=r)).json()["ok"]                # and it can be played
    assert c.post("/api/charts/transpose", json=dict(text=SRC, semitones=40)).status_code == 400
    assert c.post("/api/charts/capo", json=dict(text="title: x")).status_code in (400, 404)
    assert c.post("/api/charts/capo", json=dict(text=SRC)).json()[0]["capo"] > 0
