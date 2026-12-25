from guitarr import config, history


def test_config_roundtrip():
    config.update_audio(device="Scarlett 2i2 \"USB\"", channel=2, latency_ms=12.5)
    config.save_song_preset("my song.gp5", track="lead", start_bar=9, end_bar=12, speed=0.7)
    data = config.load()
    assert data["audio"] == {"device": 'Scarlett 2i2 "USB"', "channel": 2, "latency_ms": 12.5}
    assert config.song_preset("/another/path/my song.gp5") == {"track": "lead", "start_bar": 9,
                                                               "end_bar": 12, "speed": 0.7}


def _session(score, bars):
    return dict(kind="live", mode="tempo", speed=0.7, reference=dict(name="riff", path="/x/riff.mid", track=None),
                summary=dict(score=score), bars=bars)


def test_history_and_problem_bars():
    for k in range(3):
        history.save(_session(60 + 10 * k, [dict(bar=1, notes=8, errors=0, timing=0),
                                            dict(bar=2, notes=8, errors=4 - k, timing=1),
                                            dict(bar=3, notes=8, errors=1, timing=0)]),
                     section=dict(start_bar=1, end_bar=3))
    songs = history.songs()
    assert songs[0]["id"] == "riff" and songs[0]["sessions"] == 3 and songs[0]["last_score"] == 80
    sess = history.load_sessions("riff")
    pb = history.problem_bars(sess)
    assert [r["bar"] for r in pb] == [2, 3]
    cmd = history.suggest_command("riff", sess)
    assert "--start-bar 2 --end-bar 3" in cmd and "--trainer" in cmd


def test_json_is_written_whole_or_not_at_all(tmp_path, monkeypatch):
    from pathlib import Path

    from guitarr import config
    p = tmp_path / "sub" / "data.json"
    config.write_json(p, {"a": "ñ"})
    assert p.read_text(encoding="utf-8") == '{\n "a": "ñ"\n}'

    def boom(self, target):
        raise OSError("disk full")
    monkeypatch.setattr(Path, "replace", boom)
    try:
        config.write_json(p, {"a": "new"})
    except OSError:
        pass
    assert p.read_text(encoding="utf-8") == '{\n "a": "ñ"\n}'          # the old file is intact
    assert sorted(x.name for x in p.parent.iterdir()) == ["data.json"]   # and no temp file is left


def test_a_damaged_file_is_kept_aside_and_never_an_earlier_one(home, capsys):
    from guitarr import plan, progress
    home.mkdir(parents=True, exist_ok=True)
    p = home / "progress.json"
    for text in (b'{"xp": 900, "chords', b'\xff\xfe{"xp": 901}'):
        p.write_bytes(text)
        assert progress.get()["xp"] == 0
        progress.add_practice(60)                                        # the next save starts a new one
        assert p.exists() and "progress.json" in capsys.readouterr().out
        next(home.glob("progress.json.*.broken")).rename(home / f"kept-{len(text)}")        # (same second, same name)
    assert sorted(x.read_bytes() for x in home.glob("kept-*")) == sorted((b'{"xp": 900, "chords', b'\xff\xfe{"xp": 901}'))
    (home / "plan.json").write_bytes(b"\0" * 40)                         # after a power cut: nothing to keep
    assert plan.get() and not list(home.glob("*.broken"))


def test_a_file_that_cannot_be_opened_is_not_taken_for_an_empty_one(home, monkeypatch):
    from pathlib import Path

    import pytest

    from guitarr import progress
    progress.add_practice(600)
    before, real = (home / "progress.json").read_bytes(), Path.read_bytes

    def refuse(self):
        if self.name == "progress.json":
            raise PermissionError(13, "not allowed", str(self))
        return real(self)
    monkeypatch.setattr(Path, "read_bytes", refuse)
    with pytest.raises(PermissionError):
        progress.add_practice(60)
    monkeypatch.undo()
    assert (home / "progress.json").read_bytes() == before


def test_what_is_saved_can_always_be_read_back(tmp_path):
    import json
    for s in ("a\0b", "a\\u0000b", "\\\0", "\0", "ñ 🎸"):
        assert json.loads(config.to_json(dict(s=s)))["s"] == s.replace("\0", "")
    assert json.loads(config.to_json(dict(a=[float("nan"), (1.5, float("-inf"))]))) == dict(a=[None, [1.5, None]])


def test_sessions_that_cannot_be_read_are_skipped(home):
    history.save(_session(80, []))
    folder = home / "history" / "riff"
    (folder / "20200101-000000-1.json").write_bytes(b"\xff\xfe\0{")
    (folder / "20200101-000000-2.json").write_text("[1, 2]")
    (folder / "20200101-000000-3.json").write_text('{"date": "2020')
    assert [s["summary"]["score"] for s in history.load_sessions("riff")] == [80]
    assert len(list(history.export())) == 1 and history.songs()[0]["sessions"] == 1


def test_a_very_long_song_name_has_a_history_of_its_own():
    a, b = (dict(_session(80, []), reference=dict(name="x", path="/x/" + "歌" * 78 + f"{k}.mid", track="Lead guitar (left)")) for k in "ab")
    assert history.save(a).exists() and history.save(b).exists()
    assert len(history.songs()) == 2 and all(len(s["id"].encode()) <= 200 for s in history.songs())


def test_the_suggested_command_can_be_pasted_in_a_shell():
    import shlex
    for k in range(3):
        history.save(dict(_session(60, [dict(bar=2, notes=8, errors=4, timing=1)]), reference=dict(name="s", path="/my songs/Rock & Roll's.mid", track="Lead's")))
    sid = history.songs()[0]["id"]
    assert shlex.split(history.suggest_command(sid, history.load_sessions(sid)))[:5] == ["guitarr", "live", "/my songs/Rock & Roll's.mid", "--track", "Lead's"]


def test_then_and_now_pairs_the_first_and_latest_takes():
    import numpy as np
    import soundfile as sf
    from fastapi.testclient import TestClient

    from guitarr import config, history
    from guitarr.gui.server import app

    config.TAKES_DIR.mkdir(parents=True, exist_ok=True)
    ref = dict(name="Tune", path="/x/tune.mid", track=None)
    for k, score in enumerate((55, 70, 88)):
        take = config.TAKES_DIR / f"take-2026010{k + 1}-100000.wav"
        sf.write(take, np.zeros(8000, np.float32), 8000)
        history.save(dict(kind="live", mode="tempo", reference=ref, take=str(take), speed=0.8 + 0.1 * k,
                          summary=dict(score=score)))
    history.save(dict(kind="live", mode="wait", reference=ref, summary=dict(score=90)))      # no take: not paired
    h = TestClient(app).get(f"/api/history/{history.song_id('/x/tune.mid')}").json()
    tn = h["then_now"]
    assert tn["then"]["take"].endswith("01-100000.wav") and tn["now"]["take"].endswith("03-100000.wav")
    assert (tn["then"]["score"], tn["now"]["score"], tn["sessions"]) == (55, 88, 4)
    (config.TAKES_DIR / tn["then"]["take"]).unlink()                                           # deleted takes don't count
    (config.TAKES_DIR / "take-20260102-100000.wav").unlink()
    assert TestClient(app).get(f"/api/history/{history.song_id('/x/tune.mid')}").json()["then_now"] is None
