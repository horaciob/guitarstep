"""Easier versions of a song, the one that grows with you, and playing from memory."""
import io
import time

import numpy as np
import pretty_midi
import pytest
from fastapi.testclient import TestClient

from guitarr import history, library
from guitarr.core import Grid, Note, Reference
from guitarr.follow import Memory, WaitFollower, group_events
from guitarr.gui.server import app
from guitarr.simplify import simplify

c = TestClient(app)


def _ref(items, beats=8):
    return Reference([Note(b * .5, (b + d) * .5, p, marks=("b",) if p == 67 else ()) for b, d, *ps in items for p in ps], Grid(np.arange(beats + 1) * .5, 4))


def _strokes(ref):
    return [(round(e.time * 2, 2), sorted(e.pitches)) for e in group_events(ref.notes)]


def test_one_stroke_per_beat_where_the_song_has_it():
    ref = _ref([(k / 4, .25, 60 + k) for k in range(8)] + [(2.5, .5, 67), (3, 1, 40, 47)])
    simplify(ref, 1)
    # the ones on the beat; where nothing falls on it, the one there is; a power chord is its root
    assert _strokes(ref) == [(0, [60]), (1, [64]), (2.5, [67]), (3, [40])]
    assert ref.notes[0].end == pytest.approx(0.5) and not ref.notes[2].marks           # it rings over what was left out


def test_two_per_beat_and_the_song_as_it_is():
    items = [(k / 4, .25, 60 + k) for k in range(8)]
    assert [b for b, _ in _strokes(simplify(_ref(items), 2))] == [0, .5, 1, 1.5]
    assert len(simplify(_ref(items), 3).notes) == 8


def test_a_barre_chord_becomes_its_open_shape():
    ref = simplify(_ref([(0, 4, 47, 54, 59, 62, 66), (4, 4, 43, 47, 50, 55, 59, 67), (6, 1, 45, 52, 57, 60, 64)]), 1)
    s = _strokes(ref)
    assert s[1][1] == [43, 47, 50, 55, 59, 67] and s[2][1] == [45, 52, 57, 60, 64]          # G and Am as everyone learns them
    assert len(s[0][1]) == 5                                                                # Bm has no open shape: as it was
    assert all(n.string for n in ref.notes if n.start > 1)


def _midi():
    pm, g = pretty_midi.PrettyMIDI(), pretty_midi.Instrument(25, name="Guitar")
    g.notes = [pretty_midi.Note(90, [57, 60, 62, 64][k % 4] + k // 8, k * .25, k * .25 + .2) for k in range(32)]
    pm.instruments = [g]
    out = io.BytesIO()
    pm.write(out)
    return out.getvalue()


def test_the_page_says_how_much_it_keeps():
    c.post("/api/songs", files={"file": ("tune.mid", _midi())})
    ask = lambda **k: c.post("/api/preview", json=dict(song="tune.mid", track="0", **k)).json()
    assert ask()["level"] is None and len(ask()["notes"]) == 32
    easy = ask(level="easy")
    assert easy["level"] == dict(now="easy", kept=16, of=32) and len(easy["notes"]) == 16
    assert ask(level="grow")["level"]["now"] == "easy"


def _report(score, speed=1.0, judged=16):
    return dict(mode="tempo", speed=speed, passes=[], summary=dict(score=score, judged=judged, events=16))


def test_it_grows_when_you_play_it_clean_at_full_speed():
    g = lambda *a, **k: library.grow("song:tune.mid", "0", _report(*a, **k))
    assert g(95, speed=.6) == dict(now=1, up=False) and not g(80)["up"] and not g(95, judged=5)["up"]
    assert g(95) == dict(now=2, up=True)
    assert g(91) == dict(now=3, up=True) and g(100) == dict(now=3, up=False)
    assert library.level("song:tune.mid", "0") == 3 and library.level("song:tune.mid", "1") == 1


def test_an_easier_version_has_its_own_history():
    rep = dict(kind="live", reference=dict(name="tune", path="/x/tune.mid", track="0"), summary=dict(score=90))
    history.save(rep)
    history.save(dict(rep, reference=dict(rep["reference"], level="easy"), summary=dict(score=99)))
    assert {(s["level"], s["last_score"]) for s in history.songs()} == {(None, 90), ("easy", 99)}


# ---------------------------------------------------------------- from memory
class _Yes:
    """Hears whatever it's told: True is the right note."""
    transpose = 0

    def __call__(self, e, det):
        return ("ok", None) if det.ok else ("wrong", dict(kind="note"))


class _Det:
    midi = None

    def __init__(self, t, ok):
        self.t, self.ok = t, ok


def test_bars_go_after_good_passes_and_come_back_after_bad_ones():
    ref = _ref([(k, 1, 60 + k % 5) for k in range(20)], beats=20)
    ev = group_events(ref.notes)
    m = Memory(ref.grid, ev)

    def play(bad=()):
        for i, e in enumerate(ev):
            e.status = "wrong" if i in bad else "ok"
        m.after(ev, 100 * (1 - len(bad) / 20))
    play(bad=(0,))
    assert m.hidden and 1 not in m.hidden                     # the bar you missed stays the longest
    for _ in range(3):
        play()
    before = set(m.hidden)
    assert len(before) == 4 and not m.done
    play(bad=range(0, 10))                                    # bars 1–3 went wrong
    assert m.hidden == before - {1, 2, 3}
    for _ in range(4):
        play()
    assert len(m.hidden) == 5
    play()
    assert m.done and m.view() == dict(hidden=[1, 2, 3, 4, 5], total=5, done=True)


def test_a_session_from_memory_ends_when_you_know_it():
    ref = _ref([(k, 1, 60 + k) for k in range(8)])
    ev = group_events(ref.notes)
    f = WaitFollower(ev, _Yes(), loop=True)
    f.memory = Memory(ref.grid, ev)
    t = 0
    while not f.done and t < 100:
        f.on_detection(_Det(t, True))
        t += 1
    assert f.done and len(f.passes) == 3 and f.k == 8 and f.finished


def test_by_heart_is_remembered():
    c.post("/api/songs", files={"file": ("tune.mid", _midi())})
    library.by_heart("song:tune.mid", "0", 1, 4, True)
    library.by_heart("song:tune.mid", "0", 1, 4, True)
    assert [(k["from"], k["to"], k["whole"]) for k in library.entry("song:tune.mid")["heart"]] == [(1, 4, True)]


def test_a_live_session_with_an_easier_version_and_from_memory(tmp_path, demo_dir):
    """End to end with a recorded take: its report says the version, and the state which bars are hidden."""
    from guitarr import config
    import shutil
    config.SONGS_DIR.mkdir(parents=True, exist_ok=True)
    config.TAKES_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy(demo_dir / "reference.mid", config.SONGS_DIR / "demo.mid")
    take = next(p for p in demo_dir.glob("*.wav") if "reference" not in p.name)
    shutil.copy(take, config.TAKES_DIR / "take.wav")
    r = c.post("/api/live/start", json=dict(song="demo.mid", mode="wait", level="easy", memory=True, simulate="take.wav", fast=True))
    assert r.status_code == 200, r.text
    for _ in range(100):
        st = c.get("/api/live/state").json()
        if st.get("report"):
            break
        time.sleep(0.1)
    rep = st["report"]
    assert rep["reference"]["level"] == "easy" and rep["memory"]["total"] >= 4 and st["state"]["memory"]["done"] is False
