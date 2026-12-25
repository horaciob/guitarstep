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


def test_a_take_comes_back_beside_the_one_that_has_its_name_now():
    config.TAKES_DIR.mkdir(parents=True, exist_ok=True)
    p = config.TAKES_DIR / "a.wav"
    p.write_bytes(b"old")
    takeclick.click_path(p).write_text('{"clicks": "old"}')
    takes.cleanup(0)
    p.write_bytes(b"new")
    trash.restore(trash.view()["items"][0]["id"])
    back = config.TAKES_DIR / "a (2).wav"
    assert p.read_bytes() == b"new" and back.read_bytes() == b"old"
    assert takeclick.click_path(back).read_text() == '{"clicks": "old"}' and not takeclick.click_path(p).exists()


def test_a_chart_that_cannot_be_read_goes_to_the_trash_too():
    catalog.restore_chart("odd", "title: Odd\nbpm: fast\n\nG | D\n")               # a file you wrote by hand
    text = catalog.user_charts()["odd"]
    c.post("/api/today/queue", json=dict(chart="odd", section="song"))
    r = c.delete("/api/charts/odd")
    assert r.status_code == 200 and catalog.user_charts() == {}
    c.post(f"/api/trash/{r.json()['trash']}/restore")
    assert catalog.user_charts() == dict(odd=text)


def test_what_is_deleted_leaves_todays_list(tmp_path):
    from guitarr import progress
    _import("Song.mid", _midi(tmp_path / "a.mid"))
    cid = c.post("/api/charts", json=dict(text="title: Mine\nbpm: 80\n\nG | D")).json()["id"]
    for ref, section in (("song:Song.mid", "a"), ("song:Song.mid", "b"), (f"chart:{cid}", "a"), ("chart:01-em-am", "a")):
        progress.queue_add(ref, section)
    c.delete("/api/songs/Song.mid")
    c.delete(f"/api/charts/{cid}")
    assert [x["ref"] for x in progress.get()["queue"]] == ["chart:01-em-am"]
    progress.queue_add("chart:01-em-am", "b")
    assert [x["section"] for x in progress.queue_remove("chart:01-em-am", "a")] == ["b"]


def test_strums_travel_in_the_backup():
    import numpy as np
    ear.keep("G", "A", np.zeros(4410, "float32"), 44100)
    data = backup.create()
    ear.forget()
    backup.restore(data)
    assert [(a, p) for a, p, _ in ear.clips()] == [("G", "A")]
    assert json.dumps(ear.view())


def _at_once(calls):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(len(calls)) as ex:
        return [f.result(30) for f in [ex.submit(x) for x in calls]]


def test_deleting_a_song_twice_at_once(tmp_path):
    data = _midi(tmp_path / "a.mid")
    for k in range(12):
        _import(f"S{k}.mid", data)
        codes = sorted(r.status_code for r in _at_once([lambda k=k: c.delete(f"/api/songs/S{k}.mid")] * 4 + [lambda: c.get("/api/library")] * 2))
        assert codes == [200, 200, 200, 404, 404, 404]
    assert [x["name"] for x in trash.view()["items"]].count("S3.mid") == 1        # once, and it comes back
    assert all(trash.restore(x["id"]) for x in trash.view()["items"])


def test_charts_with_the_same_title_saved_at_once():
    text = "title: Mine\nbpm: 90\n| G | C |"
    for _ in range(5):
        _at_once([lambda: c.post("/api/charts", json=dict(text=text))] * 4 + [lambda: c.get("/api/charts")] * 2)
    ids = sorted(catalog.user_charts())
    assert len(ids) == 20
    for cid in ids:
        assert sorted(r.status_code for r in _at_once([lambda cid=cid: c.delete(f"/api/charts/{cid}")] * 3 + [lambda: c.get("/api/charts")])) == [200, 200, 400, 400]
    assert len(trash.view()["items"]) == 20
