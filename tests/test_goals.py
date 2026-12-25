"""A song ready by a date: what each bar has climbed, today's piece and whether you'll make it."""
from datetime import date, timedelta

from fastapi.testclient import TestClient

from guitarr import goals, history, routine
from guitarr.gui.server import app

c = TestClient(app)
D0 = date(2026, 3, 2)
CID = "02-d-a-e"
BARS = list(range(1, 11))


def goal(days, start=D0):
    return dict(ref=f"chart:{CID}", track=None, ref_track=None, name="x", by=(start + timedelta(days=days)).isoformat(), set=start.isoformat(), bars=BARS, bar_s=2.0)


def took(day, a, z, speed, score=95, wrong=(), **k):
    return dict(dict(kind="live", mode="tempo", speed=speed, passes=[dict(speed=speed, score=score)], date=f"{day.isoformat()}T10:00:00", section=dict(start_bar=a, end_bar=z),
                     summary=dict(judged=4, events=4), bars=[dict(bar=b, notes=4, errors=int(b in wrong), timing=0) for b in range(a, z + 1)]), **k)


def test_bars_climb():
    up = goals.climbed(BARS, [took(D0, 1, 4, 0.6), took(D0, 1, 2, 0.8, score=70, wrong=[2]), took(D0, 3, 3, 1.0), took(D0, 9, 9, 0.5, mode="wait")])
    assert [up[b] for b in BARS] == [2, 1, 3, 1, 0, 0, 0, 0, 1, 0]


def test_the_plan_shares_what_is_left():
    p = goals.plan(goal(10), [], D0)
    assert (p["done"], p["total"], p["state"], p["steps"]) == (0, 30, "on_track", [0, 0, 0])
    assert p["need"] == 4                                                     # 30 steps in 8 days: the last 2 are to play it whole
    assert (p["today"]["from"], p["today"]["to"], p["today"]["speed"], p["today"]["done"]) == (1, 2, 60, False)
    p = goals.plan(goal(10), [took(D0, 1, 4, 0.6)], D0)
    assert p["gained"] == 4 and p["today"]["done"] and p["today"]["from"] == 1 and p["need"] == 4
    late = goals.plan(goal(10), [took(D0, 1, 2, 0.6)], D0 + timedelta(days=6))
    assert late["need"] == 14 and late["state"] == "behind" and late["ready_on"] > late["by"]
    assert goals.plan(goal(10), [], D0 + timedelta(days=11))["state"] == "over"


def test_near_the_date_and_when_it_is_ready_you_play_it_whole():
    all_up = [took(D0, 1, 10, 1.0)]
    p = goals.plan(goal(10), all_up, D0 + timedelta(days=1))
    assert p["state"] == "ready" and p["pct"] == 100 and p["today"]["whole"] and not p["today"]["done"]
    p = goals.plan(goal(10), [*all_up, took(D0 + timedelta(days=1), 1, 10, 1.0, section=None)], D0 + timedelta(days=1))
    assert p["today"]["done"]
    p = goals.plan(goal(10), [took(D0, 1, 9, 1.0)], D0 + timedelta(days=9))
    assert p["today"]["whole"] and p["state"] != "ready"


def test_api_and_today():
    by = (date.today() + timedelta(days=20)).isoformat()
    code = lambda **b: c.post("/api/goals", json=dict(dict(chart=CID, by=by), **b)).json()["detail"]["code"]
    assert code(by="soon") == code(by=date.today().isoformat()) == code(by="2099-01-01") == "goal_date"
    assert c.post("/api/goals", json=dict(by=by)).json()["detail"]["code"] == "no_song"
    (g,) = c.post("/api/goals", json=dict(chart=CID, by=by)).json()
    assert g["days"] == 20 and g["bars"] > 0
    ref = dict(path=f"chart:{CID}", name="x", track=None)
    a, z = g["today"]["from"], g["today"]["to"]
    history.save(dict(took(date.today(), a, z, 0.6), reference=ref), dict(start_bar=a, end_bar=z))
    assert c.get("/api/goals").json()[0]["steps"][0] == z - a + 1              # what you played, from your own history
    step = next(s for s in routine.build()["steps"] if s["kind"] == "goal")
    assert step["params"]["name"] == g["name"] and "speed=60" in g["today"]["route"]
    others = [x["id"] for x in c.get("/api/charts").json() if x["id"] != CID][:3]
    for x in others[:2]:
        assert c.post("/api/goals", json=dict(chart=x, by=by)).status_code == 200
    assert code(chart=others[2]) == "goal_max"
    assert len(c.post("/api/goals", json=dict(chart=CID, by=(date.today() + timedelta(days=9)).isoformat())).json()) == 3      # another date, same goal
    assert len(c.delete("/api/goals", params=dict(ref=f"chart:{CID}")).json()) == 2


def test_a_deleted_charts_goal_leaves_its_place():
    by = (date.today() + timedelta(days=20)).isoformat()
    mine = [c.post("/api/charts", json=dict(text=f"title: Mine {k}\nbpm: 80\n\nG | D")).json()["id"] for k in range(4)]
    for x in mine[:3]:
        assert c.post("/api/goals", json=dict(chart=x, by=by)).status_code == 200
    assert c.post("/api/goals", json=dict(chart=mine[3], by=by)).json()["detail"]["code"] == "goal_max"
    c.delete(f"/api/charts/{mine[0]}")
    assert len(c.get("/api/goals").json()) == 2
    assert len(c.post("/api/goals", json=dict(chart=mine[3], by=by)).json()) == 3
