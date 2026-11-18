"""Accounts for the web service: sign in with a one-time link sent by email, or with a password set on the
server's console (`guitarr user password`); stay signed in with a cookie.

Only SHA-256 hashes of the link and cookie tokens are stored, so a copy of the database can't be
used to sign in. Without SMTP settings (local Docker Compose) the link is printed to the server
log instead of being emailed: `docker compose logs guitarr`.

    GUITARR_SMTP_HOST, GUITARR_SMTP_PORT (587), GUITARR_SMTP_USER, GUITARR_SMTP_PASSWORD,
    GUITARR_SMTP_TLS (starttls; ssl on port 465; off for a local mail catcher),
    GUITARR_MAIL_FROM, GUITARR_PUBLIC_URL (the address in the link, e.g. https://guitarr.example)
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import smtplib
import ssl
from email.message import EmailMessage

from . import db
from .errors import CodedError

LINK_MINUTES = 15
SESSION_DAYS = 30
LINKS_PER_HOUR = 5                 # per email address
COOKIE = "guitarr_session"
BROWSER_COOKIE = "guitarr_login"   # marks the browser that asked for a link
MIN_PASSWORD = 8
MAX_FAILED = 10                    # wrong passwords in a row before a pause
# from one address (any email): sign-in links per hour, wrong passwords per PAUSE_MINUTES
IP_LINKS_PER_HOUR = 20
IP_FAILED = 30
PAUSE_MINUTES = 15
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def normalize_email(email) -> str:
    e = str(email or "").strip()
    if len(e) > 254 or not EMAIL.match(e):
        raise CodedError("bad_email", "That doesn't look like an email address")
    return e


def _ip_limit(conn, ip: str | None, kind: str, most: int, minutes: int) -> None:
    """Refuses when `ip` already made `most` attempts of `kind` in the last `minutes`."""
    if not ip:
        return
    n = conn.execute("SELECT count(*) AS n FROM auth_attempts WHERE ip = %s AND kind = %s "
                     "AND at > now() - make_interval(mins => %s)", (ip, kind, minutes)).fetchone()["n"]
    if n >= most:
        raise CodedError("too_many_requests", "Too many attempts from your connection; try again later")


def _ip_attempt(conn, ip: str | None, kind: str) -> None:
    if ip:
        conn.execute("INSERT INTO auth_attempts (ip, kind) VALUES (%s, %s)", (ip, kind))


def request_link(email, base_url: str, send=None, browser: str | None = None, ip: str | None = None) -> None:
    """Sends a sign-in link (a new account is made when it's first used). `browser` is the
    BROWSER_COOKIE of the browser that asked, to tell later whether the link is opened there;
    `ip` the address it came from (it can ask for IP_LINKS_PER_HOUR links an hour, for any emails)."""
    email = normalize_email(email)
    token = secrets.token_urlsafe(32)
    with db.pool().connection() as conn:
        _ip_limit(conn, ip, "link", IP_LINKS_PER_HOUR, 60)
        _ip_attempt(conn, ip, "link")
        n = conn.execute("SELECT count(*) AS n FROM login_tokens WHERE lower(email) = lower(%s) "
                         "AND created_at > now() - interval '1 hour'", (email,)).fetchone()["n"]
        if n >= LINKS_PER_HOUR:
            raise CodedError("too_many_links", "Too many sign-in links for this address; try again in an hour")
        _insert_link(conn, token, email, browser)
    (send or send_link)(email, _link_url(base_url, token))


def _insert_link(conn, token: str, email: str, browser: str | None) -> None:
    conn.execute("INSERT INTO login_tokens (token_hash, email, expires_at, browser_hash) "
                 "VALUES (%s, %s, now() + make_interval(mins => %s), %s)",
                 (_hash(token), email, LINK_MINUTES, browser and _hash(browser)))


def _link_url(base_url: str, token: str) -> str:
    return f"{(os.environ.get('GUITARR_PUBLIC_URL') or base_url).rstrip('/')}/auth/verify?token={token}"


def console_link(email, base_url: str = "http://localhost:8765") -> str:
    """A sign-in link made on the server's console (`guitarr user link`), for when there's no mail server:
    the account is created now if it's new. Only someone with access to the server can make one."""
    email = normalize_email(email)
    token = secrets.token_urlsafe(32)
    ensure_user(email)
    with db.pool().connection() as conn:
        _insert_link(conn, token, email, None)
    return _link_url(base_url, token)


def ensure_user(email) -> dict:
    """The account of an email, made now if it's new: {id, email}."""
    email = normalize_email(email)
    with db.pool().connection() as conn:
        conn.execute("INSERT INTO users (email) VALUES (%s) ON CONFLICT ((lower(email))) DO NOTHING", (email,))
        return conn.execute("SELECT id::text AS id, email FROM users WHERE lower(email) = lower(%s)", (email,)).fetchone()


def send_link(email: str, url: str) -> None:
    host = os.environ.get("GUITARR_SMTP_HOST")
    if not host:
        print(f"[guitarr] sign-in link for {email}: {url}", flush=True)
        return
    msg = EmailMessage()
    msg["Subject"] = "Your guitarr sign-in link"
    msg["From"] = os.environ.get("GUITARR_MAIL_FROM", "guitarr <no-reply@localhost>")
    msg["To"] = email
    msg.set_content(f"Open this link to sign in to guitarr (it works once, for {LINK_MINUTES} minutes):\n\n{url}\n\n"
                    "If you didn't ask for it, ignore this email.")
    try:
        with _smtp(host) as s:
            if os.environ.get("GUITARR_SMTP_USER"):
                s.login(os.environ["GUITARR_SMTP_USER"], os.environ.get("GUITARR_SMTP_PASSWORD", ""))
            s.send_message(msg)
    except (smtplib.SMTPException, OSError) as e:
        print(f"[guitarr] couldn't send the sign-in email: {type(e).__name__}: {e}", flush=True)
        raise CodedError("mail_failed", "Couldn't send the email; try again in a few minutes") from None


def _smtp(host: str) -> smtplib.SMTP:
    """A connection to the mail server: TLS from the start on port 465, else STARTTLS (GUITARR_SMTP_TLS)."""
    port = int(os.environ.get("GUITARR_SMTP_PORT", "587"))
    tls = (os.environ.get("GUITARR_SMTP_TLS") or ("ssl" if port == 465 else "starttls")).lower()
    if tls == "ssl":
        return smtplib.SMTP_SSL(host, port, timeout=15, context=ssl.create_default_context())
    s = smtplib.SMTP(host, port, timeout=15)
    if tls == "starttls":
        try:
            s.starttls(context=ssl.create_default_context())
        except BaseException:
            s.close()
            raise
    return s


def peek_link(token: str, browser: str | None = None) -> dict:
    """Whose link this is, without using it: opening a link only shows "sign in as …" (so a link
    someone else sent you, or a mail scanner opening it, doesn't sign anybody in)."""
    with db.pool().connection() as conn:
        row = conn.execute("SELECT email, browser_hash FROM login_tokens WHERE token_hash = %s AND used_at IS NULL "
                           "AND expires_at > now()", (_hash(token or ""),)).fetchone()
    if row is None:
        raise CodedError("bad_link", "This sign-in link is used or expired; ask for a new one")
    # a link made on the console wasn't asked for in any browser: no warning
    same = row["browser_hash"] is None or bool(browser and row["browser_hash"] == _hash(browser))
    return dict(email=row["email"], same_browser=same)


def redeem_link(token: str) -> tuple[str, dict]:
    """A link token → (session token for the cookie, user). The link works once."""
    with db.pool().connection() as conn:
        row = conn.execute("UPDATE login_tokens SET used_at = now() WHERE token_hash = %s AND used_at IS NULL "
                           "AND expires_at > now() RETURNING email", (_hash(token or ""),)).fetchone()
        if row is None:
            raise CodedError("bad_link", "This sign-in link is used or expired; ask for a new one")
        user = conn.execute(
            "INSERT INTO users (email, last_login) VALUES (%s, now()) "
            "ON CONFLICT ((lower(email))) DO UPDATE SET last_login = now() RETURNING id::text AS id, email, blocked_at",
            (row["email"],)).fetchone()
        if user.pop("blocked_at") is not None:
            raise CodedError("blocked", "This account is blocked")
        session = _new_session(conn, user["id"])
    return session, user


def _new_session(conn, user_id: str) -> str:
    session = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions (token_hash, user_id, expires_at) "
                 "VALUES (%s, %s, now() + make_interval(days => %s))", (_hash(session), user_id, SESSION_DAYS))
    return session


# ---------------------------------------------------------------- passwords

def _hash_password(password: str, salt: bytes | None = None, n: int = 2 ** 15, r: int = 8, p: int = 1) -> str:
    salt = salt or secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=64 * 1024 ** 2, dklen=32)
    b64 = lambda b: base64.b64encode(b).decode()
    return f"scrypt${n}${r}${p}${b64(salt)}${b64(key)}"


def _password_ok(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, _key = stored.split("$")
        again = _hash_password(password, base64.b64decode(salt), int(n), int(r), int(p))
    except ValueError:
        return False
    return hmac.compare_digest(again, stored)


_DUMMY = None


def set_password(email, password: str) -> dict:
    """Sets (or changes) an account's password; the account is made if it's new. Returns the user."""
    email = normalize_email(email)
    if len(password or "") < MIN_PASSWORD:
        raise CodedError("short_password", f"The password needs at least {MIN_PASSWORD} characters")
    with db.pool().connection() as conn:
        return conn.execute(
            "INSERT INTO users (email, password_hash) VALUES (%s, %s) ON CONFLICT ((lower(email))) "
            "DO UPDATE SET password_hash = EXCLUDED.password_hash, failed_logins = 0, failed_at = NULL "
            "RETURNING id::text AS id, email", (email, _hash_password(password))).fetchone()


def sign_in_password(email, password: str, ip: str | None = None) -> tuple[str, dict]:
    """Email and password → (session token for the cookie, user). After MAX_FAILED wrong passwords in a row the
    account waits PAUSE_MINUTES. A wrong email and a wrong password get the same answer."""
    global _DUMMY
    email = normalize_email(email)
    error = None
    with db.pool().connection() as conn:
        _ip_limit(conn, ip, "password", IP_FAILED, PAUSE_MINUTES)
        user = conn.execute(
            "SELECT id::text AS id, email, password_hash, blocked_at, failed_logins, "
            "failed_at > now() - make_interval(mins => %s) AS recent FROM users WHERE lower(email) = lower(%s) FOR UPDATE",
            (PAUSE_MINUTES, email)).fetchone()
        if user is None or not user["password_hash"]:
            _DUMMY = _DUMMY or _hash_password("guitarr")
            _password_ok(password or "", _DUMMY)               # the same time as a real check
            error = ("bad_password", "Wrong email or password")
            _ip_attempt(conn, ip, "password")
        elif user["recent"] and user["failed_logins"] >= MAX_FAILED:
            error = ("too_many_attempts", f"Too many wrong passwords; try again in {PAUSE_MINUTES} minutes")
        elif not _password_ok(password or "", user["password_hash"]):
            conn.execute("UPDATE users SET failed_logins = CASE WHEN failed_at > now() - make_interval(mins => %s) "
                         "THEN failed_logins + 1 ELSE 1 END, failed_at = now() WHERE id = %s", (PAUSE_MINUTES, user["id"]))
            error = ("bad_password", "Wrong email or password")
            _ip_attempt(conn, ip, "password")
        elif user["blocked_at"] is not None:
            error = ("blocked", "This account is blocked")
        else:
            conn.execute("UPDATE users SET failed_logins = 0, failed_at = NULL, last_login = now() WHERE id = %s",
                         (user["id"],))
            session = _new_session(conn, user["id"])
    if error:                                                  # after the commit: the failed attempt is counted
        raise CodedError(*error)
    return session, dict(id=user["id"], email=user["email"])


def user_for(session: str | None) -> dict | None:
    """The signed-in user of a cookie, or None."""
    if not session:
        return None
    token = _hash(session)
    with db.pool().connection() as conn:
        row = conn.execute(
            "SELECT u.id::text AS id, u.email, s.last_seen < now() - interval '5 minutes' AS stale FROM sessions s "
            "JOIN users u ON u.id = s.user_id WHERE s.token_hash = %s AND s.expires_at > now() AND u.blocked_at IS NULL",
            (token,)).fetchone()
        if row and row.pop("stale"):          # "last seen" is for the admin page: no write on every request
            conn.execute("UPDATE sessions SET last_seen = now() WHERE token_hash = %s", (token,))
    return row


def sign_out(session: str | None) -> None:
    if session:
        with db.pool().connection() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = %s", (_hash(session),))
