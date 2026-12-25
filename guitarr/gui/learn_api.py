"""Learning: chords, charts, the course and progress, the daily warm-up, drawn exercises and quizzes, ear
training, stats over time and the theory tools."""
from __future__ import annotations

import json
import uuid
from pathlib import Path

from fastapi import File, UploadFile

from .. import catalog, config, history, jobs, plan, progress, trash
from ..reference import AUDIO_EXT

from fastapi import APIRouter

from .common import _catalog, _float, _int, fail, service, song_path

router = APIRouter()


# ---------------------------------------------------------------- chords, charts, course, progress
@router.get("/api/chords")
def api_chords():
    return dict(groups=catalog.chord_groups(), chords=catalog.chords(), mastered=progress.get()["chords"])


@router.get("/api/charts")
def api_charts():
    """Every chart, with its readiness: the average of its sections' states (0–100)."""
    saved = progress.get()["sections"]
    rows = catalog.charts()
    for r in rows:
        if r.get("error"):
            continue
        st = saved.get(r["id"], {})
        try:
            keys = [s["key"] for s in catalog.chart_sections(catalog.get_chart(r["id"]))]
        except catalog.CatalogError:
            keys = []
        r["readiness"] = progress.section_mastery([st.get(k, {}).get("state", "not_started") for k in keys]) if keys else None
    return rows


@router.get("/api/charts/{cid}")
def api_chart(cid: str):
    try:
        text, mine = catalog.chart_text(cid)
        return dict(id=cid, text=text, mine=mine, chart=catalog.parse_chart(text, cid))
    except catalog.CatalogError as e:
        fail(404, e.code, str(e), e.params)


@router.post("/api/charts/import-text")
def chart_import_text(body: dict):
    """A chord sheet (chords over lyrics, or ChordPro) → chart text for the editor."""
    from .. import chordsheet
    text = str(body.get("text") or "")
    if len(text) > 100_000:
        fail(400, "too_long", "That's too long for a chord sheet")
    try:
        return chordsheet.convert(text)
    except ValueError as e:                       # like /validate: not a failed request, just nothing to convert
        return dict(error=dict(code="no_chords", message=str(e)))


@router.post("/api/charts/from-audio")
def chart_from_audio(file: UploadFile = File(...)):
    """A first-draft chart from a recording you upload (chords per bar, the tempo); nothing is kept."""
    from ..reference import AUDIO_EXT
    from .server import _save_upload
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in AUDIO_EXT:
        fail(400, "bad_format", "Upload an audio file (wav, mp3, flac, ogg, m4a)")
    tmp = _save_upload(file, config.HOME / f".{uuid.uuid4().hex}{suffix}")
    args = dict(file=tmp.name, title=Path(file.filename).stem, once=True)
    if service():
        try:
            job = jobs.enqueue("chords", args)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        raise jobs.JobPending(job)
    return _chords(args)


@jobs.handler("chords")
def _chords(args: dict) -> dict:
    """{file (in the user's folder), title, once (deleted after)} → the draft."""
    from .. import chordrec
    p = config.HOME / args["file"]
    try:
        return chordrec.from_audio(p, args["title"])
    except ValueError as e:
        fail(400, getattr(e, "code", "no_beat"), str(e))
    finally:
        if args.get("once"):
            p.unlink(missing_ok=True)


@router.post("/api/songs/{name}/chart")
def song_chart(name: str):
    """A first-draft chart from one of your uploaded recordings."""
    from .server import _kept_in_browser
    p = song_path(name)
    if p.suffix.lower() not in AUDIO_EXT:
        fail(400, "not_audio", f"'{name}' is not a recording")
    args = dict(file=str(p), title=Path(name).stem)
    if service() and not _kept_in_browser(name):
        raise jobs.JobPending(jobs.enqueue("chords", args))
    return _chords(args)


@router.post("/api/charts/validate")
def api_chart_validate(body: dict):
    try:
        c = catalog.parse_chart(str(body.get("text") or ""), "preview")
        return dict(ok=not c["missing"], chart=c, unknown=c["missing"],
                    error=(f"Unknown chords: {', '.join(c['missing'])}" if c["missing"] else None))
    except catalog.CatalogError as e:
        return dict(ok=False, error=str(e), detail=e.detail())


@router.post("/api/charts/transpose")
def api_chart_transpose(body: dict):
    """The chart's text with every chord `semitones` higher (negative: lower)."""
    from .. import transpose
    n = _int(body.get("semitones")) or 0
    if not -11 <= n <= 11:
        fail(400, "bad_semitones", "Move it between 1 and 11 semitones")
    return dict(text=_catalog(transpose.text, str(body.get("text") or ""), n))


@router.post("/api/charts/capo")
def api_chart_capo(body: dict):
    """Where a capo leaves easier chords for the same song, with the chart written for each one."""
    from .. import transpose
    return _catalog(transpose.capos, str(body.get("text") or ""))


@router.post("/api/charts")
def api_chart_save(body: dict):
    cid = str(body.get("id") or "") or None
    if cid and cid not in catalog.user_charts():          # a file you put there keeps its name ("My Song.txt")
        cid = catalog.slug(cid)
    return _catalog(catalog.save_chart, str(body.get("text") or ""), cid)


@router.delete("/api/charts/{cid}")
def api_chart_delete(cid: str):
    text, tid = catalog.user_charts().get(cid), None
    if text is not None:                    # to the trash first, whatever is written in it
        try:
            title = catalog.parse_chart(text, cid)["title"]
        except catalog.CatalogError:
            title = cid
        tid = trash.put("chart", title, name=cid, text=text)
    try:
        catalog.delete_chart(cid)
    except catalog.CatalogError as e:
        if tid:                             # another request deleted it meanwhile: once in the trash is enough
            trash.remove(tid)
        fail(400, e.code, str(e), e.params)
    progress.queue_remove(f"chart:{cid}")
    return dict(ok=True, trash=tid)


def _figure(f: dict) -> dict:
    """A lesson figure. Fretboards get their marks from the theory engine: every scale or chord tone in the
    fret window, labeled with its degree or its (spelled) note name."""
    from .. import theory as th

    if f.get("type") == "staff":                       # notes on the staff: the open strings, or frets on one string
        pos = [(st, 0) for st in (6, 5, 4, 3, 2, 1)] if f.get("notes") == "open" else [(f["string"], fr) for fr in f["frets"]]
        return dict(type="staff", notes=[th.staff_note(th.fret_pitch(st, fr), bool(f.get("flats"))) for st, fr in pos])
    if f.get("type") != "fretboard":
        return f
    lo, hi = f.get("frets", [0, 12])
    tones = th.chord(f["chord"])["tones"] if f.get("chord") else th.scale(f["key"], f["scale"])
    by_pc = {t["pc"]: t for t in tones}
    strings = tuple(f.get("strings", (6, 5, 4, 3, 2, 1)))
    if f.get("path"):                                  # just one playable run (e.g. one octave in one position)
        pos = th.scale_path(f["key"], f["scale"], lo, hi, string=f.get("string"))
    else:
        pos = th.positions(set(by_pc), lo, hi, strings)
    label = "note" if f.get("labels") == "notes" else "degree"
    marks = [dict(string=s, fret=fr, text=by_pc[p % 12][label], kind="root" if by_pc[p % 12]["degree"] == "1" else "tone")
             for s, fr, p in pos]
    return dict(type="fretboard", lo=lo, hi=hi, marks=marks)


def _exercise_extras(e: dict) -> dict:
    """What the UI needs to draw an exercise: tab steps (licks, bends, runs) or chord shapes."""
    out = {}
    steps = catalog.exercise_steps(e)
    if steps is not None:
        out["steps"] = steps
    shapes = catalog.exercise_shapes(e)
    if shapes is not None:
        out["shapes"] = shapes
    return out


# ---------------------------------------------------------------- the daily warm-up
@router.get("/api/warmup")
def api_warmup(drill: str | None = None, key: str | None = None, position: int | None = None, surprise: bool = False):
    """Today's drill (or the one asked for): its notes, its tempo goal and where it sits on the neck."""
    from .. import theory as th
    from .. import warmup

    lvl = progress.get()["level"]["level"]
    plan = warmup.surprise(level=lvl) if surprise else warmup.today_plan(level=lvl)
    pick = dict(drill=drill or plan["drill"], key=key or plan["key"], position=plan["position"] if position is None else position)
    if pick["drill"] not in warmup.DRILLS:
        fail(400, "bad_drill", "Unknown drill")
    try:
        th.pc(pick["key"])
    except th.TheoryError:
        fail(400, "bad_key", "Unknown key")
    saved = progress.get()["warmup"]
    info = warmup.DRILLS[pick["drill"]]
    return dict(today=warmup.today_plan(level=lvl), **pick, steps=warmup.steps(**pick), goal=warmup.goal(saved, pick["drill"]),
                per_beat=info["per_beat"], positions=info["positions"], uses_key=info["uses_key"],
                label=warmup.position_label(pick["drill"], pick["position"]), raise_by=warmup.RAISE, need=warmup.PASS,
                drills=[dict(id=k, goal=warmup.goal(saved, k), best=saved.get(k, {}).get("best"), positions=v["positions"],
                             labels=[warmup.position_label(k, i) for i in range(v["positions"])]) for k, v in warmup.DRILLS.items()])


# ---------------------------------------------------------------- drawn exercises and quizzes
@router.post("/api/exercise/draw")
def exercise_draw(body: dict):
    from .. import quiz

    try:
        ex = catalog.get_exercise(body.get("lesson"), body.get("exercise"))
        return quiz.draw(body["lesson"], ex, ex.get("min", 80))
    except catalog.CatalogError as e:
        fail(404, e.code, str(e), e.params)
    except quiz.QuizError as e:
        fail(400, "quiz", str(e))


@router.post("/api/exercise/check")
def exercise_check(body: dict):
    from .. import quiz

    try:
        r = quiz.check(str(body.get("token", "")), _int(body.get("index", -1)), body.get("answer"))
    except (quiz.QuizError, ValueError) as e:
        fail(400, "quiz_expired", str(e))
    progress.record_facts(quiz.take_facts())               # weak spots: misses come back, right answers space out
    return r


@router.get("/api/weak")
def api_weak():
    """Weak spots due today: the exact facts you missed (a note, an interval, a chord by ear), most missed first."""
    def title(f):
        try:
            return catalog.get_exercise(f["lesson"], f["exercise"])["title"]
        except catalog.CatalogError:
            return None
    return [dict(f, route=progress.fact_route(f), title=title(f) if f["lesson"] != "__tools__" else None) for f in progress.weak_facts()]


@router.post("/api/exercise/finish")
def exercise_finish(body: dict):
    from .. import quiz

    try:
        r = quiz.finish(str(body.get("token", "")))
    except quiz.QuizError as e:
        fail(400, "quiz_expired", str(e))
    award = progress.exercise_answered(r["lesson"], r["exercise"], r["score"], r["need"])
    award["next"] = catalog.next_step(r["lesson"], r["exercise"], award, progress.get())
    award.pop("progress", None)
    return dict(summary=dict(score=r["score"]), award=award)


@router.post("/api/exercise/variation")
def exercise_variation(body: dict):
    """The exercise a 4th higher (another key or position): what to show; the listener uses it next."""
    from .. import quiz

    try:
        ex = catalog.get_exercise(body.get("lesson", ""), body.get("exercise", ""))
    except catalog.CatalogError as e:
        fail(404, e.code, str(e), e.params)
    v = quiz.make_variant(body["lesson"], ex)
    if v is None:
        fail(400, "no_variation", "This exercise doesn't move to another key")
    return dict(label=v["_label"], **_exercise_extras(v))


@router.post("/api/lesson/seen")
def lesson_seen(body: dict):
    try:
        catalog.get_lesson(body.get("lesson", ""))
    except catalog.CatalogError as e:
        fail(404, e.code, str(e), e.params)
    progress.mark_seen(body["lesson"])
    return dict(ok=True)


@router.post("/api/lesson/testout")
def lesson_testout(body: dict):
    from .. import quiz

    try:
        ls = catalog.get_lesson(body.get("lesson", ""))
    except catalog.CatalogError as e:
        fail(404, e.code, str(e), e.params)
    return quiz.testout_start(ls["id"], ls)


@router.post("/api/lesson/testout/finish")
def lesson_testout_finish(body: dict):
    """Grades the questions of a check. Passing them unlocks the part you play (or completes the lesson
    when there's nothing to play)."""
    from .. import quiz

    try:
        r = quiz.finish(str(body.get("token", "")))
    except quiz.QuizError as e:
        fail(400, "quiz_expired", str(e))
    ok = quiz.testout_answered(r["lesson"], r["score"])
    award = dict(passed=ok, score=r["score"], need=r["need"], xp=0)
    final = next((e["id"] for e in reversed(catalog.get_lesson(r["lesson"])["exercises"]) if e["kind"] not in catalog.ANSWER_KINDS), None)
    if ok and final is None:
        award.update(progress.test_out(r["lesson"]))
    return dict(summary=dict(score=r["score"]), award=award, final=final if ok else None)


@router.get("/api/charts/{cid}/sections")
def chart_sections_get(cid: str):
    try:
        chart = catalog.get_chart(cid)
    except catalog.CatalogError as e:
        fail(404, e.code, str(e), e.params)
    saved = progress.get()["sections"].get(cid, {})
    secs = [dict(s, state=saved.get(s["key"], {}).get("state", "not_started"), bpm=saved.get(s["key"], {}).get("bpm"),
                 preset=saved.get(s["key"], {}).get("preset")) for s in catalog.chart_sections(chart)]
    return dict(sections=secs, states=list(progress.SECTION_STATES), mastery=progress.section_mastery([s["state"] for s in secs]))


@router.post("/api/charts/{cid}/sections")
def chart_sections_set(cid: str, body: dict):
    try:
        chart = catalog.get_chart(cid)
    except catalog.CatalogError as e:
        fail(404, e.code, str(e), e.params)
    if str(body.get("key")) not in {s["key"] for s in catalog.chart_sections(chart)}:
        fail(400, "bad_section", "That chart has no such section")
    try:
        progress.set_section(cid, body["key"], body.get("state"), _float(body.get("bpm")), body.get("preset"))
    except ValueError as e:
        fail(400, str(e), "Invalid state or tempo (20–300 BPM)" if str(e) == "bad_bpm" else "Invalid state or tone")
    return chart_sections_get(cid)


def _strums() -> list[dict]:
    return json.loads((catalog.DATA_DIR / "strums.json").read_text(encoding="utf-8"))["patterns"]


@router.get("/api/strums")
def strums():
    return dict(patterns=_strums())


# ---------------------------------------------------------------- ear training (tools, not tied to a lesson)
EAR_KINDS = {"chord_quality": dict(quiz="hear_quality", qualities=["maj", "min", "7", "maj7", "m7", "m7b5"]),
             "chord_basic": dict(quiz="hear_quality", qualities=["maj", "min", "7"]),
             "interval": dict(quiz="interval_ear", intervals=["m3", "M3", "P4", "P5", "m6", "M6", "m7", "P8"])}


CYCLE_MAX, CYCLE_MIN = 200, 8                         # rounds drawn for an interval cycle, rounds that count


@router.post("/api/ear/draw")
def ear_draw(body: dict):
    from .. import quiz

    kind = str(body.get("kind"))
    if kind == "echo":
        d = quiz.draw("__tools__", quiz.TOOLS_ECHO, 75)
        return d
    if kind == "cycle":                               # the interval cycle: a long run, scored on what you heard
        module, mode = str(body.get("module") or "3-5"), body.get("mode") or "melodic"
        if module not in quiz.EAR_MODULES or mode not in ("melodic", "harmonic", "both"):
            fail(400, "bad_kind", "Unknown interval module")
        return quiz.draw("__tools__", dict(id=f"ear-cycle-{module}", kind="quiz", quiz="interval_ear", count=CYCLE_MAX,
                                           intervals=quiz.EAR_MODULES[module], mode=mode, all_choices=True), 80)
    if kind not in EAR_KINDS:
        fail(400, "bad_kind", "Unknown ear-training kind")
    return quiz.draw("__tools__", dict(id=f"ear-{kind}", kind="quiz", count=max(1, min(CYCLE_MAX, _int(body.get("count")) or 10)), **EAR_KINDS[kind]), 80)


@router.post("/api/ear/finish")
def ear_finish(body: dict):
    from .. import quiz

    try:
        r = quiz.finish(str(body.get("token", "")), asked_only=bool(body.get("asked_only")))
    except quiz.QuizError as e:
        fail(400, "quiz_expired", str(e))
    kind = r["exercise"].removeprefix("ear-")
    if r["asked"] < CYCLE_MIN and kind.startswith("cycle-"):     # a few rounds aren't a result worth keeping
        return dict(summary=dict(score=r["score"], asked=r["asked"]), award=dict(passed=False, need=80, xp=0, too_short=True))
    award = progress.ear_result(kind, r["score"])
    return dict(summary=dict(score=r["score"], asked=r["asked"]), award=dict(award, passed=r["score"] >= 80, need=80))


# ---------------------------------------------------------------- stats: consistency and tempo over time
@router.get("/api/stats")
def stats():
    """Minutes per day for the last 12 months (rounded to the minute) and, per song or chart practiced with the
    listener, the tempo reached in each session."""
    from datetime import timedelta

    days = plan.get_days()
    today = config.today()
    start = today - timedelta(days=364)
    grid = []
    for k in range(365):
        dd = start + timedelta(days=k)
        secs = sum(days.get(dd.isoformat(), {}).values())
        grid.append(dict(date=dd.isoformat(), minutes=round(secs / 60)))
    tempo = []
    for song in history.songs():
        pts = []
        chart_bpm = None
        if (song.get("path") or "").startswith("chart:"):
            try:
                chart_bpm = catalog.get_chart(song["path"][6:])["bpm"]
            except catalog.CatalogError:
                chart_bpm = None
        for s in history.load_sessions(song["id"]):
            bpm, sp = s.get("bpm") or chart_bpm, s.get("final_speed") or s.get("speed")
            score = (s.get("summary") or {}).get("score")
            if sp:
                pts.append(dict(date=(s.get("date") or "")[:10], speed=round(float(sp) * 100), bpm=round(float(bpm) * float(sp)) if bpm else None,
                                score=score))
        if len(pts) >= 1:
            tempo.append(dict(id=song["id"], name=song["name"], points=pts[-60:]))
    songs_played = history.songs()
    return dict(days=grid, tempo=tempo, totals=dict(minutes=sum(g["minutes"] for g in grid),
                                                     active_days=sum(g["minutes"] > 0 for g in grid),
                                                     songs=len(songs_played), sessions=sum(x["sessions"] for x in songs_played),
                                                     streak=progress.get()["streak"]))


@router.get("/api/improv/backings")
def improv_backings():
    """The backings you can improvise over: their chords, tempo and the scale suggested for each."""
    from .. import improv
    return improv.BACKINGS


@router.get("/api/glossary")
def glossary():
    return catalog.glossary()


# ---------------------------------------------------------------- theory (tools)
@router.get("/api/theory/scale")
def theory_scale(key: str = "C", name: str = "major"):
    from .. import theory as th

    try:
        return dict(key=key, name=name, notes=th.scale(key, name), scales=list(th.SCALES))
    except th.TheoryError as e:
        fail(400, "theory", str(e))


@router.get("/api/theory/chord")
def theory_chord(symbol: str):
    from .. import theory as th

    try:
        return th.chord(symbol)
    except th.TheoryError as e:
        fail(400, "theory", str(e))


@router.get("/api/theory/voicings")
def theory_voicings(chord: str, kind: str = "triad"):
    from .. import theory as th

    try:
        return dict(chord=th.chord(chord), voicings=th.voicings(chord, kind), kinds=list(th.VOICING_SETS))
    except th.TheoryError as e:
        fail(400, "theory", str(e))


@router.post("/api/theory/name")
def theory_name(body: dict):
    from .. import theory as th

    frets = body.get("frets") or []
    tuning = config.instrument_tuning()[::-1] if body.get("tuned") else th.OPEN       # tuned: on your instrument, as it's tuned
    if not isinstance(frets, list) or len(frets) != len(tuning) or any(not isinstance(f, int) or not -1 <= f <= 24 for f in frets):
        fail(400, "bad_frets", "A fret per string, from the lowest to the 1st (-1 = not played)")
    pitches = th.shape_pitches(frets, tuning)
    return dict(names=th.name_chord(pitches), notes=[th.plain_name(p) for p in pitches])


@router.post("/api/theory/voice-lead")
def theory_voice_lead(body: dict):
    from .. import theory as th

    prog = [c for c in str(body.get("progression", "")).replace(",", " ").split() if c]
    if not 2 <= len(prog) <= 16:
        fail(400, "bad_progression", "Write 2 to 16 chords, separated by spaces")
    try:
        kind = body.get("kind", "drop2")
        shapes = th.guide_tones(prog) if kind == "guide" else th.voice_lead(prog, kind, body.get("lead", "smooth"))
        return dict(shapes=[dict(name=s["name"], frets=s["frets"]) for s in shapes])
    except th.TheoryError as e:
        fail(400, "theory", str(e))


@router.get("/api/theory/paths")
def theory_paths():
    return catalog.THEORY_PATHS


@router.get("/api/theory/intervals")
def theory_intervals(root: str = "C"):
    from .. import theory as th

    try:
        return th.intervals_from(root)
    except th.TheoryError as e:
        fail(400, "theory", str(e))


@router.get("/api/theory/build")
def theory_build(root: str, intervals: str):
    """A chord built from its intervals ("P1,M3,P5"), with a few ways to play it."""
    from .. import theory as th

    try:
        c = th.build_chord(root, intervals.split(","))
        shapes = []
        if c["symbol"]:
            known = catalog.get_chord(c["symbol"])
            shapes = [known["frets"]] if known else []
            found = th.voicings(c["symbol"], "triad" if len(c["tones"]) == 3 else "drop2", 0, 12)
            shapes += [v["frets"] for v in found if v["frets"] not in shapes and v["strings"] in ("123", "234", "1234", "2345")]
        return dict(c, shapes=shapes[:6])
    except th.TheoryError as e:
        fail(400, "theory", str(e))


@router.get("/api/theory/caged")
def theory_caged(root: str = "C", quality: str = "maj"):
    from .. import theory as th

    if quality not in th.GRIPS:
        fail(400, "theory", "CAGED shapes are major or minor")
    try:
        return th.caged_map(root, quality)
    except th.TheoryError as e:
        fail(400, "theory", str(e))


def _lesson_flow(lid: str, exs: list[dict], p: dict) -> dict:
    """Where you are in the lesson's five steps, and understanding vs playing kept apart.
    discover: you opened it · understand: its quizzes · guided: what you play with help on screen ·
    independent: the same with less help · apply: charts and the exercise in another key."""
    answer = [e for e in exs if e["how"] == "answer"]
    played = [e for e in exs if e["how"] == "play"]
    guided = [e for e in exs if e["stage"] == "guided"]
    fade = [e for e in guided if e["fadeable"]]
    apply = [e for e in exs if e["stage"] == "apply"]
    vary = [e for e in exs if e["can_vary"]]
    seen = lid in p["seen"] or any(e["best"] is not None for e in exs)
    steps = dict(
        discover=seen,
        understand=all(e["passed"] for e in answer) if answer else seen,
        guided=all(e["passed"] for e in guided) if guided else all(e["passed"] for e in played),
        independent=all((e["guidance"] or 0) >= 1 for e in fade) if fade else all(e["passed"] for e in played),
        # nothing to apply in this lesson: the step is done when everything else is
        apply=(all(e["passed"] for e in (apply or exs))) and (any(e["varied"] for e in vary) if vary else True),
    )
    return dict(flow=[dict(step=s, done=steps[s]) for s in catalog.STAGES],
                understood=dict(done=sum(e["passed"] for e in answer), total=len(answer)),
                played=dict(done=sum(e["passed"] for e in played), total=len(played)))


@router.get("/api/course")
def api_course():
    p = progress.get()

    def level_dict(lvl):
        ls = []
        for x in lvl["lessons"]:
            exs = []
            for e in x["exercises"]:
                key = f"{x['id']}/{e['id']}"
                exs.append(dict(e, best=p["exercises"].get(key), passed=p["exercises"].get(key, -1) >= e.get("min", 80),
                                how="answer" if e["kind"] in catalog.ANSWER_KINDS else "play", stage=catalog.exercise_stage(e),
                                fadeable=e["kind"] in catalog.FADEABLE, guidance=p["guidance"].get(key),
                                can_vary=catalog.variation(e) is not None,
                                varied=p["variations"].get(key, -1) >= e.get("min", 80), **_exercise_extras(e)))
            ls.append(dict(x, exercises=exs, chords=catalog.lesson_chords(x), figures=[_figure(f) for f in x.get("figures", [])],
                           done=x["id"] in p["lessons"], playground=catalog.playground_of(x["id"]), pinned=p["tutorials"].get(x["id"]),
                           tested_out=x["id"] in p["tested_out"], **_lesson_flow(x["id"], exs, p)))
        return dict(lvl, lessons=ls)

    levels = [level_dict(lv) for lv in catalog.course()["levels"]]
    optional = [level_dict(lv) for lv in catalog.course()["optional"]]
    from ..placement import next_lesson
    nxt = next_lesson(set(p["lessons"]), p.get("start_level"))
    return dict(levels=levels, optional=optional, next=nxt and dict(id=nxt["id"], title=nxt["title"]),
                start_level=p.get("start_level"))


@router.get("/api/placement")
def placement_get():
    from .. import placement
    levels = {lv["id"]: lv for lv in catalog.course()["levels"]}
    return dict(levels=[dict(id=lid, number=levels[lid]["number"], title=levels[lid]["title"]) for lid in placement.LEVELS],
                start_level=progress.get().get("start_level"))


@router.post("/api/placement")
def placement_set(body: dict):
    """Saves where to start, from the yes/no answers, from one answer about what you
    already play (`experience`), or `reset` to start from the beginning."""
    from .. import placement
    if body.get("reset"):
        start = None
    elif "experience" in body:
        if body["experience"] not in list(placement.EXPERIENCE):
            fail(400, "bad_experience", "Pick what you already play")
        start = placement.EXPERIENCE[body["experience"]]
    else:
        answers = body.get("answers")
        if not isinstance(answers, list) or not answers or not all(isinstance(a, bool) for a in answers):
            fail(400, "bad_answers", "Answer yes or no to each skill")
        start = placement.start_from(answers[:len(placement.LEVELS)])
    progress.set_start_level(start)
    return dict(start_level=start, wording=placement.wording(progress.get()))


@router.get("/api/wording")
def wording_get():
    """How technical the texts are for you (placement.wording)."""
    from .. import placement
    return placement.wording(progress.get())


@router.put("/api/wording")
def wording_set(body: dict):
    choice = body.get("choice")
    if choice is not None and (isinstance(choice, bool) or choice not in (1, 2, 3)):
        fail(400, "bad_wording", "Pick one of the options")
    progress.set_wording(choice)
    return wording_get()


@router.get("/api/skills")
def api_skills():
    """Your skills by area (0–100), for the radar on the home page."""
    from .. import skills
    return skills.compute(progress.get())


@router.get("/api/weekly")
def api_weekly():
    """This week's three challenges and how far you are in each."""
    from .. import weekly
    return weekly.view(progress.get())


@router.get("/api/report/week")
def api_report_week():
    """The last 7 days on one page (to print or save as a PDF)."""
    from .. import report
    return report.week()


@router.get("/api/progress")
def api_progress():
    return dict(progress.get(), wording=wording_get())


@router.post("/api/progress/chord")
def api_progress_chord(body: dict):
    via = body.get("via")
    if via not in ("ear", "camera") or catalog.get_chord(body.get("chord", "")) is None:
        fail(400, "bad_chord", "Invalid chord or method")
    return progress.chord_mastered(body["chord"], via)


@router.post("/api/progress/tutorial")
def api_progress_tutorial(body: dict):
    url = str(body.get("url") or "").strip() or None
    if url and not url.startswith(("https://", "http://")):
        fail(400, "bad_url", "Paste a link starting with https://")
    _catalog(catalog.get_lesson, body.get("lesson", ""))
    return progress.pin_tutorial(body["lesson"], url)
