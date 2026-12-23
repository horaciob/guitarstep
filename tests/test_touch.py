"""How each note is played: loudness, accents, palm mutes, open strings left sounding, and the strumming pattern."""
import numpy as np
import pytest

from guitarr import ear, touch
from guitarr.core import STANDARD_TUNING, Grid, Note, Reference
from guitarr.reference import RefOptions, load_reference
from guitarr.session import LiveOptions, LiveSession

SR = 44100
RNG = np.random.default_rng(5)


def _pluck(p, seconds, fall=0.6, level=0.3):
    t = np.arange(int(seconds * SR)) / SR
    f = 440 * 2 ** ((p - 69) / 12)
    return level * sum(np.sin(2 * np.pi * f * h * t + RNG.random()) / h ** 1.2 * np.exp(-t * h ** .4 / fall) for h in range(1, 14) if f * h < 9000) * np.minimum(1, t / .002)


def _audio(notes, seconds):
    """notes: (second, pitch, fall, level)."""
    y = np.zeros(int((seconds + 2) * SR))
    for at, p, fall, level in notes:
        x = _pluck(p, 1.5, fall, level)
        i = int(at * SR)
        y[i:i + len(x)] += x[:len(y) - i]
    return y + 1e-4 * RNG.standard_normal(len(y))


def _strokes(items, mute=False):
    """items: (second, pitch, amp)."""
    out = [dict(at=a, time=a, pitches=[p], open=[], bar=int(a // 2) + 1, beat=a % 2 * 2 + 1, label=str(p), amp=v, mute=mute) for a, p, v in items]
    for a, b in zip(out, out[1:] + [None]):
        a["next"] = b["at"] if b else a["at"] + 1
    return out


TUNE = [(k * .5, [52, 54, 57, 56][k % 4]) for k in range(16)]
GRID = Grid(np.arange(0, 20) * .5, 4)


def test_an_open_string_left_sounding_is_told():
    clean = _audio([(a, p, .3, .3) for a, p in TUNE], 8)
    st = _strokes([(a, p, 1) for a, p in TUNE])
    assert touch.ringing(st, clean, SR, STANDARD_TUNING) == []
    dirty = clean + _audio([(k * 1.5, 50, 3, .2) for k in range(6)], 8)
    (r,) = touch.ringing(st, dirty, SR, STANDARD_TUNING)
    assert r["string"] == 4 and r["note"] == "D" and r["times"] >= 12 and r["bars"] == [1, 2, 3, 4]
    for s in st:                                              # unless the tab has it
        s["open"] = [4]
    assert touch.ringing(st, dirty, SR, STANDARD_TUNING) == []


def test_palm_mutes_that_ring():
    at = [(k * .25, 40, 1) for k in range(12)]
    say = lambda falls: touch.muting(_strokes(at, mute=True), _audio([(a, p, f, .3) for (a, p, _), f in zip(at, falls)], 3), SR)
    assert say([.05] * 12) == dict(n=12, muted=12, bars=[])
    some = say([.05] * 8 + [1.5] * 4)
    assert some["muted"] == 8 and some["bars"] == [2]
    assert touch.muting(_strokes(at), np.zeros(5 * SR), SR) is None                # the tab asks for none


def test_loudness_accents_and_notes_that_stick_out():
    levels = [.3] * 16
    levels[5] = .9
    amp = [1.0 if k % 4 == 0 else .7 for k in range(16)]
    say = lambda lv: touch.loudness(_strokes([(a, p, v) for (a, p), v in zip(TUNE, amp)]), _audio([(a, p, .15, x) for (a, p), x in zip(TUNE, lv)], 8), SR, GRID)
    flat = say(levels)
    assert [(o["bar"], o["label"]) for o in flat["out"]] == [(2, "54")] and 7 <= flat["out"][0]["db"] <= 11
    assert flat["accents"]["n"] == 4 and not flat["accents"]["ok"]
    played = say([.45 if k % 4 == 0 else .25 for k in range(16)])
    assert played["accents"]["ok"] and 4 <= played["accents"]["db"] <= 6 and played["spread_db"] < 1.5 and not played["out"]


def test_the_strumming_pattern():
    g = Grid(np.arange(0, 33) * .5, 4)
    place = [i / 2 for i, s in enumerate("D.DU.UDU") if s != "."]
    whole = [(b * 4 + x) * .5 + RNG.normal() * .015 for b in range(8) for x in place]
    r = touch.strumming([whole], g, "D.DU.UDU")
    assert r["bars"] == 8 and not r["missed"] and not r["added"] and [s["played"] for s in r["slots"]] == [8, 0, 8, 8, 0, 8, 8, 8]
    # without the "and" of 2, and with a stroke on 3, where the hand should pass
    other = [(b * 4 + x) * .5 for b in range(8) for x in (0, 1, 2, 2.5, 3, 3.5)]
    r = touch.strumming([other], g, "D.DU.UDU")
    assert r["missed"] == [3] and r["added"] == [4]
    swung = [(b * 4 + x + (.17 if x % 1 else 0)) * .5 for b in range(8) for x in np.arange(0, 4, .5)]
    assert not touch.strumming([swung], g, "DUDUDUDU", .67)["missed"]
    assert touch.strumming([whole], g, None) is None and touch.strumming([], g, "D.DU.UDU") is None


def test_a_session_says_it(tmp_path):
    """Graded from a recording: the D string rings all along."""
    import soundfile as sf
    items = [(k * .6, [52, 54, 57, 56][k % 4]) for k in range(16)]
    ref = Reference([Note(a, a + .5, p, .8, 3, p - 45) for a, p in items], Grid(np.arange(0, 40) * .6, 4))
    y = _audio([(a + .5, p, .3, .3) for a, p in items] + [(.5 + 1.8 * k, 50, 3, .15) for k in range(6)], 11)
    sf.write(tmp_path / "t.wav", y, SR)
    rep = LiveSession(ref, LiveOptions(mode="wait", simulate=tmp_path / "t.wav", fast=True, legato=False)).run()
    assert rep["summary"]["first_try"] >= 9
    assert [r["string"] for r in rep["touch"]["ringing"]] == [4] and rep["touch"]["loudness"]["n"] >= 13 and rep["strumming"] is None


def test_charts_bring_their_pattern():
    from guitarr import catalog
    c = next(x for x in catalog.charts() if x.get("strum")) if hasattr(catalog, "charts") else None
    chart = catalog.get_chart(c["id"]) if c else dict(title="x", bars=[dict(chord="G", frets=[3, 2, 0, 0, 0, 3])], strum="D.DU.UDU")
    assert load_reference(RefOptions(chart=chart), log=lambda m: None).strum == chart["strum"]


def test_the_notes_you_marked_as_right_are_measured():
    clip = lambda p: _audio([(ear.BEFORE, p, .8, .3)], 0)[:int(1.8 * SR)]
    assert ear.notes() is None
    for p, said in ((64, "E4"), (57, "A3"), (50, "D3")):
        ear.keep(said, said, clip(p), SR)
    ear.keep("G4", "G4", clip(55), SR)                          # an octave lower
    ear.keep("C4", "C4", clip(65), SR)                          # another note
    ear.keep("B3", "B3", np.zeros(SR), SR)
    ear.keep("E2+B3", "E2+B3", clip(40), SR)                    # not a single note: not counted
    r = ear.notes()
    assert r["n"] == 6 and r["right"] == 3 and r["heard"] == dict(octave=1, other=1, nothing=1)
    assert r["cents"] is None


def test_out_of_tune_notes_say_so():
    for k, p in enumerate((60, 62, 64, 65)):
        y = _audio([(ear.BEFORE, p + .35, .8, .3)], 0)[:int(1.8 * SR)]
        ear.keep(["C4", "D4", "E4", "F4"][k], "note", y, SR)
    assert ear.notes()["cents"] == pytest.approx(35, abs=6)
