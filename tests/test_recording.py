"""Playing over the original recording: finding the score in it, its clock, and the stretches that play under you."""
import io
import shutil
import sys

import numpy as np
import pretty_midi
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from guitarr import config, recording
from guitarr.gui.server import app

c = TestClient(app)
SR = 22050


def _song(bars=16):
    """→ (MIDI bytes, notes [(start, end, pitch)]): a bass line and a tune, 120 BPM."""
    rng = np.random.default_rng(3)
    pm, g, b = pretty_midi.PrettyMIDI(), pretty_midi.Instrument(25, name="Guitar"), pretty_midi.Instrument(33, name="Bass")
    for m in range(bars):
        root = [0, 5, 7, 9, 2, 4, 5, 7][m % 8]
        for k in range(4):
            b.notes.append(pretty_midi.Note(90, 36 + root, m * 2 + k / 2, m * 2 + k / 2 + 0.45))
        for k in range(8):
            if k == 0 or rng.random() < 0.8:
                g.notes.append(pretty_midi.Note(80, 52 + (root + int(rng.choice([0, 3, 7, 10]))) % 12, m * 2 + k / 4, m * 2 + k / 4 + 0.22))
    pm.instruments = [g, b]
    out = io.BytesIO()
    pm.write(out)
    return out.getvalue(), [(n.start, n.end, n.pitch) for i in pm.instruments for n in i.notes]


def _performed(notes, when, semitones=0, tail=2.0):
    """The notes played at when(second of the score), as audio."""
    y = np.zeros(int((when(max(n[1] for n in notes)) + tail) * SR), np.float32)
    for a, b, p in notes:
        i, n = int(when(a) * SR), int((when(b) - when(a)) * SR)
        t = np.arange(n) / SR
        f = 440 * 2 ** ((p + semitones - 69) / 12)
        y[i:i + n] += 0.1 * sum(np.sin(2 * np.pi * f * h * t) / h for h in range(1, 6)) * np.exp(-t / 0.3) * np.minimum(1, (n - np.arange(n)) / 200)
    return y


def _wav(y, sr=SR):
    out = io.BytesIO()
    sf.write(out, y, sr, format="WAV")
    return out.getvalue()


@pytest.fixture(scope="module")
def played():
    """The song played by people: 8% slower and drifting, 4 s later and half a step down."""
    midi, notes = _song()
    at = np.linspace(0, 40, 400)
    clock = 4 + at * 1.08 + 0.35 * np.sin(at / 6)
    when = lambda s: float(np.interp(s, at, clock))
    return midi, when, _wav(_performed(notes, when, semitones=-1))


@pytest.fixture
def song(played):
    midi, when, wav = played
    c.post("/api/songs", files={"file": ("tune.mid", midi)})
    r = c.post("/api/songs/tune.mid/recording", files={"file": ("the record.wav", wav)}, data={"track": "0"})
    assert r.status_code == 200, r.text
    return r.json(), when


def test_the_score_is_found_in_the_recording(song):
    x, when = song
    assert x["ready"] and not x["own"] and x["semitones"] == 1 and not x["poor"] and x["file"] == "the record.wav"
    late = [abs(v - when(u)) for u, v in x["map"]]
    assert np.median(late) < 0.02 and max(late) < 0.08
    clock = recording.Clock(x["map"], 0.05)
    for s in (0.0, 3.21, 17.7, 40.0):
        assert clock.back(clock.to(s)) == pytest.approx(s, abs=1e-6)


def test_another_song_is_said_not_to_match(played):
    midi, _, _ = played
    c.post("/api/songs", files={"file": ("tune.mid", midi)})
    noise = np.random.default_rng(1).standard_normal(40 * SR) * 0.1
    assert c.post("/api/songs/tune.mid/recording", files={"file": ("x.wav", _wav(noise))}).json()["poor"]
    short = c.post("/api/songs/tune.mid/recording", files={"file": ("x.wav", _wav(noise[:5 * SR]))})
    assert short.status_code == 400 and short.json()["detail"]["code"] == "recording_short"
    assert c.get("/api/songs/tune.mid/recording").json()["poor"]                           # the one there was stays
    bad = c.post("/api/songs/tune.mid/recording", files={"file": ("x.mp3", b"not audio")})
    assert bad.json()["detail"]["code"] == "recording_unreadable"
    assert c.post("/api/songs/tune.mid/recording", files={"file": ("x.pdf", b"")}).json()["detail"]["code"] == "not_audio"


def test_nudge_and_remove(song):
    assert c.put("/api/songs/tune.mid/recording", json={"nudge_ms": 40}).json()["nudge_ms"] == 40
    assert c.delete("/api/songs/tune.mid/recording").json()["ready"] is False
    assert not recording.folder("tune.mid").exists()
    assert c.get("/api/songs/tune.mid/recording/audio").status_code == 404


def test_it_goes_to_the_trash_and_the_backup_with_its_song(song):
    from guitarr import backup
    names = [arc for arc, _ in backup._members(False)]
    assert {"recordings/tune.mid/recording.wav", "recordings/tune.mid/recording.json"} <= set(names)
    tid = c.delete("/api/songs/tune.mid").json()["trash"]
    assert not recording.folder("tune.mid").exists()
    c.post(f"/api/trash/{tid}/restore")
    assert c.get("/api/songs/tune.mid/recording").json()["semitones"] == 1 and (config.SONGS_DIR / "tune.mid").exists()


@pytest.mark.parametrize("ffmpeg", [True, False])
def test_a_clip_changes_speed_and_key_separately(tmp_path, monkeypatch, ffmpeg):
    if ffmpeg and not shutil.which("ffmpeg"):
        pytest.skip("no ffmpeg")
    if not ffmpeg:
        monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path / "c")
    t = np.arange(8 * SR) / SR
    y = 0.3 * np.sin(2 * np.pi * 440 * t)
    for k in range(1, 8):                                        # a click each second
        y[k * SR:k * SR + 60] += 0.6
    p = tmp_path / "a.wav"
    sf.write(p, y, SR)
    out, sr = sf.read(recording.clip(p, 0.8, 2, 1.5, 6.5, SR))
    assert len(out) / sr == pytest.approx(5 / 0.8, abs=0.01)
    freq = np.fft.rfftfreq(len(out), 1 / sr)[np.abs(np.fft.rfft(out)).argmax()]
    assert freq == pytest.approx(440 * 2 ** (2 / 12), rel=0.005)
    # each click where it goes, not where the stretching leaves it
    edges = np.abs(np.diff(out, 2))
    for k in range(2, 7):
        i = int(((k - 1.5) / 0.8 - 0.1) * sr)
        assert abs(np.argmax(edges[i:i + int(0.2 * sr)]) / sr - 0.1) < 0.012
    whole, _ = sf.read(recording.clip(p, 1.0, 0, 1.5, 6.5, SR))
    assert len(whole) == 5 * SR and np.allclose(whole[1000:2000], y[int(1.5 * SR) + 1000:int(1.5 * SR) + 2000], atol=1e-3)


def test_the_follower_keeps_the_recordings_time(song):
    """Each note is due when the recording plays it, at any speed; the metronome only counts you in."""
    from guitarr.follow import group_events
    from guitarr.follow import Judge, TempoFollower
    from guitarr.reference import RefOptions, load_reference
    x, when = song
    ref = load_reference(RefOptions(path=config.SONGS_DIR / "tune.mid", track="0", start_bar=3, end_bar=5), log=lambda m: None)
    rec = recording.Record(recording.path_of(config.SONGS_DIR / "tune.mid"), recording.Clock(x["map"]), 1, SR, mono=True)
    f = TempoFollower(group_events(ref.notes), Judge(), 0.8, 0.2, ref.grid)
    f.record = rec
    rec.prepare(f.bar0, f.section_end, 0.8)
    f.schedule(1.0)
    assert len(f.clicks) == 4 and [k for _, k in f.backing] == ["rec:0.800"]
    start = f.backing[0][0]                                       # when the clip begins, at bar 3
    assert start == pytest.approx(f._bar_start(), abs=1e-6)
    for e in f.events:
        assert (e.due - start) * 0.8 == pytest.approx(when(e.time) - when(f.bar0), abs=0.06)
        assert f.position(e.due) == pytest.approx(ref.grid.beat_pos(e.time) - ref.grid.beat_pos(f.bar0), abs=1e-3)
    assert len(rec.waves["rec:0.800"]) / SR == pytest.approx((when(f.section_end) - when(f.bar0)) / 0.8, abs=0.1)


def test_a_session_over_the_recording(song, monkeypatch):
    """With the guitar in the browser: the clip is ready before it starts, and the browser can fetch it."""
    from guitarr.gui.server import S
    body = dict(song="tune.mid", track="0", mode="tempo", speed=0.9, click=False, input="browser", sr=44100, record={},
                start_bar=1, end_bar=2, trainer=True, speed_step=5, max_speed=100)
    assert c.post("/api/live/start", json=body).status_code == 200
    try:
        assert S.session.use_click
        with c.websocket_connect("/ws/stream") as ws:
            ws.send_json(dict(type="attach"))
            got = [ws.receive_json() for _ in range(3)]
            item = next(m for m in got if m["type"] == "backing")["items"]
            assert [k for _, k in item] == ["rec:0.900"]
        r = c.get("/api/live/record/rec:0.900")
        assert r.status_code == 200 and r.content[:4] == b"fLaC"
        assert c.get("/api/live/record/rec:9").status_code == 404
    finally:
        c.post("/api/live/stop")
    assert c.post("/api/live/start", json=dict(body, record=dict(no_guitar=True))).json()["detail"]["code"] == "not_separated"


def test_without_its_guitar(song, monkeypatch):
    """Demucs is optional: without it the page says so; with it, its "no_guitar" is what plays."""
    from guitarr import reference
    monkeypatch.setitem(sys.modules, "demucs", None)
    monkeypatch.setattr(recording, "separable", lambda: False)
    assert c.post("/api/songs/tune.mid/recording/separate").json()["detail"]["code"] == "no_demucs"
    monkeypatch.setattr(recording, "separable", lambda: True)

    def demucs(cmd, check):
        out = recording.without_guitar(recording.path_of(config.SONGS_DIR / "tune.mid"))
        assert cmd[-1].endswith("recording.wav") and str(out).startswith(cmd[cmd.index("-o") + 1])
        out.parent.mkdir(parents=True)
        for n in ("guitar.wav", "no_guitar.wav"):
            sf.write(out.with_name(n), np.zeros(SR), SR)
    monkeypatch.setattr(reference.subprocess, "run", demucs)
    assert c.post("/api/songs/tune.mid/recording/separate").json()["separated"]
    assert len(c.get("/api/songs/tune.mid/recording/audio?no_guitar=true").content) == 2 * SR + 44


def test_a_song_that_is_a_recording(played):
    _, _, wav = played
    c.post("/api/songs", files={"file": ("rec.wav", wav)})
    x = c.get("/api/songs/rec.wav/recording").json()
    assert x["ready"] and x["own"] and x["map"] is None
    assert c.post("/api/songs/rec.wav/recording", files={"file": ("a.wav", wav)}).json()["detail"]["code"] == "already_recording"
    r = c.get("/api/songs/rec.wav/recording/audio?semitones=-2")
    y, sr = sf.read(io.BytesIO(r.content))
    assert len(y) / sr == pytest.approx(len(wav) / 2 / SR, abs=0.05)
