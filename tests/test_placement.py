"""Placement: where to start the course when you already play."""
import json
import re

from fastapi.testclient import TestClient

from guitarr import catalog, placement, progress, routine
from guitarr.gui.server import app


def test_first_no_is_where_you_start():
    assert placement.start_from([False]) is None
    assert placement.start_from([True, True, False]) == "n3"
    assert placement.start_from([True] * 3) == "n16"                      # stopped answering: the next level
    assert placement.start_from([True] * len(placement.LEVELS)) == placement.LEVELS[-1]


def test_next_lesson_starts_at_the_level_then_wraps():
    first_n5 = placement.next_lesson(set(), "n5")
    assert first_n5["id"] == "barre"
    assert placement.next_lesson(set(), None)["id"] == "strings"


def test_api_moves_the_suggested_lesson_without_passing_anything():
    c = TestClient(app)
    assert c.get("/api/course").json()["next"]["id"] == "strings"
    r = c.post("/api/placement", json=dict(answers=[True, True, True, True, True, True, False])).json()
    assert r["start_level"] == "n5"
    course = c.get("/api/course").json()
    assert course["next"]["id"] == "barre" and course["start_level"] == "n5"
    assert not any(ls["done"] for lv in course["levels"] for ls in lv["lessons"])
    assert any(s["params"].get("lesson") == "barre" for s in routine.build()["steps"] if s["kind"] == "lesson")
    assert c.get("/api/placement").json()["levels"][0] == dict(id="n1", number=1, title="First sounds")
    assert c.post("/api/placement", json=dict(answers=[])).json()["detail"]["code"] == "bad_answers"
    assert c.post("/api/placement", json=dict(reset=True)).json()["start_level"] is None
    assert c.get("/api/course").json()["next"]["id"] == "strings"


def test_who_started_in_a_level_that_is_now_a_style_keeps_going():
    with progress._lock:
        progress._write({**progress._empty(), "start_level": "n6"})
    course = TestClient(app).get("/api/course").json()
    assert course["start_level"] == "n7" and course["next"]["id"] == "november-rain"


def test_placement_levels_follow_the_course():
    ids = [lv["id"] for lv in catalog.course()["levels"]]
    assert [x for x in ids if x in placement.LEVELS] == placement.LEVELS
    ui = json.loads((catalog.DATA_DIR.parent / "gui/static/locales/en.json").read_text(encoding="utf-8"))["ui"]["placement"]
    assert {k[6:] for k in ui if k.startswith("skill_")} == set(placement.LEVELS)


def _finish(d, *levels):
    for lv in catalog.course()["levels"]:
        if lv["id"] in levels:
            d["lessons"] += [x["id"] for x in lv["lessons"] if not x.get("recap")]


def test_texts_get_more_technical_as_you_advance():
    d = progress._empty()
    assert placement.wording(d) == dict(stage=1, auto=1, choice=None, new=False, ask=True)
    _finish(d, "n1", "n2")
    assert placement.stage(d) == 1
    _finish(d, "n3")
    assert placement.stage(d) == 2 and placement.wording(d)["new"]
    d["lessons"].pop(0)                                                   # one lesson left behind doesn't hold you back
    assert placement.stage(d) == 2
    _finish(d, "n7")
    assert placement.stage(d) == 3
    d["wording"] = 1                                                      # your choice wins, and nothing is announced
    assert placement.wording(d)["stage"] == 1 and not placement.wording(d)["new"]


def test_api_one_answer_sets_the_start_the_words_and_today():
    c = TestClient(app)
    assert c.get("/api/progress").json()["wording"]["ask"]
    r = c.post("/api/placement", json=dict(experience="advanced")).json()
    assert r["start_level"] == "n8" and r["wording"] == dict(stage=3, auto=3, choice=None, new=False, ask=False)
    steps = {s["kind"]: s for s in routine.build()["steps"]}
    chart = next(x for x in catalog.charts() if x["id"] == steps["chart"]["params"]["chart"])
    assert chart["level"] > 5 and steps["drill"]["params"]["chords"] != ["Em", "Am"]
    assert c.put("/api/wording", json=dict(choice=1)).json()["stage"] == 1
    assert c.put("/api/wording", json=dict(choice=None)).json()["stage"] == 3
    assert c.put("/api/wording", json=dict(choice=7)).json()["detail"]["code"] == "bad_wording"
    assert c.post("/api/placement", json=dict(experience="guru")).json()["detail"]["code"] == "bad_experience"
    r = c.post("/api/placement", json=dict(experience="new")).json()
    assert r["start_level"] is None and r["wording"]["stage"] == 1 and not r["wording"]["ask"]


def test_every_stage_variant_has_a_plain_text_and_both_languages():
    root = catalog.DATA_DIR.parent / "gui/static/locales"
    en, es = (json.loads((root / f"{x}.json").read_text(encoding="utf-8"))["ui"] for x in ("en", "es"))
    flat = lambda ui: {f"{s}.{k}": v for s, kv in ui.items() if isinstance(kv, dict) for k, v in kv.items()}
    en, es = flat(en), flat(es)
    variants = [k for k in en if k.endswith(("_s2", "_s3"))]
    assert variants and set(en) == set(es)
    holes = lambda s: set(re.findall(r"{{(\w+)}}", s))
    for k in variants:
        assert k[:-3] in en, k
        assert holes(en[k]) == holes(es[k]), k
