"""Songs you learned and bars you fixed come back in the review calendar."""
from datetime import date, timedelta

from fastapi.testclient import TestClient

from guitarr import comeback, progress, routine
from guitarr.gui.server import app

c = TestClient(app)
REF = "chart:02-d-a-e"
D0 = date(2026, 3, 2)


def rep(score, speed=1.0, mode="tempo"):
    return dict(mode=mode, passes=[dict(speed=speed, score=score)], summary=dict(score=score, judged=8, events=8), reference=dict(name="Two chords"))


def play(d, score, day, speed=1.0, **ctx):
    return comeback.played(d, dict(ref=REF, track=None, **ctx), rep(score, speed), day)


def test_a_song_starts_comes_back_and_falls_back():
    d, k = progress._empty(), comeback.key(REF, None)
    assert play(d, 95, D0, speed=0.8) is None and play(d, 80, D0) is None and not d["reviews"]      # slow, or not clean enough
    assert comeback.played(d, dict(ref=REF), rep(99, mode="wait"), D0) is None and not d["reviews"]
    assert play(d, 95, D0, level=1) is None and not d["reviews"]                                     # an easier version
    assert play(d, 90, D0) == k and d["reviews"][k]["what"]["name"] == "Two chords"
    due = date.fromisoformat(d["reviews"][k]["due"])
    assert due > D0
    assert play(d, 60, D0) is None and d["reviews"][k]["due"] == due.isoformat()                     # before its day a bad take changes nothing
    assert play(d, 90, due) is None and d["reviews"][k]["step"] == 1
    later = date.fromisoformat(d["reviews"][k]["due"])
    assert later - due > due - D0
    play(d, 60, later)
    assert d["reviews"][k]["step"] == 0 and d["reviews"][k]["due"] == (later + timedelta(days=progress.REVIEW_DAYS[0])).isoformat()


def test_bars_are_reviewed_when_you_play_over_them():
    comeback.learned_bars(REF, None, 3, 4, "Two chords", D0)
    k = comeback.key(REF, None, 3, 4)
    d = progress._read()
    due = date.fromisoformat(d["reviews"][k]["due"])
    play(d, 95, due, start_bar=1, end_bar=3)
    assert d["reviews"][k]["step"] == 0
    play(d, 95, due, start_bar=2, end_bar=5)
    assert d["reviews"][k]["step"] == 1


def test_today_and_the_api():
    today = date.today()
    comeback.learned_bars(REF, None, 3, 4, "Two chords", today - timedelta(days=30))
    comeback.learned_bars("song:gone.mid", None, 1, 2, "Gone", today - timedelta(days=30))
    with progress._lock:                                     # chords due before it: yours still goes first
        d = progress._read()
        d["reviews"].update({f"chord:{x}": dict(step=0, due="2020-01-01", last="2020-01-01") for x in ("Em", "Am", "C", "G")})
        progress._write(d)
    steps = [s for s in routine.build(today)["steps"] if s["kind"].startswith("review")]
    assert len(steps) == routine.MAX_REVIEWS and steps[0]["kind"] == "review_bars"
    assert steps[0]["route"].endswith("from=3&to=4&mode=tempo&speed=100") and steps[0]["params"]["start"] == 3
    (r,) = c.get("/api/reviews").json()
    assert r["now"] and r["name"] == "Two chords" and (r["step"], r["steps"]) == (1, len(progress.REVIEW_DAYS))
    assert c.delete("/api/reviews", params=dict(key="chord:Em")).json() and "chord:Em" in progress.get()["reviews"]
    assert c.delete("/api/reviews", params=dict(key=r["key"])).json() == []


def test_a_practice_session_says_you_learned_it():
    r = dict(rep(95), simulated=False, date="2026-03-02T10:00:00", issues=[], bars=[])
    ctx = dict(type="practice", ref=REF, track=None)
    assert progress.on_session(ctx, r)["learned"] is True
    assert "learned" not in progress.on_session(ctx, r)
