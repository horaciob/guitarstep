"""What isn't what the page sends, damaged files and a full disk: an answer you can read, never an error of ours."""
import errno

import pytest
from fastapi.testclient import TestClient

from guitarr import catalog, config
from guitarr.gui import common, server
from guitarr.gui.server import app

c = TestClient(app)


def code(r):
    return r.json()["detail"]["code"]


@pytest.mark.parametrize("path, body, want", [
    ("/api/config", dict(channel="abc"), "bad_number"), ("/api/config", dict(latency_ms="12,5"), "bad_number"),
    ("/api/config", dict(gate_db="nan"), "bad_number"), ("/api/config", dict(samplerate="1e999"), "bad_number"),
    ("/api/preview", dict(chart="02-d-a-e", start_bar=10**30), "bad_number"), ("/api/preview", dict(exercise=dict(lesson="strings")), "bad_request"),
    ("/api/preview", dict(exercise=[1]), "bad_request"), ("/api/preview", dict(checkup=[1]), "bad_part"),
    ("/api/preview", dict(warmup=dict(drill="pentatonic", key="H")), "bad_key"), ("/api/preview", dict(chart=["x"]), "chart_missing"),
    ("/api/preview", dict(drill=dict(chords=5)), "bad_request"), ("/api/live/start", dict(rhythm="x"), "bad_request"),
    ("/api/exercise/draw", dict(lesson=[1], exercise={}), "catalog"), ("/api/ear/draw", dict(kind=["echo"]), "bad_kind"),
    ("/api/theory/name", dict(frets=5), "bad_frets"), ("/api/guitars", dict(name="x", kind=[1]), "bad_kind"),
    ("/api/layers", dict(name="x", base="song"), "bad_base"), ("/api/today/budget", dict(minutes="many"), "bad_budget"),
    ("/api/takes/cleanup", dict(days="1e999"), "bad_days"), ("/api/plan/categories", dict(name="x", minutes="nan"), "bad_minutes"),
    ("/api/progress/tutorial", dict(lesson="strings", url=5), "bad_url"), ("/api/charts/transpose", dict(text="G", semitones=99), "bad_semitones"),
])
def test_not_what_the_page_sends(path, body, want):
    r = c.post(path, json=body)
    assert r.status_code in (400, 404) and code(r) == want, r.text


def test_analyze_with_options_that_are_not_json(midi_bytes):
    assert code(c.post("/api/analyze", data=dict(options="{"))) == "bad_request"
    assert code(c.post("/api/analyze", data=dict(options="[1]"))) == "bad_request"


@pytest.mark.parametrize("data", [b"", b"not audio at all" * 20, b"RIFF\x24\x00\x00\x00WAVE"])
def test_a_recording_that_cannot_be_read_says_so(data, midi_bytes):
    c.post("/api/songs", files=dict(file=("a.mid", midi_bytes)))
    for name in ("x.wav", "x.mp3"):
        assert code(c.post("/api/charts/from-audio", files=dict(file=(name, data)))) == "recording_unreadable"
        r = c.post("/api/analyze", data=dict(options='{"song": "a.mid"}'), files=dict(take=(name, data)))
        assert r.status_code == 400 and code(r) == "recording_unreadable", r.text


def test_very_long_names_are_cut_and_keep_their_ending(midi_bytes):
    for name in ("a" * 300 + ".mid", "歌" * 200 + ".mid"):
        kept = c.post("/api/songs", files=dict(file=(name, midi_bytes))).json()["name"]
        assert len(kept.encode()) <= common.MAX_FILE_NAME and kept.endswith(".mid") and (config.SONGS_DIR / kept).exists()
        assert c.get(f"/api/songs/{kept}/tracks").status_code == 200 and c.delete(f"/api/songs/{kept}").status_code == 200
    assert code(c.get(f"/api/songs/{'a' * 400}.mid/tracks")) in ("bad_filename", "song_not_found")
    assert code(c.post("/api/songs", files=dict(file=(".mid", midi_bytes)))) == "bad_filename"


def test_a_full_disk_says_so(monkeypatch, midi_bytes):
    def full(*a):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(server, "_save_upload", full)
    r = c.post("/api/songs", files=dict(file=("a.mid", midi_bytes)))
    assert r.status_code == 507 and code(r) == "disk_full"


def test_hidden_files_are_not_songs(midi_bytes):
    """What a Mac leaves in zips and USB drives ("._name.mid"), and a song on its way in."""
    c.post("/api/songs", files=dict(file=("a.mid", midi_bytes)))
    (config.SONGS_DIR / "._a.mid").write_bytes(b"\x00\x05\x16\x07")
    assert [s["name"] for s in c.get("/api/songs").json()] == ["a.mid"]
    assert [s["name"] for s in c.get("/api/library").json()["songs"]] == ["a.mid"]


def test_a_chart_file_in_another_encoding_does_not_break_the_list():
    catalog.user_dir().mkdir(parents=True)
    (catalog.user_dir() / "Canción.txt").write_bytes("title: Canción\nG | C\n".encode("latin-1"))
    (catalog.user_dir() / "._x.txt").write_bytes(b"\x00\x05\x16\x07\xff")
    mine = [x for x in c.get("/api/charts").json() if x.get("mine")]
    assert len(mine) == 1 and mine[0]["id"].startswith("Canci") and mine[0]["title"].startswith("Canci")


def test_a_new_chart_never_replaces_another_one():
    save = lambda **k: c.post("/api/charts", json=k).json()["id"]
    a, b = save(text="title: Mine\nG | C\n"), save(text="title: Mine\nD | A\n")
    assert a != b and "G | C" in catalog.user_charts()[a] and "D | A" in catalog.user_charts()[b]
    assert save(text="G | D\n") != save(text="C | D\n")                            # nor one without a title
    assert save(id=a, text="title: Other\nE | A\n") == a and "E | A" in catalog.user_charts()[a] and len(catalog.user_charts()) == 4
    (catalog.user_dir() / "My Song.txt").write_text("title: My Song\nG | C\n")     # a file you put there: edited, not copied
    assert save(id="My Song", text="title: My Song\nG | D\n") == "My Song" and len(catalog.user_charts()) == 5


def test_a_capo_goes_on_the_first_twelve_frets():
    for capo in (-3, 13, 99):
        with pytest.raises(catalog.CatalogError):
            catalog.parse_chart(f"capo: {capo}\nG | C\n")
    assert catalog.parse_chart("capo: 12\nG | C\n")["capo"] == 12


def test_another_file_with_the_same_name_never_replaces_it(midi_bytes):
    """Phones call every recording the same."""
    up = lambda path, name, data: c.post(path, files=dict(file=(name, data))).json()["name"]
    assert up("/api/songs", "a.mid", midi_bytes) == "a.mid" and up("/api/songs", "a.mid", midi_bytes + b"\0") == "a (2).mid"
    assert up("/api/songs", "a.mid", midi_bytes) == "a.mid"                              # the very same: once
    assert up("/api/takes", "New Recording.wav", b"RIFF1") == "New Recording.wav" and up("/api/takes", "New Recording.wav", b"RIFF2") == "New Recording (2).wav"
    tab = "e|--0--1--|\nB|--------|\nG|--------|\nD|--------|\nA|--------|\nE|--------|\n"
    assert up("/api/songs", "t.txt", tab.encode()) == "t.tab" and up("/api/songs", "t.txt", tab.replace("1", "3").encode()) == "t (2).tab"
    assert (config.SONGS_DIR / "a.mid").read_bytes() == midi_bytes and (config.TAKES_DIR / "New Recording.wav").read_bytes() == b"RIFF1"


def test_half_an_emoji_is_refused_with_nothing_saved():
    r = c.post("/api/setlists", content='{"name": "\\ud83d x"}', headers={"content-type": "application/json"})
    assert r.status_code == 400 and code(r) == "bad_request" and c.get("/api/setlists").json() == []
