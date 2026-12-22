"""The Theory page: its paths, and what the playgrounds show about intervals, chords and CAGED."""
import random

import pytest
from fastapi.testclient import TestClient

from guitarr import catalog, quiz
from guitarr import theory as th
from guitarr.gui.server import app


def test_paths_only_use_lessons_of_the_course_in_teaching_order():
    order = [x["id"] for x in catalog.lessons()]
    for ids in catalog.THEORY_PATHS.values():
        assert set(ids) <= set(order) and len(ids) == len(set(ids))
    for path in ("intervals", "caged"):
        ids = catalog.THEORY_PATHS[path]
        assert ids == sorted(ids, key=order.index)
    assert catalog.playground_of("four-triads") == "chords" and catalog.playground_of("strings") is None


def test_intervals_are_spelled_and_flip():
    got = {x["interval"]: x for x in th.intervals_from("C")}
    assert got["m3"]["note"] == "Eb" and got["M3"]["semitones"] == 4 and len(got) == 12
    assert got["M3"]["flip"] == "m6" and got["P4"]["flip"] == "P5" and got["A4"]["flip"] == "A4"


def test_a_chord_is_named_from_its_ingredients():
    c = th.build_chord("C", ["P1", "M3", "P5"])
    assert c["symbol"] == "C" and [s["semitones"] for s in c["steps"]] == [4, 3]
    assert th.build_chord("A", ["P1", "m3", "P5", "m7"])["symbol"] == "Am7"
    assert th.build_chord("C", ["P1", "M3", "P5", "M6"])["others"] == ["Am7/C"]
    assert th.build_chord("B", ["P1", "m3", "d5", "d7"])["symbol"] == "Bdim7"
    assert th.build_chord("C", ["P1", "M2", "d5"])["symbol"] is None
    for bad in (["P1"], ["M3", "P5"], ["P1", "P1"], ["P1", "X"]):
        with pytest.raises(th.TheoryError):
            th.build_chord("C", bad)


@pytest.mark.parametrize("quality", ["maj", "min"])
@pytest.mark.parametrize("root", th.PLAIN)
def test_every_caged_grip_is_the_chord_it_says(root, quality):
    symbol = th.chord_symbol(root, quality)
    pcs = {t["pc"] for t in th.chord(symbol)["tones"]}
    shapes = th.caged_map(root, quality)
    assert len(shapes) >= 4 and [s["lo"] for s in shapes] == sorted(s["lo"] for s in shapes)
    for s in shapes:
        assert {t["pitch"] % 12 for t in s["tones"]} == pcs
        assert {(t["string"], t["fret"]) for t in s["tones"]} <= {(t["string"], t["fret"]) for t in s["scale"]}
        if s["grip"]:
            assert {p % 12 for p in th.shape_pitches(s["grip"])} == pcs
            assert all(s["lo"] <= f <= s["hi"] for f in s["grip"] if f >= 0)


def test_interval_pick_accepts_the_exact_note_only():
    ex = dict(pick="interval", strings=[6, 5, 4, 3], intervals=["m3", "M3", "P4", "P5"], frets=[0, 14])
    for seed in range(60):
        it = quiz.pick_item(random.Random(seed), ex)
        s, f = it["root"]
        rise = it["want"][0] - th.fret_pitch(s, f)
        assert rise in (3, 4, 5, 7) and it["frets"][0] >= 0
        assert any(place[0] == s - 1 for place in it["expected"])            # it can be found on the next string
        assert quiz._check_pick(it, it["expected"][:1]) and not quiz._check_pick(it, [it["root"]])


def test_api():
    c = TestClient(app)
    assert set(c.get("/api/theory/paths").json()) == {"intervals", "chords", "caged"}
    r = c.get("/api/theory/build?root=C&intervals=P1,M3,P5").json()
    assert r["symbol"] == "C" and r["shapes"][0] == catalog.get_chord("C")["frets"]
    assert c.get("/api/theory/build?root=C&intervals=P1,nope").json()["detail"]["code"] == "theory"
    assert c.get("/api/theory/intervals?root=H").json()["detail"]["code"] == "theory"
    assert [x["shape"] for x in c.get("/api/theory/caged?root=G").json()] == list("GEDCA")
    assert c.get("/api/theory/caged?root=G&quality=dim").status_code == 400
    lessons = {ls["id"]: ls for lv in c.get("/api/course").json()["levels"] for ls in lv["lessons"]}
    assert lessons["caged-idea"]["playground"] == "caged" and lessons["strings"]["playground"] is None
