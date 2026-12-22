"""Exercises from your mistakes, and hearing a bar of your take."""
import numpy as np
import pytest
from fastapi.testclient import TestClient

from guitarr import history, library, repair
from guitarr.core import Grid, Note, Reference
from guitarr.gui.server import app
from guitarr.reference import RefOptions, cut, load_reference
from guitarr.session import LiveOptions, LiveSession

c = TestClient(app)
CHART = "chart:02-two-chords-em-am"


def session(errors, bars=None, ref=CHART, **k):
    iss = [dict(t=t, bar=b, beat=1.0, label=n, type="wrong", beat_s=0.5) for t, b, n in errors]
    bars = bars or sorted({b for _, b, _ in errors})
    history.save(dict(dict(kind="live", mode="tempo", speed=0.8, reference=dict(path=ref, name="x", track=None), summary=dict(score=70), issues=iss,
                           bars=[dict(bar=b, notes=4, errors=sum(e[1] == b for e in errors), timing=0) for b in bars]), **k))


def test_spots_join_neighbours_and_forget_what_you_got_right():
    session([(2.0, 2, "Am"), (2.5, 2, "Am"), (8.0, 5, "Em")], date="2026-01-01T10:00:00")
    session([(8.0, 5, "Em"), (20.0, 11, "G")], date="2026-01-02T10:00:00")
    s = repair.spots(CHART)
    assert [(x["bar"], x["times"], x["count"]) for x in s] == [(5, 2, 1), (2, 1, 2), (11, 1, 1)]
    assert (s[1]["from"], s[1]["to"], s[1]["speed"]) == (2.0, 2.5, 0.55)
    session([], bars=[5], date="2026-01-03T10:00:00")                          # right this time
    assert [x["bar"] for x in repair.spots(CHART)] == [2, 11]
    r = library.repaired(CHART, s[1]["id"], dict(passes=[dict(speed=0.8, score=95), dict(speed=0.85, score=40)]))
    assert r == dict(best_speed=0.8, done=False, record=True)
    assert repair.spots(CHART)[0]["speed"] == 0.8                              # goes on from your record
    assert library.repaired(CHART, s[1]["id"], dict(passes=[dict(speed=1.0, score=95)]))["done"]
    assert [x["bar"] for x in repair.spots(CHART)] == [11]


def test_a_passage_on_its_own():
    ref = Reference([Note(k * 0.5, k * 0.5 + 0.5, 60 + k) for k in range(12)], Grid.from_bpm(120, 0, 4, 6), name="x")
    r = cut(ref, 2.0, 2.5)
    assert [n.pitch for n in r.notes] == [63, 64, 65, 66] and [n.start for n in r.notes] == [0, 0.5, 1, 1.5]      # one before, one after
    assert r.grid.bpb == 5 and r.grid.bar_time(2) == pytest.approx(2.5) and r.grid.bar_index(1.5) == 1            # and a beat to rest
    r = cut(ref, 0.0, 0.0)
    assert [n.pitch for n in r.notes] == [60, 61]
    r = cut(ref, 5.5, 5.5)
    assert [n.pitch for n in r.notes] == [70, 71]


def test_the_passage_through_the_api():
    cid = c.get("/api/charts").json()[0]["id"]
    whole = c.post("/api/preview", json=dict(chart=cid)).json()
    starts = sorted({n["s"] for n in whole["notes"]})
    pv = c.post("/api/preview", json=dict(chart=cid, fix={"id": "x", "from": starts[1], "to": starts[1]})).json()
    assert len({n["s"] for n in pv["notes"]}) == 3 and pv["song_bars"] == [1, 1] and pv["notes"][0]["s"] == 0
    assert c.post("/api/preview", json=dict(chart=cid, fix=dict(id="x"))).status_code == 400
    assert c.get("/api/spots", params=dict(ref=f"chart:{cid}")).json() == []
    assert c.get("/api/spots", params=dict(ref="chart:nope")).status_code == 404


@pytest.mark.parametrize("mode", ["tempo", "wait"])
def test_each_bar_of_the_take_can_be_found(demo_dir, mode):
    ref = load_reference(RefOptions(demo_dir / "reference.mid"), log=lambda m: None)
    s = LiveSession(ref, LiveOptions(simulate=demo_dir / "take.wav", fast=True, mode=mode, speed=0.9 if mode == "tempo" else 1.0))
    r = s.run()
    spans = r["spans"]
    assert [x["bar"] for x in spans] == [b["bar"] for b in r["bars"]]
    x = spans[2]                                          # what sounds there is that bar's first note
    first = next(e for e in s.events if ref.grid.bar_index(e.time) == x["bar"])
    from guitarr.dsp import yin
    a = int((x["from"] + (0.12 if mode == "tempo" else 0.2)) * s.sr)
    m, _ = yin(np.asarray(s.rec.data[a:a + 4096]), s.sr)
    assert abs(m - first.pitches[0]) < 0.5
    if mode == "tempo":
        assert np.allclose(np.diff([x["from"] for x in spans]), spans[0]["to"] - spans[0]["from"], atol=0.02)
