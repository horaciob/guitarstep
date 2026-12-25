"""Background jobs for the web service: slow work (transcribing a recording with basic-pitch, separating
the guitar with Demucs, analyzing a take) runs in a worker, not in the request.

A request that needs one enqueues it and answers 202 {"job": {...}, "retry": bool}; the page waits for it at
/api/jobs/<id> (lib/ui.js api() does it for every call) and gets the job's result, or sends its request again
when `retry` (the job only prepared what the request needs). Workers: `guitarr worker` (any number of them, a
job is claimed with FOR UPDATE SKIP LOCKED) or threads of the app itself (GUITARR_WORKERS, 1 by default; 0 when
a worker service runs). A job runs as its user (config.use_user).

    GUITARR_JOBS_PER_USER (3): jobs one user can have waiting or running at once
"""
from __future__ import annotations

import contextlib
import contextvars
import os
import threading
import time

from . import config, db
from .errors import CodedError

HANDLERS: dict = {}
_running: contextvars.ContextVar[bool] = contextvars.ContextVar("guitarr_job", default=False)
BEAT_S = 60               # a running job says this often that its worker is there
STALE_MINUTES = 5         # one that hasn't for this long lost it: it's tried again
MAX_ATTEMPTS = 2
KEEP_DAYS = 7             # finished jobs are deleted after this
TIDY_EVERY_S = 600
_tidied = [0.0]


def per_user() -> int:
    return int(os.environ.get("GUITARR_JOBS_PER_USER") or 3)


def handler(kind: str):
    """Registers fn(args) -> result (JSON) as the work of a kind of job."""
    def deco(fn):
        HANDLERS[kind] = fn
        return fn
    return deco


class JobPending(Exception):
    """Raised by a request that has to wait for a job: the server answers 202 with it."""

    def __init__(self, job: dict, retry: bool = False):
        super().__init__(job["kind"])
        self.job, self.retry = job, retry


def in_job() -> bool:
    """True inside a job (where the slow work is done, not deferred to another job)."""
    return _running.get()


def public(row: dict) -> dict:
    return dict(id=row["id"], kind=row["kind"], status=row["status"], result=row["result"], error=row["error"])


def enqueue(kind: str, args: dict) -> dict:
    """The current user's job of this kind with these arguments: the one waiting or running already, or a new one."""
    from psycopg.types.json import Jsonb
    user = config.user_id()
    with db.pool().connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (user,))      # one enqueue per user at a time
        row = conn.execute("SELECT * FROM jobs WHERE user_id = %s AND kind = %s AND args = %s "
                           "AND status IN ('queued', 'running')", (user, kind, Jsonb(args))).fetchone()
        if row:
            return public(row)
        n = conn.execute("SELECT count(*) AS n FROM jobs WHERE user_id = %s AND status IN ('queued', 'running')",
                         (user,)).fetchone()["n"]
        if n >= per_user():
            raise CodedError("too_many_jobs", "Wait for what's being prepared to finish first")
        row = conn.execute("INSERT INTO jobs (user_id, kind, args, zone) VALUES (%s, %s, %s, %s) RETURNING *",
                           (user, kind, Jsonb(args), config.zone())).fetchone()
    return public(row)


def get(job_id: int) -> dict | None:
    """One of the current user's jobs."""
    with db.pool().connection() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = %s AND user_id = %s", (job_id, config.user_id())).fetchone()
    return row and public(row)


def _claim(conn) -> dict | None:
    conn.execute("UPDATE jobs SET status = 'queued' WHERE status = 'running' AND attempts < %s "
                 "AND coalesce(seen_at, started_at) < now() - make_interval(mins => %s)", (MAX_ATTEMPTS, STALE_MINUTES))
    conn.execute("UPDATE jobs SET status = 'failed', finished_at = now(), "
                 "error = '{\"code\": \"job_failed\", \"message\": \"The job stopped halfway\"}' "
                 "WHERE status = 'running' AND coalesce(seen_at, started_at) < now() - make_interval(mins => %s)", (STALE_MINUTES,))
    return conn.execute(
        "UPDATE jobs SET status = 'running', started_at = now(), seen_at = now(), attempts = attempts + 1 WHERE id = "
        "(SELECT id FROM jobs WHERE status = 'queued' ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *").fetchone()


@contextlib.contextmanager
def _beating(job_id: int):
    done = threading.Event()

    def beat():
        while not done.wait(BEAT_S):
            with contextlib.suppress(Exception):          # the database restarting: next time
                with db.pool().connection() as conn:
                    conn.execute("UPDATE jobs SET seen_at = now() WHERE id = %s", (job_id,))
    threading.Thread(target=beat, daemon=True, name="guitarr-job-beat").start()
    try:
        yield
    finally:
        done.set()


def _finish(job_id: int, result, error: dict | None) -> None:
    from psycopg.types.json import Jsonb
    with db.pool().connection() as conn:
        conn.execute("UPDATE jobs SET status = %s, result = %s, error = %s, finished_at = now() WHERE id = %s",
                     ("failed" if error else "done", None if result is None else Jsonb(result), error and Jsonb(error), job_id))


def run_next() -> bool:
    """Runs one waiting job; False when there was none."""
    import psycopg
    with db.pool().connection() as conn:
        row = _claim(conn)
        if row is None:
            if time.monotonic() - _tidied[0] > TIDY_EVERY_S:
                _tidied[0] = time.monotonic()
                tidy(conn)
            return False
    result = error = None
    try:
        fn = HANDLERS.get(row["kind"])
        if fn is None:
            raise CodedError("job_failed", f"Unknown job: {row['kind']}")
        tok = _running.set(True)
        try:
            with config.use_user(str(row["user_id"])), config.use_zone(row["zone"]), _beating(row["id"]):
                result = fn(row["args"])
        finally:
            _running.reset(tok)
    except CodedError as e:
        error = dict(code=e.code, message=str(e))
    except Exception as e:  # noqa: BLE001 - the job fails, the worker goes on
        detail = getattr(e, "detail", None)          # an HTTPException from a shared helper
        error = detail if isinstance(detail, dict) else dict(code="job_failed", message=str(e) or type(e).__name__)
    try:
        _finish(row["id"], result, error)
    except (TypeError, ValueError, psycopg.DataError) as e:      # a result that can't be kept: it failed, instead of running for ever
        _finish(row["id"], None, dict(code="job_failed", message=str(e)))
    return True


def tidy(conn) -> None:
    """Deletes what expired: finished jobs, sign-in links and attempts (kept a day for the rate limits), sessions, invitations."""
    conn.execute("DELETE FROM jobs WHERE finished_at < now() - make_interval(days => %s)", (KEEP_DAYS,))
    conn.execute("DELETE FROM login_tokens WHERE expires_at < now() - interval '1 day'")
    conn.execute("DELETE FROM sessions WHERE expires_at < now()")
    conn.execute("DELETE FROM class_invites WHERE expires_at < now()")
    conn.execute("DELETE FROM auth_attempts WHERE at < now() - interval '1 day'")
    tidy_imported()


IMPORTED_DAYS = 30


def tidy_imported(days: int = IMPORTED_DAYS) -> int:
    """Deletes the files and folders kept as `<name>.imported` once moved into the database (plan.json.imported,
    history.imported, charts.imported…) after `days`: they were a safety copy, and they count against the space."""
    import shutil
    cutoff = time.time() - days * 86400
    gone = 0
    for p in (config.BASE / "users").glob("*/*.imported"):
        try:
            st = p.stat()
            if max(st.st_mtime, st.st_ctime) < cutoff:     # ctime: when it was renamed (moved in)
                shutil.rmtree(p) if p.is_dir() else p.unlink()
                gone += 1
        except OSError:
            continue
    return gone


def work(stop: threading.Event | None = None, idle_s: float = 1.0) -> None:
    """Runs jobs until `stop` is set."""
    stop = stop or threading.Event()
    while not stop.is_set():
        try:
            busy = run_next()
        except Exception as e:  # noqa: BLE001 - e.g. the database restarting: try again in a moment
            print(f"[guitarr] worker: {e}", flush=True)
            busy = False
        if not busy:
            stop.wait(idle_s)


def start_threads(n: int | None = None) -> None:
    n = int(os.environ.get("GUITARR_WORKERS", "1")) if n is None else n
    for _ in range(n):
        threading.Thread(target=work, daemon=True, name="guitarr-worker").start()


def wait(job_id: int, timeout_s: float = 30) -> dict | None:
    """The job once it finished (tests)."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        j = get(job_id)
        if j and j["status"] in ("done", "failed"):
            return j
        time.sleep(0.05)
    return get(job_id)
