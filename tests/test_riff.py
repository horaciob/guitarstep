"""What you play, written: strokes on a grid with their tab, saved as a song."""
import io

import numpy as np
import pretty_midi
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from guitarr import config, riff, takeclick
from guitarr.core import Note
from guitarr.gui.server import app
from guitarr.reference import load_reference, RefOptions
from guitarr.session import LiveOptions, LiveSession

c = TestClient(app)
RHYTHM = [0, 1, 1.5, 2, 3, 3.25, 3.5, 4, 5, 6, 6.5, 7, 8, 9, 9.5, 10, 11, 11.25, 11.5, 12]


def played(at, bpm, wobble=.012, t0=.8, drift=0.0, seed=1, length=.8):
    """Notes a person would play: a bit off, and pushing the tempo by `drift` along the way."""
    rng = np.random.default_rng(seed)
    beat = 60 / bpm
    t = [t0 + b * beat * (1 - drift * b / at[-1] / 2) + rng.normal(0, wobble) for b in at]
    gaps = np.diff([*at, at[-1] + 1]) * beat
    return [Note(a, a + g * length, 45 + (k * 5) % 12, .7) for k, (a, g) in enumerate(zip(t, gaps))]


def beats(w):
    return [round(n.start * w["bpm"] / 60, 2) for n in w["ref"].notes]


@pytest.mark.parametrize("bpm", [92, 120, 138])
def test_the_tempo_comes_from_the_notes(bpm):
    w = riff.write(played(RHYTHM, bpm))
    assert w["how"] == "heard" and w["bpm"] == pytest.approx(bpm, rel=.02) and beats(w) == RHYTHM
    assert all(n.string for n in w["ref"].notes)


def test_it_follows_you_and_takes_your_word():
    long = [b + 12 * k for k in range(3) for b in RHYTHM[:-1]]
    assert beats(riff.write(played(long, 100, drift=.06), bpm=100)) == long                 # speeding up
    w = riff.write(played(RHYTHM, 120), bpm=60)                                                 # the same, written at half the tempo
    assert w["how"] == "you" and w["bpm"] == 60 and beats(w)[:4] == [0, .5, .75, 1]
    assert beats(riff.write(played(RHYTHM, 120), bpm=120, first_beat=4))[0] == 3                # it starts before the bar


def test_triplets_and_chords():
    at = [0, 1 / 3, 2 / 3, 1, 4 / 3, 5 / 3, 2, 3]
    assert beats(riff.write(played(at, 90, wobble=.006), bpm=90)) == [round(x, 2) for x in at]
    chord = [Note(1.0 + d, 2.0, p, .7) for d, p in ((0, 45), (.015, 52), (.03, 57))]
    w = riff.write(chord + [Note(2.0, 2.9, 50, .7), Note(3.0, 3.9, 52, .7)], bpm=60)
    assert beats(w) == [0, 0, 0, 1, 2] and len({n.string for n in w["ref"].notes[:3]}) == 3


def test_with_the_click_the_beats_are_known():
    """A pickup before the bar, and nothing to guess."""
    clicks = dict(clicks=[[1 + k * .5, k % 4 == 0] for k in range(24)], bpm=120)
    at = [7, 7.5, 8, 9, 10, 10.5, 11]                       # beat 4 of the count-in's second bar
    w = riff.write([Note(1 + b * .5 - .01, 1 + b * .5 + .3, 50 + k, .7) for k, b in enumerate(at)], clicks)
    assert (w["how"], w["bpm"], w["beats_per_bar"], w["first_beat"]) == ("click", 120, 4, 4) and beats(w) == [b - 4 for b in at]


def _take(name, notes, clicks=None):
    config.TAKES_DIR.mkdir(parents=True, exist_ok=True)
    p = config.TAKES_DIR / name
    sr = 44100
    y = np.zeros(int((notes[-1].end + 1) * sr))
    for n in notes:
        t = np.arange(int((n.end - n.start) * sr)) / sr
        f = 440 * 2 ** ((n.pitch - 69) / 12)
        x = .3 * sum(np.sin(2 * np.pi * f * h * t) / h ** 1.5 for h in range(1, 7)) * np.exp(-t / .5) * np.minimum(1, t / .004)
        y[int(n.start * sr):int(n.start * sr) + len(x)] += x
    sf.write(p, y, sr)
    if clicks:
        takeclick.save(p, clicks, 120)
    return p


def test_from_a_take_to_a_song():
    notes = [Note(1 + k * .5, 1.45 + k * .5, p, .8) for k, p in enumerate((45, 48, 50, 52, 50, 48, 45, 43))]
    _take("take-riff.wav", notes, [(1 + k * .5, k % 4 == 0) for k in range(8)])
    r = c.post("/api/riff", json=dict(take="take-riff.wav")).json()
    assert r["how"] == "click" and [n["p"] for n in r["lane"]["notes"]] == [n.pitch for n in notes] and len(r["score"]["bars"]) == 2
    code = lambda **b: c.post("/api/riff/save", json=dict(dict(take="take-riff.wav"), **b)).json()["detail"]["code"]
    assert code(title="  ") == "riff_title" and code(title="x", bpm=1000) == "bad_bpm" and code(title="x", take="no.wav") == "take_not_found"
    name = c.post("/api/riff/save", json=dict(take="take-riff.wav", title="My riff / A")).json()["name"]
    assert c.post("/api/riff/save", json=dict(take="take-riff.wav", title="My riff / A")).json()["name"] != name          # never over another one
    ref = load_reference(RefOptions(path=config.SONGS_DIR / name))
    assert [n.pitch for n in ref.notes] == [n.pitch for n in notes] and 60 / ref.grid.beat_len() == pytest.approx(120, abs=.1) and ref.grid.bar_index(ref.notes[4].start) == 2
    assert next(s for s in c.get("/api/songs").json() if s["name"] == name)["title"] == "My riff / A"
    first = c.post("/api/preview", json=dict(song=name)).json()["notes"][0]["id"]                                         # a correction, and it's in the file
    assert c.post(f"/api/songs/{name}/edits", json=dict(op="change", id=first, string=6, fret=7)).status_code == 200
    pm = pretty_midi.PrettyMIDI(io.BytesIO(c.get(f"/api/songs/{name}/part.mid").content))
    assert sorted(n.pitch for n in pm.instruments[0].notes if n.start < .01) == [47] and pm.time_signature_changes[0].numerator == 4
    assert b"<score-partwise" in c.get(f"/api/songs/{name}/score.musicxml").content


def test_the_session_keeps_no_score(tmp_path, monkeypatch):
    p = _take("x.wav", [Note(1 + k * .5, 1.45 + k * .5, 45 + k, .8) for k in range(6)])
    s = LiveSession(load_reference(RefOptions(chart=riff.chart(120, 3))), LiveOptions(mode="riff", simulate=p, fast=True, click=False))
    rep = s.run()
    assert rep["mode"] == "riff" and 5 <= rep["summary"]["judged"] <= 6 and rep["summary"]["score"] is None
    s.follower.schedule(1.0)
    assert not s.follower.backing and [a for _, a in s.follower.clicks[-6:]] == [True, False, False] * 2
    assert c.post("/api/riff", json=dict(take="silence.wav")).status_code == 404
    sf.write(config.TAKES_DIR / "silence.wav", np.zeros(22050 * 2), 22050)
    assert c.post("/api/riff", json=dict(take="silence.wav")).json()["detail"]["code"] == "riff_empty"
