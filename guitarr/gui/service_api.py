"""The web service's own pages: signing in, classes (a teacher and their students), admin, and jobs."""
from __future__ import annotations

import os
from typing import Annotated

from fastapi import APIRouter, Path, Request
from fastapi.responses import FileResponse

from .. import accounts, jobs, quota
from . import common

router = APIRouter()
RowId = Annotated[int, Path(ge=0, le=2**63 - 1)]          # what a Postgres bigint takes


def _need_service():
    if not common.service():
        common.fail(404, "not_a_service", "Accounts exist only in the web service")


def _secure_cookies() -> bool:
    return (os.environ.get("GUITARR_PUBLIC_URL") or "").startswith("https://")


def _public_base(request: Request) -> str:
    """The address for links we send (sign-in, invitations). On the network the Host header is anyone's to set,
    so a link built from it could send its token elsewhere: there it must come from GUITARR_PUBLIC_URL."""
    if os.environ.get("GUITARR_PUBLIC_URL"):
        return os.environ["GUITARR_PUBLIC_URL"]
    if common.ALLOWED_HOSTS is None:
        common.fail(500, "no_public_url", "The server needs GUITARR_PUBLIC_URL (its address) to send links")
    return str(request.base_url)


@router.post("/api/auth/link")
def auth_link(body: dict, request: Request):
    """Emails a sign-in link (printed to the server log without SMTP settings)."""
    from fastapi.responses import JSONResponse
    import secrets
    _need_service()
    browser = request.cookies.get(accounts.BROWSER_COOKIE) or secrets.token_urlsafe(24)
    accounts.request_link(body.get("email"), _public_base(request), browser=browser, ip=_ip(request))
    r = JSONResponse(dict(ok=True))
    r.set_cookie(accounts.BROWSER_COOKIE, browser, max_age=accounts.LINK_MINUTES * 60, httponly=True,
                 samesite="lax", secure=_secure_cookies())
    return r


@router.get("/auth/verify")
def auth_verify():
    """The link from the email: a page that shows whose account it is; its button signs in (POST)."""
    _need_service()
    return FileResponse(common.STATIC / "signin.html", headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.get("/api/auth/link")
def auth_link_info(request: Request, token: str = ""):
    _need_service()
    return accounts.peek_link(token, request.cookies.get(accounts.BROWSER_COOKIE))


@router.post("/api/auth/verify")
def auth_redeem(body: dict):
    _need_service()
    session, _ = accounts.redeem_link(str(body.get("token") or ""))
    return _signed_in(session)


@router.post("/api/auth/password")
def auth_password(body: dict, request: Request):
    """Signs in with an email and the password set on the server (guitarr user password)."""
    _need_service()
    session, _ = accounts.sign_in_password(body.get("email"), str(body.get("password") or ""), ip=_ip(request))
    return _signed_in(session)


def _ip(request: Request) -> str | None:
    """The address a request came from (behind the https proxy, uvicorn takes it from X-Forwarded-For)."""
    return request.client.host if request.client else None


def _signed_in(session: str):
    from fastapi.responses import JSONResponse
    r = JSONResponse(dict(ok=True))
    r.set_cookie(accounts.COOKIE, session, max_age=accounts.SESSION_DAYS * 86400, httponly=True, samesite="lax",
                 secure=_secure_cookies())
    r.delete_cookie(accounts.BROWSER_COOKIE)
    return r


@router.get("/api/auth/me")
def auth_me(request: Request):
    user = request.scope.get("state", {}).get("user")
    from .. import admin
    return dict(service=common.service(), user=user and dict(email=user["email"], admin=admin.is_admin(user)),
                usage=quota.usage())


# ---------------------------------------------------------------- classes (web service)
@router.get("/api/class")
def class_overview():
    """Your students (with their week), your teachers, and the assignments waiting for you."""
    from .. import classes
    _need_service()
    return classes.overview()


@router.post("/api/class/invite")
def class_invite(request: Request):
    from .. import classes
    _need_service()
    return classes.invite(_public_base(request))


@router.get("/api/class/invite/{code}")
def class_invite_info(code: str):
    from .. import classes
    _need_service()
    return classes.peek_invite(code)


@router.post("/api/class/join")
def class_join(body: dict):
    from .. import classes
    _need_service()
    return classes.join(str(body.get("code") or ""))


@router.delete("/api/class/teachers/{teacher_id}")
def class_leave(teacher_id: str):
    from .. import classes
    _need_service()
    classes.leave(_uuid(teacher_id))
    return dict(ok=True)


@router.delete("/api/class/students/{student_id}")
def class_remove(student_id: str):
    from .. import classes
    _need_service()
    classes.remove(_uuid(student_id))
    return dict(ok=True)


@router.get("/api/class/students/{student_id}/report")
def class_student_report(student_id: str):
    from .. import classes
    _need_service()
    return classes.student_report(_uuid(student_id))


@router.post("/api/class/students/{student_id}/assignments")
def class_send(student_id: str, body: dict):
    from .. import classes
    _need_service()
    return classes.send(_uuid(student_id), str(body.get("setlist") or ""), body.get("note") or "")


@router.post("/api/class/assignments/{assignment_id}")
def class_answer(assignment_id: RowId, body: dict):
    from .. import classes
    _need_service()
    return classes.answer(assignment_id, bool(body.get("accept")))


@router.post("/api/class/teachers/{teacher_id}/takes")
def class_share_take(teacher_id: str, body: dict):
    """A student shares one of their takes with a teacher of theirs."""
    from .. import classes
    _need_service()
    return classes.share_take(_uuid(teacher_id), body.get("take"), body.get("note") or "")


@router.get("/api/class/takes/{shared_id}/audio")
def class_take_audio(shared_id: RowId):
    from .. import classes
    _need_service()
    p = classes.shared_take_path(shared_id)
    return FileResponse(p, media_type="audio/wav" if p.suffix.lower() == ".wav" else None)


@router.post("/api/class/takes/{shared_id}/comments")
def class_take_comment(shared_id: RowId, body: dict):
    from .. import classes
    _need_service()
    return classes.comment(shared_id, body.get("text"), body.get("bar"))


def _uuid(v: str) -> str:
    import uuid
    try:
        return str(uuid.UUID(v))
    except ValueError:
        common.fail(404, "no_user", "No such account")


# ---------------------------------------------------------------- admin (web service)
def _need_admin(request: Request):
    from .. import admin
    _need_service()
    if not admin.is_admin(request.scope.get("state", {}).get("user")):
        common.fail(403, "not_admin", "Only admins can do that")


@router.get("/api/admin")
def admin_overview(request: Request):
    from .. import admin
    _need_admin(request)
    return admin.overview()


@router.post("/api/admin/users/{user_id}")
def admin_user(user_id: str, body: dict, request: Request):
    from .. import admin
    _need_admin(request)
    admin.block(_uuid(user_id), bool(body.get("blocked")))
    return dict(ok=True)


@router.get("/api/jobs/{job_id}")
def job_state(job_id: RowId):
    """A job of yours: {id, kind, status: queued | running | done | failed, result, error}."""
    _need_service()
    j = jobs.get(job_id)
    if j is None:
        common.fail(404, "no_job", "No such job")
    return j


@router.post("/api/auth/signout")
def auth_signout(request: Request):
    from fastapi.responses import JSONResponse
    _need_service()
    from .. import private_songs
    private_songs.forget_all()          # the songs this browser handed over (another one hands them over again)
    accounts.sign_out(common.session_cookie(request.scope))
    r = JSONResponse(dict(ok=True))
    r.delete_cookie(accounts.COOKIE)
    return r
