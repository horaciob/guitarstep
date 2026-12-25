"""The web service's jobs (slow work in a worker) and quotas, against a real Postgres (skipped without one)."""
import threading
import time

import numpy as np
import soundfile as sf

from guitarr import config, jobs, reference
from tests.test_service import links, signed_in  # noqa: F401 - the fixture


def fake_basic_pitch(monkeypatch):
    """Transcription without the model: two notes, and a count of how many times it ran."""
    ran = []

    def predict(path, model, **k):
        ran.append(path)
        return None, None, [(0.5, 1.0, 64, 0.8, []), (1.0, 1.5, 67, 0.8, [])]
    monkeypatch.setattr(reference, "_quiet_import_basic_pitch", lambda: (predict, None))
    return ran


def a_recording(tmp_path, hz=330.0):
    """A recording of its own (the transcription cache is shared by the tests, keyed by content)."""
    sr = 22050
    t = np.arange(3 * sr) / sr
    p = tmp_path / f"rec-{hz}.wav"
    sf.write(p, (0.3 * np.sin(2 * np.pi * hz * t)).astype(np.float32), sr)
    return p


def test_a_recording_is_transcribed_by_a_job_then_the_request_goes_through(links, monkeypatch, tmp_path):
    ran = fake_basic_pitch(monkeypatch)
    c = signed_in(links, "ana@example.com")
    assert c.post("/api/songs", files=dict(file=("riff.wav", a_recording(tmp_path, 331.0).read_bytes()))).status_code == 200
    r = c.get("/api/songs/riff.wav/theory")
    assert r.status_code == 202 and r.json()["retry"] is True
    job = r.json()["job"]
    assert job["kind"] == "prepare" and job["status"] == "queued" and not ran        # nothing heavy in the request
    assert c.get("/api/songs/riff.wav/theory").json()["job"]["id"] == job["id"]       # asked again: the same job
    assert jobs.run_next() and not jobs.run_next()
    assert c.get(f"/api/jobs/{job['id']}").json()["status"] == "done" and len(ran) == 1
    assert c.get("/api/songs/riff.wav/theory").status_code == 200                     # ready: no job now
    bob = signed_in(links, "bob@example.com")
    assert bob.get(f"/api/jobs/{job['id']}").status_code == 404                        # not his


def test_analyzing_a_take_is_a_job_with_its_result(links):
    c = signed_in(links, "ana@example.com")
    d = c.post("/api/demo").json()
    import json
    r = c.post("/api/analyze", data=dict(options=json.dumps(dict(song=d["song"], take=d["take"]))))
    assert r.status_code == 202 and r.json()["retry"] is False
    assert jobs.run_next()
    j = c.get(f"/api/jobs/{r.json()['job']['id']}").json()
    assert j["status"] == "done", j
    assert j["result"]["summary"]["score"] > 80 and j["result"]["take_name"] == d["take"]
    assert [h["sessions"] for h in c.get("/api/history").json()] == [1]               # saved as Ana's
    bad = c.post("/api/analyze", data=dict(options=json.dumps(dict(song="nope.mid", take=d["take"]))))
    assert jobs.run_next()
    j = c.get(f"/api/jobs/{bad.json()['job']['id']}").json()
    assert j["status"] == "failed" and j["error"]["code"] == "song_not_found"


def test_the_chords_of_a_recording_are_a_job(links, tmp_path):
    c = signed_in(links, "ana@example.com")
    sr = 22050
    t = np.arange(12 * sr) / sr
    x = sum(np.sin(2 * np.pi * f * t) for f in (196.0, 246.9, 293.7)) * 0.2 * np.exp(-6 * (t % 0.5))       # G, 120 bpm
    sf.write(tmp_path / "g.wav", x.astype(np.float32), sr)
    files = lambda: dict(file=("g.wav", (tmp_path / "g.wav").read_bytes()))
    assert c.post("/api/songs", files=files()).status_code == 200
    for r in (c.post("/api/charts/from-audio", files=files()), c.post("/api/songs/g.wav/chart")):
        assert r.status_code == 202, r.text
        assert jobs.run_next()
        j = c.get(f"/api/jobs/{r.json()['job']['id']}").json()
        assert j["status"] == "done" and "title: g" in j["result"]["text"], j
    assert not list(config.BASE.glob("users/*/.*.wav"))                                # the upload isn't kept
    assert c.post("/api/songs/g.wav/chart").status_code == 202                         # the song is


def test_one_user_cant_fill_the_queue(links, monkeypatch, tmp_path):
    monkeypatch.setenv("GUITARR_JOBS_PER_USER", "1")
    c = signed_in(links, "ana@example.com")
    for name, hz in (("a.wav", 440.0), ("b.wav", 550.0)):
        c.post("/api/songs", files=dict(file=(name, a_recording(tmp_path, hz).read_bytes())))
    assert c.get("/api/songs/a.wav/theory").status_code == 202
    r = c.get("/api/songs/b.wav/theory")
    assert r.status_code == 400 and r.json()["detail"]["code"] == "too_many_jobs"
    assert signed_in(links, "bob@example.com").post("/api/demo").status_code == 200   # others aren't held up


def test_each_job_runs_once_with_several_workers(links, monkeypatch):
    done = []
    monkeypatch.setitem(jobs.HANDLERS, "slow", lambda args: (time.sleep(0.05), done.append(args["n"]))[1])
    monkeypatch.setenv("GUITARR_JOBS_PER_USER", "20")
    signed_in(links, "ana@example.com")
    import psycopg
    with psycopg.connect(config.os.environ["GUITARR_DATABASE_URL"]) as conn:
        (uid,), = conn.execute("SELECT id::text FROM users").fetchall()
    with config.use_user(uid):
        for n in range(12):
            jobs.enqueue("slow", dict(n=n))
    stop = threading.Event()
    workers = [threading.Thread(target=jobs.work, args=(stop, 0.02)) for _ in range(4)]
    for w in workers:
        w.start()
    t0 = time.time()
    while len(done) < 12 and time.time() - t0 < 10:
        time.sleep(0.02)
    stop.set()
    for w in workers:
        w.join()
    assert sorted(done) == list(range(12))


def test_the_quota_limits_what_a_user_keeps(links, monkeypatch):
    monkeypatch.setenv("GUITARR_QUOTA_MB", "0.01")               # ~10 KB
    c = signed_in(links, "ana@example.com")
    assert c.post("/api/takes", files=dict(file=("small.wav", b"RIFF" * 500))).status_code == 200
    r = c.post("/api/takes", files=dict(file=("big.wav", b"RIFF" * 5000)))
    assert r.status_code == 400 and r.json()["detail"]["code"] == "quota_exceeded"
    assert [t["name"] for t in c.get("/api/takes").json()] == ["small.wav"]
    assert c.get("/api/takes/usage").json()["space"]["quota_mb"] == 0
    assert c.get("/api/auth/me").json()["usage"]["used_mb"] >= 0


def test_a_take_against_a_song_kept_in_the_browser_is_analyzed_here(links, pg_url):
    """The worker is another process and doesn't have the song: the request does the work."""
    import json
    c = signed_in(links, "kim@example.com")
    d = c.post("/api/demo").json()
    from tests.test_service import _db
    (uid,), = _db(pg_url, "SELECT id::text FROM users WHERE email = 'kim@example.com'")
    data = (config.user_home(uid) / "songs" / d["song"]).read_bytes()
    assert c.post("/api/songs/private", files=dict(file=("kept.mid", data))).status_code == 200
    r = c.post("/api/analyze", data=dict(options=json.dumps(dict(song="kept.mid", take=d["take"]))))
    assert r.status_code == 200 and r.json()["summary"]["score"] > 80


def test_copies_of_moved_in_files_go_after_a_month(tmp_path, monkeypatch):
    home = config.BASE / "users" / "u1"
    (home / "history.imported" / "song").mkdir(parents=True)
    (home / "plan.json.imported").write_text("{}")
    (home / "plan.json").write_text("{}")
    assert jobs.tidy_imported() == 0                        # just moved in: kept for now
    assert jobs.tidy_imported(days=-1) == 2                 # a month later
    assert not list(home.glob("*.imported")) and (home / "plan.json").exists()


def _user(c, pg_url):
    from tests.test_service import _db
    return _db(pg_url, "SELECT id::text FROM users WHERE email = %s", c.get("/api/auth/me").json()["user"]["email"])[0][0]


def test_a_long_job_is_not_run_twice_and_one_whose_worker_died_is(links, pg_url, monkeypatch):
    from tests.test_service import _db
    monkeypatch.setattr(jobs, "BEAT_S", 0.05)
    ran, again = [], []

    def long(args):
        ran.append(1)
        if len(ran) == 1:
            _db(pg_url, "UPDATE jobs SET started_at = now() - interval '2 hours', seen_at = now() - interval '2 hours' RETURNING id")     # it takes hours
            time.sleep(0.4)                                                          # it says it's there meanwhile
            again.append(jobs.run_next())                                            # another worker looks for work
    monkeypatch.setitem(jobs.HANDLERS, "long", long)
    uid = _user(signed_in(links, "ana@example.com"), pg_url)
    with config.use_user(uid):
        job = jobs.enqueue("long", {})
        assert jobs.run_next() and again == [False] and jobs.get(job["id"])["status"] == "done"
        job = jobs.enqueue("long", dict(n=2))
        _db(pg_url, "UPDATE jobs SET status = 'running', attempts = 1, started_at = now() - interval '6 minutes' WHERE id = %s RETURNING id", job["id"])
        assert jobs.run_next() and len(ran) == 2 and jobs.get(job["id"])["status"] == "done"


def test_a_job_always_ends_whatever_its_result_is(links, pg_url, monkeypatch):
    results = iter([dict(x=object()), dict(name="a\0b", level=float("nan"))])
    monkeypatch.setitem(jobs.HANDLERS, "odd", lambda args: next(results))
    uid = _user(signed_in(links, "ana@example.com"), pg_url)
    with config.use_user(uid):
        first = jobs.enqueue("odd", dict(n=1))
        assert jobs.run_next()
        assert jobs.get(first["id"])["status"] == "failed" and jobs.get(first["id"])["error"]["code"] == "job_failed"
        second = jobs.enqueue("odd", dict(n=2))
        assert jobs.run_next()
        assert jobs.get(second["id"])["result"] == dict(name="ab", level=None)


def test_measuring_a_folder_while_it_changes(tmp_path, monkeypatch):
    from guitarr import quota
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "x.wav").write_bytes(b"12345")
    (tmp_path / "gone.wav").symlink_to(tmp_path / "nothing")
    real = quota.os.lstat

    def lstat(p):
        if str(p).endswith("deleted.wav"):
            raise FileNotFoundError(p)
        return real(p)
    (tmp_path / "deleted.wav").write_bytes(b"123")
    monkeypatch.setattr(quota.os, "lstat", lstat)
    assert quota.folder_bytes(tmp_path) == 5
