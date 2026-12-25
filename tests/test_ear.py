"""Your guitars, and the chord judge fitted to your strums."""
from datetime import datetime

import numpy as np
import pytest
from fastapi.testclient import TestClient

from guitarr import catalog, config, ear, guitars, history, judgecheck, repair
from guitarr.errors import CodedError
from guitarr.gui import server
from guitarr.gui.server import app
from tests.test_learning import SR, synth_strums

c = TestClient(app)


def strum(played):
    chart = catalog.chart_from_chord(played)
    return synth_strums(dict(chart, bpm=60, bars=chart["bars"][:1], capo=0))


def test_each_guitar_keeps_its_settings():
    config.update_audio(gate_db=-41.0, sensitivity=0.7, latency_ms=12.0)
    config.save_instrument(tuning="drop_d", left_handed=True)
    a = c.post("/api/guitars", json=dict(name="Red", kind="electric")).json()
    red = a["active"]
    assert config.load()["audio"]["gate_db"] == -41 and config.instrument()["tuning"] == "drop_d"      # the first one is what you had
    b = c.post("/api/guitars", json=dict(name="Nylon", kind="classical")).json()
    au = config.load()["audio"]
    assert (au["gate_db"], au["sensitivity"], au["latency_ms"]) == (-48, 1.3, 12) and config.instrument()["tuning"] == "standard"
    assert config.instrument()["left_handed"]
    config.update_audio(gate_db=-52.0)                                         # changed in Settings while it's in use
    c.post(f"/api/guitars/{red}/use")
    assert config.load()["audio"]["gate_db"] == -41 and config.instrument()["tuning"] == "drop_d"
    c.post(f"/api/guitars/{b['active']}/use")
    assert config.load()["audio"]["gate_db"] == -52
    assert c.post("/api/guitars", json=dict(name="red", kind="electric")).json()["detail"]["code"] == "duplicate_name"
    assert c.post("/api/guitars", json=dict(name="x", kind="drum")).json()["detail"]["code"] == "bad_kind"
    r = c.delete(f"/api/guitars/{b['active']}").json()
    assert r["active"] == red and len(r["guitars"]) == 1 and config.load()["audio"]["gate_db"] == -41
    assert c.put(f"/api/guitars/{red}", json=dict(name="Blue")).json()["guitars"][0]["name"] == "Blue"


def test_the_threshold_fits_the_strums():
    with pytest.raises(CodedError):
        ear.fit()
    for a, p in [("G", "G"), ("Am", "Am"), ("E", "E"), ("D", "D"), ("C", "C"), ("F#m", "F#m"), ("G", "A"), ("Am", "A"), ("E", "Em"), ("D", "Dm")]:
        ear.keep(a, p, strum(p), SR)
    v = ear.view()
    assert (v["right"], v["wrong"], v["other"]) == (6, 4, 0) and len(v["script"]) == v["total"] - 8          # F#m isn't in the script
    assert ("F#m", "F#m") in [(a, p) for a, p, _ in ear.clips()]
    assert judgecheck.run(ear.folder(), log=lambda m: None)["files"] >= 9                    # the same layout as judge-check
    guitars.set_chord_thr(1.2)                                                               # an ear far too strict
    m = ear.measure()
    assert m["now"]["false_mistakes"] >= 3 and m["best"]["false_mistakes"] == 0
    r = ear.fit()
    assert r["after"]["thr"] == guitars.chord_thr() < 0.89 and r["after"]["caught"] >= 2
    c.post("/api/guitars", json=dict(name="Red", kind="electric"))
    assert guitars.chord_thr() == r["after"]["thr"] and ear.view()["count"] == 10             # they were this guitar's
    c.post("/api/guitars", json=dict(name="Other", kind="acoustic"))
    assert guitars.chord_thr() == guitars.CHORD_THR and ear.view()["count"] == 0
    assert c.post("/api/ear/reset", json=dict(strums=True)).json()["count"] == 0


def test_a_strum_on_purpose_ends_by_itself(tmp_path):
    import soundfile as sf
    from guitarr.reference import RefOptions, load_reference
    from guitarr.session import LiveOptions, LiveSession
    y = np.concatenate([strum("A"), strum("Am")])
    sf.write(tmp_path / "x.wav", y, SR)
    s = LiveSession(load_reference(RefOptions(chart=catalog.chart_from_chord("Am"))), LiveOptions(simulate=tmp_path / "x.wav", fast=True, legato=False, one=True))
    s.run()
    assert s.judged_at is not None and s.events[0].status != "ok"
    assert server._teach(s, dict(asked="Am", played="A")) == dict(kept=True, heard="wrong")
    assert [(a, p) for a, p, _ in ear.clips()] == [("Am", "A")]


def test_i_played_it_right(tmp_path, monkeypatch):
    import soundfile as sf
    from guitarr.reference import RefOptions, load_reference
    from guitarr.session import LiveOptions, LiveSession
    chart = dict(catalog.chart_from_chord("G"), id="02-d-a-e")
    chart["bars"] = chart["bars"][:1]
    sf.write(tmp_path / "x.wav", np.concatenate([strum("A"), strum("G")]), SR)
    s = LiveSession(load_reference(RefOptions(chart=chart)), LiveOptions(simulate=tmp_path / "x.wav", fast=True, legato=False))
    rep = s.run()
    rep.update(simulated=False, date=datetime.now().isoformat())
    assert rep["issues"][0]["type"] == "fixed" and rep["issues"][0]["at"] > 0 and rep["bars"][0]["errors"] == 1
    ref = rep["reference"]["path"]
    for k, v in dict(session=s, final=rep, saved=history.save(rep)).items():
        monkeypatch.setattr(server.S.current(), k, v)
    assert len(repair.spots(ref)) == 1
    v = c.post("/api/live/dispute", json=dict(issue=0)).json()
    assert v["right"] == 1 and ear.clips()[0][:2] == ("G", "G")
    assert c.post("/api/live/dispute", json=dict(issue=0)).json()["right"] == 1                # once
    saved = history.load_sessions(history.song_id(ref))[0]
    assert saved["issues"][0]["disputed"] and saved["bars"][0]["errors"] == 0 and repair.spots(ref) == []
    assert c.post("/api/live/dispute", json=dict(issue=7)).status_code == 404


def _session(monkeypatch, seconds, **kw):
    from guitarr.audio_io import StreamSource
    from guitarr.reference import RefOptions, load_reference
    from guitarr.session import LiveOptions, LiveSession
    src = StreamSource(8000)
    ramp = np.arange(int(seconds * 8000)) / 8000 / 100                  # says when it is
    src.push(0, ramp.astype(np.float32))
    s = LiveSession(load_reference(RefOptions(chart=catalog.chart_from_chord("G"))), LiveOptions(mode="wait", **kw), src=src)
    return s, src


def test_a_sessions_sound_is_read_from_its_take_once_saved(monkeypatch):
    s, src = _session(monkeypatch, 5)
    src.end()
    s.run()
    assert s.take.exists() and s.rec.data.base is None and len(s.rec.data) == 0      # not in memory any more
    x = ear.around(s, 3.0)
    assert len(x) == int(8000 * (ear.BEFORE + ear.AFTER)) and abs(x[0] * 100 - (3 - ear.BEFORE)) < 0.02
    assert len(ear.around(s, 500.0)) == 0 and len(ear.around(s, 0.0)) == int(8000 * ear.AFTER)
    s.take.unlink()
    assert len(ear.around(s, 3.0)) == 0
    unsaved, src = _session(monkeypatch, 5, save_dir=None)
    src.end()
    unsaved.run()
    assert abs(ear.around(unsaved, 3.0)[0] * 100 - (3 - ear.BEFORE)) < 0.02


def test_a_session_left_alone_ends_by_itself(monkeypatch):
    from guitarr import session
    monkeypatch.setattr(session, "IDLE_S", 3)
    s, _ = _session(monkeypatch, 10)                                    # the input never ends
    rep = s.run()
    assert rep["summary"]["judged"] == 0 and s.take.exists()


def test_who_left_is_forgotten_unless_something_is_running():
    per = server._PerUser()
    tok = server._user.set("ana")
    try:
        ana = per.current()
        server._user.set("bob")
        bob = per.current()
        bob.tuner = object()
        for st in (ana, bob):
            st.used -= server.STATE_IDLE_S + 1
        server._user.set("cam")
        per.current()
        assert set(per._states) == {"bob", "cam"}
    finally:
        server._user.reset(tok)
