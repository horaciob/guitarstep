"""Today's practice: a routine built from your own data, sized to your daily goal.

Steps, in order: tune up, the daily warm-up, reviews that are due (spaced repetition), the next
lesson, your weakest bars, a chord chart and a chord-change minute. Each step knows how to tell that you
did it today (from progress, history and the practice plan), except tuning, which you tick.
Titles are built in the UI from `kind` + `params`, so they can be translated.
"""
from __future__ import annotations

from datetime import date, datetime
from urllib.parse import quote

from . import warmup
from . import catalog, checkup, comeback, goals, history, placement, plan, progress

TUNE_MIN = 2
REVIEW_MIN = 3
BARS_MIN = 5
CHART_MIN = 8
DRILL_MIN = 2
WARMUP_MIN = 3
CHECKUP_MIN = 6
MAX_REVIEWS = 3
# by stage (placement.stage): the warm-up drills someone who already plays starts with, and a change worth a minute
WARMUP_LEVEL = {1: 1, 2: 2, 3: 4}
DRILL_PAIR = {1: ["Em", "Am"], 2: ["G", "C"], 3: ["F", "Bm"]}


def _seed_reviews(d: dict, today: date) -> bool:
    """Things passed before spaced review existed get a review schedule (once)."""
    changed = False
    for cid, rec in d["chords"].items():
        key = f"chord:{cid}"
        if key not in d["reviews"] and rec:
            first = min(rec.values())
            d["reviews"][key] = dict(step=0, due=first, last=first)
            changed = True
    for lesson in catalog.lessons():
        for ex in lesson["exercises"]:
            key = f"{lesson['id']}/{ex['id']}"
            score = d["exercises"].get(key)
            if score is not None and score >= ex.get("min", 80) and f"exercise:{key}" not in d["reviews"]:
                d["reviews"][f"exercise:{key}"] = dict(step=0, due=today.isoformat(), last=None)
                changed = True
    return changed


def _played_today(sid: str, today: str) -> bool:
    return any((s.get("date") or "").startswith(today) for s in history.load_sessions(sid)[-20:])


def _events_today(d: dict, today: str) -> list[dict]:
    return [e for e in d["events"] if (e.get("at") or "").startswith(today)]


def build(today: date | None = None) -> dict:
    today = today or date.today()
    t = today.isoformat()
    with progress._lock:
        d = progress._read()
        if _seed_reviews(d, today):
            progress._write(d)
    checked = set(d["checked"].get(t, []))
    events = _events_today(d, t)
    lessons = catalog.all_lessons()                    # the styles' too: you may be in one
    steps: list[dict] = []

    def add(sid, kind, minutes, route, done, category, **params):
        steps.append(dict(id=sid, kind=kind, minutes=minutes, route=route, done=bool(done),
                          category=category, params=params))

    add("tune", "tune", TUNE_MIN, "#/tuner", "tune" in checked, "technique")
    # the daily warm-up: one short drill of your level, graded by the listener
    w = warmup.today_plan(today, max(progress.level(d["xp"])["level"], WARMUP_LEVEL[placement.stage(d)]))
    add("warmup", "warmup", WARMUP_MIN, "#/tools?tab=warmup", any(v.get("day") == t for v in d.get("warmup", {}).values()),
        "technique", drill=w["drill"], key=w["key"])

    for g in goals.view(today):                         # songs with a date: today's share of them
        x = g["today"]
        if g["state"] != "over":
            add(f"goal:{g['ref']}:{g['track'] or ''}", "goal_whole" if x["whole"] else "goal", x["minutes"], x["route"], x["done"], "repertoire",
                name=g["name"], days=g["days"], start=x.get("from"), end=x.get("to"), speed=x["speed"])

    # sections you pinned yourself: they stay on the plan until you clear them
    for q in d.get("queue", []):
        kind, ref = q["ref"].split(":", 1)
        a = z = None
        if kind == "chart":
            try:
                sec = next((s for s in catalog.chart_sections(catalog.get_chart(ref)) if s["key"] == q["section"]), None)
            except catalog.CatalogError:
                continue
            if sec:
                a, z = sec["from"], sec["to"]
            route = f"#/practice?chart={quote(ref, safe='')}" + (f"&from={a}&to={z}" if a else "")
            played = _played_today(history.song_id(f"chart:{ref}"), t)
        else:
            route = f"#/song/{quote(ref, safe='')}"
            # a song keeps one history per track you practiced
            played = any(_played_today(s["id"], t) for s in history.songs() if (s.get("path") or "").rsplit("/", 1)[-1] == ref)
        add(f"queue:{q['ref']}:{q['section']}", "queued", BARS_MIN, route, played, "repertoire",
            ref=q["ref"], section=q["section"], source=kind, name=ref)

    # due reviews, plus the ones you already did today (so they stay on the list, ticked)
    due = [k for k, _ in progress.due_reviews(d, today)]
    did = [k for k, r in d["reviews"].items() if r.get("last") == t and k not in due]
    gone = {k for k in did + due if (d["reviews"][k].get("what") or {}).get("ref") and not comeback.exists(d["reviews"][k]["what"]["ref"])}
    due = [k for k in due if k not in gone]
    mine = next((k for k in due if d["reviews"][k].get("what")), None)
    due.sort(key=lambda k: k != mine)                  # one of your songs first
    for key in ([k for k in did if k not in gone] + due)[:MAX_REVIEWS]:
        r = d["reviews"][key]
        if r.get("what"):                              # a song you learned, or bars you fixed or memorized
            w = r["what"]
            add(f"review:{key}", "review_bars" if w.get("from") else "review_song", REVIEW_MIN,
                comeback.route(w["ref"], w.get("track"), w.get("from"), w.get("to")), r.get("last") == t, "repertoire",
                name=w["name"], start=w.get("from"), end=w.get("to"))
            continue
        kind, ref = key.split(":", 1)
        done = r.get("last") == t
        if kind == "chord":
            add(key, "review_chord", REVIEW_MIN, f"#/chords?chord={quote(ref, safe='')}", done, "technique", chord=ref)
        elif "/" in ref:
            lid, eid = ref.split("/", 1)
            if any(x["id"] == lid for x in lessons):
                ls = next(x for x in lessons if x["id"] == lid)
                ex = next((e for e in ls["exercises"] if e["id"] == eid), {})
                add(key, "review_exercise", REVIEW_MIN, f"#/lesson/{lid}?ex={eid}", done, "technique", lesson=lid, exercise=eid,
                    title=ex.get("title", eid))

    facts = progress.weak_facts(d, today)                 # weak spots: the fact you missed most, back where it came from
    if facts:
        f = facts[0]
        add(f"weak:{f['key']}", "weak", REVIEW_MIN, progress.fact_route(f), False, "technique", label=f["label"], more=len(facts) - 1)

    nxt = placement.next_lesson(set(d["lessons"]), d.get("start_level"))
    done_lesson = next((e["params"]["lesson"] for e in events if e["code"] in ("exercise_passed", "lesson_completed")), None)
    if nxt or done_lesson:
        lid = done_lesson or nxt["id"]
        ls = next(x for x in lessons if x["id"] == lid)
        add(f"lesson:{lid}", "lesson", ls.get("minutes", 10), f"#/lesson/{lid}", bool(done_lesson), "technique",
            lesson=lid, title=ls["title"])

    for song in history.songs()[:5]:                       # weakest bars of a recent song
        sessions = history.load_sessions(song["id"])
        bars = history.problem_bars(sessions)
        path = song.get("path") or ""
        if not bars or not path:
            continue
        a, z = min(b["bar"] for b in bars[:2]), max(b["bar"] for b in bars[:2])
        if path.startswith("chart:"):
            route = f"#/practice?chart={quote(path[6:], safe='')}&from={a}&to={z}"
        else:
            name = path.rsplit("/", 1)[-1]
            route = f"#/practice?song={quote(name, safe='')}&from={a}&to={z}"
        add(f"bars:{song['id']}", "bars", BARS_MIN, route, _played_today(song["id"], t), "repertoire",
            name=song["name"], start=a, end=z)
        break

    charts = [c for c in catalog.charts() if not c.get("error") and not c.get("mine")]
    if charts:
        lesson_level = next((lvl["number"] for lvl in catalog.course()["levels"]
                             for x in lvl["lessons"] if nxt and x["id"] == nxt["id"]), 99)
        fit = [c for c in charts if (c.get("level") or 1) <= lesson_level] or charts[:1]
        played = {c["id"]: history.load_sessions(history.song_id(f"chart:{c['id']}")) for c in fit}
        today_chart = next((c for c in fit if _played_today(history.song_id(f"chart:{c['id']}"), t)), None)
        last = lambda c: (played[c["id"]][-1].get("date") or "") if played[c["id"]] else ""
        start = next((lvl["number"] for lvl in catalog.course()["levels"] if lvl["id"] == d.get("start_level")), 1)

        def order(c):              # charts below where you started come last, the closest ones first
            lv = c.get("level") or 1
            return (last(c), 1, -lv) if lv < start else (last(c), 0, lv)

        pick = today_chart or min(fit, key=order)
        add(f"chart:{pick['id']}", "chart", CHART_MIN, f"#/practice?chart={pick['id']}", today_chart is not None,
            "repertoire", chart=pick["id"], title=pick["title"])

    lesson_chords = (nxt or {}).get("chords") or []
    if len(lesson_chords) >= 2:
        pair = lesson_chords[:2]
    elif d["drills"]:
        pair = min(d["drills"].items(), key=lambda kv: kv[1])[0].split("-")
    else:
        pair = DRILL_PAIR[placement.stage(d)]
    pk = "-".join(pair)
    add(f"drill:{pk}", "drill", DRILL_MIN, f"#/tools?tab=drill&pair={quote(pk, safe='')}", d["drill_days"].get(pk) == t,
        "technique", chords=pair)

    c = checkup.view(d, today)
    if c["due"]:
        add("checkup", "checkup", CHECKUP_MIN, "#/checkup", False, "technique", left=len(c["parts"]) - c["done"])

    budget = d.get("budget")
    if budget:
        steps = fit_budget(steps, budget)
    goal = plan.get()["today"]["goal"]
    total = sum(s["minutes"] for s in steps)
    return dict(date=t, goal=goal, minutes=total, done=sum(s["done"] for s in steps), steps=steps, budget=budget,
                budgets=list(progress.BUDGETS), generated=datetime.now().isoformat(timespec="seconds"))


# what grows when there's time left over, and how much of the extra each one takes
GROW = {"goal": 0.4, "lesson": 0.4, "chart": 0.35, "bars": 0.15, "drill": 0.1}
SHRINKABLE = {"goal", "goal_whole", "lesson", "chart", "bars"}


def fit_budget(steps: list[dict], budget: int) -> list[dict]:
    """Fits the plan in `budget` minutes. Steps keep their order of priority (tune up, reviews, the lesson,
    weak bars, a chart, the chord-change minute): what doesn't fit is left out (or shortened, if at least 3
    minutes are left), and time left over goes to the lesson, the chart, the bars and the drill."""
    out, used = [], 0
    for s in steps:
        left = budget - used
        if s["minutes"] <= left:
            out.append(dict(s))
            used += s["minutes"]
        elif s["kind"] in SHRINKABLE and left >= 3:
            out.append(dict(s, minutes=left))
            used += left
    extra = budget - used
    growers = [s for s in out if s["kind"] in GROW]
    if extra > 0 and growers:
        weight = sum(GROW[s["kind"]] for s in growers)
        for s in growers:
            s["minutes"] += int(extra * GROW[s["kind"]] / weight)
        rest = budget - sum(s["minutes"] for s in out)
        growers[0]["minutes"] += rest                  # rounding leftovers go to the first one
    return out
