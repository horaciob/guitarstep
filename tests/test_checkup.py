"""The monthly checkup: the same tests every month, compared with the time before."""
from datetime import date

from fastapi.testclient import TestClient

from guitarr import checkup, progress, routine
from guitarr.gui.server import app, ref_options

c = TestClient(app)


def test_a_month_keeps_the_best_and_is_compared():
    d = progress._empty()
    jan, feb = date(2026, 1, 9), date(2026, 2, 3)
    assert checkup.record(d, "rhythm", None, jan) is None
    for v in (30, 22, 40):
        r = checkup.record(d, "rhythm", v, jan)
    assert r == dict(part="rhythm", value=40, best=22)                        # less is better
    for v in (20, 25):
        checkup.record(d, "changes", v, jan)
    assert not checkup.view(d, jan)["due"]                                    # the first month is yours to start
    checkup.record(d, "rhythm", 15, feb)
    checkup.record(d, "changes", 24, feb)
    checkup.record(d, "ear", 80, feb)
    v = checkup.view(d, feb)
    by = {p["part"]: p for p in v["parts"]}
    assert (by["rhythm"]["now"], by["rhythm"]["before"], by["rhythm"]["change"]) == (15, 22, "better")
    assert by["changes"]["change"] == "same" and by["ear"]["change"] is None and by["neck"]["now"] is None
    assert v["done"] == 3 and v["due"] and [m["month"] for m in v["months"]] == ["2026-01", "2026-02"]


def test_what_counts():
    whole, cut = dict(events=10, judged=10, score=84.4), dict(events=10, judged=6, score=99)
    assert checkup.result("fingers", whole, {}) == 84 and checkup.result("fingers", cut, {}) is None
    assert checkup.result("rhythm", dict(events=8, judged=8), dict(rhythm=dict(n=8, std=12))) == 12
    assert checkup.result("rhythm", dict(events=8, judged=8), dict(rhythm=dict(n=2, std=1))) is None      # two strums aren't a rhythm
    assert checkup.result("changes", dict(judged=0), dict(changes=0)) is None
    assert checkup.result("neck", dict(judged=9, events=150), dict(found=9)) == 9


def test_every_part_can_be_asked_and_is_recorded():
    kinds = {}
    for part in checkup.PARTS:
        opts, ctx = ref_options(dict(checkup=part))
        assert ctx["checkup"] == part and ctx["first"]
        kinds[part] = ctx["type"]
    assert kinds == dict(rhythm="rhythm", changes="drill", fingers="warmup", neck="neck", ear="dictation")
    assert c.post("/api/live/start", json=dict(checkup="nope")).json()["detail"]["code"] == "bad_part"
    _, ctx = ref_options(dict(checkup="ear"))
    out = progress.on_session(ctx, dict(simulated=False, date="x", summary=dict(events=5, judged=5, score=80), passes=[], issues=[]))
    assert out["checkup"]["value"] == 80
    assert next(p for p in c.get("/api/checkup").json()["parts"] if p["part"] == "ear")["now"] == 80
    assert not [s for s in routine.build()["steps"] if s["kind"] == "checkup"]
    with progress._lock:
        d = progress._read()
        d["checkups"]["2020-01"] = dict(ear=60)
        progress._write(d)
    assert next(s for s in routine.build()["steps"] if s["kind"] == "checkup")["params"]["left"] == 4
