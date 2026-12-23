"""Importing a folder, the trash, and the strums in the backup."""
import json
import time

from fastapi.testclient import TestClient

from guitarr import backup, catalog, config, ear, library, takeclick, takes, trash
from guitarr.gui.server import app
from tests.test_band import _save, _track

c = TestClient(app)


def _midi(path, note=64):
    return _save(path, _track("Lead", 0, 30, [note, note + 1])).read_bytes()


def _import(name, data):
    return c.post("/api/songs/import", files=dict(file=(name, data)))


def test_import_never_replaces_a_song(tmp_path):
    a, b = _midi(tmp_path / "a.mid"), _midi(tmp_path / "b.mid", 50)
    assert _import("Song.mid", a).json() == dict(name="Song.mid", status="added")
    assert _import("Song.mid", b).json() == dict(name="Song (2).mid", status="added")
    assert _import("Copy.mid", a).json() == dict(name="Song.mid", status="same")
    for bad in (b"not a midi", _save(tmp_path / "e.mid", _track("x", 0, 30, [])).read_bytes()):
        assert _import("bad.mid", bad).json()["detail"]["code"] == "unreadable"
    assert _import("x.exe", b"MZ").json()["detail"]["code"] == "bad_format"
    assert sorted(p.name for p in config.SONGS_DIR.iterdir()) == ["Song (2).mid", "Song.mid"]
    assert (config.SONGS_DIR / "Song.mid").read_bytes() == a


def test_a_song_comes_back_with_its_things(tmp_path):
    _import("Song.mid", _midi(tmp_path / "a.mid"))
    library.set_details("song:Song.mid", dict(title="Mine", tags="rock"))
    library.add_loop("song:Song.mid", "solo", 1, 1)
    tid = c.delete("/api/songs/Song.mid").json()["trash"]
    assert c.get("/api/library").json()["songs"] == [] and library.entry("song:Song.mid") == {}
    v = c.get("/api/trash").json()
    assert (v["items"][0]["title"], v["items"][0]["kind"], v["items"][0]["days_left"]) == ("Mine", "song", 29) and v["bytes"] > 0
    _import("Song.mid", _midi(tmp_path / "b.mid", 50))                      # another one took its name meanwhile
    assert c.post(f"/api/trash/{tid}/restore").json()["name"] == "Song (2).mid"
    assert library.entry("song:Song (2).mid")["title"] == "Mine" and library.loops("song:Song (2).mid")[0]["name"] == "solo"
    assert c.get("/api/trash").json()["items"] == []
    assert c.post(f"/api/trash/{tid}/restore").json()["detail"]["code"] == "not_in_trash"
    assert c.post("/api/trash/..%2F..%2Fsongs/restore").status_code in (404, 400)


def test_charts_and_takes_come_back_and_old_things_go():
    cid = c.post("/api/charts", json=dict(text="title: Mine\nbpm: 80\n\nG | D")).json()["id"]
    text = catalog.user_charts()[cid]
    tid = c.delete(f"/api/charts/{cid}").json()["trash"]
    assert cid not in catalog.user_charts()
    c.post(f"/api/trash/{tid}/restore")
    assert catalog.user_charts()[cid] == text
    config.TAKES_DIR.mkdir(parents=True, exist_ok=True)
    p = config.TAKES_DIR / "a.wav"
    p.write_bytes(b"x")
    takeclick.click_path(p).write_text("{}")
    takes.cleanup(0)
    assert not p.exists()
    trash.restore(trash.view()["items"][0]["id"])
    assert p.exists() and takeclick.click_path(p).exists()
    takes.cleanup(0)
    trash.purge(time.time() + 29 * 86400)
    assert len(trash.view()["items"]) == 1
    trash.purge(time.time() + 31 * 86400)
    assert trash.view()["items"] == [] and list((config.HOME / "trash").iterdir()) == []


def test_strums_travel_in_the_backup():
    import numpy as np
    ear.keep("G", "A", np.zeros(4410, "float32"), 44100)
    data = backup.create()
    ear.forget()
    backup.restore(data)
    assert [(a, p) for a, p, _ in ear.clips()] == [("G", "A")]
    assert json.dumps(ear.view())
