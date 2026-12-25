"""The song library: details, deleting, loops, where you left off and corrections to the tab."""
import pytest
from fastapi.testclient import TestClient

from guitarr import backup, config, history, library
from guitarr.gui.server import app
from tests.test_score import write_gp7

c = TestClient(app)


@pytest.fixture
def song():
    config.SONGS_DIR.mkdir(parents=True, exist_ok=True)
    write_gp7(config.SONGS_DIR / "tune.gp")
    return "tune.gp"


def code(r):
    return r.json()["detail"]["code"]


def test_your_title_and_tags_leave_the_file_and_its_scores_alone(song):
    history.save(dict(kind="live", reference=dict(path=str(config.SONGS_DIR / song), name="Tune", track="Lead"), summary=dict(score=71)))
    r = c.put(f"/api/songs/{song}/details", json=dict(title="  My   solo ", tags="Rock, rock, hard one", favorite=True)).json()
    assert r == dict(title="My solo", tags=["rock", "hard one"], favorite=True)
    lib = c.get("/api/library").json()
    row = lib["songs"][0]
    assert (row["title"], row["artist"], row["key"], row["sessions"], row["last_score"], row["status"]) == ("My solo", "Nobody", "Em", 1, 71, "learning")
    assert "hard one" in lib["tags"] and (config.SONGS_DIR / song).exists()
    assert c.get("/api/history").json()[0]["name"] == "My solo" and c.get(f"/api/songs/{song}/facts").json()["title"] == "My solo"
    c.put(f"/api/songs/{song}/details", json=dict(title=""))
    assert c.get("/api/songs").json()[0]["title"] is None and c.get("/api/library").json()["songs"][0]["title"] == "Tune"
    assert code(c.put(f"/api/songs/{song}/details", json=dict(title="x" * 200))) == "long_title"
    assert c.put("/api/songs/nope.gp/details", json={}).status_code == 404


def test_deleting_a_song_keeps_its_scores(song):
    history.save(dict(kind="live", reference=dict(path=str(config.SONGS_DIR / song), name="Tune"), summary=dict(score=71)))
    c.put(f"/api/songs/{song}/details", json=dict(title="Mine"))
    c.post("/api/presets", json=dict(song=song, speed=0.8))
    assert c.delete(f"/api/songs/{song}").status_code == 200
    assert c.get("/api/songs").json() == [] and not (config.SONGS_DIR / song).exists()
    assert len(c.get("/api/history").json()) == 1 and library.entry(f"song:{song}") == {} and song not in config.load()["songs"]
    assert c.delete(f"/api/songs/{song}").status_code == 404


def test_loops_keep_their_tempo_and_record(song):
    ref = f"song:{song}"
    add = lambda **k: c.post("/api/loops", json=dict(dict(ref=ref, name="Solo", start_bar=1, end_bar=2, track="0"), **k))
    lid = add().json()[0]["id"]
    assert code(add(name="solo")) == "duplicate_name" and code(add(name=" ")) == "empty_name"
    assert code(add(name="x", start_bar=3)) == "bad_bars" and code(add(ref="song:nope.gp")) == "song_not_found"
    spot = dict(track="0", start_bar=1, end_bar=2, mode="tempo")
    passes = [dict(speed=0.7, score=95), dict(speed=0.75, score=92), dict(speed=0.8, score=60)]
    library.started(ref, speed=0.7, **spot)
    library.finished(ref, report=dict(passes=passes, summary=dict(score=60)), **spot)
    library.finished(ref, report=dict(passes=[dict(speed=0.6, score=99)], summary={}), **dict(spot, end_bar=1))      # other bars
    x = c.get("/api/loops", params=dict(ref=ref)).json()[0]
    assert (x["speed"], x["best_speed"], x["best_score"], x["times"]) == (0.8, 0.75, 95, 3)
    r = c.get("/api/resume").json()
    assert (r["song"], r["title"], r["start_bar"], r["end_bar"]) == (song, "Tune", 1, 2)
    assert c.delete(f"/api/loops/{lid}", params=dict(ref=ref)).json() == []
    c.delete(f"/api/songs/{song}")
    assert c.get("/api/resume").json() is None


def preview(song, **k):
    return c.post("/api/preview", json=dict(song=song, track="0", **k)).json()


def test_corrections_to_the_tab(song):
    edit = lambda **b: c.post(f"/api/songs/{song}/edits", json=dict(track="0", **b))
    first = preview(song)["notes"][0]
    assert (first["string"], first["fret"], first["p"]) == (6, 5, 45)
    edit(op="change", id=first["id"], string=5, fret=-1)                                          # refused below
    assert code(edit(op="change", id=first["id"], string=5, fret=-1)) == "bad_note"
    assert code(edit(op="change", id="o1-1", string=5, fret=1)) == "no_note"
    assert edit(op="change", id=first["id"], string=5, fret=0).json()["count"] == 1               # A string, capo 2: B, another note
    n = preview(song)["notes"][0]
    assert (n["string"], n["fret"], n["p"], n["id"]) == (5, 0, 47, first["id"])                   # and it can be corrected again
    edit(op="change", id=first["id"], beats=0.5)
    assert preview(song)["notes"][0]["s"] == pytest.approx(0.5)
    assert code(edit(op="add", bar=1, beat=9, string=1, fret=0)) == "bad_time"
    edit(op="add", bar=2, beat=2, string=2, fret=1, length=0.5)
    new = next(x for x in preview(song)["notes"] if x["string"] == 2)
    assert (new["s"], new["e"], new["p"]) == (4, 4.5, 62)
    before = len(preview(song)["notes"])
    edit(op="remove", id=new["id"])
    edit(op="remove", id=first["id"])
    assert len(preview(song)["notes"]) == before - 2
    assert len(preview(song, start_bar=2, end_bar=2)["notes"]) == 3                               # bar 2 has its own notes, untouched
    assert edit(op="reset").json()["count"] == 0 and preview(song)["notes"][0]["p"] == 45
    assert code(edit(op="grid", bpm=100)) == "not_audio"


def test_a_bend_moved_to_another_string_is_still_a_bend(song):
    n = preview(song)["notes"][1]
    assert (n["string"], n["fret"], n["p"], n["marks"]) == (1, 7, 75, ["b"])
    c.post(f"/api/songs/{song}/edits", json=dict(track="0", op="change", id=n["id"], string=2, fret=12))
    n = preview(song)["notes"][1]
    assert (n["string"], n["fret"], n["p"], n["marks"]) == (2, 12, 75, ["b"])


def test_the_beat_of_a_recording(monkeypatch):
    from guitarr import reference
    from guitarr.core import Grid, Note

    config.SONGS_DIR.mkdir(parents=True, exist_ok=True)
    (config.SONGS_DIR / "rec.wav").write_bytes(b"RIFF")
    monkeypatch.setattr(reference, "transcribe", lambda *a, **k: [Note(1, 2, 64), Note(2, 3, 67)])
    monkeypatch.setattr(reference, "audio_grid", lambda p: Grid.from_bpm(120, 0, 4, 4))
    e = c.get("/api/songs/rec.wav/edits").json()
    assert e["audio"] and e["now"] == dict(bpm=120, first_beat=0, beats_per_bar=4) and e["grid"] is None
    c.post("/api/songs/rec.wav/edits", json=dict(op="grid", bpm=60, first_beat=1, beats_per_bar=3))
    pv = c.post("/api/preview", json=dict(song="rec.wav")).json()
    assert pv["bpm"] == 60 and pv["downbeats"][:2] == [1, 4]
    assert code(c.post("/api/songs/rec.wav/edits", json=dict(op="grid", bpm=5))) == "bad_grid"
    assert c.post("/api/songs/rec.wav/edits", json=dict(op="grid")).json()["grid"] is None


def test_the_library_is_in_the_backup(song):
    c.put(f"/api/songs/{song}/details", json=dict(title="Mine"))
    z = backup.create()
    library.forget(f"song:{song}")
    backup.restore(z)
    assert library.title(f"song:{song}") == "Mine"


def test_taking_a_loop_off_a_song_without_loops_leaves_no_trace():
    from guitarr import library

    assert library.remove_loop("song:nope.mid", "x") == [] and library.entries() == {}
