"""Inputs and outputs that come and go: plugged in after the app started, unplugged while you play, or in use by another app
(with a made-up audio system: no device is touched)."""
import sys
import threading
import time
import types

import numpy as np
import pytest
from fastapi.testclient import TestClient

from guitarr import audio_io, catalog, config, guitars, tuner
from guitarr.audio_io import AudioError, MicSource
from guitarr.gui import server
from guitarr.gui.server import app
from guitarr.reference import RefOptions, load_reference
from guitarr.session import LiveOptions, LiveSession

c = TestClient(app)


class Failed(Exception):
    pass


class Stream:
    def __init__(self, sd, kind, device, channels, callback, samplerate, **k):
        if sd.busy:
            raise Failed("device unavailable")
        self.sd, self.name, self.channels, self.cb, self.sr = sd, sd.query_devices(device, kind)["name"], channels, callback, samplerate
        self.latency, self.closed = 0.0, False
        sd.streams.append(self)

    def start(self):
        if self.sd.no_start:
            raise Failed("internal error")

        def feed():
            for _ in range(self.sd.blocks):           # and then nothing more: unplugged
                if self.closed:
                    return
                if self.sd.blocks > 1000:             # as fast as it sounds
                    time.sleep(256 / self.sr)
                self.cb(np.full((256, self.channels), 0.001, np.float32), 256, types.SimpleNamespace(inputBufferAdcTime=0.0, outputBufferDacTime=0.0, currentTime=0.0),
                        types.SimpleNamespace(input_overflow=False))
        if self.sd.blocks:
            threading.Thread(target=feed, daemon=True).start()

    def stop(self):
        pass

    def close(self):
        self.closed = True


class FakeSD(types.ModuleType):
    """Like PortAudio, it lists the devices only when it starts."""
    PortAudioError = Failed

    def __init__(self, *names):
        super().__init__("sounddevice")
        self.plugged, self.streams, self._initialized, self.blocks, self.busy, self.no_start = list(names), [], 0, 0, False, False
        self._initialize()

    def _initialize(self):
        self._initialized, self.listed = 1, list(self.plugged)

    def _terminate(self):
        assert self._initialized and all(s.closed for s in self.streams), "this cuts whoever is listening"
        self._initialized = 0

    def query_devices(self, device=None, kind=None):
        all_ = [dict(name=n.removeprefix("out:"), max_input_channels=0 if n.startswith("out:") else 2, max_output_channels=2 if n.startswith("out:") else 0,
                     default_samplerate=8000.0) for n in self.listed]
        if device is None:
            return all_ if kind is None else next(d for d in all_ if d[f"max_{kind}_channels"])
        if isinstance(device, int):
            return all_[device]
        hits = [d for d in all_ if d["name"] == device and (kind is None or d[f"max_{kind}_channels"])]
        if len(hits) != 1:
            raise ValueError("no such device")
        return hits[0]

    def InputStream(self, **k):
        return Stream(self, "input", **k)

    def OutputStream(self, **k):
        return Stream(self, "output", **k)


@pytest.fixture
def sd(monkeypatch):
    fake = FakeSD("Built-in Microphone", "Scarlett 2i2", "out:Speakers", "out:Scarlett 2i2")
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    monkeypatch.setattr(audio_io, "STALL_S", 0.3)
    return fake


def test_what_is_plugged_in_later_shows_up(sd):
    assert [d["name"] for d in c.get("/api/devices").json()["inputs"]] == ["Built-in Microphone", "Scarlett 2i2"]
    sd.plugged.insert(0, "Pedal USB")
    d = c.get("/api/devices").json()
    assert [(x["index"], x["id"]) for x in d["inputs"]] == [(0, "Pedal USB"), (1, "Built-in Microphone"), (2, "Scarlett 2i2")] and d["suggested"] == "Pedal USB"
    sd.plugged = ["Cable", "Cable"]
    assert [x["id"] for x in c.get("/api/devices").json()["inputs"]] == [0, 1]                 # one name for both: only the number tells


def test_looking_at_the_list_does_not_cut_who_is_listening(sd):
    mic = MicSource("Scarlett 2i2", 1)
    sd.plugged.append("Pedal USB")
    assert "Pedal USB" not in str(audio_io.devices())
    mic.stop()
    assert "Pedal USB" in str(audio_io.devices())


def test_your_input_is_the_same_one_when_others_come_and_go(sd):
    r = c.post("/api/config", json=dict(device="1", channel="1", output_device="3", samplerate=44100)).json()          # by its number, as before
    assert (r["saved"]["device"], r["saved"]["output_device"], r["saved"]["samplerate"]) == ("Scarlett 2i2", "Scarlett 2i2", 44100)
    sd.plugged.insert(0, "Phone Microphone")
    MicSource(config.load()["audio"]["device"]).stop()
    assert sd.streams[-1].name == "Scarlett 2i2"
    assert c.post("/api/config", json=dict(r["saved"], gate_db=-40)).json()["saved"]["samplerate"] == 44100
    assert "samplerate" not in c.post("/api/config", json=dict(r["saved"], device="Phone Microphone")).json()["saved"]     # that rate was the other one's


def test_numbers_saved_before_become_names(sd):
    config.update_audio(device=1, output_device=2)
    guitars.add("Tele", "electric")
    with guitars._lock:
        d = guitars._read()
        d["list"][0]["settings"]["audio"]["device"] = 0
        guitars.store.write("guitars", d)
    server._name_devices()
    a = config.load()["audio"]
    assert (a["device"], a["output_device"]) == ("Scarlett 2i2", "Speakers")
    assert guitars._read()["list"][0]["settings"]["audio"]["device"] == "Built-in Microphone"


def test_each_thing_that_can_go_wrong_has_its_own_text(sd):
    start = lambda **a: (config.update_audio(**a), c.post("/api/live/start", json=dict(chart="01-em-am")))[1].json()["detail"]["code"]
    assert start(device="Not here", channel=1) == "input_missing"
    assert start(device="Scarlett 2i2", channel=5) == "bad_channel"
    sd.busy = True
    assert start(channel=1) == "input_failed"
    sd.busy, sd.no_start = False, True
    with pytest.raises(AudioError) as e:
        tuner.calibrate("Scarlett 2i2", 1, "Speakers")
    assert e.value.code == "input_failed" and all(s.closed for s in sd.streams)
    with pytest.raises(AudioError) as e:
        tuner.calibrate("Scarlett 2i2", 1, "Not here")
    assert e.value.code == "output_missing" and all(s.closed for s in sd.streams)             # the input doesn't stay open


def _wait(cond, s=10):
    t0 = time.time()
    while not (r := cond()) and time.time() - t0 < s:
        time.sleep(0.02)
    return r


def test_unplugged_while_you_play_keeps_what_you_played(sd):
    sd.blocks = 100
    s = LiveSession(load_reference(RefOptions(chart=catalog.get_chart("01-em-am"))), LiveOptions(device="Scarlett 2i2"))
    rep = s.run()
    assert s.error_code == "input_lost" and rep["take"] and s.take.exists() and s.rec.n == 25600
    sd.blocks = 0                                                                             # nothing at all came in
    s = LiveSession(load_reference(RefOptions(chart=catalog.get_chart("01-em-am"))), LiveOptions(device="Scarlett 2i2"))
    with pytest.raises(AudioError):
        s.run()
    assert s.error_code == "input_lost" and s.report is None and all(x.closed for x in sd.streams)


def test_the_page_is_told_when_the_input_goes(sd):
    config.update_audio(device="Scarlett 2i2", channel=1)
    sd.blocks = 40
    for path in ("/ws/tuner", "/ws/signal"):
        with c.websocket_connect(path) as ws:
            while "error" not in (m := ws.receive_json()):
                pass
        assert m["error"]["code"] == "input_lost"
    assert c.post("/api/live/start", json=dict(chart="01-em-am")).status_code == 200
    st = _wait(lambda: (x := c.get("/api/live/state").json())["report"] and x)
    assert st["state"]["error_code"] == "input_lost" and st["report"]["take"]


def test_an_error_of_ours_while_listening_is_logged_and_said(sd, monkeypatch, capsys):
    config.update_audio(device="Scarlett 2i2", channel=1)
    sd.blocks = 40
    monkeypatch.setattr(LiveSession, "build_report", lambda self, saved: 1 / 0)
    assert c.post("/api/live/start", json=dict(chart="01-em-am")).status_code == 200
    assert _wait(lambda: c.get("/api/live/state").json()["state"]["error_code"] == "session_failed")
    assert '"path": "listening"' in capsys.readouterr().out


def test_several_pages_asking_at_once_never_see_it_half_started(sd, monkeypatch):
    start, query = sd._initialize, sd.query_devices

    def slowly():
        time.sleep(0.002)
        start()

    def ask(*a, **k):
        if not sd._initialized:
            raise Failed("not initialized")
        return query(*a, **k)
    monkeypatch.setattr(sd, "_initialize", slowly)
    monkeypatch.setattr(sd, "query_devices", ask)
    bad = []

    def pages():
        for _ in range(25):
            for f in (audio_io.devices, lambda: audio_io.output_rate(None), lambda: audio_io.names(None, None)[0] or 1 / 0):
                try:
                    f()
                except Exception as e:
                    bad.append(repr(e))
    ts = [threading.Thread(target=pages) for _ in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not bad


def test_choosing_a_guitar_while_the_devices_get_their_names(sd):
    """Each one takes the settings and the guitars: in the same order, or both would wait for ever."""
    config.update_audio(device=1)
    guitars.add("Tele", "electric")
    config.update_audio(device=1)
    with guitars._lock:                                   # choosing one: the guitars first, then the settings
        t = threading.Thread(target=server._name_devices, daemon=True)
        t.start()
        time.sleep(.3)
        free = config.editing()._thread.acquire(timeout=3)
        assert free
        config.editing()._thread.release()
    t.join(5)
    assert not t.is_alive()
