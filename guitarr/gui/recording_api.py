"""The original recording of a song: attaching it, listening to it in another key or without its guitar, and the
stretches a session plays under you (recording.py)."""
from __future__ import annotations

import threading
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import FileResponse

from .. import config, jobs, recording
from .common import _float, _int, _safe_name, fail, service, song_path

router = APIRouter()
_heavy = threading.Semaphore(2)               # stretching and finding use a whole processor each


def _private(name: str) -> bool:
    return song_path(name).parent != config.SONGS_DIR


@router.get("/api/songs/{name}/recording")
def recording_get(name: str):
    return recording.info(song_path(name))


@router.post("/api/songs/{name}/recording")
def recording_set(name: str, file: UploadFile = File(...), track: str = Form("")):
    from ..reference import AUDIO_EXT
    from .server import _save_upload

    p, name = song_path(name), _safe_name(name)
    if p.suffix.lower() in AUDIO_EXT:
        fail(400, "already_recording", "This song is a recording already")
    ext = Path(_safe_name(file.filename)).suffix.lower()
    if ext not in AUDIO_EXT:
        fail(400, "not_audio", f"'{file.filename}' is not a recording")
    part = recording.folder(name) / f".{uuid.uuid4().hex}{ext}"
    _save_upload(file, part)
    args = dict(song=name, track=track or None, part=part.name, shown=_safe_name(file.filename))
    if service() and not _private(name):
        raise jobs.JobPending(jobs.enqueue("recording", args))
    return _attach(args)


@jobs.handler("recording")
def _attach(args: dict) -> dict:
    from .server import ref_from
    part = recording.folder(args["song"]) / args["part"]
    try:
        with _heavy:
            return recording.attach(song_path(args["song"]), ref_from(dict(song=args["song"], track=args["track"])), part, args["shown"])
    finally:
        part.unlink(missing_ok=True)


@router.put("/api/songs/{name}/recording")
def recording_nudge(name: str, body: dict):
    return recording.nudge(song_path(name), _float(body.get("nudge_ms")) or 0.0)


@router.delete("/api/songs/{name}/recording")
def recording_remove(name: str):
    recording.remove(_safe_name(name))
    return recording.info(song_path(name))


@router.post("/api/songs/{name}/recording/separate")
def recording_separate(name: str):
    """Takes the guitar out of the recording (minutes, once)."""
    p = _recording(name)
    if service() and not recording.without_guitar(p).exists() and recording.separable():
        raise jobs.JobPending(jobs.enqueue("separate", dict(song=_safe_name(name), file=str(p.relative_to(config.HOME)))))
    with _heavy:
        recording.separate(p)
    return recording.info(song_path(name))


@jobs.handler("separate")
def _separate_job(args: dict) -> dict:
    with _heavy:
        recording.separate(config.HOME / args["file"])
    return dict(ready=True, separated=True)


def _recording(name: str) -> Path:
    p = recording.path_of(song_path(name))
    if p is None or not recording.info(song_path(name))["ready"]:
        fail(404, "no_recording", "This song has no recording")
    return p


def _version(p: Path, no_guitar: bool) -> Path:
    if not no_guitar:
        return p
    if not recording.without_guitar(p).exists():
        fail(400, "not_separated", "The guitar hasn't been taken out of this recording yet")
    return recording.without_guitar(p)


@router.get("/api/songs/{name}/recording/audio")
def recording_audio(name: str, semitones: int = 0, no_guitar: bool = False):
    """The whole recording, `semitones` higher or lower and at the same speed."""
    p = _version(_recording(name), no_guitar)
    if not semitones:
        return FileResponse(p)
    with _heavy:
        return FileResponse(recording.clip(p, 1.0, max(-12, min(12, semitones))), media_type="audio/flac")


def for_session(body: dict, browser: bool, device) -> recording.Record | None:
    """What a session plays under you: body.record = {no_guitar}. It's brought to the key of what you play."""
    if not isinstance(body.get("record"), dict) or not body.get("song"):
        return None
    from ..audio_io import output_rate
    name = body["song"]
    p, x = _recording(name), recording.info(song_path(name))
    return recording.Record(_version(p, bool(body["record"].get("no_guitar"))), recording.Clock(x["map"], x["nudge_ms"] / 1000),
                            x["semitones"] + (_int(body.get("transpose")) or 0), 44100 if browser else output_rate(device), mono=not browser)


def get_ready(rec: recording.Record, sess) -> None:
    """The first speed now; the ones the trainer can reach, while you play."""
    f, o = sess.follower, sess.opts
    with _heavy:
        rec.prepare(f.bar0, f.section_end, f.speed)
    if not o.trainer:
        return
    step, speeds = max(1, round(o.speed_step * 1000)), []
    for k in range(1, 40):
        up, down = round(f.speed * 1000) + k * step, round(f.speed * 1000) - k * step
        speeds += [min(up, round(o.max_speed * 1000)) / 1000] + ([down / 1000] if k <= 2 and down >= 300 else [])
    speeds = [s for s in dict.fromkeys(speeds) if s != f.speed]

    def rest():
        for s in speeds:
            if sess.report is not None or sess.error:
                return
            with _heavy:
                rec.prepare(f.bar0, f.section_end, s)
    threading.Thread(target=config.in_this_context(rest), daemon=True).start()


@router.get("/api/live/record/{key}")
def live_record(key: str):
    """What the browser plays for a {"type": "backing"} item "rec:<speed>"."""
    from .server import S
    rec = S.session and S.session.opts.record
    if not rec or key not in rec.clips:
        fail(404, "no_recording", "Nothing to play")
    return FileResponse(rec.clips[key][1], media_type="audio/flac")


