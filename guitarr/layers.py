"""Layered recordings: several tracks of yours over a base (a song, a chart's bass and drums, or just the click). The
tracks are kept as they came in; how loud each one is, and when it comes in, is only written down."""
from __future__ import annotations

import io
import shutil
import uuid
from datetime import datetime
from pathlib import Path

import numpy as np

from . import config, store
from .errors import CodedError

_lock = store.Lock("layers")
MAX_PROJECTS, MAX_TRACKS, MAX_S = 50, 8, 600
BASES = ("click", "song", "recording", "chart")
GAIN_DB = (-40.0, 12.0)


class LayerError(CodedError):
    pass


def _read() -> list[dict]:
    d = store.read("layers")
    return d if isinstance(d, list) else []


def folder(pid: str) -> Path:
    return config.HOME / "layers" / pid


def _find(d: list[dict], pid: str) -> dict:
    p = next((x for x in d if x["id"] == pid), None)
    if p is None:
        raise LayerError("no_project", "That recording is gone")
    return p


def _track(p: dict, tid: str) -> dict:
    t = next((x for x in p["tracks"] if x["id"] == tid), None)
    if t is None:
        raise LayerError("no_layer", "That track is gone")
    return t


def _name(s, default: str = "") -> str:
    s = " ".join(str(s or "").split())[:60] or default
    if not s:
        raise LayerError("layer_name", "Give it a name")
    return s


def _within(v, lo: float, hi: float) -> float:
    try:
        v = float(v)
    except (TypeError, ValueError):
        v = 0.0
    return float(np.clip(v if np.isfinite(v) else 0.0, lo, hi))


def _gain(v) -> float:
    return round(_within(v, *GAIN_DB), 1)


def view() -> list[dict]:
    return sorted(_read(), key=lambda p: p["at"], reverse=True)


def get(pid: str) -> dict:
    return _find(_read(), pid)


def create(name: str, base: dict, bpm: float | None, beats_per_bar: int | None) -> dict:
    if base.get("kind") not in BASES:
        raise LayerError("bad_base", "Pick what to play over")
    if base["kind"] == "click" and not bpm:
        raise LayerError("bad_bpm", "Between 30 and 300 BPM, and 2 to 7 beats per bar")
    if bpm is not None and not 30 <= bpm <= 300 or not 2 <= (beats_per_bar or 4) <= 12:
        raise LayerError("bad_bpm", "Between 30 and 300 BPM, and 2 to 7 beats per bar")
    p = dict(id=uuid.uuid4().hex[:12], name=_name(name), at=datetime.now().isoformat(timespec="seconds"), base=dict(base, gain=0.0, mute=False),
             bpm=bpm and round(bpm, 2), beats_per_bar=beats_per_bar or 4, tracks=[])
    with _lock:
        d = _read()
        if len(d) >= MAX_PROJECTS:
            raise LayerError("layers_full", f"Up to {MAX_PROJECTS} recordings: delete one first")
        store.write("layers", [*d, p])
    return p


def update(pid: str, body: dict) -> dict:
    """{name} · {base: {gain, mute}} · {track, name, gain, mute, nudge_ms}"""
    with _lock:
        d = _read()
        p = _find(d, pid)
        x = _track(p, body["track"]) if body.get("track") else p["base"] if body.get("base") else p
        new = body["base"] if body.get("base") else body
        if not isinstance(new, dict):
            raise LayerError("bad_base", "Pick what to play over")
        if "name" in new and x is not p["base"]:
            x["name"] = _name(new["name"])
        if x is not p:
            if "gain" in new:
                x["gain"] = _gain(new["gain"])
            if "mute" in new:
                x["mute"] = bool(new["mute"])
            if "nudge_ms" in new and x is not p["base"]:
                x["nudge_ms"] = round(_within(new["nudge_ms"], -500, 500))
        store.write("layers", d)
    return p


def add(pid: str, wav: bytes, name: str, at: float, latency_ms: float) -> dict:
    """A take just recorded: it starts at `at` seconds of the recording, and came in `latency_ms` late."""
    import soundfile as sf
    p = get(pid)
    if len(p["tracks"]) >= MAX_TRACKS:
        raise LayerError("layers_tracks", f"Up to {MAX_TRACKS} tracks: delete one first")
    try:
        audio, sr = sf.read(io.BytesIO(wav), dtype="float32", always_2d=True)
    except Exception:
        raise LayerError("not_audio", "That isn't a recording") from None
    audio = audio.mean(axis=1)[:MAX_S * sr]
    if len(audio) < 0.2 * sr or float(np.max(np.abs(audio))) < 1e-4:
        raise LayerError("layer_silent", "Nothing came in: check your input")
    tid = uuid.uuid4().hex[:12]
    folder(pid).mkdir(parents=True, exist_ok=True)
    f = folder(pid) / f"{tid}.flac"
    sf.write(f, audio, sr, format="FLAC", subtype="PCM_24")
    try:
        with _lock:
            d = _read()
            p = _find(d, pid)
            if len(p["tracks"]) >= MAX_TRACKS:
                raise LayerError("layers_tracks", f"Up to {MAX_TRACKS} tracks: delete one first")
            loud = float(np.sqrt(np.mean(audio ** 2)))
            p["tracks"].append(dict(id=tid, name=_name(name), at=round(_within(at, 0, 3600), 4), seconds=round(len(audio) / sr, 2), latency_ms=round(_within(latency_ms, 0, 1000), 1),
                                    nudge_ms=0, gain=_gain(-20 - 20 * np.log10(max(loud, 1e-4))), mute=False))     # about as loud as the rest
            store.write("layers", d)
    except BaseException:
        f.unlink(missing_ok=True)
        raise
    return p


def file(pid: str, tid: str) -> Path:
    _track(get(pid), tid)
    p = folder(pid) / f"{tid}.flac"
    if not p.exists():
        raise LayerError("no_layer", "That track is gone")
    return p


def remove_track(pid: str, tid: str) -> dict:
    with _lock:
        d = _read()
        p = _find(d, pid)
        _track(p, tid)
        p["tracks"] = [t for t in p["tracks"] if t["id"] != tid]
        store.write("layers", d)
    (folder(pid) / f"{tid}.flac").unlink(missing_ok=True)
    return p


def remove(pid: str) -> None:
    with _lock:
        d = _read()
        _find(d, pid)
        store.write("layers", [p for p in d if p["id"] != pid])
    shutil.rmtree(folder(pid), ignore_errors=True)


def chart_band(chart: dict, times: int, sr: int = 44100) -> bytes:
    """The bass and drums of a chord chart, `times` in a row: a WAV."""
    import soundfile as sf

    from .audio_io import BackingSounds
    from .follow import backing_track, group_events
    from .reference import load_chart
    ref = load_chart(dict(chart, bars=chart["bars"] * times))
    end = sum(float(b.get("beats") or ref.grid.bpb) for b in chart["bars"]) * times * ref.grid.beat_len()
    sounds, out = BackingSounds(sr, 0.5), np.zeros(int((end + 1.0) * sr), np.float32)
    for t, key in backing_track(group_events(ref.notes), ref.grid, 0.0, end, 0.0, 1.0, ref.capo):
        w, a = sounds.get(key), int(round(t * sr))
        n = min(len(w), len(out) - a)
        if n > 0:
            out[a:a + n] += w[:n]
    buf = io.BytesIO()
    sf.write(buf, out / max(1.0, float(np.max(np.abs(out))) / .9), sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()
