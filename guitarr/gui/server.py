"""Web UI: local server (FastAPI) + a web page in your browser.

Audio is still processed in Python (sounddevice, low latency); the browser only shows
the state it receives over a WebSocket ~20 times per second.

API errors are `{"detail": {"code": ..., "message": ...}}`: the UI translates `code`
and falls back to the English `message`.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import threading
import time
import webbrowser
from pathlib import Path

import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from ..errors import CodedError
from .. import __version__, accounts, backup, catalog, config, db, history, jobs, latency, plan, progress, quota, reminder, rig, routine, signalcheck
from ..audio_io import AudioError, FileSource, MicSource, StreamSource, devices
from ..reference import AUDIO_EXT, REFERENCE_EXT, RefOptions, ReferenceError, list_tracks, load_reference

STATIC = Path(__file__).parent / "static"
app = FastAPI(title="guitarr", docs_url=None, redoc_url=None)


def fail(status: int, code: str, message: str):
    raise HTTPException(status, detail=dict(code=code, message=message))


@app.exception_handler(CodedError)
async def coded_error(request, e: CodedError):
    """Errors the user can fix (a bad name, too many presets…): 400 with their code."""
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=400, content=dict(detail=dict(code=e.code, message=str(e))))


@app.exception_handler(jobs.JobPending)
async def job_pending(request, e: jobs.JobPending):
    """The request waits for a job (web service): 202 with it; the page polls /api/jobs/<id>."""
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=202, content=dict(job=e.job, retry=e.retry))


# The server only answers its own page. Any website open in the browser can send requests to
# 127.0.0.1, so a request from another origin (or, on loopback, for another host name: DNS
# rebinding) is refused before it can restore a backup, start the microphone or change settings.
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}
ALLOWED_HOSTS: set[str] | None = set(LOOPBACK_HOSTS)      # None: any host name (bound to the network)
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _host_name(host: str) -> str:
    host = host.strip().lower()
    if host.startswith("["):                               # [::1]:8765
        return host[1:host.find("]")] if "]" in host else host
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def request_allowed(scope: dict) -> bool:
    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
    host = headers.get("host", "")
    if ALLOWED_HOSTS is not None and _host_name(host) not in ALLOWED_HOSTS:
        return False
    origin = headers.get("origin")
    if origin is None:                                     # not a browser page (curl, the CLI, tests)
        return True
    unsafe = scope["type"] == "websocket" or scope.get("method", "GET") not in SAFE_METHODS
    if not unsafe:
        return True
    from urllib.parse import urlsplit
    return origin != "null" and urlsplit(origin).netloc.lower() == host.lower()


class SameOriginOnly:
    def __init__(self, app_):
        self.app = app_

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket") and not request_allowed(scope):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            body = json.dumps(dict(detail=dict(code="forbidden_origin", message="Requests from other sites are not allowed"))).encode()
            await send({"type": "http.response.start", "status": 403,
                        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)




@app.middleware("http")
async def revalidate_static(request, call_next):
    """Make the browser revalidate JS/CSS (via ETag) so it never runs stale versions."""
    resp = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.session = None          # LiveSession
        self.thread: threading.Thread | None = None
        self.section: dict | None = None
        self.ctx: dict | None = None     # what the session is for: practice, exercise, chord, drill
        self.final: dict | None = None   # report + what was earned (once progress was recorded)
        self.tuner = None
        self.probe = None            # signal check: live input
        self.signal: dict = {}       # signal check: results and clips per step
        self.calib: dict = dict(running=False)
        self.calib_src = None        # a calibration's input when it comes from the browser
        self.listened: list[list] = []   # recent [start, end or None] of listening sessions (wall clock)

    def listening_overlap(self, start: float, end: float) -> float:
        """Seconds of [start, end] during which a listening session was running."""
        import time
        now = time.time()
        return sum(max(0.0, min(end, e if e is not None else now) - max(start, s)) for s, e in self.listened)


class _PerUser:
    """`S` is the listening state of whoever is asking: one per signed-in user as a web service,
    a single one for the local app. Threads see the right one through config.in_this_context."""

    def __init__(self):
        object.__setattr__(self, "_states", {})
        object.__setattr__(self, "_guard", threading.Lock())

    def current(self) -> State:
        key = _user.get()
        with self._guard:
            st = self._states.get(key)
            if st is None:
                st = self._states[key] = State()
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


def service() -> bool:
    return db.enabled()


def _cookie(scope: dict) -> str | None:
    from http.cookies import SimpleCookie
    for k, v in scope.get("headers") or []:
        if k == b"cookie":
            c = SimpleCookie()
            try:
                c.load(v.decode("latin-1"))
            except Exception:
                return None
            m = c.get(accounts.COOKIE)
            return m.value if m else None
    return None


class SignedInOnly:
    def __init__(self, app_):
        self.app = app_

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket") or not service():
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        user = await asyncio.to_thread(accounts.user_for, _cookie(scope))
        if user is None and not (path in ("/", "/api/status", "/api/health") or path.startswith(PUBLIC_PATHS)):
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
            with config.use_user(user["id"] if user else None):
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
def _safe_name(name: str) -> str:
    n = Path(name or "").name
    if not n or n.startswith("."):
        fail(400, "bad_filename", "Invalid file name")
    return n


def song_path(name: str) -> Path:
    p = config.SONGS_DIR / _safe_name(name)
    if not p.exists():
        fail(404, "song_not_found", f"Song '{name}' not found")
    return p


def take_path(name: str) -> Path:
    p = config.TAKES_DIR / _safe_name(name)
    if not p.exists():
        fail(404, "take_not_found", f"Take '{name}' not found")
    return p


def audio_settings() -> dict:
    a = dict(config.load()["audio"])
    if a.get("device") is None:
        try:
            a["device"] = devices()["suggested"]
        except AudioError:
            pass
    a.setdefault("channel", 1)
    return a


def ref_options(body: dict) -> tuple[RefOptions, dict]:
    """Builds the requested reference and its context. Sources: an uploaded file (song),
    a chart, a single chord, a course exercise or the chord-change minute (drill)."""
    common = dict(start_bar=_int(body.get("start_bar")), end_bar=_int(body.get("end_bar")))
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
            key, pos = w.get("key") or "A", int(w.get("position") or 0)
            return RefOptions(timed=warmup.timed(drill, key, pos), bpm=bpm), dict(type="warmup", mode="tempo", drill=drill, bpm=bpm)
        if body.get("echo"):                          # the phrase drawn in the tools (melodic echo)
            from .. import quiz
            ex = quiz.TOOLS_ECHO
            return RefOptions(timed=quiz.drawn_timed("__tools__", ex), bpm=float(ex["bpm"])), dict(type="echo", mode="tempo")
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
            from .. import improv, theory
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
                type="drill", chords=chords, mode="wait", seconds=int(body["drill"].get("seconds", 60)))
        if body.get("chord"):
            return RefOptions(chart=catalog.chart_from_chord(body["chord"])), dict(
                type="chord", chord=body["chord"], mode="wait")
        if body.get("chart"):
            return RefOptions(chart=catalog.get_chart(body["chart"]), **common), dict(type="practice", chart=True)
    except catalog.CatalogError as e:
        fail(404, "catalog", str(e))
    if not body.get("song"):
        fail(400, "no_song", "Pick a song")
    return RefOptions(
        path=song_path(body["song"]), track=body.get("track") or None,
        bpm=_float(body.get("bpm")), first_beat=_float(body.get("first_beat")) or 0.0,
        beats_per_bar=_int(body.get("beats_per_bar")) or 4, separate=bool(body.get("separate")), **common,
    ), dict(type="practice")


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
        raise CodedError("reference", str(e))
    return dict(song=args["song"])


def ref_from(body: dict):
    opts, _ = ref_options(body)
    try:
        return _load(opts)
    except ReferenceError as e:
        fail(400, "reference", str(e))


def _int(v):
    return int(v) if v not in (None, "", "null") else None


def _float(v):
    return float(v) if v not in (None, "", "null") else None


def _section(body: dict) -> dict | None:
    sb, eb = _int(body.get("start_bar")), _int(body.get("end_bar"))
    return dict(start_bar=sb, end_bar=eb) if sb or eb else None


def _catalog(fn, *a):
    try:
        return fn(*a)
    except catalog.CatalogError as e:
        fail(400, "catalog", str(e))


# ---------------------------------------------------------------- pages
@app.get("/")
def index(request: Request):
    if service() and not request.scope.get("state", {}).get("user"):
        return FileResponse(STATIC / "signin.html")
    return FileResponse(STATIC / "index.html")


# ---------------------------------------------------------------- sign in (web service)
def _need_service():
    if not service():
        fail(404, "not_a_service", "Accounts exist only in the web service")


def _secure_cookies() -> bool:
    return (os.environ.get("GUITARR_PUBLIC_URL") or "").startswith("https://")


def _public_base(request: Request) -> str:
    """The address for links we send (sign-in, invitations). On the network the Host header is anyone's to set,
    so a link built from it could send its token elsewhere: there it must come from GUITARR_PUBLIC_URL."""
    if os.environ.get("GUITARR_PUBLIC_URL"):
        return os.environ["GUITARR_PUBLIC_URL"]
    if ALLOWED_HOSTS is None:
        fail(500, "no_public_url", "The server needs GUITARR_PUBLIC_URL (its address) to send links")
    return str(request.base_url)


@app.post("/api/auth/link")
def auth_link(body: dict, request: Request):
    """Emails a sign-in link (printed to the server log without SMTP settings)."""
    from fastapi.responses import JSONResponse
    import secrets
    _need_service()
    browser = request.cookies.get(accounts.BROWSER_COOKIE) or secrets.token_urlsafe(24)
    accounts.request_link(body.get("email"), _public_base(request), browser=browser)
    r = JSONResponse(dict(ok=True))
    r.set_cookie(accounts.BROWSER_COOKIE, browser, max_age=accounts.LINK_MINUTES * 60, httponly=True,
                 samesite="lax", secure=_secure_cookies())
    return r


@app.get("/auth/verify")
def auth_verify():
    """The link from the email: a page that shows whose account it is; its button signs in (POST)."""
    _need_service()
    return FileResponse(STATIC / "signin.html", headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@app.get("/api/auth/link")
def auth_link_info(request: Request, token: str = ""):
    _need_service()
    return accounts.peek_link(token, request.cookies.get(accounts.BROWSER_COOKIE))


@app.post("/api/auth/verify")
def auth_redeem(body: dict):
    _need_service()
    session, _ = accounts.redeem_link(str(body.get("token") or ""))
    return _signed_in(session)


@app.post("/api/auth/password")
def auth_password(body: dict):
    """Signs in with an email and the password set on the server (guitarr user password)."""
    _need_service()
    session, _ = accounts.sign_in_password(body.get("email"), str(body.get("password") or ""))
    return _signed_in(session)


def _signed_in(session: str):
    from fastapi.responses import JSONResponse
    r = JSONResponse(dict(ok=True))
    r.set_cookie(accounts.COOKIE, session, max_age=accounts.SESSION_DAYS * 86400, httponly=True, samesite="lax",
                 secure=_secure_cookies())
    r.delete_cookie(accounts.BROWSER_COOKIE)
    return r


@app.get("/api/auth/me")
def auth_me(request: Request):
    user = request.scope.get("state", {}).get("user")
    from .. import admin
    return dict(service=service(), user=user and dict(email=user["email"], admin=admin.is_admin(user)),
                usage=quota.usage())


# ---------------------------------------------------------------- classes (web service)
@app.get("/api/class")
def class_overview():
    """Your students (with their week), your teachers, and the assignments waiting for you."""
    from .. import classes
    _need_service()
    return classes.overview()


@app.post("/api/class/invite")
def class_invite(request: Request):
    from .. import classes
    _need_service()
    return classes.invite(_public_base(request))


@app.get("/api/class/invite/{code}")
def class_invite_info(code: str):
    from .. import classes
    _need_service()
    return classes.peek_invite(code)


@app.post("/api/class/join")
def class_join(body: dict):
    from .. import classes
    _need_service()
    return classes.join(str(body.get("code") or ""))


@app.delete("/api/class/teachers/{teacher_id}")
def class_leave(teacher_id: str):
    from .. import classes
    _need_service()
    classes.leave(_uuid(teacher_id))
    return dict(ok=True)


@app.delete("/api/class/students/{student_id}")
def class_remove(student_id: str):
    from .. import classes
    _need_service()
    classes.remove(_uuid(student_id))
    return dict(ok=True)


@app.get("/api/class/students/{student_id}/report")
def class_student_report(student_id: str):
    from .. import classes
    _need_service()
    return classes.student_report(_uuid(student_id))


@app.post("/api/class/students/{student_id}/assignments")
def class_send(student_id: str, body: dict):
    from .. import classes
    _need_service()
    return classes.send(_uuid(student_id), str(body.get("setlist") or ""), body.get("note") or "")


@app.post("/api/class/assignments/{assignment_id}")
def class_answer(assignment_id: int, body: dict):
    from .. import classes
    _need_service()
    return classes.answer(assignment_id, bool(body.get("accept")))


def _uuid(v: str) -> str:
    import uuid
    try:
        return str(uuid.UUID(v))
    except ValueError:
        fail(404, "no_user", "No such account")


# ---------------------------------------------------------------- admin (web service)
def _need_admin(request: Request):
    from .. import admin
    _need_service()
    if not admin.is_admin(request.scope.get("state", {}).get("user")):
        fail(403, "not_admin", "Only admins can do that")


@app.get("/api/admin")
def admin_overview(request: Request):
    from .. import admin
    _need_admin(request)
    return admin.overview()


@app.post("/api/admin/users/{user_id}")
def admin_user(user_id: str, body: dict, request: Request):
    from .. import admin
    _need_admin(request)
    admin.block(_uuid(user_id), bool(body.get("blocked")))
    return dict(ok=True)


@app.get("/api/jobs/{job_id}")
def job_state(job_id: int):
    """A job of yours: {id, kind, status: queued | running | done | failed, result, error}."""
    _need_service()
    j = jobs.get(job_id)
    if j is None:
        fail(404, "no_job", "No such job")
    return j


@app.post("/api/auth/signout")
def auth_signout(request: Request):
    from fastapi.responses import JSONResponse
    _need_service()
    accounts.sign_out(_cookie(request.scope))
    r = JSONResponse(dict(ok=True))
    r.delete_cookie(accounts.COOKIE)
    return r


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.api_route("/takes/{name}", methods=["GET", "HEAD"])
def get_take(name: str, click: bool = False):
    """The take as recorded (clean guitar), or with click=1 the metronome you heard mixed in."""
    from .. import takeclick
    p = take_path(name)
    if click:
        data = takeclick.mixed_wav(p)
        if data is not None:
            return Response(data, media_type="audio/wav")
    return FileResponse(p, media_type="audio/wav")


# ---------------------------------------------------------------- learn: chords, charts, course, progress
@app.get("/api/chords")
def api_chords():
    return dict(groups=catalog.chord_groups(), chords=catalog.chords(), mastered=progress.get()["chords"])


@app.get("/api/charts")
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


@app.get("/api/charts/{cid}")
def api_chart(cid: str):
    try:
        text, mine = catalog.chart_text(cid)
        return dict(id=cid, text=text, mine=mine, chart=catalog.parse_chart(text, cid))
    except catalog.CatalogError as e:
        fail(404, "catalog", str(e))


@app.post("/api/charts/import-text")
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


@app.post("/api/charts/from-audio")
async def chart_from_audio(file: UploadFile = File(...)):
    """A first-draft chart from a recording you upload (chords per bar, the tempo); nothing is kept."""
    import tempfile

    from .. import chordrec
    from ..reference import AUDIO_EXT
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in AUDIO_EXT:
        fail(400, "bad_format", "Upload an audio file (wav, mp3, flac, ogg, m4a)")
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d) / f"rec{suffix}"
        with open(tmp, "wb") as f:
            shutil.copyfileobj(file.file, f)
        try:
            return await asyncio.to_thread(chordrec.from_audio, tmp, Path(file.filename).stem)
        except ValueError as e:
            fail(400, "no_beat", str(e))


@app.post("/api/songs/{name}/chart")
def song_chart(name: str):
    """A first-draft chart from one of your uploaded recordings."""
    from .. import chordrec
    p = song_path(name)
    if p.suffix.lower() not in AUDIO_EXT:
        fail(400, "not_audio", f"'{name}' is not a recording")
    try:
        return chordrec.from_audio(p, Path(name).stem)
    except ValueError as e:
        fail(400, "no_beat", str(e))


@app.post("/api/charts/validate")
def api_chart_validate(body: dict):
    try:
        c = catalog.parse_chart(body.get("text", ""), "preview")
        return dict(ok=not c["missing"], chart=c, unknown=c["missing"],
                    error=(f"Unknown chords: {', '.join(c['missing'])}" if c["missing"] else None))
    except catalog.CatalogError as e:
        return dict(ok=False, error=str(e))


@app.post("/api/charts")
def api_chart_save(body: dict):
    cid = body.get("id")
    if cid:
        cid = catalog.slug(cid)
    return _catalog(catalog.save_chart, body.get("text", ""), cid)


@app.delete("/api/charts/{cid}")
def api_chart_delete(cid: str):
    _catalog(catalog.delete_chart, cid)
    return dict(ok=True)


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
@app.get("/api/warmup")
def api_warmup(drill: str | None = None, key: str | None = None, position: int | None = None, surprise: bool = False):
    """Today's drill (or the one asked for): its notes, its tempo goal and where it sits on the neck."""
    from .. import theory as th
    from .. import warmup

    plan = warmup.surprise() if surprise else warmup.today_plan()
    pick = dict(drill=drill or plan["drill"], key=key or plan["key"], position=plan["position"] if position is None else position)
    if pick["drill"] not in warmup.DRILLS:
        fail(400, "bad_drill", "Unknown drill")
    try:
        th.pc(pick["key"])
    except th.TheoryError:
        fail(400, "bad_key", "Unknown key")
    saved = progress.get()["warmup"]
    info = warmup.DRILLS[pick["drill"]]
    return dict(today=warmup.today_plan(), **pick, steps=warmup.steps(**pick), goal=warmup.goal(saved, pick["drill"]),
                per_beat=info["per_beat"], positions=info["positions"], uses_key=info["uses_key"],
                label=warmup.position_label(pick["drill"], pick["position"]), raise_by=warmup.RAISE, need=warmup.PASS,
                drills=[dict(id=k, goal=warmup.goal(saved, k), best=saved.get(k, {}).get("best"), positions=v["positions"],
                             labels=[warmup.position_label(k, i) for i in range(v["positions"])]) for k, v in warmup.DRILLS.items()])


# ---------------------------------------------------------------- drawn exercises and quizzes
@app.post("/api/exercise/draw")
def exercise_draw(body: dict):
    from .. import quiz

    try:
        ex = catalog.get_exercise(body.get("lesson", ""), body.get("exercise", ""))
        return quiz.draw(body["lesson"], ex, ex.get("min", 80))
    except catalog.CatalogError as e:
        fail(404, "catalog", str(e))
    except quiz.QuizError as e:
        fail(400, "quiz", str(e))


@app.post("/api/exercise/check")
def exercise_check(body: dict):
    from .. import quiz

    try:
        r = quiz.check(str(body.get("token", "")), int(body.get("index", -1)), body.get("answer"))
    except (quiz.QuizError, ValueError) as e:
        fail(400, "quiz_expired", str(e))
    progress.record_facts(quiz.take_facts())               # weak spots: misses come back, right answers space out
    return r


@app.get("/api/weak")
def api_weak():
    """Weak spots due today: the exact facts you missed (a note, an interval, a chord by ear), most missed first."""
    def title(f):
        try:
            return catalog.get_exercise(f["lesson"], f["exercise"])["title"]
        except catalog.CatalogError:
            return None
    return [dict(f, route=progress.fact_route(f), title=title(f) if f["lesson"] != "__tools__" else None) for f in progress.weak_facts()]


@app.post("/api/exercise/finish")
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


@app.post("/api/exercise/variation")
def exercise_variation(body: dict):
    """The exercise a 4th higher (another key or position): what to show; the listener uses it next."""
    from .. import quiz

    try:
        ex = catalog.get_exercise(body.get("lesson", ""), body.get("exercise", ""))
    except catalog.CatalogError as e:
        fail(404, "catalog", str(e))
    v = quiz.make_variant(body["lesson"], ex)
    if v is None:
        fail(400, "no_variation", "This exercise doesn't move to another key")
    return dict(label=v["_label"], **_exercise_extras(v))


@app.post("/api/lesson/seen")
def lesson_seen(body: dict):
    try:
        catalog.get_lesson(body.get("lesson", ""))
    except catalog.CatalogError as e:
        fail(404, "catalog", str(e))
    progress.mark_seen(body["lesson"])
    return dict(ok=True)


@app.post("/api/lesson/testout")
def lesson_testout(body: dict):
    from .. import quiz

    try:
        ls = catalog.get_lesson(body.get("lesson", ""))
    except catalog.CatalogError as e:
        fail(404, "catalog", str(e))
    return quiz.testout_start(ls["id"], ls)


@app.post("/api/lesson/testout/finish")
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


@app.get("/api/charts/{cid}/sections")
def chart_sections_get(cid: str):
    try:
        chart = catalog.get_chart(cid)
    except catalog.CatalogError as e:
        fail(404, "catalog", str(e))
    saved = progress.get()["sections"].get(cid, {})
    secs = [dict(s, state=saved.get(s["key"], {}).get("state", "not_started"), bpm=saved.get(s["key"], {}).get("bpm"),
                 preset=saved.get(s["key"], {}).get("preset")) for s in catalog.chart_sections(chart)]
    return dict(sections=secs, states=list(progress.SECTION_STATES), mastery=progress.section_mastery([s["state"] for s in secs]))


@app.post("/api/charts/{cid}/sections")
def chart_sections_set(cid: str, body: dict):
    try:
        chart = catalog.get_chart(cid)
    except catalog.CatalogError as e:
        fail(404, "catalog", str(e))
    if body.get("key") not in {s["key"] for s in catalog.chart_sections(chart)}:
        fail(400, "bad_section", "That chart has no such section")
    try:
        progress.set_section(cid, body["key"], body.get("state"), _float(body.get("bpm")), body.get("preset"))
    except ValueError as e:
        fail(400, str(e), "Invalid state or tempo (20–300 BPM)" if str(e) == "bad_bpm" else "Invalid state or tone")
    return chart_sections_get(cid)


def _strums() -> list[dict]:
    return json.loads((catalog.DATA_DIR / "strums.json").read_text(encoding="utf-8"))["patterns"]


@app.get("/api/strums")
def strums():
    return dict(patterns=_strums())


# ---------------------------------------------------------------- ear training (tools, not tied to a lesson)
EAR_KINDS = {"chord_quality": dict(quiz="hear_quality", qualities=["maj", "min", "7", "maj7", "m7", "m7b5"]),
             "chord_basic": dict(quiz="hear_quality", qualities=["maj", "min", "7"]),
             "interval": dict(quiz="interval_ear", intervals=["m3", "M3", "P4", "P5", "m6", "M6", "m7", "P8"])}


CYCLE_MAX, CYCLE_MIN = 200, 8                         # rounds drawn for an interval cycle, rounds that count


@app.post("/api/ear/draw")
def ear_draw(body: dict):
    from .. import quiz

    kind = body.get("kind")
    if kind == "echo":
        d = quiz.draw("__tools__", quiz.TOOLS_ECHO, 75)
        return d
    if kind == "cycle":                               # the interval cycle: a long run, scored on what you heard
        module, mode = body.get("module") or "3-5", body.get("mode") or "melodic"
        if module not in quiz.EAR_MODULES or mode not in ("melodic", "harmonic", "both"):
            fail(400, "bad_kind", "Unknown interval module")
        return quiz.draw("__tools__", dict(id=f"ear-cycle-{module}", kind="quiz", quiz="interval_ear", count=CYCLE_MAX,
                                           intervals=quiz.EAR_MODULES[module], mode=mode, all_choices=True), 80)
    if kind not in EAR_KINDS:
        fail(400, "bad_kind", "Unknown ear-training kind")
    return quiz.draw("__tools__", dict(id=f"ear-{kind}", kind="quiz", count=int(body.get("count") or 10), **EAR_KINDS[kind]), 80)


@app.post("/api/ear/finish")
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
@app.get("/api/stats")
def stats():
    """Minutes per day for the last 12 months (rounded to the minute) and, per song or chart practiced with the
    listener, the tempo reached in each session."""
    from datetime import date, timedelta

    days = plan.get_days()
    today = date.today()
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


@app.get("/api/improv/backings")
def improv_backings():
    """The backings you can improvise over: their chords, tempo and the scale suggested for each."""
    from .. import improv
    return improv.BACKINGS


@app.get("/api/glossary")
def glossary():
    return catalog.glossary()


# ---------------------------------------------------------------- theory (tools)
@app.get("/api/theory/scale")
def theory_scale(key: str = "C", name: str = "major"):
    from .. import theory as th

    try:
        return dict(key=key, name=name, notes=th.scale(key, name), scales=list(th.SCALES))
    except th.TheoryError as e:
        fail(400, "theory", str(e))


@app.get("/api/theory/chord")
def theory_chord(symbol: str):
    from .. import theory as th

    try:
        return th.chord(symbol)
    except th.TheoryError as e:
        fail(400, "theory", str(e))


@app.get("/api/theory/voicings")
def theory_voicings(chord: str, kind: str = "triad"):
    from .. import theory as th

    try:
        return dict(chord=th.chord(chord), voicings=th.voicings(chord, kind), kinds=list(th.VOICING_SETS))
    except th.TheoryError as e:
        fail(400, "theory", str(e))


@app.post("/api/theory/name")
def theory_name(body: dict):
    from .. import theory as th

    frets = body.get("frets") or []
    if len(frets) != 6 or any(not isinstance(f, int) or not -1 <= f <= 24 for f in frets):
        fail(400, "bad_frets", "Six frets, from the 6th string to the 1st (-1 = not played)")
    pitches = th.shape_pitches(frets)
    return dict(names=th.name_chord(pitches), notes=[th.plain_name(p) for p in pitches])


@app.post("/api/theory/voice-lead")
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
        apply=(all(e["passed"] for e in apply) if apply else True) and (any(e["varied"] for e in vary) if vary else True),
    )
    return dict(flow=[dict(step=s, done=steps[s]) for s in catalog.STAGES],
                understood=dict(done=sum(e["passed"] for e in answer), total=len(answer)),
                played=dict(done=sum(e["passed"] for e in played), total=len(played)))


@app.get("/api/course")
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
                           done=x["id"] in p["lessons"], pinned=p["tutorials"].get(x["id"]),
                           tested_out=x["id"] in p["tested_out"], **_lesson_flow(x["id"], exs, p)))
        return dict(lvl, lessons=ls)

    levels = [level_dict(lv) for lv in catalog.course()["levels"]]
    optional = [level_dict(lv) for lv in catalog.course()["optional"]]
    from ..placement import next_lesson
    nxt = next_lesson(set(p["lessons"]), p.get("start_level"))
    return dict(levels=levels, optional=optional, next=nxt and dict(id=nxt["id"], title=nxt["title"]),
                start_level=p.get("start_level"))


@app.get("/api/placement")
def placement_get():
    from .. import placement
    levels = {lv["id"]: lv for lv in catalog.course()["levels"]}
    return dict(levels=[dict(id=lid, number=levels[lid]["number"], title=levels[lid]["title"]) for lid in placement.LEVELS],
                start_level=progress.get().get("start_level"))


@app.post("/api/placement")
def placement_set(body: dict):
    """Saves where to start, from the yes/no answers (or `reset` to start from the beginning)."""
    from .. import placement
    if body.get("reset"):
        start = None
    else:
        answers = body.get("answers")
        if not isinstance(answers, list) or not answers or not all(isinstance(a, bool) for a in answers):
            fail(400, "bad_answers", "Answer yes or no to each skill")
        start = placement.start_from(answers[:len(placement.LEVELS)])
    progress.set_start_level(start)
    return dict(start_level=start)


@app.get("/api/skills")
def api_skills():
    """Your skills by area (0–100), for the radar on the home page."""
    from .. import skills
    return skills.compute(progress.get())


@app.get("/api/weekly")
def api_weekly():
    """This week's three challenges and how far you are in each."""
    from .. import weekly
    return weekly.view(progress.get())


@app.get("/api/report/week")
def api_report_week():
    """The last 7 days on one page (to print or save as a PDF)."""
    from .. import report
    return report.week()


@app.get("/api/progress")
def api_progress():
    return progress.get()


@app.post("/api/progress/chord")
def api_progress_chord(body: dict):
    via = body.get("via")
    if via not in ("ear", "camera") or catalog.get_chord(body.get("chord", "")) is None:
        fail(400, "bad_chord", "Invalid chord or method")
    return progress.chord_mastered(body["chord"], via)


@app.post("/api/progress/tutorial")
def api_progress_tutorial(body: dict):
    url = (body.get("url") or "").strip() or None
    if url and not url.startswith(("https://", "http://")):
        fail(400, "bad_url", "Paste a link starting with https://")
    _catalog(catalog.get_lesson, body.get("lesson", ""))
    return progress.pin_tutorial(body["lesson"], url)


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


@app.get("/api/devices")
def api_devices():
    if service():
        return dict(inputs=[], outputs=[], suggested=None, browser=True)
    try:
        return devices()
    except AudioError as e:
        return dict(inputs=[], outputs=[], suggested=None, error=str(e))


@app.get("/api/config")
def get_config():
    return dict(audio=audio_settings(), saved=config.load()["audio"], path=None if service() else str(config.CONFIG_PATH))


@app.post("/api/config")
def set_config(body: dict):
    audio = {k: body.get(k) for k in config.AUDIO_KEYS}
    for k in ("channel", "samplerate"):
        audio[k] = _int(audio[k])
    for k in ("latency_ms", "gate_db", "sensitivity"):
        audio[k] = _float(audio[k])
    for k in ("device", "output_device"):
        if audio[k] in ("", None):
            audio[k] = None
        elif str(audio[k]).lstrip("-").isdigit():
            audio[k] = int(audio[k])
    with config.editing():
        data = config.load()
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
        progress.set_budget(None if m in (None, "", 0) else int(m))
    except (ValueError, TypeError):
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
    if tuning is not None and tuning not in TUNINGS:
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
MAX_UPLOAD = 1024 ** 3


@app.get("/api/backup")
def api_backup(takes: bool = False):
    return Response(backup.create(takes), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{backup.filename()}"'})


@app.post("/api/backup")
async def api_restore(file: UploadFile = File(...)):
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        fail(400, "backup_too_big", "The backup is too big")
    quota.check(len(data) + backup.unpacked_size(data))     # its files, and the safety copy of what's there
    with S.lock:
        if S.session and S.session.running:
            fail(409, "busy", "Stop practicing first")
        return backup.restore(data)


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
async def api_rig_ir_upload(file: UploadFile = File(...)):
    data = await file.read(rig.IR_MAX_BYTES + 1)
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
async def rig_capture(di: UploadFile = File(...), amp: UploadFile = File(...)):
    """Fits the capture pedal from a direct recording and the same playing through an amp (experimental)."""
    import io

    import soundfile as sf

    from .. import capture

    try:
        x, sr_x = sf.read(io.BytesIO(await di.read(50 * 1024 * 1024)))
        y, sr_y = sf.read(io.BytesIO(await amp.read(50 * 1024 * 1024)))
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
@app.get("/api/songs")
def songs():
    config.SONGS_DIR.mkdir(parents=True, exist_ok=True)
    presets = config.load()["songs"]
    out = []
    saved = progress.get()["sections"]
    for p in sorted(config.SONGS_DIR.iterdir(), key=lambda p: -p.stat().st_mtime):
        if p.suffix.lower() in REFERENCE_EXT:
            st = saved.get(f"song:{p.name}", {})
            readiness = None
            if st:                                    # only songs you've started tracking: reading every file is slow
                keys = [s["key"] for s in _song_sections(p.name)]
                readiness = progress.section_mastery([st.get(k, {}).get("state", "not_started") for k in keys])
            out.append(dict(name=p.name, ext=p.suffix.lower(), preset=presets.get(p.name, {}), readiness=readiness))
    return out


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
        fail(400, "reference", str(e))
    return songtheory.analyze(ref)


@app.get("/api/songs/{name}/sections")
def song_sections_get(name: str):
    saved = progress.get()["sections"].get(f"song:{name}", {})
    secs = [dict(s, state=saved.get(s["key"], {}).get("state", "not_started"), bpm=saved.get(s["key"], {}).get("bpm"),
                 preset=saved.get(s["key"], {}).get("preset")) for s in _song_sections(name)]
    return dict(sections=secs, states=list(progress.SECTION_STATES), mastery=progress.section_mastery([s["state"] for s in secs]))


@app.post("/api/songs/{name}/sections")
def song_sections_set(name: str, body: dict):
    if body.get("key") not in {s["key"] for s in _song_sections(name)}:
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
            p = config.SONGS_DIR / _safe_name(it["id"])
            st = saved.get(f"song:{it['id']}", {})
            keys = [x["key"] for x in _song_sections(it["id"])] if st and p.exists() else []
            row.update(title=it["id"], exists=p.exists(),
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
        fail(400, str(e), {"empty_name": "Give the setlist a name", "long_name": "Use 80 characters or fewer",
                            "duplicate_name": "There's already a setlist with that name"}.get(str(e), str(e)))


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
        fail(404 if str(e) == "no_setlist" else 400, str(e), "Setlist not found" if str(e) == "no_setlist" else "Invalid setlist")


@app.get("/api/setlists/{sid}/assignment")
def setlist_assignment(sid: str, note: str = ""):
    """The setlist as an assignment file (with your note and your own charts inside), to send to a student."""
    from .. import assignment, setlists

    try:
        data = assignment.export(sid, note)
    except setlists.SetlistError as e:
        fail(404, str(e), "Setlist not found")
    fname = re.sub(r"[^\w\-]+", "-", data["name"]).strip("-").lower() or "assignment"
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
async def upload_song(file: UploadFile = File(...)):
    from ..importers import MAX_BYTES, looks_like_tab

    name = _safe_name(file.filename)
    config.SONGS_DIR.mkdir(parents=True, exist_ok=True)
    if Path(name).suffix.lower() == ".txt":                # a text tab: keep it as .tab
        text = (await file.read(MAX_BYTES + 1)).decode("utf-8", errors="replace")
        if not looks_like_tab(text):
            fail(400, "bad_format", "That text file doesn't look like a tablature")
        name = Path(name).stem + ".tab"
        quota.check(len(text.encode()))
        (config.SONGS_DIR / name).write_text(text, encoding="utf-8")
        return dict(name=name)
    if Path(name).suffix.lower() not in REFERENCE_EXT:
        fail(400, "bad_format", "Unsupported format: upload MIDI, Guitar Pro, MusicXML, a text tab or audio")
    _save_upload(file, config.SONGS_DIR / name)
    return dict(name=name)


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
    try:
        return list_tracks(song_path(name))
    except HTTPException:
        raise
    except Exception as e:
        fail(400, "reference", str(e))


@app.post("/api/preview")
def preview(body: dict):
    ref = ref_from(body)
    g = ref.grid
    last_bar = g.bar_index(max(n.start for n in ref.notes))
    first_bar = g.bar_index(ref.notes[0].start)
    return dict(
        name=ref.name, track=ref.track, tuning=ref.tuning, first_bar=first_bar, last_bar=last_bar,
        notes=[dict(s=round(n.start, 3), e=round(n.end, 3), p=n.pitch, string=n.string, fret=n.fret, label=n.label)
               for n in ref.notes],
        downbeats=[round(g.bar_time(b), 3) for b in range(first_bar, last_bar + 2)],
        bpm=round(60 / g.beat_len(ref.notes[0].start), 1),
    )


@app.post("/api/presets")
def save_preset(body: dict):
    song = _safe_name(body.pop("song"))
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
    return [dict(name=p.name, size=p.stat().st_size, mtime=p.stat().st_mtime, **takeclick.info(p))
            for p in sorted(config.TAKES_DIR.glob("*.wav"), key=lambda p: -p.stat().st_mtime)]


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


def _save_upload(file: UploadFile, path: Path) -> None:
    """Keeps an uploaded file, within the user's quota (web service)."""
    quota.check(file.size or 0)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        shutil.copyfileobj(file.file, f)
    try:
        quota.check()
    except CodedError:
        path.unlink(missing_ok=True)
        raise


def _store_take(file: UploadFile) -> str:
    name = _safe_name(file.filename)
    _save_upload(file, config.TAKES_DIR / name)
    return name


@app.post("/api/takes")
async def upload_take(file: UploadFile = File(...)):
    return dict(name=_store_take(file))


@app.post("/api/analyze")
def analyze(options: str = Form(...), take: UploadFile | None = File(None)):
    body = json.loads(options)
    tname = _store_take(take) if take is not None and take.filename else take_path(body.get("take") or "").name
    if service():           # transcribing the take takes a while: a job (the page waits for its result)
        raise jobs.JobPending(jobs.enqueue("analyze", dict(body=body, take=tname)))
    return _analyze(body, tname)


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
        fail(400, "analysis", str(e))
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
            fail(400, "reference", str(e))
        a = audio_settings()
        sim = take_path(body["simulate"]) if body.get("simulate") else None
        # the guitar is in the browser: it streams the audio to /ws/stream (attach) once this returns
        browser = sim is None and (service() or body.get("input") == "browser")
        sr = _int(body.get("sr"))
        if browser and not (sr and 8000 <= sr <= 192000):
            fail(400, "bad_sample_rate", "Send the browser's sample rate (sr)")
        mode = ctx.get("mode") or body.get("mode", "wait")
        speed = ctx.get("speed") or _float(body.get("speed")) or 1.0
        chart = ropts.chart is not None
        opts = LiveOptions(
            mode=mode, speed=speed,
            device=a.get("device"), channel=a.get("channel") or 1, output_device=a.get("output_device"),
            samplerate=a.get("samplerate"), click=body.get("click", True),
            count_in=_int(body.get("count_in")),
            latency_ms=latency.for_browser(body.get("input_name"), _float(body.get("latency_ms")) or 0.0) if browser
            else (a.get("latency_ms") or 0.0),
            gate_db=a["gate_db"] if a.get("gate_db") is not None else -50.0,
            sensitivity=a.get("sensitivity") or 1.0, loop=bool(body.get("loop")) and ctx["type"] == "practice",
            trainer=bool(body.get("trainer")) and mode == "tempo" and ctx["type"] == "practice",
            speed_step=(_float(body.get("speed_step")) or 5) / 100, target=_float(body.get("target")) or 90,
            max_speed=(_float(body.get("max_speed")) or 100) / 100,
            legato=body.get("legato", not chart) and not chart,
            count_extras=not chart, transpose=_int(body.get("transpose")) or 0,
            simulate=sim, fast=bool(body.get("fast")) and sim is not None,
            backing=bool(body.get("backing")) and chart, hold=ctx.get("hold", 1.0),
            hum_hz=None if sim else a.get("hum_hz"),
            improv_key=ctx.get("key", "A"), improv_scale=ctx.get("scale", "minor_pentatonic"),
            # swing is felt, not measured: a swung chart gets a wider timing window
            timing_tol=0.09 if chart and (ropts.chart or {}).get("swing") else 0.06,
        )
        try:
            sess = LiveSession(ref, opts, src=StreamSource(sr) if browser else None)
        except AudioError as e:
            fail(400, "audio", str(e))
        if not body.get("simulate"):
            plan.pause_timer()          # it started: the session counts its own time
        S.session, S.section, S.ctx, S.final = sess, _section(body), ctx, None
        span = [time.time(), None]
        S.listened = [x for x in S.listened if x[1] is None or x[1] > span[0] - 600] + [span]

        def run():
            try:
                rep = sess.run()
                if ctx["type"] == "practice" and rep["summary"]["judged"] and not opts.simulate:
                    history.save(rep, S.section)
                rep["award"] = progress.on_session(ctx, rep)
                if ctx and ctx.get("type") == "exercise":
                    rep["award"]["next"] = catalog.next_step(ctx["lesson"], ctx["exercise"], rep["award"], progress.get())
                rep["award"]["practice_s"] = plan.record_session(ctx, rep)
                rep["context"] = ctx
                S.final = rep
            except Exception as e:  # kept in sess.error for the UI
                sess.error = sess.error or str(e)
            finally:
                span[1] = time.time()

        sess.running = True             # now, not once the thread runs: the browser may attach before that
        S.thread = threading.Thread(target=config.in_this_context(run), daemon=True)
        S.thread.start()
        if sess.remote:                 # a browser that never sends audio doesn't keep it busy
            threading.Timer(15, lambda: sess.src.n or sess.stop()).start()
        if ctx["type"] in ("drill", "neck"):  # the chord-change minute and the neck game stop by themselves
            threading.Timer(ctx["seconds"] + 1.5, sess.stop).start()
    return dict(ok=True, events=len(sess.events), context=ctx, stream=sess.remote,
                grid_bpm=round(60 / ref.grid.beat_len(ref.notes[0].start), 1))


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
    return dict(active=True, state=S.session.snapshot(), report=S.final, context=S.ctx)


@app.websocket("/ws/live")
async def ws_live(ws: WebSocket):
    await ws.accept()
    sent = None
    try:
        while True:
            sess = S.session
            if sess is not None:
                await ws.send_json(dict(type="state", state=sess.snapshot(), context=S.ctx))
                if S.final is not None and sent is not S.final:
                    sent = S.final
                    await ws.send_json(dict(type="report", report=S.final))
                if sess.error and not sess.running:
                    await ws.send_json(dict(type="error", error=sess.error))
            await asyncio.sleep(0.05)
    except (WebSocketDisconnect, RuntimeError):
        pass


# ---------------------------------------------------------------- audio from the browser
STREAM_HEADER = 8      # each binary frame: uint64 LE index of its first sample, then float32 LE samples


def _push_frame(src: StreamSource, b: bytes) -> None:
    if len(b) > STREAM_HEADER and (len(b) - STREAM_HEADER) % 4 == 0:
        src.push(int.from_bytes(b[:STREAM_HEADER], "little"), np.frombuffer(b, "<f4", offset=STREAM_HEADER))


def _wants_browser(ws: WebSocket) -> bool:
    """The tuner and the signal check listen to this browser's input (always, as a web service)."""
    return not ws.query_params.get("simulate") and (service() or ws.query_params.get("input") == "browser")


async def _browser_source(ws: WebSocket) -> StreamSource:
    """The first message of a browser input: {"type": "start", "sr"}; binary frames follow."""
    first = await ws.receive_json()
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
        raise CodedError("reference", str(e))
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
    the bass & drums likewise as {"type": "backing", "items": [[t, "kick" | "snare" | "hat" | "bass:<midi>"]...]}."""
    await ws.accept()
    probe = False
    try:
        first = await ws.receive_json()
        if first.get("type") == "attach" and first.get("to") == "calibrate":
            sess = None
            src = S.calib_src
            if not (src and S.calib.get("running")) or src.n:
                raise CodedError("no_session", "No calibration is waiting for audio from the browser")
        elif first.get("type") == "attach":
            sess = S.session
            if not (sess and sess.running and sess.remote) or sess.src.n:
                raise CodedError("no_session", "No session is waiting for audio from the browser")
            src = sess.src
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

    backing_on = bool(sess and sess.opts.backing and sess.use_click)

    async def send_updates():
        sent = sent_b = 0
        while alive():
            clicks = list(getattr(sess.follower, "clicks", None) or []) if sess else []
            if len(clicks) > sent:
                await ws.send_json(dict(type="clicks", clicks=[[round(t, 4), bool(a)] for t, a in clicks[sent:]]))
                sent = len(clicks)
            backing = list(getattr(sess.follower, "backing", None) or []) if backing_on else []
            if len(backing) > sent_b:        # bass & drums for a chart: played by the browser like the clicks
                await ws.send_json(dict(type="backing", items=[[round(t, 4), k] for t, k in backing[sent_b:]]))
                sent_b = len(backing)
            if probe:
                await ws.send_json(dict(type="state", state=sess.snapshot(), metrics=metrics()))
            await asyncio.sleep(0.05)
        if not probe:
            await ws.send_json(dict(type="ended"))

    sender = asyncio.create_task(send_updates())
    recv = None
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
            if m.get("type") == "stop":
                break
            if m.get("type") == "ping":
                await ws.send_json(dict(type="pong", t=m.get("t")))
        src.end()           # what was heard is graded; the session ends with it
        if probe:
            await asyncio.to_thread(th.join, 30)
            sender.cancel()
            if sess.error:
                await ws.send_json(dict(type="error", detail=dict(code="audio", message=sess.error)))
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
        await ws.send_json(dict(error=dict(code="audio", message=str(e))))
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
        await ws.send_json(dict(error=dict(code="audio", message=str(e))))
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
        r = signalcheck.analyze_notes(y, probe.sr, int(body.get("expected") or 6), config.instrument_tuning(),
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
    if body.get("gate_db") is not None:
        keys["gate_db"] = max(-90.0, min(-20.0, float(body["gate_db"])))
    if body.get("sensitivity") is not None:
        keys["sensitivity"] = max(0.3, min(3.0, float(body["sensitivity"])))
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
    if S.calib.get("running"):
        fail(409, "busy", "Calibration already running")
    if S.session and S.session.running:
        fail(409, "busy", "Stop practicing first")
    a = audio_settings()
    bpm = _float(body.get("bpm")) or 90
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
    S.calib, S.calib_src = calib, src
    names = (str(body.get("input_name") or "")[:200] or None, None) if browser else _device_names(a)

    def run():
        try:
            r = calibrate(a.get("device"), channel, a.get("output_device"), bpm=bpm, on_progress=calib.update,
                          loopback=loop, src=src)
            if r["ok"]:
                r["status"] = latency.record(r["method"], r["latency_ms"], r["spread_ms"], *names)
        except Exception as e:
            r = dict(ok=False, code="error", message=str(e))
        calib.update(running=False, result=r)

    threading.Thread(target=config.in_this_context(run), daemon=True).start()
    if src:      # a browser that never sends its input ends it
        threading.Timer(15, lambda: src.n or src.end()).start()
    return calib


@app.get("/api/calibrate")
def calibrate_state():
    return S.calib


def _device_names(a: dict) -> tuple[str | None, str | None]:
    """The names of the input and of the metronome output (the system default when none is chosen)."""
    try:
        import sounddevice as sd
        from ..audio_io import parse_device
        inp = sd.query_devices(parse_device(a.get("device")), "input")["name"]
        out = sd.query_devices(parse_device(a.get("output_device")), "output")["name"]
        return inp, out
    except Exception:
        return None, None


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
    return history.songs()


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
        song = Path(rpath).name if rpath and (config.SONGS_DIR / Path(rpath).name).exists() else None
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

    global ALLOWED_HOSTS
    if host in ("0.0.0.0", "::", ""):          # on the network (Docker, a phone): any host name, same origin only
        ALLOWED_HOSTS = None
    else:
        ALLOWED_HOSTS = LOOPBACK_HOSTS | {_host_name(host)}
    url = f"http://{host}:{port}/"
    if service():
        from ..db import migrate
        waiting = migrate.pending(db.url())
        if waiting:
            raise SystemExit(f"The database needs {len(waiting)} migration(s): run guitarr db migrate")
    print(f"guitarr {__version__} — open {url}  (Ctrl+C to quit)")
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    if not service():                         # desktop notifications: for the single-user app
        reminder.start_loop()
    else:
        jobs.start_threads()                  # GUITARR_WORKERS (1); 0 when `guitarr worker` runs apart
    uvicorn.run(app, host=host, port=port, log_level="warning")
