"""Web UI: local server (FastAPI) + a web page in your browser.

Audio is still processed in Python (sounddevice, low latency); the browser only shows
the state it receives over a WebSocket ~20 times per second.

API errors are `{"detail": {"code": ..., "message": ...}}`: the UI translates `code`
and falls back to the English `message`.
"""
from __future__ import annotations

import asyncio
import contextlib
import errno
import filecmp
import io
import json
import os
import re
import shutil
import tempfile
import threading
import time
import traceback
import uuid
import webbrowser
from pathlib import Path

import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from ..errors import CodedError
from .. import __version__, accounts, backup, catalog, comeback, config, db, ear, guitars, history, jobs, latency, library, plan, progress, quota, reminder, rig, routine, signalcheck, simplify, theory, trash
from ..audio_io import AudioError, FileSource, MicSource, StreamSource, devices, in_use, parse_device, to_save
from ..reference import AUDIO_EXT, REFERENCE_EXT, RefOptions, ReferenceError, list_tracks, load_reference, ring_ends

from . import common
from .common import STATIC, SameOriginOnly, _float, _int, _safe_name, fail, kept_name, service, song_path, take_path
from .learn_api import _strums, router as _learn_routes
from .layers_api import router as _layers_routes
from .recording_api import for_session, get_ready, router as _recording_routes
from .riff_api import router as _riff_routes
from .score_api import router as _score_routes
from .study_api import router as _study_routes
from .song_api import router as _song_routes

app = FastAPI(title="guitarr", docs_url=None, redoc_url=None)


@app.exception_handler(CodedError)
async def coded_error(request, e: CodedError):
    """Errors the user can fix (a bad name, too many presets…): 400 with their code."""
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=400, content=dict(detail=dict(code=e.code, message=str(e))))


@app.exception_handler(OSError)
async def disk_error(request, e: OSError):
    """What the disk refuses and you can do something about; anything else is an error of ours."""
    from fastapi.responses import JSONResponse
    if e.errno == errno.ENAMETOOLONG:
        return JSONResponse(status_code=400, content=dict(detail=dict(code="bad_filename", message="Invalid file name")))
    if e.errno in (errno.ENOSPC, errno.EDQUOT):
        return JSONResponse(status_code=507, content=dict(detail=dict(code="disk_full", message="There's no space left on the disk")))
    raise e


@app.exception_handler(UnicodeEncodeError)
async def not_text(request, e: UnicodeEncodeError):
    """Half an emoji: nothing that can be saved or sent back."""
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=400, content=dict(detail=dict(code="bad_request", message="Those options aren't valid")))


@app.exception_handler(jobs.JobPending)
async def job_pending(request, e: jobs.JobPending):
    """The request waits for a job (web service): 202 with it; the page polls /api/jobs/<id>."""
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=202, content=dict(job=e.job, retry=e.retry))


# What the page may load: only its own files (the hand tracker's WebAssembly included), lesson videos from
# youtube-nocookie, its own sockets; no other site may frame it. Inline styles stay (bars set their width).
CSP = ("default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self' ws: wss:; worker-src 'self' blob:; "
       "frame-src https://www.youtube-nocookie.com; object-src 'none'; base-uri 'none'; form-action 'self'; "
       "frame-ancestors 'none'")


ERRORS = dict(n=0)          # 5xx answers since this process started (for /api/metrics)


def _log_error(request, e: Exception | None, status: int = 500) -> None:
    """One JSON line per server error, for the logs (docker compose logs guitarr | grep guitarr_error).
    `request`: None for what goes wrong while listening."""
    import datetime
    ERRORS["n"] += 1
    print(json.dumps(dict(event="guitarr_error", at=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                          status=status, method=request and request.method, path=request.url.path if request else "listening", user=_user.get(),
                          error=f"{type(e).__name__}: {e}" if e else None)), flush=True)


@app.middleware("http")
async def headers(request, call_next):
    """Make the browser revalidate JS/CSS (via ETag) so it never runs stale versions; security headers."""
    try:
        resp = await call_next(request)
    except Exception as e:
        _log_error(request, e)
        raise
    if resp.status_code >= 500:
        _log_error(request, None, resp.status_code)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"
    resp.headers.setdefault("Content-Security-Policy", CSP)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    if (os.environ.get("GUITARR_PUBLIC_URL") or "").startswith("https://"):
        resp.headers["Strict-Transport-Security"] = "max-age=31536000"
    return resp


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.session = None          # LiveSession
        self.thread: threading.Thread | None = None
        self.section: dict | None = None
        self.ctx: dict | None = None     # what the session is for: practice, exercise, chord, drill
        self.saved = None                # where the history keeps it (history.save)
        self.final: dict | None = None   # report + what was earned (once progress was recorded)
        self.tuner = None
        self.probe = None            # signal check: live input
        self.signal: dict = {}       # signal check: results and clips per step
        self.calib: dict = dict(running=False)
        self.calib_src = None        # a calibration's input when it comes from the browser
        self.listened: list[list] = []   # recent [start, end or None] of listening sessions (wall clock)
        self.used = 0.0              # when someone last asked for it (monotonic)

    def busy(self) -> bool:
        return bool(self.session and self.session.running or self.thread and self.thread.is_alive() or self.tuner or self.probe or self.calib.get("running"))

    def listening_overlap(self, start: float, end: float) -> float:
        """Seconds of [start, end] during which a listening session was running."""
        import time
        now = time.time()
        return sum(max(0.0, min(end, e if e is not None else now) - max(start, s)) for s, e in self.listened)


STATE_IDLE_S = 2 * 3600      # what someone who left doesn't use any more is forgotten: reports, sounds of the signal check


class _PerUser:
    """`S` is the listening state of whoever is asking: one per signed-in user as a web service,
    a single one for the local app. Threads see the right one through config.in_this_context."""

    def __init__(self):
        object.__setattr__(self, "_states", {})
        object.__setattr__(self, "_guard", threading.Lock())

    def current(self) -> State:
        key, now = _user.get(), time.monotonic()
        with self._guard:
            st = self._states.get(key)
            if st is None:
                for k in [k for k, x in self._states.items() if k is not None and now - x.used > STATE_IDLE_S and not x.busy()]:
                    del self._states[k]
                st = self._states[key] = State()
            st.used = now
            return st

    def __getattr__(self, name):
        return getattr(self.current(), name)

    def __setattr__(self, name, value):
        setattr(self.current(), name, value)


S = _PerUser()


# ---------------------------------------------------------------- web service: accounts
# With GUITARR_DATABASE_URL set, every request needs a signed-in user, and that user's data
# folder is the one config.HOME points to while the request runs.
import contextvars

_user: contextvars.ContextVar[str | None] = contextvars.ContextVar("guitarr_user", default=None)
PUBLIC_PATHS = ("/static/", "/api/auth/", "/auth/")


class SignedInOnly:
    def __init__(self, app_):
        self.app = app_

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket") or not service() or scope.get("path", "").startswith("/static/"):
            await self.app(scope, receive, send)        # the page's files are the same for everyone: no lookup
            return
        path = scope.get("path", "")
        user = await asyncio.to_thread(accounts.user_for, common.session_cookie(scope))
        if user is None and not (path in ("/", "/sw.js", "/api/status", "/api/health", "/api/metrics") or path.startswith(PUBLIC_PATHS)):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            body = json.dumps(dict(detail=dict(code="not_signed_in", message="Sign in first"))).encode()
            await send({"type": "http.response.start", "status": 401,
                        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})
            return
        scope.setdefault("state", {})["user"] = user
        tok = _user.set(user and user["id"])
        try:
            with config.use_user(user["id"] if user else None), config.use_zone(common.session_cookie(scope, "guitarr_zone")):
                await self.app(scope, receive, send)
        finally:
            _user.reset(tok)


app.add_middleware(SignedInOnly)
app.add_middleware(SameOriginOnly)    # added last, runs first: other sites are refused before anything else


def no_server_audio() -> None:
    """As a web service the guitar is in the user's browser: the server's own audio devices are off limits."""
    if service():
        fail(400, "browser_audio", "Here the audio comes from your browser")


# ---------------------------------------------------------------- helpers
def _later(seconds: float, fn) -> None:
    """Runs `fn` after a while; closing the app doesn't wait for it."""
    t = threading.Timer(seconds, fn)
    t.daemon = True
    t.start()


def audio_settings() -> dict:
    a = dict(config.load()["audio"])
    if a.get("device") is None:
        try:
            a["device"] = devices()["suggested"]
        except AudioError:
            pass
    a.setdefault("channel", 1)
    return a


def _name_devices() -> None:
    """Devices used to be saved by their number in the list, which changes when something is plugged in or out."""
    def fix(audio: dict) -> bool:
        before = dict(audio)
        for k, kind in (("device", "inputs"), ("output_device", "outputs")):
            if isinstance(parse_device(audio.get(k)), int):
                audio[k] = to_save(audio[k], kind)
        return audio != before
    with contextlib.suppress(AudioError):
        with config.editing():
            data = config.load()
            if fix(data["audio"]):
                config.save(data)
        guitars.fix_audio(fix)          # not inside: choosing a guitar holds the guitars and then the settings


def ref_options(body: dict) -> tuple[RefOptions, dict]:
    """Builds the requested reference and its context. Sources: an uploaded file (song),
    a chart, a single chord, a course exercise or the chord-change minute (drill)."""
    common = dict(start_bar=_int(body.get("start_bar")), end_bar=_int(body.get("end_bar")))
    ctx = dict(type="practice")
    if body.get("checkup"):                           # a part of the monthly checkup: always asked the same way
        from .. import checkup
        part = str(body["checkup"])
        if part not in checkup.PARTS:
            fail(400, "bad_part", "Unknown part")
        opts, ctx = ref_options(checkup.PARTS[part][0])
        return opts, dict(ctx, checkup=part, first=True)
    if body.get("fix"):                               # one of the passages you keep missing (repair.py), on its own
        try:
            common = dict(spot=(float(body["fix"]["from"]), float(body["fix"]["to"])))
        except (TypeError, ValueError, KeyError):
            fail(400, "bad_bars", "Pick the passage")
        ctx = dict(type="fix", spot=str(body["fix"].get("id") or "")[:80], mode="tempo")
    try:
        if body.get("exercise"):
            from .. import quiz

            req = body["exercise"]
            lid, eid = req["lesson"], req["exercise"]
            variant, testout = bool(req.get("variant")), bool(req.get("testout"))
            if testout and not quiz.testout_ready(lid):
                fail(400, "testout_quiz", "Answer the questions of the check first")
            opts, mode, speed, need = catalog.exercise_setup(lid, eid, variant=variant)
            ctx = dict(type="exercise", lesson=lid, exercise=eid, min=need, mode=mode, speed=speed,
                       guidance=max(0, min(2, _int(req.get("guidance")) or 0)), hints=0, variant=variant, testout=testout)
            if testout:
                ctx["min"] = max(need, quiz.TESTOUT_PLAY_NEED)
            if mode == "bend":
                ctx["hold"] = float(catalog.get_exercise(lid, eid).get("hold", 1.0))
            return opts, ctx
        if body.get("rhythm"):                        # strum on every beat; the listener measures each strum's timing
            r = body["rhythm"]
            bpm = max(40.0, min(200.0, _float(r.get("bpm")) or 80.0))
            bars = max(2, min(16, _int(r.get("bars")) or 4))
            chord = r.get("chord") or "Em"
            if catalog.get_chord(chord) is None:
                fail(400, "bad_chord", "Unknown chord")
            frets = catalog.get_chord(chord)["frets"]
            chart = dict(id="rhythm", title="rhythm", bpm=bpm, beats_per_bar=4, capo=0,
                         bars=[dict(chord=chord, beats=1, frets=frets) for _ in range(bars * 4)])
            return RefOptions(chart=chart), dict(type="rhythm", mode="tempo", bpm=bpm, bars=bars)
        if body.get("warmup"):                        # a daily warm-up drill, played on the metronome
            from .. import warmup
            w = body["warmup"]
            drill = w.get("drill")
            if drill not in warmup.DRILLS:
                fail(400, "bad_drill", "Unknown drill")
            bpm = max(30.0, min(240.0, _float(w.get("bpm")) or warmup.goal(progress.get()["warmup"], drill)))
            key, pos = w.get("key") or "A", _int(w.get("position")) or 0
            return RefOptions(timed=warmup.timed(drill, key, pos), bpm=bpm), dict(type="warmup", mode="tempo", drill=drill, bpm=bpm)
        if body.get("echo"):                          # the phrase drawn in the tools (melodic echo)
            from .. import quiz
            ex = quiz.TOOLS_ECHO
            return RefOptions(timed=quiz.drawn_timed("__tools__", ex), bpm=float(ex["bpm"])), dict(type="echo", mode="tempo")
        if body.get("dictation"):                     # the phrase drawn in /api/dictation/draw, looked for by ear
            from .. import dictation, quiz
            w = body["dictation"]
            level = "song" if w.get("song") else _int(w.get("level")) or 1
            if level != "song" and level not in dictation.LEVELS:
                fail(400, "bad_level", "Choose a level")
            return RefOptions(timed=quiz.drawn_timed("__tools__", dict(quiz.TOOLS_ECHO, id="dictation")), bpm=dictation.BPM), dict(
                type="dictation", mode="free", level=level, first=bool(w.get("first")))
        if body.get("riff"):                          # whatever you play, to have it written (riff.py)
            from .. import riff
            r = body["riff"]
            bpm, bpb = max(30.0, min(300.0, _float(r.get("bpm")) or 90.0)), max(2, min(7, _int(r.get("beats_per_bar")) or 4))
            return RefOptions(chart=riff.chart(bpm, bpb)), dict(type="riff", mode="riff")
        if body.get("strum"):                         # a strumming pattern over two chords, graded on the changes
            pat = next((p for p in _strums() if p["id"] == body["strum"].get("pattern")), None)
            chords = [c for c in (body["strum"].get("chords") or ["G", "C"]) if catalog.get_chord(c)][:4]
            if not pat or len(chords) < 2:
                fail(400, "bad_strum", "Pick a pattern and two chords")
            bpb = int(pat["time"].split("/")[0])
            chart = dict(id=f"strum-{pat['id']}", title=pat["name"], bpm=_float(body["strum"].get("bpm")) or 80, beats_per_bar=bpb,
                         capo=0, strum=pat["strum"], bars=[dict(chord=c, beats=bpb, frets=catalog.get_chord(c)["frets"])
                                                            for _ in range(2) for c in chords])
            return RefOptions(chart=chart), dict(type="practice", chart=True)
        if body.get("neck"):                          # the neck game: name + string → play it, against the clock
            import random

            r = body["neck"]
            tuning = config.instrument_tuning()            # 1st (highest) string first
            open_of = lambda st: tuning[st - 1]
            strings = sorted({int(x) for x in (r.get("strings") or [6, 5]) if str(x).isdigit() and 1 <= int(x) <= len(tuning)})
            if not strings:
                fail(400, "bad_strings", "Pick at least one string")
            sharps = bool(r.get("accidentals"))
            pcs = list(range(12)) if sharps else [0, 2, 4, 5, 7, 9, 11]
            seconds = 30 if _int(r.get("seconds")) == 30 else 60
            rng, steps, last = random.Random(), [], None
            while len(steps) < 150:                   # more than anyone plays in a minute
                st, p = rng.choice(strings), rng.choice(pcs)
                if (st, p) == last:
                    continue
                last = (st, p)
                fret = next(f for f in range(12) if (open_of(st) + f) % 12 == p)
                steps.append(dict(string=st, fret=fret, pitch=open_of(st) + fret))
            key = f"{''.join(map(str, strings))}{'#' if sharps else ''}-{seconds}"
            return RefOptions(tab=steps), dict(type="neck", mode="wait", seconds=seconds, key=key)
        if body.get("improv"):                        # improvising over a backing; every note heard against the chord
            from .. import improv
            r = body["improv"]
            backing = r.get("backing") or "blues_a"
            if backing not in improv.BACKINGS:
                fail(400, "bad_backing", "Unknown backing")
            b = improv.BACKINGS[backing]
            scale = r.get("scale") or b["scale"]
            if scale != improv.FOLLOW and scale not in theory.SCALES:
                fail(400, "bad_scale", "Unknown scale")
            key = r.get("key") or b["key"]
            try:
                theory.pc(key)
            except theory.TheoryError:
                fail(400, "bad_key", "Unknown key")
            bpm = max(40.0, min(200.0, _float(r.get("bpm")) or b["bpm"]))
            choruses = max(1, min(8, _int(r.get("choruses")) or 2))
            return RefOptions(chart=improv.chart(backing, bpm, choruses)), dict(
                type="improv", mode="improv", backing=backing, key=key, scale=scale, bpm=bpm)
        if body.get("drill"):
            chords = list(body["drill"]["chords"])[:2]
            return RefOptions(chart=catalog.chart_alternating(chords, 60)), dict(
                type="drill", chords=chords, mode="wait", seconds=max(10, min(600, _int(body["drill"].get("seconds")) or 60)))
        if body.get("teach"):                         # a strum recorded on purpose, to fit the judge to your guitar (ear.py)
            asked, played = str(body["teach"].get("asked")), str(body["teach"].get("played"))
            if catalog.get_chord(asked) is None or catalog.get_chord(played) is None:
                fail(400, "bad_chord", "Unknown chord")
            return RefOptions(chart=catalog.chart_from_chord(asked)), dict(type="teach", asked=asked, played=played, mode="wait")
        if body.get("chord"):
            return RefOptions(chart=catalog.chart_from_chord(body["chord"])), dict(
                type="chord", chord=body["chord"], mode="wait")
        if body.get("chart"):
            return RefOptions(chart=catalog.get_chart(body["chart"]), **common), dict(ctx, chart=True)
    except catalog.CatalogError as e:
        fail(404, e.code, str(e), e.params)
    except theory.TheoryError:
        fail(400, "bad_key", "Unknown key")
    except (KeyError, TypeError, AttributeError) as e:         # not what the page sends
        fail(400, "bad_request", f"That can't be read: {e}")
    if not body.get("song"):
        fail(400, "no_song", "Pick a song")
    ref, track = f"song:{_safe_name(body['song'])}", str(body.get("track") or "") or None
    bpm = _float(body.get("bpm")) or None
    if bpm is not None and not 20 <= bpm <= 400:
        fail(400, "bad_grid", "Use 20–400 BPM and 1–16 beats per bar")
    if body.get("level") and ctx["type"] == "practice":       # an easier version (simplify.py), or the one that grows with you
        level = library.level(ref, track) if body["level"] == "grow" else simplify.LEVELS.get(str(body["level"]), 3)
        common["level"], ctx["level"], ctx["grow"] = level, level, body["level"] == "grow"
    return RefOptions(
        path=song_path(body["song"]), track=track,
        bpm=bpm, first_beat=_float(body.get("first_beat")) or 0.0,
        beats_per_bar=max(1, min(16, _int(body.get("beats_per_bar")) or 4)), separate=bool(body.get("separate")),
        edits=library.edits(ref, track), **common,
    ), ctx


def _load(opts: RefOptions):
    """load_reference, but as a web service a recording that still has to be transcribed is a job: the
    request answers 202 and is sent again when the job is done (see jobs.py)."""
    from ..reference import audio_ready
    if service() and not jobs.in_job() and not audio_ready(opts):
        raise jobs.JobPending(jobs.enqueue("prepare", dict(
            song=Path(opts.path).name, separate=opts.separate,
            onset_threshold=opts.onset_threshold, frame_threshold=opts.frame_threshold)), retry=True)
    return load_reference(opts, log=lambda m: None)


@jobs.handler("prepare")
def _prepare_job(args: dict) -> dict:
    """Transcribes a recording (and separates its guitar) once; then it loads from the cache."""
    try:
        load_reference(RefOptions(path=song_path(args["song"]), separate=bool(args.get("separate")),
                                  onset_threshold=args.get("onset_threshold", 0.5),
                                  frame_threshold=args.get("frame_threshold", 0.3)), log=lambda m: None)
    except ReferenceError as e:
        raise CodedError(e.code, str(e))
    return dict(song=args["song"])


def ref_from(body: dict):
    opts, _ = ref_options(body)
    try:
        return _load(opts)
    except ReferenceError as e:
        fail(400, e.code, str(e))


def _section(body: dict) -> dict | None:
    sb, eb = _int(body.get("start_bar")), _int(body.get("end_bar"))
    return dict(start_bar=sb, end_bar=eb) if sb or eb else None


# ---------------------------------------------------------------- pages
@app.get("/")
def index(request: Request):
    if service() and not request.scope.get("state", {}).get("user"):
        return FileResponse(STATIC / "signin.html")
    return FileResponse(STATIC / "index.html")


@app.get("/sw.js")
def service_worker():
    """From the root, so it covers the whole app (see static/sw.js)."""
    return FileResponse(STATIC / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


from .service_api import router as _service_routes   # noqa: E402  (signing in, classes, admin, jobs)

app.include_router(_service_routes)
app.include_router(_song_routes)               # the library, loops, corrections to the tab
app.include_router(_score_routes)              # standard notation
app.include_router(_riff_routes)               # what you play, written
app.include_router(_study_routes)              # reviews, goals, the monthly checkup, dictation
app.include_router(_layers_routes)             # your tracks one over another
app.include_router(_recording_routes)          # playing over the original recording
app.include_router(_learn_routes)              # chords, charts, course, quizzes, ear training, theory
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.api_route("/takes/{name}", methods=["GET", "HEAD"])
def get_take(name: str, click: bool = False, band: bool = False):
    """The take as recorded (clean guitar), with click=1 the metronome you heard mixed in, or with band=1 the bass and
    drums of its chord chart."""
    from .. import takeclick
    p = take_path(name)
    if click or band:
        data = takeclick.with_band(p) if band else takeclick.mixed_wav(p)
        if data is not None:
            return Response(data, media_type="audio/wav")
    return FileResponse(p, media_type="audio/wav" if p.suffix.lower() == ".wav" else None)


# ---------------------------------------------------------------- status / settings
@app.get("/api/settings/sources")
def settings_sources():
    """Where each setting's value comes from: the environment, what you saved, auto-detected, or the default."""
    import os

    saved = config.load()
    audio, inst = saved.get("audio", {}), saved.get("instrument", {})
    src = lambda d, k, auto=False: "saved" if d.get(k) is not None else ("auto" if auto else "default")
    return dict(
        home=dict(value=None if service() else str(config.HOME),        # a service doesn't show its folders
                  source="env" if os.environ.get("GUITARR_HOME") else "default", env="GUITARR_HOME"),
        device=dict(value=audio_settings().get("device"), source=src(audio, "device", auto=True)),
        channel=dict(value=audio_settings().get("channel"), source=src(audio, "channel")),
        output_device=dict(value=audio.get("output_device"), source=src(audio, "output_device", auto=True)),
        latency_ms=dict(value=audio.get("latency_ms") or 0, source=src(audio, "latency_ms")),
        tuning=dict(value=config.instrument()["tuning"], source=src(inst, "tuning")),
        left_handed=dict(value=config.instrument()["left_handed"], source=src(inst, "left_handed")),
        tab_low_on_top=dict(value=config.instrument()["tab_low_on_top"], source=src(inst, "tab_low_on_top")),
    )


@app.get("/api/status")
def status():
    return dict(version=__version__, home=None if service() else str(config.HOME), service=service(),
                live=bool(S.session and S.session.running), tuner=S.tuner is not None)


@app.get("/api/health")
def health():
    """For a container's health check: the app answers and, as a web service, reaches its database."""
    if service():
        try:
            with db.pool().connection(timeout=3) as conn:
                conn.execute("SELECT 1")
        except Exception:  # noqa: BLE001 - any failure means "not healthy"
            from fastapi.responses import JSONResponse
            return JSONResponse(status_code=503, content=dict(ok=False, database=False))
    return dict(ok=True)


@app.get("/api/metrics")
def metrics(request: Request):
    """Numbers for a monitor (Prometheus text format): from this machine, or with GUITARR_METRICS_TOKEN as a
    bearer token. Alert on guitarr_jobs_oldest_queued_seconds (workers down) and guitarr_up / database."""
    token = os.environ.get("GUITARR_METRICS_TOKEN")
    local = request.client is not None and request.client.host in ("127.0.0.1", "::1", "testclient")
    if not (token and request.headers.get("authorization") == f"Bearer {token}") and not (local and not token):
        fail(403, "forbidden", "Metrics need GUITARR_METRICS_TOKEN")
    lines = ["# TYPE guitarr_up gauge", "guitarr_up 1",
             "# HELP guitarr_live_sessions Practice sessions listening now on this replica",
             "# TYPE guitarr_live_sessions gauge",
             f"guitarr_live_sessions {sum(1 for st in list(S._states.values()) if st.session and st.session.running)}",
             "# HELP guitarr_http_errors_total 5xx answers since the process started",
             "# TYPE guitarr_http_errors_total counter", f"guitarr_http_errors_total {ERRORS['n']}"]
    if service():
        with db.pool().connection(timeout=3) as conn:
            jobs_ = {r["status"]: r["n"] for r in conn.execute(
                "SELECT status, count(*) AS n FROM jobs WHERE status IN ('queued', 'running') GROUP BY status")}
            oldest = conn.execute("SELECT coalesce(extract(epoch FROM now() - min(created_at)), 0) AS s FROM jobs "
                                  "WHERE status = 'queued'").fetchone()["s"]
            hour = {r["status"]: r["n"] for r in conn.execute(
                "SELECT status, count(*) AS n FROM jobs WHERE finished_at > now() - interval '1 hour' GROUP BY status")}
            users = conn.execute("SELECT count(*) AS n FROM users").fetchone()["n"]
            active = conn.execute("SELECT count(DISTINCT user_id) AS n FROM sessions "
                                  "WHERE last_seen > now() - interval '15 minutes'").fetchone()["n"]
        lines += ["# TYPE guitarr_jobs gauge"] + [f'guitarr_jobs{{status="{s}"}} {jobs_.get(s, 0)}' for s in ("queued", "running")]
        lines += ["# HELP guitarr_jobs_oldest_queued_seconds How long the oldest waiting job has waited",
                  "# TYPE guitarr_jobs_oldest_queued_seconds gauge", f"guitarr_jobs_oldest_queued_seconds {float(oldest):.0f}",
                  "# TYPE guitarr_jobs_finished_last_hour gauge"]
        lines += [f'guitarr_jobs_finished_last_hour{{status="{s}"}} {hour.get(s, 0)}' for s in ("done", "failed")]
        lines += ["# TYPE guitarr_users gauge", f"guitarr_users {users}",
                  "# HELP guitarr_active_users Users seen in the last 15 minutes", "# TYPE guitarr_active_users gauge",
                  f"guitarr_active_users {active}"]
    return Response("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")


@app.get("/api/devices")
def api_devices():
    if service():
        return dict(inputs=[], outputs=[], suggested=None, browser=True)
    t0 = time.monotonic()                  # the list can't be read again while the meter you've just left is closing
    while in_use() and not (S.session and S.session.running) and time.monotonic() - t0 < 1:
        time.sleep(0.05)
    try:
        return devices()
    except AudioError as e:
        return dict(inputs=[], outputs=[], suggested=None, error=dict(code=e.code, message=str(e)))


@app.get("/api/config")
def get_config():
    return dict(audio=audio_settings(), saved=config.load()["audio"], path=None if service() else str(config.CONFIG_PATH))


@app.post("/api/config")
def set_config(body: dict):
    audio = {k: body.get(k) for k in config.AUDIO_KEYS}
    for k in ("channel", "samplerate", "hum_hz"):
        audio[k] = _int(audio[k])
    for k in ("latency_ms", "gate_db", "sensitivity"):
        audio[k] = _float(audio[k])
    for k in ("device", "output_device"):
        audio[k] = None if audio[k] in ("", None) else str(audio[k]) if service() else to_save(str(audio[k]), f"{'in' if k == 'device' else 'out'}puts")
    with config.editing():
        data = config.load()
        if audio["device"] != data["audio"].get("device") and audio["samplerate"] == data["audio"].get("samplerate"):
            audio["samplerate"] = None                    # the other input's may not suit this one
        for k, v in audio.items():
            if v is None:
                data["audio"].pop(k, None)
            else:
                data["audio"][k] = v
        config.save(data)
    return get_config()


# ---------------------------------------------------------------- today's practice
@app.get("/api/today")
def api_today():
    return routine.build()


@app.post("/api/today/budget")
def api_today_budget(body: dict):
    """How much time you have today (15, 30, 60 or 120 minutes, or none): the plan is rebuilt to fit."""
    m = body.get("minutes")
    try:
        progress.set_budget(None if m in (None, "", 0) else _int(m))
    except ValueError:
        fail(400, "bad_budget", "Pick 15, 30, 60 or 120 minutes")
    return routine.build()


@app.post("/api/today/queue")
def api_today_queue(body: dict):
    """Pins a section of a chart ("chart:<id>") or a song ("song:<name>") to today's plan."""
    ref, section = str(body.get("ref") or ""), str(body.get("section") or "")
    if not ref.startswith(("chart:", "song:")) or not section:
        fail(400, "bad_queue", "Pick a chart or song section")
    try:
        progress.queue_add(ref, section)
    except ValueError:
        fail(400, "queue_full", f"Today's queue holds up to {progress.QUEUE_MAX} sections: clear some first")
    return routine.build()


@app.delete("/api/today/queue")
def api_today_queue_clear(ref: str | None = None, section: str | None = None):
    progress.queue_remove(ref, section)
    return routine.build()


@app.post("/api/today/check")
def api_today_check(body: dict):
    step = str(body.get("step") or "")
    if step != "tune":
        fail(400, "bad_step", "Only steps that can't be detected can be ticked")
    progress.check_step(step, bool(body.get("done", True)))
    return routine.build()


# ---------------------------------------------------------------- your guitars, and the judge fitted to each one
@app.get("/api/guitars")
def api_guitars():
    return guitars.view()


@app.post("/api/guitars")
def api_guitar_add(body: dict):
    return guitars.add(body.get("name"), body.get("kind"))


@app.post("/api/guitars/{gid}/use")
def api_guitar_use(gid: str):
    if S.session and S.session.running:
        fail(409, "busy", "A session is already running")
    return guitars.choose(gid)


@app.put("/api/guitars/{gid}")
def api_guitar_rename(gid: str, body: dict):
    return guitars.rename(gid, body.get("name"))


@app.delete("/api/guitars/{gid}")
def api_guitar_remove(gid: str):
    return guitars.remove(gid)


@app.get("/api/ear")
def api_ear():
    return ear.view()


@app.get("/api/ear/measure")
def api_ear_measure():
    return dict(ear.measure(), notes=ear.notes())


@app.post("/api/ear/fit")
def api_ear_fit():
    return ear.fit()


@app.post("/api/ear/reset")
def api_ear_reset(body: dict):
    """Back to the threshold everyone starts with; with `strums`, your recordings go too."""
    guitars.set_chord_thr(None)
    if body.get("strums"):
        ear.forget()
    return ear.view()


# ---------------------------------------------------------------- instrument (tuning, handedness)
@app.get("/api/instrument")
def api_instrument():
    from ..core import TUNINGS
    inst = config.instrument()
    return {**inst, "strings": config.instrument_tuning(), "tunings": {k: v for k, v in TUNINGS.items()}}


@app.put("/api/instrument")
def api_instrument_set(body: dict):
    from ..core import TUNINGS
    tuning = body.get("tuning")
    if tuning is not None and str(tuning) not in TUNINGS:
        fail(400, "bad_tuning", "Unknown tuning")
    lefty, low_top = body.get("left_handed"), body.get("tab_low_on_top")
    config.save_instrument(tuning=tuning, left_handed=None if lefty is None else bool(lefty),
                           tab_low_on_top=None if low_top is None else bool(low_top))
    return api_instrument()


# ---------------------------------------------------------------- daily reminder
@app.get("/api/reminder")
def api_reminder():
    r = reminder.get()
    return {**r, "due": reminder.due(cfg=r)}


@app.put("/api/reminder")
def api_reminder_set(body: dict):
    return reminder.update(body.get("enabled"), body.get("time"), body.get("title"), body.get("body"))


@app.post("/api/reminder/shown")
def api_reminder_shown():
    """The page showed the reminder as a browser notification (no desktop notifier)."""
    reminder.mark_sent()
    return dict(ok=True)


@app.post("/api/reminder/test")
def api_reminder_test():
    r = reminder.get()
    sent = reminder.notify(r["title"], r["body"].replace("{left}", "0:15"))
    return dict(desktop=sent)


# ---------------------------------------------------------------- backup
@app.get("/api/backup")
def api_backup(takes: bool = False):
    from starlette.background import BackgroundTask
    fd, tmp = tempfile.mkstemp(suffix=".zip")
    try:
        with os.fdopen(fd, "wb") as f:
            backup.write(f, takes)
    except BaseException:
        os.unlink(tmp)
        raise
    return FileResponse(tmp, media_type="application/zip", filename=backup.filename(), background=BackgroundTask(os.unlink, tmp))


@app.post("/api/backup")
def api_restore(file: UploadFile = File(...)):
    quota.check((file.size or 0) + backup.unpacked_size(file.file))     # its files, and the safety copy of what's there
    with S.lock:
        if S.session and S.session.running:
            fail(409, "busy", "Stop practicing first")
        return backup.restore(file.file)


# ---------------------------------------------------------------- practice plan
@app.get("/api/plan")
def api_plan():
    return plan.get()


@app.put("/api/plan/goal")
def api_plan_goal(body: dict):
    return plan.set_weekly_goal(body.get("weekly_minutes"))


@app.put("/api/plan/categories/{cid}")
def api_plan_minutes(cid: str, body: dict):
    return plan.set_minutes(cid, body.get("minutes"))


@app.post("/api/plan/categories")
def api_plan_add(body: dict):
    return plan.add_category(body.get("name"), body.get("minutes"))


@app.delete("/api/plan/categories/{cid}")
def api_plan_remove(cid: str):
    return plan.remove_category(cid)


@app.post("/api/plan/free")
def api_plan_free(body: dict):
    """The rig sends the seconds with signal over its last `window_s` seconds. A listening session
    counts its own time, so the share of the window it was running is left out."""
    try:
        secs, window = _float(body.get("seconds")), _float(body.get("window_s"))
    except (TypeError, ValueError):
        fail(400, "bad_seconds", "Seconds must be a number")
    if secs is not None and window and window > 0:
        now = time.time()
        busy = min(1.0, S.listening_overlap(now - window, now) / window)
        secs = round(secs * (1 - busy), 1)
    elif S.session and S.session.running:
        return dict(counted=0.0)
    return dict(counted=plan.record_free_play(secs if secs is not None else body.get("seconds")))


@app.post("/api/plan/timer")
def api_plan_timer(body: dict):
    return plan.timer(str(body.get("action") or ""), body.get("category"))


# ---------------------------------------------------------------- tone rig (amp, pedals…)
@app.get("/api/rig")
def api_rig():
    return rig.get()


@app.put("/api/rig/current")
def api_rig_current(body: dict):
    rig.save_current(body.get("rig"))
    return dict(ok=True)


@app.post("/api/rig/presets")
def api_rig_preset_save(body: dict):
    return rig.save_preset(body.get("name"), body.get("rig"))


@app.put("/api/rig/favorites")
def api_rig_favorites(body: dict):
    return dict(favorites=rig.set_favorites(body.get("favorites")))


@app.get("/api/rig/irs")
def api_rig_irs():
    return rig.list_irs()


@app.post("/api/rig/irs")
def api_rig_ir_upload(file: UploadFile = File(...)):
    data = file.file.read(rig.IR_MAX_BYTES + 1)
    quota.check(len(data))
    return rig.save_ir(file.filename, data)


@app.get("/api/rig/irs/{name}")
def api_rig_ir(name: str):
    return FileResponse(rig.ir_path(name))


@app.delete("/api/rig/irs/{name}")
def api_rig_ir_delete(name: str):
    rig.delete_ir(name)
    return dict(ok=True)


@app.post("/api/rig/capture")
def rig_capture(di: UploadFile = File(...), amp: UploadFile = File(...)):
    """Fits the capture pedal from a direct recording and the same playing through an amp (experimental)."""
    import soundfile as sf

    from .. import capture

    try:
        x, sr_x = sf.read(io.BytesIO(di.file.read(50 * 1024 * 1024)))
        y, sr_y = sf.read(io.BytesIO(amp.file.read(50 * 1024 * 1024)))
    except Exception:
        fail(400, "bad_audio", "Both files must be audio recordings (WAV, FLAC or OGG)")
    try:
        return capture.fit(x, y, sr_x, sr_y)
    except capture.CaptureError as e:
        fail(400, f"capture_{e}", {"too_short": "Record at least half a second of playing",
                                    "silent": "One of the recordings is silent"}.get(str(e), str(e)))


@app.delete("/api/rig/presets/{pid}")
def api_rig_preset_delete(pid: str):
    if not rig.delete_preset(pid):
        fail(404, "no_preset", "Preset not found")
    return dict(ok=True)


# ---------------------------------------------------------------- songs
def _song_files() -> list[Path]:
    """Your songs, the newest first. Hidden files aren't songs: a Mac leaves "._name.mid" ones in its zips and USB
    drives, and a song on its way in has one too."""
    found = []
    for p in config.SONGS_DIR.iterdir():
        if p.suffix.lower() in REFERENCE_EXT and not p.name.startswith("."):
            with contextlib.suppress(OSError, UnicodeEncodeError):      # deleted meanwhile, or named in an old encoding (Linux)
                p.name.encode()
                found.append((p.stat().st_mtime, p))
    return [p for _, p in sorted(found, key=lambda x: -x[0])]


@app.get("/api/songs")
def songs():
    config.SONGS_DIR.mkdir(parents=True, exist_ok=True)
    presets = config.load()["songs"]
    out = []
    saved, mine = progress.get()["sections"], library.entries()
    own = lambda n: mine.get(f"song:{n}", {}).get("title")
    for p in _song_files():
        st = saved.get(f"song:{p.name}", {})
        readiness = None
        if st:                                        # only songs you've started tracking: reading every file is slow
            keys = [s["key"] for s in _song_sections(p.name)]
            readiness = progress.section_mastery([st.get(k, {}).get("state", "not_started") for k in keys])
        out.append(dict(name=p.name, title=own(p.name), ext=p.suffix.lower(), preset=presets.get(p.name, {}), readiness=readiness))
    if service():                       # kept in your browser, held here while you use them
        from .. import private_songs
        have = {s["name"] for s in out}
        for n in private_songs.names():
            if n not in have:
                st = saved.get(f"song:{n}", {})
                readiness = None
                if st:
                    keys = [s["key"] for s in _song_sections(n)]
                    readiness = progress.section_mastery([st.get(k, {}).get("state", "not_started") for k in keys])
                out.append(dict(name=n, title=own(n), ext=Path(n).suffix.lower(), preset=presets.get(n, {}), readiness=readiness,
                                private=True))
    return out


@app.post("/api/songs/private")
def private_song_put(file: UploadFile = File(...)):
    """A score kept in your browser, handed over to be used now: held in memory, never saved (web service)."""
    from .. import private_songs
    if not service():
        fail(404, "not_a_service", "Songs kept in the browser exist only in the web service")
    data = file.file.read(private_songs.MAX_BYTES + 1)
    return dict(name=private_songs.put(kept_name(file.filename), data))


@app.delete("/api/songs/private/{name}")
def private_song_forget(name: str):
    from .. import private_songs
    if not service():
        fail(404, "not_a_service", "Songs kept in the browser exist only in the web service")
    private_songs.forget(name)
    return dict(ok=True)


def _song_sections(name: str) -> list[dict]:
    """A song's sections from its file (Guitar Pro markers); without markers, the whole song is one section."""
    from .. import songfacts

    f = songfacts.facts(song_path(name))
    return f["sections"] or [{"name": "Whole song", "key": "Whole song", "from": 1, "to": None}]


@app.get("/api/songs/{name}/audio")
def song_audio(name: str):
    """The song's recording itself (audio references only), to listen to it slower."""
    p = song_path(name)
    if p.suffix.lower() not in AUDIO_EXT:
        fail(404, "not_audio", f"'{name}' is not a recording")
    return FileResponse(p)


@app.get("/api/songs/{name}/facts")
def song_facts(name: str):
    from .. import songfacts

    p = song_path(name)
    f = songfacts.facts(p)
    mine = library.entry(f"song:{p.name}")
    f = dict(f, title=mine.get("title") or f["title"], artist=mine.get("artist") or f["artist"], file_title=f["title"],
             file_artist=f["artist"], tags=mine.get("tags", []), favorite=mine.get("favorite", False))
    q = " ".join(x for x in [f.get("title"), f.get("artist")] if x)
    return dict(f, name=name, video=progress.get()["tutorials"].get(f"song:{name}"),
                tone=config.load()["songs"].get(_safe_name(name), {}).get("tone"),
                searches=dict(lesson=f"{q} guitar lesson", backing=f"{q} backing track", guitar=f"{q} guitar only"))


@app.get("/api/songs/{name}/theory")
def song_theory(name: str, track: str | None = None):
    """The song's key, the chords of the key it uses, the main progression and a bar-by-bar reading."""
    from .. import songtheory

    try:
        ref = _load(RefOptions(path=song_path(name), track=track or None))
    except ReferenceError as e:
        fail(400, e.code, str(e))
    return songtheory.analyze(ref)


@app.get("/api/songs/{name}/sections")
def song_sections_get(name: str):
    saved = progress.get()["sections"].get(f"song:{name}", {})
    secs = [dict(s, state=saved.get(s["key"], {}).get("state", "not_started"), bpm=saved.get(s["key"], {}).get("bpm"),
                 preset=saved.get(s["key"], {}).get("preset")) for s in _song_sections(name)]
    return dict(sections=secs, states=list(progress.SECTION_STATES), mastery=progress.section_mastery([s["state"] for s in secs]))


@app.post("/api/songs/{name}/sections")
def song_sections_set(name: str, body: dict):
    if str(body.get("key")) not in {s["key"] for s in _song_sections(name)}:
        fail(400, "bad_section", "That song has no such section")
    try:
        progress.set_section(f"song:{name}", body["key"], body.get("state"), _float(body.get("bpm")), body.get("preset"))
    except ValueError as e:
        fail(400, str(e), "Invalid state or tempo (20–300 BPM)" if str(e) == "bad_bpm" else "Invalid state or tone")
    return song_sections_get(name)


@app.post("/api/songs/{name}/video")
def song_video(name: str, body: dict):
    """Pins (or clears, with an empty url) a video for a song."""
    song_path(name)
    url = str(body.get("url") or "").strip()
    if url and not url.startswith(("http://", "https://")):
        fail(400, "bad_url", "A link starts with http:// or https://")
    progress.pin_tutorial(f"song:{name}", url or None)
    return dict(video=url or None)


# ---------------------------------------------------------------- setlists
SETLIST_ERRORS = {"no_setlist": "Setlist not found", "empty_name": "Give the setlist a name", "long_name": "Use 80 characters or fewer",
                  "duplicate_name": "There's already a setlist with that name"}


def _setlist_view(s: dict) -> dict:
    from .. import setlists

    saved = progress.get()["sections"]
    items = []
    for it in s["items"]:
        row = dict(it, tuning=setlists.tuning_of(it))
        if it["kind"] == "chart":
            try:
                c = catalog.get_chart(it["id"])
                keys = [x["key"] for x in catalog.chart_sections(c)]
                st = saved.get(it["id"], {})
                row.update(title=c["title"], bpm=c["bpm"], exists=True,
                           readiness=progress.section_mastery([st.get(k, {}).get("state", "not_started") for k in keys]) if keys else None)
            except catalog.CatalogError:
                row.update(title=it["id"], exists=False)
        else:
            here = comeback.exists(f"song:{it['id']}")             # in your folder, or in this browser (web service)
            st = saved.get(f"song:{it['id']}", {})
            keys = [x["key"] for x in _song_sections(it["id"])] if st and here else []
            row.update(title=library.title(f"song:{it['id']}") or it["id"], exists=here,
                       readiness=progress.section_mastery([st.get(k, {}).get("state", "not_started") for k in keys]) if keys else None)
        items.append(row)
    return dict(s, items=items, warnings=setlists.warnings(s["items"]))


@app.get("/api/setlists")
def setlists_all():
    from .. import setlists

    return [_setlist_view(s) for s in setlists.all_lists()]


@app.post("/api/setlists")
def setlists_create(body: dict):
    from .. import setlists

    try:
        return _setlist_view(setlists.create(body.get("name", "")))
    except setlists.SetlistError as e:
        fail(400, str(e), SETLIST_ERRORS.get(str(e), str(e)))


@app.get("/api/setlists/{sid}")
def setlists_get(sid: str):
    from .. import setlists

    try:
        return _setlist_view(setlists.get(sid))
    except setlists.SetlistError as e:
        fail(404, str(e), "Setlist not found")


@app.put("/api/setlists/{sid}")
def setlists_update(sid: str, body: dict):
    from .. import setlists

    try:
        return _setlist_view(setlists.update(sid, body.get("items"), body.get("name"), body.get("note")))
    except setlists.SetlistError as e:
        fail(404 if str(e) == "no_setlist" else 400, str(e), SETLIST_ERRORS.get(str(e), "Invalid setlist"))


@app.get("/api/setlists/{sid}/assignment")
def setlist_assignment(sid: str, note: str = ""):
    """The setlist as an assignment file (with your note and your own charts inside), to send to a student."""
    from .. import assignment, setlists

    try:
        data = assignment.export(sid, note)
    except setlists.SetlistError as e:
        fail(404, str(e), "Setlist not found")
    fname = re.sub(r"[^\w\-]+", "-", data["name"], flags=re.ASCII).strip("-").lower() or "assignment"   # headers are Latin-1
    return Response(json.dumps(data, ensure_ascii=False, indent=1), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{fname}.guitarr.json"'})


@app.post("/api/assignments")
def assignment_import(body: dict):
    """Imports an assignment file: a new setlist with the teacher's note and charts."""
    from .. import assignment

    try:
        r = assignment.import_(body)
    except assignment.AssignmentError as e:
        code = str(e).split(":")[0]
        fail(400, code, {"not_assignment": "That file isn't a guitarr assignment"}.get(code, str(e)))
    return dict(r, setlist=_setlist_view(r["setlist"]))


@app.delete("/api/setlists/{sid}")
def setlists_delete(sid: str):
    from .. import setlists

    try:
        setlists.delete(sid)
    except setlists.SetlistError as e:
        fail(404, str(e), "Setlist not found")
    return dict(ok=True)


@app.post("/api/songs")
def upload_song(file: UploadFile = File(...)):
    from ..importers import MAX_BYTES, looks_like_tab

    name = kept_name(file.filename)
    config.SONGS_DIR.mkdir(parents=True, exist_ok=True)
    if Path(name).suffix.lower() == ".txt":                # a text tab: keep it as .tab
        text = file.file.read(MAX_BYTES + 1).decode("utf-8", errors="replace")
        if not looks_like_tab(text):
            fail(400, "bad_format", "That text file doesn't look like a tablature")
        name = Path(name).stem + ".tab"
        file.file, file.size = io.BytesIO(text.encode()), len(text.encode())
    if Path(name).suffix.lower() not in REFERENCE_EXT:
        fail(400, "bad_format", "Unsupported format: upload MIDI, Guitar Pro, MusicXML, a text tab or audio")
    return dict(name=_save_upload(file, config.SONGS_DIR / name).name)


@app.post("/api/demo")
def make_demo():
    from ..demo import main as demo_main

    out = demo_main(config.HOME / "demo")
    config.SONGS_DIR.mkdir(parents=True, exist_ok=True)
    config.TAKES_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy(out / "reference.mid", config.SONGS_DIR / "demo-reference.mid")
    shutil.copy(out / "take.wav", config.TAKES_DIR / "demo-take.wav")
    return dict(song="demo-reference.mid", take="demo-take.wav")


@app.get("/api/songs/{name}/tracks")
def tracks(name: str):
    p = song_path(name)
    try:
        return list_tracks(p)
    except ReferenceError as e:
        fail(400, e.code, str(e))
    except Exception:                       # whatever is wrong inside the file
        fail(400, "unreadable", "That file can't be read, or has no notes")


@app.get("/api/songs/{name}/band")
def song_band(name: str):
    """Every instrument of a MIDI or Guitar Pro file and when each one plays."""
    from .. import band

    try:
        return band.describe(_band_song(name))
    except ReferenceError as e:
        fail(400, e.code, str(e))


@app.get("/api/songs/{name}/band.mid")
def song_band_midi(name: str, track: int | None = None, sound: str | None = None, without: int | None = None, speed: float = 1.0):
    """The song with one channel per instrument, for the page to play; `sound` changes what `track` sounds like, and
    `without` and `speed` are for mixing a take with the rest."""
    from fastapi.responses import Response

    from .. import band

    try:
        return Response(band.whole_midi(_band_song(name), track, sound, without, min(2.0, max(0.25, speed))), media_type="audio/midi")
    except ReferenceError as e:
        fail(400, e.code, str(e))


def _band_song(name: str) -> Path:
    from ..reference import GP_EXT, MIDI_EXT

    p = song_path(name)
    if p.suffix.lower() not in MIDI_EXT | GP_EXT:
        fail(404, "not_midi", f"'{name}' is not a MIDI or Guitar Pro file")
    return p


def _level_view(body: dict, ref) -> dict | None:
    """Of an easier version: which one it is and how many of the song's strokes it keeps."""
    if not body.get("level") or not body.get("song"):
        return None
    opts, ctx = ref_options(body)
    whole = simplify.count(ref_from(dict(body, level=None)))
    return dict(now=simplify.NAMES[ctx.get("level", 3)], kept=simplify.count(ref), of=whole)


@app.post("/api/preview")
def preview(body: dict):
    """The part as tab. With `until_bar`, placed inside the whole song: from bar 1 to that one, rests included."""
    ref = ref_from(body)
    return dict(lane(ref, _int(body.get("until_bar"))), level=_level_view(body, ref))


def lane(ref, until: int | None = None) -> dict:
    """A part as the page draws it."""
    g = ref.grid
    last_bar = g.bar_index(max(n.start for n in ref.notes))
    first_bar = own_first = g.bar_index(ref.notes[0].start)
    if until:
        first_bar, last_bar = min(1, first_bar), max(last_bar, min(until, last_bar + 2000))
    whole = ref.all_notes or ref.notes
    beat0, beat1 = round(g.beat_pos(g.bar_time(first_bar))), round(g.beat_pos(g.bar_time(last_bar + 1)))
    return dict(
        name=ref.name, track=ref.track, tuning=ref.tuning, first_bar=first_bar, last_bar=last_bar,
        song_bars=[first_bar, last_bar] if until else [g.bar_index(min(n.start for n in whole)), g.bar_index(max(n.start for n in whole))],
        lead=round(g.beat_pos(g.bar_time(own_first))) - beat0,      # beats before the part comes in
        beats=[round(g.beat_time(k), 3) for k in range(beat0, beat1 + 1)],
        program=ref.program,
        notes=[dict(s=round(n.start, 3), e=round(n.end, 3), p=n.pitch, r=round(ring, 3), v=round(n.amp, 2), string=n.string, fret=n.fret, label=n.label, marks=n.marks, id=n.id)
               for n, ring in zip(ref.notes, ring_ends(ref))],
        muted=[dict(s=round(n.start, 3), string=n.string) for n in ref.muted if n.string],
        downbeats=[round(g.bar_time(b), 3) for b in range(first_bar, last_bar + 2)],
        bpm=round(60 / g.beat_len(ref.notes[0].start), 1),
    )


@app.post("/api/presets")
def save_preset(body: dict):
    song = _safe_name(body.get("song") or "")
    kw = {k: body.get(k) for k in config.SONG_KEYS}
    for k in ("transpose", "start_bar", "end_bar", "beats_per_bar"):
        kw[k] = _int(kw[k])
    for k in ("speed", "bpm", "first_beat"):
        kw[k] = _float(kw[k])
    kw["track"] = kw["track"] or None
    with config.editing():
        data = config.load()
        tone = data["songs"].get(song, {}).get("tone")           # set on the song's page: practice settings don't touch it
        data["songs"][song] = {k: v for k, v in kw.items() if v is not None} | ({"tone": tone} if tone else {})
        config.save(data)
    return data["songs"][song]


@app.post("/api/songs/{name}/tone")
def song_tone(name: str, body: dict):
    """The rig sound for a song (a factory preset id), offered when you practice it; empty clears it."""
    song_path(name)
    tone = str(body.get("tone") or "").strip()
    if tone and not re.fullmatch(r"[a-z0-9_]{1,40}", tone):
        fail(400, "bad_tone", "Unknown sound")
    with config.editing():
        data = config.load()
        entry = data["songs"].setdefault(_safe_name(name), {})
        if tone:
            entry["tone"] = tone
        else:
            entry.pop("tone", None)
        config.save(data)
    return dict(tone=tone or None)


# ---------------------------------------------------------------- takes / analysis
@app.get("/api/takes")
def takes():
    config.TAKES_DIR.mkdir(parents=True, exist_ok=True)
    from .. import takeclick
    from .. import takes as takes_
    return [dict(name=p.name, size=p.stat().st_size, mtime=p.stat().st_mtime, **takeclick.info(p))
            for p in sorted(takes_.files(), key=lambda p: -p.stat().st_mtime)]


@app.get("/api/takes/usage")
def takes_usage():
    from .. import takes as takes_
    return dict(takes_.usage(), space=quota.usage())      # space: your quota as a web service


@app.post("/api/takes/cleanup")
def takes_cleanup(body: dict):
    from .. import takes as takes_
    with S.lock:
        if S.session and S.session.running:
            fail(409, "busy", "Stop practicing first")
        return takes_.cleanup(body.get("days"))


_naming = threading.Lock()      # two uploads with one name don't both find it free


def _save_upload(file: UploadFile, path: Path) -> Path:
    """Keeps an uploaded file, within the user's quota (web service). When there's another one with its name, this one
    gets a number: phones call every recording the same."""
    quota.check(file.size or 0)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f".{uuid.uuid4().hex}.part")      # a file with that name stays until this one is whole
    try:
        with open(part, "wb") as f:
            shutil.copyfileobj(file.file, f)
        quota.check()
        with _naming:
            if path.exists() and not filecmp.cmp(part, path, shallow=False):
                path = path.with_name(trash.free_name(path.parent, path.name))
            part.replace(path)
    finally:
        part.unlink(missing_ok=True)
    return path


def _store_take(file: UploadFile) -> str:
    return _save_upload(file, config.TAKES_DIR / kept_name(file.filename)).name


@app.post("/api/takes")
def upload_take(file: UploadFile = File(...)):
    return dict(name=_store_take(file))


@app.post("/api/analyze")
def analyze(options: str = Form(...), take: UploadFile | None = File(None)):
    try:
        body = json.loads(options)
    except ValueError:
        body = None
    if not isinstance(body, dict):
        fail(400, "bad_request", "The options can't be read")
    tname = _store_take(take) if take is not None and take.filename else take_path(body.get("take") or "").name
    # transcribing the take takes a while: a job (the page waits for its result), except against a song kept in
    # the browser, which only this process holds: then here
    if service() and not _kept_in_browser(body.get("song")):
        raise jobs.JobPending(jobs.enqueue("analyze", dict(body=body, take=tname)))
    return _analyze(body, tname)


def _kept_in_browser(name) -> bool:
    from .. import private_songs
    return bool(name) and not (config.SONGS_DIR / Path(str(name)).name).exists() \
        and private_songs.path(str(name)) is not None


@jobs.handler("analyze")
def _analyze_job(args: dict) -> dict:
    return _analyze(args["body"], args["take"])


def _analyze(body: dict, tname: str) -> dict:
    from ..analysis import FileOptions, analyze_take

    tpath = take_path(tname)
    ref = ref_from(body)
    msgs: list[str] = []
    try:
        res, _ = analyze_take(ref, tpath, FileOptions(
            transpose=_int(body.get("transpose")) or 0,
            timing_tol=(_float(body.get("timing_tol_ms")) or 60) / 1000), log=msgs.append)
    except (ReferenceError, ValueError) as e:
        fail(400, getattr(e, "code", "analysis"), str(e))
    res["messages"] = [m.strip() for m in msgs if m.strip().startswith("⚠")]
    res["take_name"] = tpath.name
    from .. import takeclick
    res["take_info"] = takeclick.info(tpath)
    history.save(res, _section(body))
    res["award"] = dict(xp=progress.add_practice(res["summary"].get("score"), "take_analysis"))
    return res


# ---------------------------------------------------------------- live
@app.post("/api/live/start")
def live_start(body: dict):
    from ..session import LiveOptions, LiveSession

    with S.lock:
        if S.session and S.session.running:
            fail(409, "busy", "A session is already running")
        if S.tuner:
            S.tuner.stop()
        ropts, ctx = ref_options(body)
        try:
            ref = _load(ropts)
        except ReferenceError as e:
            fail(400, e.code, str(e))
        a = audio_settings()
        sim = take_path(body["simulate"]) if body.get("simulate") else None
        # the guitar is in the browser: it streams the audio to /ws/stream (attach) once this returns
        browser = sim is None and (service() or body.get("input") == "browser")
        sr = _int(body.get("sr"))
        if browser and not (sr and 8000 <= sr <= 192000):
            fail(400, "bad_sample_rate", "Send the browser's sample rate (sr)")
        mode = ctx.get("mode") or body.get("mode", "wait")
        speed = ctx.get("speed") or max(0.1, min(4.0, _float(body.get("speed")) or 1.0))
        chart = ropts.chart is not None
        try:
            rec = for_session(body, browser, a.get("output_device")) if mode == "tempo" and not sim and ctx["type"] == "practice" else None
        except AudioError as e:
            fail(400, e.code, str(e))
        opts = LiveOptions(
            mode=mode, speed=speed,
            device=a.get("device"), channel=a.get("channel") or 1, output_device=a.get("output_device"),
            samplerate=a.get("samplerate"), click=body.get("click", True) or rec is not None, record=rec,
            count_in=_int(body.get("count_in")),
            latency_ms=latency.for_browser(body.get("input_name"), _float(body.get("latency_ms")) or 0.0) if browser
            else (a.get("latency_ms") or 0.0),
            gate_db=a["gate_db"] if a.get("gate_db") is not None else -50.0,
            sensitivity=a.get("sensitivity") or 1.0, loop=bool(body.get("loop")) and ctx["type"] in ("practice", "fix"),
            trainer=bool(body.get("trainer")) and mode == "tempo" and ctx["type"] in ("practice", "fix"),
            speed_step=(_float(body.get("speed_step")) or 5) / 100, target=_float(body.get("target")) or 90,
            max_speed=(_float(body.get("max_speed")) or 100) / 100,
            legato=body.get("legato", not chart) and not chart,
            count_extras=not chart, transpose=_int(body.get("transpose")) or 0,
            simulate=sim, fast=bool(body.get("fast")) and sim is not None,
            memory=bool(body.get("memory")) and ctx["type"] == "practice", backing=bool(body.get("backing")) and chart, hold=ctx.get("hold", 1.0),
            hum_hz=None if sim else a.get("hum_hz"),
            improv_key=ctx.get("key", "A"), improv_scale=ctx.get("scale", "minor_pentatonic"),
            # swing is felt, not measured: a swung chart gets a wider timing window
            chord_thr=guitars.chord_thr(), one=ctx["type"] == "teach",
            timing_tol=0.09 if chart and (ropts.chart or {}).get("swing") else 0.06,
        )
        section = _section(body)
        what = f"chart:{body['chart']}" if body.get("chart") else f"song:{_safe_name(body['song'])}" if body.get("song") else None
        spot = dict(track=body.get("track") or None, start_bar=_int(body.get("start_bar")), end_bar=_int(body.get("end_bar")), mode=mode)
        if ctx["type"] == "practice" and what:
            ctx.update(ref=what, track=spot["track"], start_bar=spot["start_bar"], end_bar=spot["end_bar"])
        try:
            sess = LiveSession(ref, opts, src=StreamSource(sr) if browser else None)
        except AudioError as e:
            fail(400, e.code, str(e))
        try:
            if rec:
                get_ready(rec, sess)
            if not body.get("simulate"):
                plan.pause_timer()      # it started: the session counts its own time
            if ctx["type"] == "practice" and what and not opts.simulate:
                library.started(what, speed=speed, **spot)
        except BaseException:
            sess.src.stop()             # it won't start: the input doesn't stay open
            raise
        if ctx["type"] == "teach":
            sess.opts.save_dir = None                 # only the strum is kept, not a take
        S.session, S.ctx, S.final, S.saved = sess, ctx, None, None
        span = [time.time(), None]
        S.listened = [x for x in S.listened if x[1] is None or x[1] > span[0] - 600] + [span]

        def run():
            try:
                rep = sess.run()
                if ctx["type"] == "practice" and ctx.get("level", 3) < 3:        # (a dictation's level is another thing)
                    rep["reference"]["level"] = simplify.NAMES[ctx["level"]]
                if ctx["type"] == "practice" and rep["summary"]["judged"] and not opts.simulate:
                    saved = history.save(rep, section)
                    if S.session is sess:           # not over a session you started meanwhile
                        S.saved = saved
                    if what:
                        library.finished(what, report=rep, **spot)
                        if ctx.get("grow") and section is None:
                            rep["level"] = library.grow(what, spot["track"], rep)
                        if (rep.get("memory") or {}).get("done") and ctx.get("level", 3) == 3:
                            library.by_heart(what, spot["track"], sess.follower.memory.bars[0], sess.follower.memory.bars[-1], section is None)
                            comeback.learned_bars(what, spot["track"], sess.follower.memory.bars[0], sess.follower.memory.bars[-1], rep["reference"]["name"])
                if ctx["type"] == "teach":
                    rep["teach"] = _teach(sess, ctx)
                rep["award"] = progress.on_session(ctx, rep)
                if ctx["type"] == "fix" and not opts.simulate:
                    rep["fix"] = library.repaired(what, ctx["spot"], rep)
                    if rep["fix"]["done"]:            # fixed: it comes back, so it stays fixed
                        inside = [sess.grid.bar_index(e.time) for e in sess.events]
                        comeback.learned_bars(what, spot["track"], min(inside), max(inside), rep["reference"]["name"])
                if ctx and ctx.get("type") == "exercise":
                    rep["award"]["next"] = catalog.next_step(ctx["lesson"], ctx["exercise"], rep["award"], progress.get())
                rep["award"]["practice_s"] = plan.record_session(ctx, rep)
                rep["context"] = ctx
                if S.session is sess:
                    S.final = rep
            except Exception as e:  # kept in sess.error for the UI
                full = isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.EDQUOT)
                sess.error_code = "disk_full" if full else getattr(e, "code", None) or "session_failed"
                sess.error = str(e)
                if sess.error_code == "session_failed":
                    _log_error(None, e)
                    traceback.print_exc()
            finally:
                span[1] = time.time()

        sess.running = True             # now, not once the thread runs: the browser may attach before that
        S.thread = threading.Thread(target=config.in_this_context(run), daemon=True)
        S.thread.start()
        if sess.remote:                 # a browser that never sends audio doesn't keep it busy
            _later(15, lambda: sess.src.n or sess.stop())
        if ctx["type"] in ("drill", "neck"):  # the chord-change minute and the neck game stop by themselves
            _later(ctx["seconds"] + 1.5, sess.stop)
    return dict(ok=True, session=sess.id, events=len(sess.events), context=ctx, stream=sess.remote,
                grid_bpm=round(60 / ref.grid.beat_len(ref.notes[0].start), 1))


def _teach(sess, ctx: dict) -> dict:
    """Keeps the strum you were asked for: {kept, heard: ok | wrong | nothing}."""
    if sess.judged_at is None:
        return dict(kept=False, heard="nothing")
    at = sess.judged_at + sess.opts.latency_ms / 1000
    ear.keep(ctx["asked"], ctx["played"], ear.around(sess, at), sess.sr)
    return dict(kept=True, heard="ok" if sess.events[0].status == "ok" else "wrong")


@app.post("/api/live/dispute")
def live_dispute(body: dict):
    """"I played it right": keeps the audio of one of the mistakes of the session that just ended, to fit the judge to
    your guitar, and stops counting it among what to work on."""
    sess, rep, i = S.session, S.final, _int(body.get("issue"))
    issues = (rep or {}).get("issues") or []
    if not sess or not rep or rep.get("simulated") or i is None or not 0 <= i < len(issues):
        fail(404, "no_session", "That session isn't there any more")
    it = issues[i]
    if it["type"] not in ("wrong", "missed", "fixed") or it.get("at") is None:
        fail(400, "nothing_heard", "There's no sound of that one")
    if not it.get("disputed"):
        clip = ear.around(sess, it["at"])
        if not len(clip):                         # its take was deleted meanwhile
            fail(400, "nothing_heard", "There's no sound of that one")
        plain = not sess.ref.capo and not sess.opts.transpose
        ear.keep(it["label"] if plain else f"{it['label']}-moved", it["label"], clip, sess.sr)
        it["disputed"] = True
        if S.saved is not None:
            history.dispute(S.saved, i)
    return ear.view()


@app.post("/api/live/hint")
def live_hint():
    """A hint for the note or chord you're on: where to play it. Each request is counted with the result."""
    sess, ctx = S.session, S.ctx
    if not sess or not ctx or ctx.get("type") != "exercise":
        fail(404, "no_session", "No exercise is listening")
    ctx["hints"] = ctx.get("hints", 0) + 1
    snap = sess.snapshot()
    cur = next((e for e in snap["lane"] if e["current"]), None)
    if cur is None:
        return dict(hints=ctx["hints"], hint=None)
    tab = [list(x) for x in cur.get("tab") or []]
    return dict(hints=ctx["hints"], hint=dict(label=cur["label"], tab=tab))


@app.post("/api/live/stop")
def live_stop():
    sess, th = S.session, S.thread
    if not sess:
        fail(404, "no_session", "No session")
    sess.stop()
    if th:
        th.join(5)
    return dict(report=S.final or sess.report, error=sess.error)


@app.get("/api/live/state")
def live_state():
    if not S.session:
        return dict(active=False)
    return dict(active=True, session=S.session.id, state=S.session.snapshot(), report=S.final, context=S.ctx)


@app.websocket("/ws/live")
async def ws_live(ws: WebSocket):
    await ws.accept()
    sent = failed = None
    try:
        while True:
            sess, final = S.session, S.final
            if sess is not None:
                await ws.send_json(dict(type="state", session=sess.id, state=sess.snapshot(), context=S.ctx))
                if final is not None and sent is not final:
                    sent = final
                    await ws.send_json(dict(type="report", session=sess.id, report=final))
                if sess.error and not sess.running and failed is not sess:      # once, not on every turn
                    failed = sess
                    await ws.send_json(dict(type="error", session=sess.id, error=sess.error, code=sess.error_code))
            await asyncio.sleep(0.05)
    except (WebSocketDisconnect, RuntimeError):
        pass


# ---------------------------------------------------------------- audio from the browser
STREAM_HEADER = 8      # each binary frame: uint64 LE index of its first sample, then float32 LE samples
STREAM_RECONNECT_S = 10    # a practice session waits this long for a browser whose connection dropped


def _push_frame(src: StreamSource, b: bytes) -> None:
    if len(b) > STREAM_HEADER and (len(b) - STREAM_HEADER) % 4 == 0:
        src.push(int.from_bytes(b[:STREAM_HEADER], "little"), np.frombuffer(b, "<f4", offset=STREAM_HEADER))


def _wants_browser(ws: WebSocket) -> bool:
    """The tuner and the signal check listen to this browser's input (always, as a web service)."""
    return not ws.query_params.get("simulate") and (service() or ws.query_params.get("input") == "browser")


async def _browser_source(ws: WebSocket) -> StreamSource:
    """The first message of a browser input: {"type": "start", "sr"}; binary frames follow."""
    first = await ws.receive_json()
    if not isinstance(first, dict):
        first = {}
    sr = _int(first.get("sr"))
    if first.get("type") != "start" or not sr or not 8000 <= sr <= 192000:
        raise CodedError("bad_start", "Send a start message with the sample rate first")
    return StreamSource(sr)


async def _send_readings(ws: WebSocket, th: threading.Thread, reading, every: float, src) -> None:
    """Sends reading() every `every` seconds while the thread listens; a browser's frames are taken
    in between (`src` a StreamSource). Returns when the thread ends or the browser leaves."""
    recv = None
    try:
        while th.is_alive():
            await ws.send_json(reading())
            if not isinstance(src, StreamSource):
                await asyncio.sleep(every)
                continue
            deadline = time.monotonic() + every
            while (left := deadline - time.monotonic()) > 0:
                if recv is None:
                    recv = asyncio.ensure_future(ws.receive())   # kept across turns: cancelling it could lose a frame
                done, _ = await asyncio.wait({recv}, timeout=left)
                if not done:
                    break
                msg, recv = recv.result(), None
                if msg["type"] == "websocket.disconnect":
                    return
                if msg.get("bytes") is not None:
                    _push_frame(src, msg["bytes"])
        if src.lost:
            gone = src.lost_error()
            await ws.send_json(dict(error=dict(code=gone.code, message=str(gone))))
    finally:
        if recv is not None:
            recv.cancel()


def _probe_session(first: dict, sr: int):
    """The LiveSession of a probe (/ws/stream's "start"): its reference loaded, the settings read."""
    from ..session import LiveOptions, LiveSession

    ropts, ctx = ref_options(first)
    try:
        ref = _load(ropts)
    except ReferenceError as e:
        raise CodedError(e.code, str(e))
    except jobs.JobPending:
        raise CodedError("preparing", "This recording is still being transcribed; try again in a while")
    a = audio_settings()
    chart = ropts.chart is not None
    opts = LiveOptions(
        mode=ctx.get("mode") or first.get("mode", "wait"),
        speed=ctx.get("speed") or _float(first.get("speed")) or 1.0,
        latency_ms=_float(first.get("latency_ms")) or 0.0, click=bool(first.get("click")),
        gate_db=a["gate_db"] if a.get("gate_db") is not None else -50.0, sensitivity=a.get("sensitivity") or 1.0,
        legato=not chart, count_extras=not chart, transpose=_int(first.get("transpose")) or 0,
        timing_tol=0.09 if chart and (ropts.chart or {}).get("swing") else 0.06,
    )
    return LiveSession(ref, opts, src=StreamSource(sr))


@app.websocket("/ws/stream")
async def ws_stream(ws: WebSocket):
    """The guitar captured in the browser, graded here with the same listener.

    The first message is either
    - {"type": "attach"}: feed the session /api/live/start just opened with input "browser"
      (state and report come as usual through /ws/live and /api/live/stop), or
    - {"type": "start", "sr", "song" | "chart", "mode", "speed", "latency_ms", "click"}: a probe
      session of its own, with "state" (~20 per second) and a final "report" with the measurements
      (CPU per second of audio). A probe records no progress, history or practice time.
    Then binary frames (see STREAM_HEADER), and {"type": "stop"} to finish; {"type": "ping", "t"} is
    answered with a pong. The clicks to play come as {"type": "clicks", "clicks": [[t, accent]...]},
    in seconds of the stream (sample index / sr), appended as the session schedules them; with "backing"
    the bass & drums likewise as {"type": "backing", "items": [[t, "kick" | "snare" | "hat" | "bass:<midi>"]...]},
    and the original recording as one item, "rec:<speed>" (GET /api/live/record/rec:<speed>)."""
    await ws.accept()
    probe = False
    try:
        first = await ws.receive_json()
        if not isinstance(first, dict):
            first = {}
        if first.get("type") == "attach" and first.get("to") == "calibrate":
            sess = None
            src = S.calib_src
            if not (src and S.calib.get("running")) or src.n:
                raise CodedError("no_session", "No calibration is waiting for audio from the browser")
        elif first.get("type") == "attach":
            sess = S.session
            if not (sess and sess.running and sess.remote) or getattr(sess.src, "attached", False):
                raise CodedError("no_session", "No session is waiting for audio from the browser")
            src = sess.src
            src.attached = True          # first time, or back after the connection dropped
        elif first.get("type") == "start":
            probe = True
            sr = _int(first.get("sr"))
            if not sr or not 8000 <= sr <= 192000:
                raise CodedError("bad_start", "Send a start message with the sample rate first")
            sess = await asyncio.to_thread(_probe_session, first, sr)     # loads the song: off the event loop
            src = sess.src
        else:
            raise CodedError("bad_start", "Send a start message with the sample rate first")
    except CodedError as e:
        await ws.send_json(dict(type="error", detail=dict(code=e.code, message=str(e))))
        await ws.close()
        return
    except HTTPException as e:
        await ws.send_json(dict(type="error", detail=e.detail))
        await ws.close()
        return
    except (WebSocketDisconnect, RuntimeError, ValueError):
        return
    sr = src.sr
    out: dict = {}
    if probe:
        def run():
            t0 = time.thread_time()
            try:
                out["report"] = sess.run()
            except Exception as e:  # sent to the browser below
                sess.error = sess.error or str(e)
            out["cpu_s"] = time.thread_time() - t0
        th = threading.Thread(target=config.in_this_context(run), daemon=True)
        th.start()
        alive = th.is_alive
    elif sess is None:          # a calibration: it plays its own clicks (POST /api/calibrate gave them)
        th = None
        calib = S.calib
        alive = lambda: calib.get("running")
    else:
        th = None
        alive = lambda: sess.running or sess.report is None and sess.error is None

    def metrics() -> dict:
        heard = sess.rec.n / sr
        return dict(heard_s=round(heard, 3), received_s=round(src.n / sr, 3), gaps=src.overflows,
                    cpu_s=round(out.get("cpu_s", 0.0), 3),
                    cpu_per_audio_s=round(out["cpu_s"] / heard, 4) if "cpu_s" in out and heard else None)

    backing_on = bool(sess and (sess.opts.backing or sess.opts.record) and sess.use_click)

    async def send_updates():
        sent = sent_b = 0
        while alive():
            clicks = list(getattr(sess.follower, "clicks", None) or []) if sess else []
            if len(clicks) > sent:
                await ws.send_json(dict(type="clicks", clicks=[[round(t, 4), bool(a)] for t, a in clicks[sent:]], **{"from": sent}))
                sent = len(clicks)
            backing = list(getattr(sess.follower, "backing", None) or []) if backing_on else []
            if len(backing) > sent_b:        # bass & drums for a chart: played by the browser like the clicks
                await ws.send_json(dict(type="backing", items=[[round(t, 4), k] for t, k in backing[sent_b:]], **{"from": sent_b}))
                sent_b = len(backing)
            if probe:
                await ws.send_json(dict(type="state", state=sess.snapshot(), metrics=metrics()))
            await asyncio.sleep(0.05)
        if not probe:
            await ws.send_json(dict(type="ended"))

    sender = asyncio.create_task(send_updates())
    recv = None
    stopped = False

    def _dropped() -> bool:
        """Gone without a "stop" while a practice session still runs (the socket closed, or sending to it failed)."""
        return sess is not None and not probe and getattr(src, "attached", False) and not stopped and alive()

    try:
        await ws.send_json(dict(type="ready", events=len(sess.events) if sess else 0, source=src.name, sr=sr))
        while alive() and not sender.done():
            if recv is None:
                recv = asyncio.ensure_future(ws.receive())     # kept across turns: cancelling it could lose a frame
            done, _ = await asyncio.wait({recv}, timeout=0.5)
            if not done:
                continue
            msg, recv = recv.result(), None
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                _push_frame(src, msg["bytes"])
                continue
            m = json.loads(msg.get("text") or "{}")
            if not isinstance(m, dict):
                continue
            if m.get("type") == "stop":
                stopped = True
                break
            if m.get("type") == "ping":
                await ws.send_json(dict(type="pong", t=m.get("t")))
        if _dropped():
            return                       # see finally
        src.end()           # what was heard is graded; the session ends with it
        if probe:
            await asyncio.to_thread(th.join, 30)
            sender.cancel()
            if sess.error:
                await ws.send_json(dict(type="error", detail=dict(code=sess.error_code or "session_failed", message=sess.error)))
            else:
                await ws.send_json(dict(type="report", report=out.get("report"), metrics=metrics()))
        else:
            await asyncio.wait_for(sender, timeout=30)
        await ws.close()
    except (WebSocketDisconnect, RuntimeError, ValueError, asyncio.TimeoutError):
        pass
    finally:
        sender.cancel()
        if recv is not None:
            recv.cancel()
        if _dropped():                   # the session waits a moment for the browser to attach again
            src.attached = False
            src.drops = n = getattr(src, "drops", 0) + 1            # dropping again gets its own wait
            _later(STREAM_RECONNECT_S, lambda: src.attached or src.drops != n or src.end())
        else:
            src.end()
        if probe:
            sess.stop()


# ---------------------------------------------------------------- tuner
@app.websocket("/ws/tuner")
async def ws_tuner(ws: WebSocket):
    from ..tuner import Tuner

    await ws.accept()
    if S.session and S.session.running:
        await ws.send_json(dict(error=dict(code="busy", message="Stop practicing to use the tuner.")))
        await ws.close()
        return
    try:
        sim = ws.query_params.get("simulate")
        a = audio_settings()
        # `device` / `channel` let the setup wizard and settings test an input before saving it.
        dev = ws.query_params.get("device")
        device = (int(dev) if dev.lstrip("-").isdigit() else dev) if dev else a.get("device")
        channel = _int(ws.query_params.get("channel")) or a.get("channel") or 1
        samplerate = a.get("samplerate") if dev is None else None
        if _wants_browser(ws):
            src = await _browser_source(ws)
        else:
            if not sim:
                no_server_audio()
            src = FileSource(take_path(sim)) if sim else MicSource(device, channel, samplerate)
    except HTTPException as e:
        await ws.send_json(dict(error=e.detail))
        await ws.close()
        return
    except CodedError as e:
        await ws.send_json(dict(error=dict(code=e.code, message=str(e))))
        await ws.close()
        return
    except (WebSocketDisconnect, RuntimeError):
        return
    except (AudioError, ValueError) as e:
        await ws.send_json(dict(error=dict(code=getattr(e, "code", "audio"), message=str(e))))
        await ws.close()
        return
    tuner = Tuner(src, tuning=config.instrument_tuning(), hum_hz=a.get("hum_hz"))
    S.tuner = tuner
    th = threading.Thread(target=tuner.run, daemon=True)
    th.start()
    try:
        await ws.send_json(dict(source=src.name))
        await _send_readings(ws, th, lambda: tuner.reading, 0.05, src)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        tuner.stop()
        if S.tuner is tuner:
            S.tuner = None


# ---------------------------------------------------------------- signal check
def _input_source(ws_params) -> MicSource:
    no_server_audio()
    a = audio_settings()
    dev = ws_params.get("device")
    device = (int(dev) if dev.lstrip("-").isdigit() else dev) if dev else a.get("device")
    channel = _int(ws_params.get("channel")) or a.get("channel") or 1
    return MicSource(device, channel, a.get("samplerate") if dev is None else None)


@app.websocket("/ws/signal")
async def ws_signal(ws: WebSocket):
    """Live input levels for the signal check; the last seconds are kept for the measurements."""
    await ws.accept()
    if (S.session and S.session.running) or S.tuner:
        await ws.send_json(dict(error=dict(code="busy", message="Stop practicing or tuning first.")))
        await ws.close()
        return
    try:
        sim = ws.query_params.get("simulate")            # a recorded take instead of the input (tests, demos)
        if _wants_browser(ws):
            src = await _browser_source(ws)
        else:
            src = FileSource(take_path(sim)) if sim else _input_source(ws.query_params)
    except HTTPException as e:
        await ws.send_json(dict(error=e.detail))
        await ws.close()
        return
    except CodedError as e:
        await ws.send_json(dict(error=dict(code=e.code, message=str(e))))
        await ws.close()
        return
    except (WebSocketDisconnect, RuntimeError):
        return
    except (AudioError, ValueError) as e:
        await ws.send_json(dict(error=dict(code=getattr(e, "code", "audio"), message=str(e))))
        await ws.close()
        return
    probe = signalcheck.Probe(src)
    S.probe, S.signal = probe, {}
    th = threading.Thread(target=probe.run, daemon=True)
    th.start()
    try:
        await ws.send_json(dict(source=src.name, sr=src.sr))
        await _send_readings(ws, th, lambda: probe.reading, signalcheck.LEVEL_EVERY, src)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        probe.stop()          # it stops listening but keeps its last seconds for the measurements


@app.post("/api/signal/measure")
def api_signal_measure(body: dict):
    """Analyzes the last `seconds` of input for one step: silence | strum | notes."""
    probe = S.probe
    if probe is None:
        fail(409, "no_probe", "The signal check isn't listening")
    step = body.get("step")
    seconds = min(max(_float(body.get("seconds")) or 4, 1), signalcheck.BUFFER_S)
    y = probe.last(seconds)
    if len(y) < probe.sr * 0.8:
        fail(400, "too_short", "Not enough audio yet")
    if step == "silence":
        r = signalcheck.analyze_silence(y, probe.sr)
    elif step == "strum":
        r = signalcheck.analyze_strum(y, probe.sr)
    elif step == "notes":
        sil = S.signal.get("silence", {}).get("result", {})
        r = signalcheck.analyze_notes(y, probe.sr, _int(body.get("expected")) or 6, config.instrument_tuning(),
                                      sil.get("floor_db"), sil.get("hum_hz"))
    else:
        fail(400, "bad_step", "Unknown step")
    S.signal[step] = dict(result=r, audio=y, sr=probe.sr)
    return r


@app.get("/api/signal/clip/{step}")
def api_signal_clip(step: str):
    """The audio of a step, to hear what guitarr heard."""
    got = S.signal.get(step)
    if not got:
        fail(404, "no_clip", "Nothing recorded for that step yet")
    return Response(signalcheck.wav_bytes(got["audio"], got["sr"]), media_type="audio/wav")


@app.post("/api/signal/apply")
def api_signal_apply(body: dict):
    """Saves what the check found: noise gate, sensitivity and the hum filter."""
    keys = {}
    gate, sens = _float(body.get("gate_db")), _float(body.get("sensitivity"))
    if gate is not None:
        keys["gate_db"] = max(-90.0, min(-20.0, gate))
    if sens is not None:
        keys["sensitivity"] = max(0.3, min(3.0, sens))
    with config.editing():
        data = config.load()
        data["audio"].update(keys)
        hum = body.get("hum_hz")
        if hum in (50, 60):
            data["audio"]["hum_hz"] = hum
        elif "hum_hz" in body:
            data["audio"].pop("hum_hz", None)
        config.save(data)
    return dict(audio=audio_settings())


# ---------------------------------------------------------------- calibration
@app.post("/api/calibrate")
def calibrate_start(body: dict | None = None):
    """Starts a latency calibration. With the browser's input (always, as a web service) the browser plays the
    clicks returned here ("clicks", and "tones" in Hz for the cable test) and streams the input to /ws/stream
    ({"type": "attach", "to": "calibrate"}); the result is recorded for that input ("input_name")."""
    from ..tuner import calibrate, calibration_clicks

    body = body or {}
    browser = service() or body.get("input") == "browser"
    if not browser:
        no_server_audio()
    a = audio_settings()
    bpm = max(40.0, min(200.0, _float(body.get("bpm")) or 90))
    loop = body.get("mode") == "loopback"
    channel = (_int(body.get("channel")) or a.get("channel") or 1) if loop else (a.get("channel") or 1)
    calib = dict(running=True, beat=0, total=13 if loop else 16, warmup=not loop, result=None, mode="loopback" if loop else "play")
    src = None
    if browser:
        sr = _int(body.get("sr"))
        if not (sr and 8000 <= sr <= 192000):
            fail(400, "bad_sample_rate", "Send the browser's sample rate (sr)")
        src = StreamSource(sr)
        clicks, tones, _, _ = calibration_clicks(bpm, loopback=loop)
        calib.update(stream=True, clicks=[[round(t, 4), k] for t, k in clicks], tones=tones and list(tones.values()))
    with S.lock:
        if S.calib.get("running"):
            fail(409, "busy", "Calibration already running")
        if S.session and S.session.running:
            fail(409, "busy", "Stop practicing first")
        S.calib, S.calib_src = calib, src
    names = (str(body.get("input_name") or "")[:200] or None, None) if browser else _device_names(a)

    def run():
        try:
            r = calibrate(a.get("device"), channel, a.get("output_device"), bpm=bpm, on_progress=calib.update,
                          loopback=loop, src=src)
            if r["ok"]:
                r["status"] = latency.record(r["method"], r["latency_ms"], r["spread_ms"], *names)
        except Exception as e:
            r = dict(ok=False, code=getattr(e, "code", "error"), message=str(e))
        calib.update(running=False, result=r)

    threading.Thread(target=config.in_this_context(run), daemon=True).start()
    if src:      # a browser that never sends its input ends it
        _later(15, lambda: src.n or src.end())
    return calib


@app.get("/api/calibrate")
def calibrate_state():
    return S.calib


def _device_names(a: dict) -> tuple[str | None, str | None]:
    from ..audio_io import names
    return names(a.get("device"), a.get("output_device"))


@app.get("/api/latency")
def latency_status(input: str = ""):
    """How the latency correction was measured, your own tendency, and warnings about the current devices
    (as a web service, `input` is the name of the browser's input)."""
    if service():
        return latency.status(input[:200] or None, None)
    return latency.status(*_device_names(audio_settings()))


# ---------------------------------------------------------------- history
@app.get("/api/history")
def api_history():
    own = {k: e["title"] for k, e in library.entries().items() if e.get("title")}
    return [dict(s, name=own.get(f"song:{Path(s['path'] or '').name}") or s["name"]) for s in history.songs()]


@app.get("/api/history/{sid}")
def api_history_song(sid: str):
    sid = _safe_name(sid)
    sessions = history.load_sessions(sid)
    if not sessions:
        fail(404, "no_sessions", "No sessions")
    light = [dict(file=s["file"], date=s.get("date"), kind=s.get("kind"), score=history.session_score(s),
                  speed=s.get("final_speed") or s.get("speed"), section=s.get("section"),
                  mode=s.get("mode"), summary=s.get("summary"), passes=s.get("passes", []))
             for s in sessions]
    ref = sessions[-1].get("reference", {})
    rpath = ref.get("path", "") or ""
    if rpath.startswith("chart:"):
        song = rpath
    else:
        from .. import private_songs
        n = Path(rpath).name if rpath else ""
        kept = n and service() and private_songs.path(n) is not None       # in your browser, handed over
        song = n if n and ((config.SONGS_DIR / n).exists() or kept) else None
    return dict(id=sid, reference=ref, song=song, sessions=light, problem_bars=history.problem_bars(sessions),
                then_now=_then_now(sessions))


def _then_now(sessions: list[dict]) -> dict | None:
    """Your first recorded take of a song next to your latest, to hear how far you came (both takes still on disk)."""
    from .. import takeclick

    def take(s):
        name = Path(s.get("take") or "").name
        return name if name and (config.TAKES_DIR / name).exists() else None

    rec = [s for s in sessions if take(s)]
    if len(rec) < 2:
        return None
    pick = lambda s: dict(take=take(s), date=s.get("date"), score=history.session_score(s),
                          speed=s.get("final_speed") or s.get("speed"), info=takeclick.info(config.TAKES_DIR / take(s)))
    return dict(then=pick(rec[0]), now=pick(rec[-1]), sessions=len(sessions))


# ---------------------------------------------------------------- startup
def serve(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    import uvicorn

    if host in ("0.0.0.0", "::", ""):          # on the network (Docker, a phone): any host name, same origin only
        common.ALLOWED_HOSTS = None
    else:
        common.ALLOWED_HOSTS = common.LOOPBACK_HOSTS | {common.host_name(host)}
    shown = {"0.0.0.0": "127.0.0.1", "": "127.0.0.1", "::": "[::1]"}.get(host) or (f"[{host}]" if ":" in host else host)
    url = f"http://{shown}:{port}/"
    if service():
        from ..db import migrate
        waiting = migrate.pending(db.url())
        if waiting:
            raise SystemExit(f"The database needs {len(waiting)} migration(s): run guitarr db migrate")
    print(f"guitarr {__version__} — open {url}  (Ctrl+C to quit)")
    if open_browser:
        _later(1.0, lambda: webbrowser.open(url))
    if not service():
        _name_devices()
        reminder.start_loop()                 # desktop notifications: for the single-user app
    if service():
        import atexit
        from .. import private_songs
        private_songs.clear()               # nothing handed over before a restart is kept
        atexit.register(private_songs.clear)
        jobs.start_threads()                  # GUITARR_WORKERS (1); 0 when `guitarr worker` runs apart
    uvicorn.run(app, host=host, port=port, log_level="warning")
