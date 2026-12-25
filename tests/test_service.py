"""The web service: accounts, one data folder per user, and audio from the browser
(against a real Postgres; skipped without one)."""
import time
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from guitarr import accounts, config
from guitarr.db import migrate
from guitarr.gui.server import app


@pytest.fixture
def links(pg_url, monkeypatch):
    """Service mode on a fresh, migrated database; returns the sign-in links "sent" so far."""
    monkeypatch.setenv("GUITARR_DATABASE_URL", pg_url)
    migrate.migrate(pg_url, log=lambda m: None)
    sent = {}
    monkeypatch.setattr(accounts, "send_link", lambda email, url: sent.__setitem__(email, url))
    return sent


def token_of(link):
    return link.split("token=")[1]


def signed_in(links, email):
    c = TestClient(app)
    assert c.post("/api/auth/link", json=dict(email=email)).status_code == 200
    assert c.post("/api/auth/verify", json=dict(token=token_of(links[email]))).status_code == 200
    assert c.get("/api/auth/me").json()["user"]["email"].lower() == email.lower()
    return c


def test_everything_needs_a_signed_in_user(links):
    c = TestClient(app)
    r = c.get("/api/progress")
    assert r.status_code == 401 and r.json()["detail"]["code"] == "not_signed_in"
    assert "signinForm" in c.get("/").text                     # the sign-in page instead of the app
    assert c.get("/api/status").json()["service"] is True
    assert c.post("/api/auth/link", json=dict(email="nope")).json()["detail"]["code"] == "bad_email"
    with pytest.raises(Exception):
        with c.websocket_connect("/ws/live") as ws:
            ws.receive_json()


def test_sign_in_link_works_once_and_sign_out_ends_the_session(links):
    c = signed_in(links, "ana@example.com")
    assert "signinForm" not in c.get("/").text
    again = TestClient(app).post("/api/auth/verify", json=dict(token=token_of(links["ana@example.com"])))
    assert again.json()["detail"]["code"] == "bad_link"
    assert c.post("/api/auth/signout").status_code == 200
    assert c.get("/api/progress").status_code == 401


def test_opening_a_link_only_shows_whose_it_is(links):
    """A link someone else sent you (or a mail scanner opening it) signs nobody in by itself."""
    mine, other = TestClient(app), TestClient(app)
    mine.post("/api/auth/link", json=dict(email="eve@example.com"))
    link = links["eve@example.com"]
    page = other.get(link.replace("http://testserver", ""))
    assert page.status_code == 200 and "confirmForm" in page.text
    assert other.get("/api/progress").status_code == 401                  # opening it didn't sign in
    tok = token_of(link)
    assert other.get(f"/api/auth/link?token={tok}").json() == dict(email="eve@example.com", same_browser=False)
    assert mine.get(f"/api/auth/link?token={tok}").json()["same_browser"] is True
    assert other.get("/api/auth/link?token=nope").json()["detail"]["code"] == "bad_link"
    assert mine.post("/api/auth/verify", json=dict(token=tok)).status_code == 200   # still unused
    assert mine.get("/api/progress").status_code == 200


def test_a_link_made_on_the_console(links, monkeypatch, capsys):
    """`guitarr user link EMAIL` (make login): no mail server needed; the account exists before the first sign-in."""
    from guitarr import admin, cli
    monkeypatch.setenv("GUITARR_PUBLIC_URL", "http://localhost:9999")
    cli.main(["user", "link", "dev@example.com"])
    link = capsys.readouterr().out.strip().splitlines()[-1]
    assert link.startswith("http://localhost:9999/auth/verify?token=") and links == {}
    assert "dev@example.com" in [u["email"] for u in admin.overview()["users"]]
    c = TestClient(app)
    tok = token_of(link)
    assert c.get(f"/api/auth/link?token={tok}").json() == dict(email="dev@example.com", same_browser=True)
    assert c.post("/api/auth/verify", json=dict(token=tok)).status_code == 200
    assert c.get("/api/auth/me").json()["user"]["email"] == "dev@example.com"


def test_password_sign_in(links, monkeypatch, capsys):
    """make user EMAIL=…: the password is asked on the server's console; the page signs in with it."""
    import io
    from guitarr import cli
    monkeypatch.setattr("sys.stdin", io.StringIO("correct horse\n"))
    cli.main(["user", "password", "Pat@example.com"])
    assert "Password set for Pat@example.com" in capsys.readouterr().out
    c = TestClient(app)
    wrong = c.post("/api/auth/password", json=dict(email="pat@example.com", password="nope-nope"))
    assert wrong.status_code == 400 and wrong.json()["detail"]["code"] == "bad_password"
    nobody = c.post("/api/auth/password", json=dict(email="who@example.com", password="correct horse"))
    assert nobody.json()["detail"]["code"] == "bad_password"                    # the same answer
    assert c.get("/api/progress").status_code == 401
    assert c.post("/api/auth/password", json=dict(email="pat@example.com", password="correct horse")).status_code == 200
    assert c.get("/api/auth/me").json()["user"]["email"] == "Pat@example.com"
    # a sign-in link still works for the same account
    TestClient(app).post("/api/auth/link", json=dict(email="pat@example.com"))
    assert "pat@example.com" in links


def test_wrong_passwords_pause_the_account(links):
    accounts.set_password("q@example.com", "right-password")
    c = TestClient(app)
    for _ in range(accounts.MAX_FAILED):
        assert c.post("/api/auth/password", json=dict(email="q@example.com", password="wrong")).json()["detail"]["code"] == "bad_password"
    r = c.post("/api/auth/password", json=dict(email="q@example.com", password="right-password"))
    assert r.json()["detail"]["code"] == "too_many_attempts"                    # even the right one, for a while
    accounts.set_password("q@example.com", "new-password")                      # setting it again lifts the pause
    assert c.post("/api/auth/password", json=dict(email="q@example.com", password="new-password")).status_code == 200


def test_short_passwords_and_blocked_accounts(links):
    import pytest as _pytest
    from guitarr import admin
    from guitarr.errors import CodedError
    with _pytest.raises(CodedError) as e:
        accounts.set_password("s@example.com", "short")
    assert e.value.code == "short_password"
    u = accounts.set_password("s@example.com", "long-enough")
    admin_user = accounts.set_password("boss@example.com", "long-enough")
    from guitarr import config
    with config.use_user(admin_user["id"]):
        admin.block(u["id"], True)
    r = TestClient(app).post("/api/auth/password", json=dict(email="s@example.com", password="long-enough"))
    assert r.json()["detail"]["code"] == "blocked"


def test_too_many_links_are_refused(links):
    c = TestClient(app)
    for _ in range(accounts.LINKS_PER_HOUR):
        assert c.post("/api/auth/link", json=dict(email="b@example.com")).status_code == 200
    r = c.post("/api/auth/link", json=dict(email="B@example.com"))
    assert r.json()["detail"]["code"] == "too_many_links"


def test_each_user_has_their_own_data(links):
    ana, bob = signed_in(links, "ana@example.com"), signed_in(links, "bob@example.com")
    assert ana.post("/api/setlists", json=dict(name="Ana's gig")).status_code == 200
    assert [s["name"] for s in ana.get("/api/setlists").json()] == ["Ana's gig"]
    assert bob.get("/api/setlists").json() == []
    assert ana.get("/api/status").json()["home"] is None        # no server paths for the users
    assert ana.get("/api/settings/sources").json()["home"]["value"] is None
    assert not (config.BASE / "users").exists() or not list((config.BASE / "users").glob("*/setlists.json"))
    # signing in again with another capitalization is the same account
    assert [s["name"] for s in signed_in(links, "ANA@example.com").get("/api/setlists").json()] == ["Ana's gig"]


def _db(pg_url, sql, *args):
    import psycopg
    with psycopg.connect(pg_url) as conn:
        return conn.execute(sql, args).fetchall()


CHART = "title: Two chords\nbpm: 90\n\n| Em | Am |\n"


def test_user_data_lives_in_the_database(links, pg_url):
    from guitarr import history
    ana = signed_in(links, "ana@example.com")
    assert ana.post("/api/setlists", json=dict(name="Gig")).status_code == 200
    assert ana.post("/api/config", json=dict(gate_db=-61)).status_code == 200
    assert ana.post("/api/charts", json=dict(text=CHART)).json()["id"] == "two-chords"
    (uid,), = _db(pg_url, "SELECT id::text FROM users WHERE email = 'ana@example.com'")
    with config.use_user(uid):
        history.save(dict(kind="live", reference=dict(path="song.mid", name="Song"), summary=dict(score=80)))
    docs = {n for n, in _db(pg_url, "SELECT name FROM user_documents WHERE user_id = %s", uid)}
    assert {"setlists", "config"} <= docs
    assert ana.get("/api/config").json()["audio"]["gate_db"] == -61
    assert [c["id"] for c in ana.get("/api/charts").json() if c.get("mine")] == ["two-chords"]
    assert [(h["id"], h["sessions"], h["last_score"]) for h in ana.get("/api/history").json()] == [("song", 1, 80)]
    assert ana.get("/api/history/song").json()["sessions"][0]["score"] == 80
    home = config.user_home(uid)
    assert not any((home / f).exists() for f in ("setlists.json", "config.toml", "history", "charts"))
    # nobody else sees it
    bob = signed_in(links, "bob@example.com")
    assert bob.get("/api/history").json() == [] and not [c for c in bob.get("/api/charts").json() if c.get("mine")]
    assert bob.delete("/api/charts/two-chords").status_code != 200
    assert ana.delete("/api/charts/two-chords").status_code == 200
    assert not _db(pg_url, "SELECT 1 FROM user_charts")


def test_files_from_before_the_database_are_moved_in(links, pg_url):
    """A user's data kept as files (phase 1) is moved into the database the first time it's read."""
    import json
    c = signed_in(links, "old@example.com")
    (uid,), = _db(pg_url, "SELECT id::text FROM users WHERE email = 'old@example.com'")
    home = config.user_home(uid)
    (home / "history" / "song").mkdir(parents=True)
    (home / "history" / "song" / "20250101-120000-000000-live.json").write_text(json.dumps(
        dict(kind="live", date="2025-01-01T12:00:00", reference=dict(name="Song"), summary=dict(score=70))))
    (home / "charts").mkdir()
    (home / "charts" / "old-one.txt").write_text(CHART)
    (home / "setlists.json").write_text(json.dumps([dict(id="x", name="Old gig", items=[])]))
    (home / "config.toml").write_text("[audio]\ngate_db = -55.0\n")
    assert [s["name"] for s in c.get("/api/setlists").json()] == ["Old gig"]
    assert c.get("/api/config").json()["audio"]["gate_db"] == -55
    assert [h["sessions"] for h in c.get("/api/history").json()] == [1]
    assert "old-one" in [x["id"] for x in c.get("/api/charts").json() if x.get("mine")]
    assert (home / "setlists.json.imported").exists() and (home / "history.imported").is_dir()
    assert [h["sessions"] for h in c.get("/api/history").json()] == [1]      # moved once


def test_a_document_moved_in_stays_when_the_request_fails(links, pg_url):
    """Moving a file in is its own transaction: the request's error doesn't roll it back (the file is renamed)."""
    import json
    c = signed_in(links, "fail@example.com")
    (uid,), = _db(pg_url, "SELECT id::text FROM users WHERE email = 'fail@example.com'")
    home = config.user_home(uid)
    home.mkdir(parents=True, exist_ok=True)
    cats = [dict(id="mine", name="Mine", default_min=7, active=True)]
    (home / "plan.json").write_text(json.dumps(dict(categories=cats, since="2025-01-01")))
    r = c.put("/api/plan/categories/nope", json=dict(minutes=5))
    assert r.json()["detail"]["code"] == "no_category"
    assert (home / "plan.json.imported").exists()
    assert "mine" in [x["id"] for x in c.get("/api/plan").json()["categories"]]


def test_links_on_the_network_need_the_public_address(links, monkeypatch):
    """The Host header is anyone's to set there: a link built from it could send its token elsewhere."""
    from guitarr.gui import common
    monkeypatch.delenv("GUITARR_PUBLIC_URL", raising=False)
    monkeypatch.setattr(common, "ALLOWED_HOSTS", None)
    r = TestClient(app).post("/api/auth/link", json=dict(email="host@example.com"), headers={"Host": "evil.example"})
    assert r.json()["detail"]["code"] == "no_public_url" and "host@example.com" not in links
    monkeypatch.setenv("GUITARR_PUBLIC_URL", "https://guitarr.example")
    TestClient(app).post("/api/auth/link", json=dict(email="host@example.com"), headers={"Host": "evil.example"})
    assert links["host@example.com"].startswith("https://guitarr.example/auth/verify?token=")


def test_a_backup_moves_between_accounts(links, pg_url):
    from guitarr import history
    ana = signed_in(links, "ana@example.com")
    ana.post("/api/setlists", json=dict(name="Gig"))
    ana.post("/api/charts", json=dict(text=CHART))
    (uid,), = _db(pg_url, "SELECT id::text FROM users WHERE email = 'ana@example.com'")
    with config.use_user(uid):
        history.save(dict(kind="live", reference=dict(path="song.mid", name="Song"), summary=dict(score=80)))
    zipped = ana.get("/api/backup").content
    bob = signed_in(links, "bob@example.com")
    for _ in range(2):                                   # restoring twice doesn't double the history
        r = bob.post("/api/backup", files=dict(file=("b.zip", zipped, "application/zip")))
        assert r.status_code == 200, r.text
    assert [s["name"] for s in bob.get("/api/setlists").json()] == ["Gig"]
    assert [h["sessions"] for h in bob.get("/api/history").json()] == [1]
    assert "two-chords" in [c["id"] for c in bob.get("/api/charts").json() if c.get("mine")]


def _add_xp(url, home, uid, n):
    """In another process (like a worker): n practices of 20 XP for one user."""
    import os
    os.environ["GUITARR_DATABASE_URL"] = url
    from pathlib import Path

    from guitarr import config, progress
    config.BASE = Path(home)
    with config.use_user(uid):
        for _ in range(n):
            progress.add_practice(100)


def test_processes_writing_the_same_progress_lose_nothing(links, pg_url):
    """The app and the workers are different processes: each read-modify-write holds the document's lock."""
    import multiprocessing as mp
    signed_in(links, "ana@example.com")
    (uid,), = _db(pg_url, "SELECT id::text FROM users WHERE email = 'ana@example.com'")
    ctx = mp.get_context("spawn")
    procs = [ctx.Process(target=_add_xp, args=(pg_url, str(config.BASE), uid, 15)) for _ in range(3)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
        assert p.exitcode == 0
    (data,), = _db(pg_url, "SELECT data FROM user_documents WHERE user_id = %s AND name = 'progress'", uid)
    assert data["xp"] >= 3 * 15 * 20             # weekly challenges can add bonus XP on top, never less


def test_health_and_tidying_up(links, pg_url):
    from guitarr import db, jobs
    c = TestClient(app)
    assert c.get("/api/health").json() == dict(ok=True)              # no sign-in needed
    c.post("/api/auth/link", json=dict(email="old@example.com"))
    _db(pg_url, "UPDATE login_tokens SET expires_at = now() - interval '2 days' RETURNING 1")
    with db.pool().connection() as conn:
        jobs.tidy(conn)
    assert not _db(pg_url, "SELECT 1 FROM login_tokens")


def test_the_servers_own_audio_is_off_limits(links):
    c = signed_in(links, "ana@example.com")
    assert c.post("/api/calibrate", json={}).json()["detail"]["code"] == "bad_sample_rate"    # the browser's input instead
    assert c.get("/api/config").json()["path"] is None
    assert c.get("/api/devices").json()["browser"] is True
    d = c.post("/api/demo").json()
    r = c.post("/api/live/start", json=dict(song=d["song"], mode="wait"))
    assert r.json()["detail"]["code"] == "bad_sample_rate"


def test_practice_with_audio_from_the_browser(links):
    import soundfile as sf
    c = signed_in(links, "ana@example.com")
    d = c.post("/api/demo").json()
    wav, = (config.BASE / "users").glob(f"*/takes/{d['take']}")     # in Ana's own folder
    y, sr = sf.read(wav, dtype="float32")
    r = c.post("/api/live/start", json=dict(song=d["song"], mode="tempo", speed=0.9, sr=sr, click=True))
    assert r.status_code == 200, r.text
    assert r.json()["stream"] is True
    clicks = []
    with c.websocket_connect("/ws/stream") as ws:
        ws.send_json(dict(type="attach"))
        assert ws.receive_json()["type"] == "ready"
        for i in range(0, len(y), 2048):
            ws.send_bytes(i.to_bytes(8, "little") + y[i:i + 2048].astype("<f4").tobytes())
        ws.send_json(dict(type="stop"))
        while True:
            m = ws.receive_json()
            if m["type"] == "clicks":
                clicks += m["clicks"]
            elif m["type"] == "ended":
                break
    assert clicks and clicks[0][0] >= 1.0 and clicks[0][1] is True     # the count-in, to play in the browser
    t0 = time.time()
    while time.time() - t0 < 20 and not c.get("/api/live/state").json().get("report"):
        time.sleep(0.1)
    rep = c.get("/api/live/state").json()["report"]
    assert rep["summary"]["judged"] == 33 and rep["award"]
    assert [h["sessions"] for h in c.get("/api/history").json()] == [1]  # it counts: it's this user's practice
    # someone else can't feed (or see) Ana's session
    bob = signed_in(links, "bob@example.com")
    assert bob.get("/api/live/state").json() == dict(active=False)



def test_the_local_apps_data_moves_into_an_account(links, pg_url, monkeypatch, tmp_path, capsys):
    """make import: `guitarr backup` saves the local app's folder, `guitarr user restore` puts it in an account."""
    import json
    from guitarr import cli, config
    local = tmp_path / "local"
    (local / "songs").mkdir(parents=True)
    (local / "songs" / "riff.gp5").write_bytes(b"gp5")
    (local / "progress.json").write_text(json.dumps(dict(xp=777)))
    monkeypatch.delenv("GUITARR_DATABASE_URL")
    with config.use_home(local):
        cli.main(["backup", str(tmp_path / "local.zip")])
    monkeypatch.setenv("GUITARR_DATABASE_URL", pg_url)
    with pytest.raises(SystemExit):
        cli.main(["backup", str(tmp_path / "again.zip")])                  # not on the web service
    cli.main(["user", "restore", "mover@example.com", str(tmp_path / "local.zip")])
    assert "into mover@example.com's account" in capsys.readouterr().out
    c = signed_in(links, "mover@example.com")
    assert c.get("/api/progress").json()["xp"] == 777
    assert "riff.gp5" in str(c.get("/api/songs").json())


def test_one_address_cant_ask_for_links_to_many_emails(links, monkeypatch):
    from guitarr import accounts
    monkeypatch.setattr(accounts, "IP_LINKS_PER_HOUR", 3)
    c = TestClient(app)
    for i in range(3):
        assert c.post("/api/auth/link", json=dict(email=f"spam{i}@example.com")).status_code == 200
    r = c.post("/api/auth/link", json=dict(email="spam9@example.com"))
    assert r.json()["detail"]["code"] == "too_many_requests" and "spam9@example.com" not in links


def test_a_number_postgres_cannot_hold_is_not_an_error_of_ours(links):
    c = signed_in(links, "ids@example.com")
    for n in (10 ** 30, -1):
        for r in (c.get(f"/api/jobs/{n}"), c.get(f"/api/class/takes/{n}/audio"), c.post(f"/api/class/assignments/{n}", json=dict(accept=True))):
            assert r.status_code == 422
    assert c.get(f"/api/jobs/{2 ** 63 - 1}").json()["detail"]["code"] == "no_job"


def test_one_address_cant_guess_many_passwords(links, monkeypatch):
    from guitarr import accounts
    monkeypatch.setattr(accounts, "IP_FAILED", 2)
    accounts.set_password("pw@example.com", "a long enough password")
    c = TestClient(app)
    for who in ("x@example.com", "y@example.com"):
        assert c.post("/api/auth/password", json=dict(email=who, password="nope")).json()["detail"]["code"] == "bad_password"
    r = c.post("/api/auth/password", json=dict(email="pw@example.com", password="a long enough password"))
    assert r.json()["detail"]["code"] == "too_many_requests"


def test_a_score_kept_in_the_browser_is_used_but_never_saved(links, pg_url, midi_bytes):
    """The file is held in memory while it's used: not in the user's folder, the database or a backup."""
    c = signed_in(links, "midi@example.com")
    (uid,), = _db(pg_url, "SELECT id::text FROM users WHERE email = 'midi@example.com'")
    r = c.post("/api/songs/private", files=dict(file=("mine.mid", midi_bytes)))
    assert r.json() == dict(name="mine.mid")
    assert [s for s in c.get("/api/songs").json() if s["name"] == "mine.mid"][0]["private"] is True
    assert c.get("/api/songs/mine.mid/tracks").status_code == 200
    home = config.user_home(uid)
    assert not [p for p in home.rglob("*") if p.name == "mine.mid"]
    assert not _db(pg_url, "SELECT 1 FROM user_documents WHERE data::text LIKE '%%MThd%%'")
    assert "mine.mid" not in str(zipfile_names(c.get("/api/backup").content))
    sid = c.post("/api/setlists", json=dict(name="Gig")).json()["id"]
    item = lambda: c.put(f"/api/setlists/{sid}", json=dict(items=[dict(kind="song", id="mine.mid")])).json()["items"][0]
    assert item()["exists"] is True                                # in the browser, not missing
    assert signed_in(links, "other@example.com").get("/api/songs/mine.mid/tracks").json()["detail"]["code"] == "song_not_loaded"
    assert c.delete("/api/songs/private/mine.mid").status_code == 200
    assert c.get("/api/songs/mine.mid/tracks").json()["detail"]["code"] == "song_not_loaded"
    assert item()["exists"] is False
    bad = c.post("/api/songs/private", files=dict(file=("take.wav", b"RIFF")))
    assert bad.json()["detail"]["code"] == "bad_format"           # recordings aren't kept this way


def test_a_score_of_the_browser_comes_back_with_a_name_that_is_free(links, midi_bytes):
    c = signed_in(links, "midi@example.com")
    put = lambda name: c.post("/api/songs/private", files=dict(file=(name, midi_bytes)))
    put("mine.mid")
    c.put("/api/songs/mine.mid/details", json=dict(title="The old one"))
    tid = c.delete("/api/songs/mine.mid").json()["trash"]
    put("mine.mid")                                                     # another one, uploaded later
    assert c.get("/api/trash").json()["items"][0]["name"] == "mine.mid"
    r = c.post(f"/api/trash/{tid}/restore?name=mine%20(2).mid").json()
    assert r == dict(kind="song", name="mine (2).mid", private=True)
    put("mine (2).mid")                                                 # what the browser does then
    assert {s["name"]: s["title"] for s in c.get("/api/library").json()["songs"]}["mine (2).mid"] == "The old one"


def test_characters_postgres_refuses(links):
    c = signed_in(links, "nul@example.com")
    assert c.post("/api/setlists", json=dict(name="a\0b")).json()["name"].replace("\0", "") == "ab"
    assert c.get("/api/setlists").json()[0]["name"] == "ab"


def zipfile_names(data: bytes) -> list[str]:
    import io
    import zipfile
    return zipfile.ZipFile(io.BytesIO(data)).namelist()


def test_metrics_for_a_monitor(links, monkeypatch):
    c = TestClient(app)
    text = c.get("/api/metrics").text                       # from this machine, with no token set
    assert "guitarr_up 1" in text and 'guitarr_jobs{status="queued"} 0' in text and "guitarr_users 0" in text
    monkeypatch.setenv("GUITARR_METRICS_TOKEN", "s3cret")
    assert c.get("/api/metrics").status_code == 403
    assert c.get("/api/metrics", headers=dict(authorization="Bearer s3cret")).status_code == 200


def test_the_day_is_the_users_and_not_the_servers(links):
    """Playing in the evening in America counts for that day, also when a worker does the job."""
    from datetime import datetime, timedelta

    from guitarr import jobs
    utc = datetime.now(ZoneInfo("UTC"))
    west, east = "Pacific/Pago_Pago", "Pacific/Kiritimati"              # 25 hours apart: never the same day
    days = {z: utc.astimezone(ZoneInfo(z)).date().isoformat() for z in (west, east)}
    assert days[west] != days[east]
    c = signed_in(links, "far@example.com")
    for z in (west, east):
        c.cookies.set("guitarr_zone", z)
        assert c.get("/api/stats").json()["days"][-1]["date"] == days[z]
    seen = []
    jobs.handler("test_day")(lambda args: seen.append(config.today().isoformat()) or {})
    try:
        with config.use_user(accounts.set_password("far@example.com", "long-enough")["id"]), config.use_zone(west):
            jobs.enqueue("test_day", {})
        assert jobs.run_next() and seen == [days[west]]
    finally:
        jobs.HANDLERS.pop("test_day")
    for odd in ("../../etc/passwd", "Nowhere/At_all", "", "Europe", "x" * 3000):         # the server's day, no error
        c.cookies.set("guitarr_zone", odd)
        assert abs(datetime.fromisoformat(c.get("/api/stats").json()["days"][-1]["date"]) - datetime.now()) < timedelta(days=2)
