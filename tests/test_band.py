"""A MIDI file as a band: one channel per instrument, nothing lost on the way."""
import io

import mido
import pretty_midi
import pytest

from guitarr import band
from guitarr.reference import RefOptions, list_tracks, load_reference
from tests.test_midi_strings import _songsterr_midi


def _track(name, ch, program, notes, extra=()):
    tr = mido.MidiTrack([mido.MetaMessage("track_name", name=name, time=0)])
    if program is not None:
        tr.append(mido.Message("program_change", channel=ch, program=program, time=0))
    tr += extra
    for p in notes:
        tr += [mido.Message("note_on", channel=ch, note=p, velocity=100, time=80), mido.Message("note_off", channel=ch, note=p, time=400)]
    return tr


def _save(path, *tracks):
    mid = mido.MidiFile(ticks_per_beat=480)
    mid.tracks += tracks
    mid.save(str(path))
    return path


def _notes(data):
    pm = pretty_midi.PrettyMIDI(io.BytesIO(data) if isinstance(data, bytes) else str(data))
    return sorted((round(n.start, 3), round(n.end, 3), n.pitch, n.velocity, "drums" if i.is_drum else i.program) for i in pm.instruments for n in i.notes)


def test_every_note_bend_and_instrument_survives(tmp_path):
    p = _save(tmp_path / "s.mid", mido.MidiTrack([mido.MetaMessage("set_tempo", tempo=600000, time=0)]),
              _track("Solo", 0, 30, [64, 67], [mido.Message("pitchwheel", channel=0, pitch=2000, time=0)]),
              _track("Bass", 0, 33, [40, 33]), _track("Kit", 9, 0, [36, 38]))          # two instruments share channel 0
    out = band.whole_midi(p)
    assert _notes(out) == _notes(p)
    rows = band.describe(p)["tracks"]
    assert [(r["index"], r["name"], r["program"], r["drum"], r["channels"]) for r in rows] == \
        [(0, "Solo", 30, False, [0]), (1, "Bass", 33, False, [1]), (None, "Kit", 0, True, [9])]
    bends = {m.channel for tr in mido.MidiFile(file=io.BytesIO(out)).tracks for m in tr if m.type == "pitchwheel"}
    assert bends == {0}                                                    # the solo's bend doesn't move the bass
    assert [t["index"] for t in list_tracks(p)] == [0, 1]                  # the same numbers as the practice page


def test_an_instrument_set_from_another_track_counts(tmp_path):
    p = _save(tmp_path / "s.mid", mido.MidiTrack([mido.Message("program_change", channel=3, program=73, time=0)]), _track("Tune", 3, None, [72]))
    assert band.describe(p)["tracks"][0]["program"] == 73
    assert _notes(band.whole_midi(p))[0][-1] == 73


def test_more_than_sixteen_instruments_use_another_port(tmp_path):
    p = _save(tmp_path / "s.mid", *[_track(f"T{k}", k % 9, k, [60 + k]) for k in range(20)], _track("Kit", 9, 0, [36]))
    chans = [c for r in band.describe(p)["tracks"] for c in r["channels"]]
    assert len(set(chans)) == 21 and max(chans) >= 16 and 9 in chans and 25 not in chans      # 25: the drums of the second port
    ports = [m.port for tr in mido.MidiFile(file=io.BytesIO(band.whole_midi(p))).tracks for m in tr if m.type == "midi_port"]
    assert set(ports) == {0, 1}


def test_your_part_can_sound_like_another_guitar(tmp_path):
    p = _save(tmp_path / "s.mid", _track("Solo", 0, 24, [64]), _track("Two", 1, 24, [60]))
    got = {n[2]: n[-1] for n in _notes(band.whole_midi(p, 0, "distorted"))}
    assert got == {64: 30, 60: 24}
    assert _notes(band.whole_midi(p, 0, "nonsense")) == _notes(p)


def test_strings_on_their_own_channels_are_one_instrument(tmp_path):
    rows = band.describe(_songsterr_midi(tmp_path / "s.mid"))["tracks"]
    assert [(r["index"], r["name"], len(r["channels"])) for r in rows[:2]] == [(0, "Rhythm Guitar", 6), (1, "Lead", 6)]
    assert rows[-1]["drum"] and len({c for r in rows for c in r["channels"]}) == 13


def test_tempo_written_in_a_later_track_is_followed(tmp_path):
    p = _save(tmp_path / "s.mid", _track("Solo", 0, 30, [64, 64]), mido.MidiTrack([mido.MetaMessage("set_tempo", tempo=1000000, time=0)]))
    ref = load_reference(RefOptions(path=p), log=lambda m: None)           # 60 bpm: 480 ticks last a second
    assert [round(n.start, 2) for n in ref.notes] == [0.17, 1.17]
    assert band.describe(p)["duration"] == pytest.approx(2.0, abs=0.01)


def test_a_bass_part_gets_a_bass(tmp_path):
    p = _save(tmp_path / "s.mid", _track("Bass", 0, 33, [28, 43]), _track("Low", 1, 33, [22, 43]))
    refs = [load_reference(RefOptions(path=p, track=k), log=lambda m: None) for k in "01"]
    assert [r.tuning for r in refs] == [[43, 38, 33, 28], [43, 38, 33, 28, 22]]
    assert all(n.string and r.tuning[n.string - 1] + n.fret == n.pitch for r in refs for n in r.notes)


def test_a_soft_file_is_brought_up(tmp_path):
    def song(name, vel):
        tr = _track("Solo", 0, 30, [64, 65, 67])
        for m in tr:
            if m.type == "note_on":
                m.velocity = vel
        return band.describe(_save(tmp_path / name, tr))["boost"]
    assert song("soft.mid", 45) > 4 > 1.2 > song("loud.mid", 127) >= 0.7


def test_the_tab_sits_inside_the_whole_song(tmp_path):
    from fastapi.testclient import TestClient

    from guitarr import config
    from guitarr.gui.server import app
    client = TestClient(app)
    config.SONGS_DIR.mkdir(parents=True, exist_ok=True)
    late = _track("Late", 1, 33, [40, 40])
    late[2].time = 480 * 8                                                # comes in at bar 3
    _save(config.SONGS_DIR / "s.mid", _track("Solo", 0, 30, [64] * 16), late)
    info = client.get("/api/songs/s.mid/band").json()
    assert len(info["bars"]) == 5
    alone = client.post("/api/preview", json=dict(song="s.mid", track="1")).json()
    inside = client.post("/api/preview", json=dict(song="s.mid", track="1", until_bar=4)).json()
    assert (alone["first_bar"], alone["lead"], len(alone["beats"])) == (3, 0, 5)
    assert (inside["first_bar"], inside["last_bar"], inside["lead"], len(inside["beats"])) == (1, 4, 8, 17)
    assert client.get("/api/songs/s.mid/band.mid").content[:4] == b"MThd"
    (config.SONGS_DIR / "x.tab").write_text("e|--0--|")
    assert client.get("/api/songs/x.tab/band").json()["detail"]["code"] == "not_midi"


def test_a_guitar_pro_file_is_a_band_too(tmp_path):
    from tests.test_score import write_gp7
    p = write_gp7(tmp_path / "t.gp")
    d = band.describe(p)
    assert [(t["index"], t["name"], t["program"], t["drum"]) for t in d["tracks"]] == [(0, "Lead", 29, False), (None, "Kit", 25, True)]
    assert d["bars"][:3] == [0, 3, 6] and d["duration"] == pytest.approx(5.67, abs=0.6)              # the repeat is there
    ref = load_reference(RefOptions(p), log=lambda m: None)
    assert [round(ref.grid.bar_time(b), 2) for b in (1, 2, 3)] == [0, 3, 6]                          # the same bars as the tab
    plain, nylon = band.whole_midi(p), band.whole_midi(p, 0, "classical")
    programs = lambda b: {m.program for tr in mido.MidiFile(file=io.BytesIO(b)).tracks for m in tr if m.type == "program_change" and m.channel != 9}
    assert programs(plain) == {29} and programs(nylon) == {24}


def test_the_rest_of_the_band_at_the_speed_you_played(tmp_path):
    path = _save(tmp_path / "x.mid", _track("Lead", 0, 30, [64]), _track("Low", 1, 33, [38, 40]))
    lead = band.describe(path)["tracks"][0]["index"]
    whole, rest = (pretty_midi.PrettyMIDI(io.BytesIO(band.whole_midi(path, without=w, speed=s))) for w, s in ((None, 1), (lead, 0.5)))
    at, slow = ({n.pitch: n.start for i in m.instruments for n in i.notes} for m in (whole, rest))
    assert set(at) == {38, 40, 64} and slow == pytest.approx({q: 2 * at[q] for q in (38, 40)}, abs=0.002)
