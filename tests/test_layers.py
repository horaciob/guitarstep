"""Layered recordings: tracks over a base, kept as they came in."""
import io
import zipfile

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from guitarr import backup, catalog, config, layers
from guitarr.gui.server import app

c = TestClient(app)


def wav(seconds=1.0, sr=48000, level=.3, channels=1):
    x = level * np.sin(2 * np.pi * 220 * np.arange(int(seconds * sr)) / sr)
    buf = io.BytesIO()
    sf.write(buf, np.column_stack([x] * channels), sr, format="WAV")
    return buf.getvalue()


def new(**k):
    r = c.post("/api/layers", json=dict(dict(name="Jam", base=dict(kind="click"), bpm=100, beats_per_bar=3), **k))
    assert r.status_code == 200, r.text
    return r.json()


def add(p, data=None, **form):
    return c.post(f"/api/layers/{p['id']}/tracks", files={"file": ("a.wav", data or wav())}, data=dict(dict(name="Rhythm", at=2.5, latency_ms=31), **form))


def code(r):
    assert r.status_code in (400, 404), r.text
    return r.json()["detail"]["code"]


def test_a_track_is_kept_and_set(home):
    p = new()
    t = add(p).json()["tracks"][0]
    assert (t["name"], t["at"], t["latency_ms"], t["seconds"]) == ("Rhythm", 2.5, 31, 1.0)
    url = f"/api/layers/{p['id']}"
    audio, sr = sf.read(io.BytesIO(c.get(f"{url}/tracks/{t['id']}").content))
    assert sr == 48000 and len(audio) == 48000 and np.max(np.abs(audio)) == pytest.approx(.3, abs=.01)
    c.put(url, json=dict(track=t["id"], gain=99, nudge_ms=-20, mute=True))
    c.put(url, json=dict(base=dict(gain=-6)))
    c.put(url, json=dict(track=t["id"], gain="loud", nudge_ms=None, name="Solo"))
    p = c.get(url).json()
    assert p["base"]["gain"] == -6 and p["tracks"][0] | dict(name="Solo", gain=0, nudge_ms=0, mute=True) == p["tracks"][0]
    assert "layers.json" in (names := zipfile.ZipFile(io.BytesIO(backup.create())).namelist()) and any(n.startswith(f"layers/{p['id']}/") for n in names)
    assert c.delete(f"{url}/tracks/{t['id']}").json()["tracks"] == [] and not list(layers.folder(p["id"]).iterdir())
    add(p)
    assert c.delete(url).json() == [] and not layers.folder(p["id"]).exists()


def test_a_quiet_track_is_brought_up_and_a_measured_input_goes_first(home, monkeypatch):
    p = new()
    quiet, loud = (add(p, wav(level=v)).json()["tracks"][-1]["gain"] for v in (.05, .5))
    assert quiet == pytest.approx(9, abs=.2) and loud == pytest.approx(-11, abs=.2)
    from guitarr import latency
    monkeypatch.setattr(latency, "for_browser", lambda name, ms: 12.0 if name == "Interface" else ms)
    assert add(p, input_name="Interface").json()["tracks"][-1]["latency_ms"] == 12


def test_what_is_refused(home):
    p = new()
    assert code(add(p, wav(level=0))) == "layer_silent" and code(add(p, b"hello")) == "not_audio"
    assert code(c.post("/api/layers", json=dict(name="x", base=dict(kind="click"), bpm=5))) == "bad_bpm"
    assert code(c.post("/api/layers", json=dict(name=" ", base=dict(kind="click"), bpm=90))) == "layer_name"
    assert code(c.post("/api/layers", json=dict(name="x", base=dict(kind="tape")))) == "bad_base"
    assert code(c.get("/api/layers/nope")) == "no_project" and code(c.get(f"/api/layers/{p['id']}/tracks/nope")) == "no_layer"
    for _ in range(layers.MAX_TRACKS):
        assert add(p).status_code == 200
    assert code(add(p)) == "layers_tracks" and len(list(layers.folder(p["id"]).iterdir())) == layers.MAX_TRACKS


def test_over_a_chart(home):
    cid = "02-d-a-e"
    p = new(base=dict(kind="chart", id=cid, times=2), bpm=None)
    chart = catalog.get_chart(cid)
    assert p["bpm"] == chart["bpm"]
    one, two = (sf.read(io.BytesIO(c.get(f"/api/charts/{cid}/band.wav?times={n}").content))[0] for n in (1, 2))
    assert len(two) - 44100 == pytest.approx(2 * (len(one) - 44100), abs=3)
    n = len(one) - 44100
    assert np.max(np.abs(two[:n // 2])) > .1 and np.max(np.abs(two[-44100 - n // 2:-44100])) > .1       # it plays to the end
    assert config.HOME.exists()


def test_a_browsers_chunk_from_nowhere_is_dropped():
    """The place of a chunk comes from the page: a wild one mustn't become hours of silence in the server's memory."""
    from guitarr.audio_io import StreamSource
    s = StreamSource(48000)
    s.push(0, np.ones(100, np.float32))
    s.push(2 ** 60, np.ones(100, np.float32))
    assert s.n == 100
    s.push(48000, np.array([np.nan, np.inf, .5], np.float32))                    # a second lost: silence, and no NaN goes in
    assert s.n == 48003 and s.overflows == 1
    got = np.concatenate([s.q.get_nowait() for _ in range(s.q.qsize())])
    assert len(got) == 48003 and np.isfinite(got).all()
