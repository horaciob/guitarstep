"""Dictation: a phrase to find by ear, corrected note by note."""
import random

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

from guitarr import dictation, progress
from guitarr.core import Grid, Note, Reference
from guitarr.gui.server import app
from guitarr.reference import RefOptions, load_reference
from guitarr.session import LiveOptions, LiveSession

c = TestClient(app)


def test_phrases_grow_with_the_level():
    for level, (n, *_) in dictation.LEVELS.items():
        for seed in range(30):
            p = dictation.draw(level, random.Random(seed))
            pitches = [x["pitch"] for x in p]
            assert len(p) == n and all(a != b for a, b in zip(pitches, pitches[1:])) and all(40 <= x <= 88 for x in pitches)
            assert p[0]["start"] == 0 and all(a["start"] + a["beats"] == b["start"] for a, b in zip(p, p[1:]))


def test_a_few_notes_of_a_song():
    line = [Note(k * .5, k * .5 + .5, 60 + k % 5) for k in range(20)]
    chords = [Note(20 + k, 21 + k, p) for k in range(4) for p in (40, 47, 52)]
    for seed in range(20):
        p = dictation.from_song(Reference(line + chords, Grid.from_bpm(120, 0, 4, 8), name="x"), random.Random(seed))
        assert 4 <= len(p) <= 8 and p[0]["start"] == 0 and all(60 <= x["pitch"] < 65 for x in p)
    assert dictation.from_song(Reference(chords, Grid.from_bpm(120, 0, 4, 8), name="x")) is None


def test_each_note_is_corrected():
    whats = lambda w, h: [n["what"] for n in dictation.grade(w, h)["notes"]]
    A = [57, 60, 62, 64]
    assert dictation.grade(A, A)["score"] == 100
    assert dictation.grade(A, [x + 12 for x in A])["score"] == 100             # the whole phrase an octave up
    r = dictation.grade(A, [57, 61, 62, 62])
    assert [n["what"] for n in r["notes"]] == ["ok", "high", "ok", "low"] and [n["off"] for n in r["notes"]] == [0, 1, 0, -2] and r["score"] == 50
    assert whats(A, [57, 62, 64]) == ["ok", "missing", "ok", "ok"]
    r = dictation.grade(A, [57, 60, 60, 62, 64])
    assert r["extra"] == [60] and r["right"] == 4 and r["score"] == 80
    assert whats(A, [57, 72, 62, 64]) == ["ok", "octave", "ok", "ok"]
    assert dictation.grade(A, [])["score"] == 0


def _wav(path, pitches, sr=44100, gap=.7):
    t = np.arange(int(gap * sr)) / sr
    y = [np.zeros(sr // 2)]
    for p in pitches:
        f = 440 * 2 ** ((p - 69) / 12)
        y.append(.3 * sum(np.sin(2 * np.pi * f * h * t) / h ** 1.2 for h in range(1, 8)) * np.exp(-t / .5) * np.minimum(1, t / .003) * np.minimum(1, (gap - t) / .02))
    sf.write(path, np.concatenate([*y, np.zeros(4 * sr)]), sr)


def test_a_session_in_your_own_time(tmp_path):
    want = [57, 60, 62, 64]
    phrase = [dict(pitch=p, start=float(k), beats=1.0) for k, p in enumerate(want)]
    _wav(tmp_path / "x.wav", [57, 61, 62, 64])
    rep = LiveSession(load_reference(RefOptions(timed=phrase, bpm=80)), LiveOptions(mode="free", simulate=tmp_path / "x.wav", fast=True)).run()
    assert [n["what"] for n in rep["dictation"]["notes"]] == ["ok", "high", "ok", "ok"] and rep["summary"]["score"] == 75
    _wav(tmp_path / "silence.wav", [])
    rep = LiveSession(load_reference(RefOptions(timed=phrase, bpm=80)), LiveOptions(mode="free", simulate=tmp_path / "silence.wav", fast=True)).run()
    assert rep["summary"]["score"] is None


def test_api_and_only_the_first_try_counts():
    d = c.post("/api/dictation/draw", json=dict(level=2)).json()
    assert len(d["phrase"]) == 4 and d["bpm"] == dictation.BPM
    assert c.post("/api/dictation/draw", json=dict(level=9)).json()["detail"]["code"] == "bad_level"
    rep = lambda s: dict(simulated=False, date="x", summary=dict(events=4, judged=4, score=s), passes=[], issues=[])
    ctx = dict(type="dictation", level=2)
    first = progress.on_session(dict(ctx, first=True), rep(75))
    assert first["passed"] and first["xp"] == 5
    again = progress.on_session(dict(ctx, first=False), rep(100))
    assert again["xp"] == 0 and progress.get()["ear"]["dictation-2"]["best"] == 75


def test_one_from_your_own_song_keeps_its_result(tmp_path, monkeypatch):
    from guitarr.gui import server
    d = c.post("/api/demo").json()
    p = c.post("/api/dictation/draw", json=dict(song=d["song"])).json()
    assert p["phrase"], p
    _wav(tmp_path / "x.wav", [n["pitch"] for n in p["phrase"]])
    from guitarr import config
    import shutil
    config.TAKES_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy(tmp_path / "x.wav", config.TAKES_DIR / "x.wav")
    for w in (dict(song=d["song"], first=True), dict(level=1)):
        assert c.post("/api/live/start", json=dict(dictation=w, simulate="x.wav", fast=True)).status_code == 200
        server.S.thread.join(30)
        s = c.get("/api/live/state").json()
        assert not s.get("error"), s
        assert server.S.final["context"]["type"] == "dictation" and "level" not in server.S.final["reference"]
    assert c.post("/api/live/start", json=dict(dictation=dict(level=-1))).json()["detail"]["code"] == "bad_level"
