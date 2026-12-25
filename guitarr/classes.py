"""Classes, in the web service: a teacher invites students with a link. A student in a class shares their
weekly report (practice time, songs and scores, XP and skills: report.week) with that teacher, and gets
the setlists the teacher sends (assignments: the same content as an assignment file, see assignment.py).
A student can also share a recorded take with a teacher, who listens to it and comments on it (at a bar or
about the whole take); either of them can answer.
Either side can end it at any time; then nothing is shared anymore (the shared takes and comments go too).
"""
from __future__ import annotations

import hashlib
import os
import secrets

from pathlib import Path

from . import assignment, config, db, report
from .errors import CodedError

INVITE_DAYS = 14
MAX_NOTE = assignment.MAX_NOTE
MAX_COMMENT = 2000
SHARED_SHOWN = 10            # the latest shared takes shown per student or teacher


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def _me() -> str:
    return config.user_id()


def invite(base_url: str) -> dict:
    """A link for students to join your class (it works for INVITE_DAYS days, for anyone who has it)."""
    code = secrets.token_urlsafe(12)
    with db.pool().connection() as conn:
        conn.execute("INSERT INTO class_invites (code_hash, teacher_id, expires_at) "
                     "VALUES (%s, %s, now() + make_interval(days => %s))", (_hash(code), _me(), INVITE_DAYS))
    base = (os.environ.get("GUITARR_PUBLIC_URL") or base_url).rstrip("/")
    return dict(code=code, url=f"{base}/#/class?join={code}", days=INVITE_DAYS)


def _teacher_of(conn, code: str) -> dict:
    row = conn.execute("SELECT u.id::text AS id, u.email FROM class_invites i JOIN users u ON u.id = i.teacher_id "
                       "WHERE i.code_hash = %s AND i.expires_at > now()", (_hash(code or ""),)).fetchone()
    if row is None:
        raise CodedError("bad_invite", "This invitation is expired or wrong; ask your teacher for a new one")
    return row


def peek_invite(code: str) -> dict:
    """Whose class an invitation is for."""
    with db.pool().connection() as conn:
        t = _teacher_of(conn, code)
        joined = conn.execute("SELECT 1 FROM class_members WHERE teacher_id = %s AND student_id = %s",
                              (t["id"], _me())).fetchone()
    return dict(teacher=t["email"], yours=t["id"] == _me(), joined=bool(joined))


def join(code: str) -> dict:
    with db.pool().connection() as conn:
        t = _teacher_of(conn, code)
        if t["id"] == _me():
            raise CodedError("own_class", "That's your own class")
        conn.execute("INSERT INTO class_members (teacher_id, student_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                     (t["id"], _me()))
    return dict(teacher=t["email"])


def leave(teacher_id: str) -> None:
    """A student leaves a class."""
    with db.pool().connection() as conn:
        conn.execute("DELETE FROM class_members WHERE teacher_id = %s AND student_id = %s", (teacher_id, _me()))
        conn.execute("DELETE FROM shared_takes WHERE teacher_id = %s AND student_id = %s", (teacher_id, _me()))


def remove(student_id: str) -> None:
    """A teacher removes a student."""
    with db.pool().connection() as conn:
        conn.execute("DELETE FROM class_members WHERE teacher_id = %s AND student_id = %s", (_me(), student_id))
        conn.execute("DELETE FROM shared_takes WHERE teacher_id = %s AND student_id = %s", (_me(), student_id))


def _student(conn, student_id: str) -> dict:
    row = conn.execute("SELECT u.id::text AS id, u.email FROM class_members m JOIN users u ON u.id = m.student_id "
                       "WHERE m.teacher_id = %s AND m.student_id = %s", (_me(), student_id)).fetchone()
    if row is None:
        raise CodedError("not_your_student", "That person isn't in your class")
    return row


def student_report(student_id: str) -> dict:
    """A student's weekly report, for their teacher."""
    with db.pool().connection() as conn:
        s = _student(conn, student_id)
    with config.use_user(s["id"]):
        r = report.week()
    return dict(r, student=s["email"])


def _summary(r: dict) -> dict:
    return dict(minutes=r["minutes"], active_days=r["active_days"], streak=r["streak"], xp=r["xp"],
                level=r["level"], songs=len(r["songs"]))


def overview() -> dict:
    """Your class (as a teacher) and your teachers (as a student), with what's waiting for you."""
    me = _me()
    with db.pool().connection() as conn:
        students = conn.execute(
            "SELECT u.id::text AS id, u.email, m.joined_at FROM class_members m JOIN users u ON u.id = m.student_id "
            "WHERE m.teacher_id = %s ORDER BY lower(u.email)", (me,)).fetchall()
        teachers = conn.execute(
            "SELECT u.id::text AS id, u.email, m.joined_at FROM class_members m JOIN users u ON u.id = m.teacher_id "
            "WHERE m.student_id = %s ORDER BY lower(u.email)", (me,)).fetchall()
        inbox = conn.execute(
            "SELECT a.id, u.email AS teacher, a.payload, a.created_at FROM assignments a JOIN users u ON u.id = a.teacher_id "
            "WHERE a.student_id = %s AND a.answered_at IS NULL ORDER BY a.id", (me,)).fetchall()
        sent = conn.execute(
            "SELECT id, student_id::text AS student_id, payload->>'name' AS name, created_at, answered_at, accepted "
            "FROM assignments WHERE teacher_id = %s ORDER BY id DESC LIMIT 100", (me,)).fetchall()
        to_me = _shared_takes(conn, "teacher_id")
        by_me = _shared_takes(conn, "student_id")
    out_students = []
    for s in students:
        with config.use_user(s["id"]):
            summary = _summary(report.week())
        out_students.append(dict(id=s["id"], email=s["email"], joined_at=s["joined_at"].isoformat(), week=summary,
                                 sent=[dict(id=a["id"], name=a["name"], created_at=a["created_at"].isoformat(),
                                            state="pending" if a["answered_at"] is None
                                            else "accepted" if a["accepted"] else "dismissed")
                                       for a in sent if a["student_id"] == s["id"]][:5],
                                 takes=to_me.get(s["id"], [])))
    return dict(
        students=out_students,
        teachers=[dict(id=t["id"], email=t["email"], joined_at=t["joined_at"].isoformat(), takes=by_me.get(t["id"], []))
                  for t in teachers],
        inbox=[dict(id=a["id"], teacher=a["teacher"], name=a["payload"].get("name"), note=a["payload"].get("note"),
                    items=len(a["payload"].get("items", [])), created_at=a["created_at"].isoformat()) for a in inbox])


def send(student_id: str, setlist_id: str, note: str = "") -> dict:
    """Sends one of your setlists to a student of yours, with a note."""
    from psycopg.types.json import Jsonb
    from .setlists import SetlistError
    try:
        payload = assignment.export(setlist_id, str(note or "")[:MAX_NOTE])
    except (SetlistError, KeyError) as e:
        raise CodedError("setlist_not_found", "That setlist doesn't exist") from e
    with db.pool().connection() as conn:
        _student(conn, student_id)
        row = conn.execute("INSERT INTO assignments (teacher_id, student_id, payload) VALUES (%s, %s, %s) RETURNING id",
                           (_me(), student_id, Jsonb(payload))).fetchone()
    return dict(id=row["id"], name=payload["name"])


def answer(assignment_id: int, accept: bool) -> dict:
    """A student takes an assignment (a new setlist, with the teacher's charts) or dismisses it."""
    with db.pool().connection() as conn:
        row = conn.execute("UPDATE assignments a SET answered_at = now(), accepted = %s FROM class_members m "
                           "WHERE m.teacher_id = a.teacher_id AND m.student_id = a.student_id "
                           "AND a.id = %s AND a.student_id = %s AND a.answered_at IS NULL RETURNING a.payload",
                           (accept, assignment_id, _me())).fetchone()     # a second click finds it answered
    if row is None:
        raise CodedError("no_assignment", "That assignment isn't waiting for you")
    result = None
    if accept:                       # with that connection given back: a whole class accepting at once would run out of them
        try:
            result = assignment.import_(row["payload"])
        except Exception as e:
            with db.pool().connection() as conn:
                conn.execute("UPDATE assignments SET answered_at = NULL, accepted = NULL WHERE id = %s", (assignment_id,))
            if isinstance(e, assignment.AssignmentError):
                raise CodedError("not_assignment", str(e)) from e
            raise
    return dict(accepted=accept, setlist=result and result["setlist"], missing_songs=result and result["missing_songs"])


# ---------------------------------------------------------------- shared takes
def share_take(teacher_id: str, take: str, note: str = "") -> dict:
    """A student shares one of their takes with a teacher of theirs."""
    name = Path(str(take or "")).name
    if not name or name.startswith(".") or not (config.TAKES_DIR / name).is_file():
        raise CodedError("take_not_found", "That take doesn't exist")
    with db.pool().connection() as conn:
        if conn.execute("SELECT 1 FROM class_members WHERE teacher_id = %s AND student_id = %s",
                        (teacher_id, _me())).fetchone() is None:
            raise CodedError("not_your_teacher", "You're not in that class")
        row = conn.execute("INSERT INTO shared_takes (student_id, teacher_id, take, note) VALUES (%s, %s, %s, %s) "
                           "RETURNING id", (_me(), teacher_id, name, str(note or "")[:MAX_NOTE])).fetchone()
    return dict(id=row["id"])


def _shared(conn, shared_id: int) -> dict:
    """A shared take you're part of (its student or its teacher, still in that class)."""
    row = conn.execute(
        "SELECT s.id, s.student_id::text AS student_id, s.teacher_id::text AS teacher_id, s.take FROM shared_takes s "
        "JOIN class_members m ON m.teacher_id = s.teacher_id AND m.student_id = s.student_id "
        "WHERE s.id = %s AND %s IN (s.student_id, s.teacher_id)", (shared_id, _me())).fetchone()
    if row is None:
        raise CodedError("no_shared_take", "That take isn't shared with you")
    return row


def shared_take_path(shared_id: int) -> Path:
    """The audio of a shared take, for its teacher or its student."""
    with db.pool().connection() as conn:
        row = _shared(conn, shared_id)
    p = config.user_home(row["student_id"]) / "takes" / row["take"]
    if not p.is_file():
        raise CodedError("take_not_found", "The student deleted that take")
    return p


def comment(shared_id: int, text: str, bar=None) -> dict:
    """A comment on a shared take, by its teacher or its student, at a bar or (bar None) about all of it."""
    text = str(text or "").strip()[:MAX_COMMENT]
    if not text:
        raise CodedError("empty_comment", "Write something first")
    try:
        bar = int(bar) if bar not in (None, "") else None
    except (TypeError, ValueError, OverflowError):
        raise CodedError("bad_bar", "The bar is a number") from None
    if bar is not None and not 1 <= bar <= 9999:
        raise CodedError("bad_bar", "The bar is a number")
    with db.pool().connection() as conn:
        _shared(conn, shared_id)
        row = conn.execute("INSERT INTO take_comments (shared_id, author_id, bar, text) VALUES (%s, %s, %s, %s) "
                           "RETURNING id", (shared_id, _me(), bar, text)).fetchone()
    return dict(id=row["id"])


def _shared_takes(conn, column: str) -> dict[str, list[dict]]:
    """Your latest shared takes, by the other person's id: as a teacher (column "teacher_id") or a student."""
    other = "student_id" if column == "teacher_id" else "teacher_id"
    rows = conn.execute(
        f"SELECT * FROM (SELECT s.id, s.{other}::text AS other, s.take, s.note, s.created_at, "
        f"row_number() OVER (PARTITION BY s.{other} ORDER BY s.id DESC) AS n FROM shared_takes s "
        f"JOIN class_members m ON m.teacher_id = s.teacher_id AND m.student_id = s.student_id "
        f"WHERE s.{column} = %s) x WHERE n <= %s ORDER BY id DESC", (_me(), SHARED_SHOWN)).fetchall()
    ids = [r["id"] for r in rows]
    notes = conn.execute(
        "SELECT c.shared_id, c.bar, c.text, c.created_at, u.email, c.author_id = %s AS mine FROM take_comments c "
        "JOIN users u ON u.id = c.author_id WHERE c.shared_id = ANY(%s) ORDER BY c.id", (_me(), ids)).fetchall() if ids else []
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(r["other"], []).append(dict(
            id=r["id"], take=r["take"], note=r["note"], created_at=r["created_at"].isoformat(),
            comments=[dict(bar=c["bar"], text=c["text"], by=c["email"], mine=c["mine"], at=c["created_at"].isoformat())
                      for c in notes if c["shared_id"] == r["id"]]))
    return out

