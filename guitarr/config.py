"""Data paths and persistent settings (~/.guitarr/config.toml).

    [audio]
    device = "Scarlett 2i2"
    channel = 1
    latency_ms = 12.5

    [songs."song.mid"]
    track = "lead"
    transpose = 0
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import math
import os
import re
import threading
import zoneinfo
from datetime import date, datetime
from pathlib import Path

# The data folder. Alone, the app keeps everything in it. As a web service each signed-in user
# gets a folder of their own (BASE/users/<id>, chosen per request by use_home), and the
# transcription cache (keyed by file hash) stays shared in BASE/cache.
BASE = Path(os.environ.get("GUITARR_HOME", "~/.guitarr")).expanduser()
CACHE_DIR = BASE / "cache"
_home: contextvars.ContextVar[Path | None] = contextvars.ContextVar("guitarr_home", default=None)
_user: contextvars.ContextVar[str | None] = contextvars.ContextVar("guitarr_user", default=None)
_zone: contextvars.ContextVar[zoneinfo.ZoneInfo | None] = contextvars.ContextVar("guitarr_zone", default=None)
_UNDER_HOME = dict(CONFIG_PATH="config.toml", SONGS_DIR="songs", TAKES_DIR="takes", HISTORY_DIR="history")


def __getattr__(name: str) -> Path:
    """config.HOME, CONFIG_PATH, SONGS_DIR, TAKES_DIR and HISTORY_DIR: the current user's."""
    if name == "HOME":
        return _home.get() or BASE
    if name in _UNDER_HOME:
        return (_home.get() or BASE) / _UNDER_HOME[name]
    raise AttributeError(name)


def user_home(user_id: str) -> Path:
    return BASE / "users" / user_id


@contextlib.contextmanager
def use_home(path: Path | None):
    """Inside the block, config.HOME (and what's under it) is `path`. Threads started inside it
    keep it only through in_this_context()."""
    tok = _home.set(path)
    try:
        yield
    finally:
        _home.reset(tok)


@contextlib.contextmanager
def use_user(user_id: str | None):
    """Inside the block the signed-in user is `user_id` (web service): their folder is config.HOME and
    their documents are in the database (see store.py)."""
    tok = _user.set(user_id)
    try:
        with use_home(user_home(user_id) if user_id else None):
            yield
    finally:
        _user.reset(tok)


def user_id() -> str | None:
    """The signed-in user of the web service (None for the local app)."""
    return _user.get()


@contextlib.contextmanager
def use_zone(name: str | None):
    """Inside the block, days and times are those of this time zone ("America/Montevideo"): the web service's clock
    isn't the user's. An unknown one leaves the computer's."""
    try:
        zone = zoneinfo.ZoneInfo(name) if name else None
    except (ValueError, OSError, zoneinfo.ZoneInfoNotFoundError):
        zone = None
    tok = _zone.set(zone)
    try:
        yield
    finally:
        _zone.reset(tok)


def zone() -> str | None:
    z = _zone.get()
    return z and z.key


def now() -> datetime:
    """The date and time where the user is (without its zone, as everything is stored)."""
    return datetime.now(_zone.get()).replace(tzinfo=None)


def today() -> date:
    return now().date()


def day_of(t: float) -> date:
    """The user's day at a time.time()."""
    return datetime.fromtimestamp(t, _zone.get()).date()


def in_this_context(fn):
    """`fn` wrapped to run with the current user's folder, for a thread or a timer."""
    ctx = contextvars.copy_context()
    return lambda *a, **k: ctx.run(fn, *a, **k)


def write_text_atomic(path: Path, text: str) -> None:
    """Writes the whole file or nothing: a temp file beside it (one per writer), on the disk before the rename (a power
    cut would leave an empty file), then the rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _finite(x):
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {k: _finite(v) for k, v in x.items()}
    return [_finite(v) for v in x] if isinstance(x, (list, tuple)) else x


def to_json(data, indent: int | None = None) -> str:
    """JSON that a browser and Postgres can read: no NaN or infinity (null), and no NUL character (some MIDI files have
    them in their names)."""
    try:
        text = json.dumps(data, ensure_ascii=False, indent=indent, allow_nan=False)
    except ValueError:
        text = json.dumps(_finite(data), ensure_ascii=False, indent=indent, allow_nan=False)
    return re.sub(r"(?<!\\)((?:\\\\)*)\\u0000", r"\1", text) if "\\u0000" in text else text


def write_json(path: Path, data) -> None:
    """Saves data as readable JSON, atomically (see write_text_atomic)."""
    write_text_atomic(path, to_json(data, indent=1))


INSTRUMENT_DEFAULTS = dict(tuning="standard", left_handed=False, tab_low_on_top=True)   # tab: 6th string on the top line
AUDIO_KEYS = ("device", "channel", "output_device", "samplerate", "latency_ms", "gate_db", "sensitivity", "hum_hz")
SONG_KEYS = ("track", "transpose", "start_bar", "end_bar", "mode", "speed", "bpm", "first_beat",
             "beats_per_bar")


def load() -> dict:
    from . import store
    data = store.read("config") or {}
    data.setdefault("audio", {})
    data.setdefault("songs", {})
    return data


def _val(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    # JSON escapes quotes, backslashes, line breaks and control characters the way TOML reads them (but for DEL)
    return json.dumps(str(v), ensure_ascii=False).replace("\x7f", "\\u007f")


def _table(name: str, d: dict) -> list[str]:
    lines = [f"[{name}]"]
    lines += [f"{k} = {_val(v)}" for k, v in d.items() if v is not None and not isinstance(v, dict)]
    return lines + [""]


_editing = None


def editing():
    """Hold it around a read-modify-write of the settings: `with config.editing(): d = load(); …; save(d)`.
    (A store.Lock, made on first use because store imports this module.)"""
    global _editing
    if _editing is None:
        from . import store
        _editing = store.Lock("config")
    return _editing


def save(data: dict) -> None:
    from . import store
    store.write("config", data)


def to_toml(data: dict) -> str:
    """The settings as config.toml."""
    lines = _table("audio", data.get("audio", {}))
    if data.get("instrument"):
        lines += _table("instrument", data["instrument"])
    if data.get("latency"):
        lines += _table("latency", data["latency"])
    if data.get("reminder"):
        lines += _table("reminder", data["reminder"])
    for song, opts in sorted(data.get("songs", {}).items()):
        lines += _table(f"songs.{_val(song)}", opts)
    return "\n".join(lines)


def update_audio(**kw) -> dict:
    with editing():
        data = load()
        data["audio"].update({k: v for k, v in kw.items() if k in AUDIO_KEYS and v is not None})
        save(data)
    return data["audio"]


def instrument() -> dict:
    """Your tuning and handedness (used by the tuners, tablature and diagrams)."""
    return {**INSTRUMENT_DEFAULTS, **load().get("instrument", {})}


def instrument_tuning() -> list[int]:
    from .core import tuning_of
    return tuning_of(instrument()["tuning"])


def save_instrument(**kw) -> dict:
    with editing():
        data = load()
        data["instrument"] = {**INSTRUMENT_DEFAULTS, **data.get("instrument", {}),
                              **{k: v for k, v in kw.items() if k in INSTRUMENT_DEFAULTS and v is not None}}
        save(data)
    return data["instrument"]


def song_key(path: Path | str) -> str:
    return Path(path).name


def song_preset(path: Path | str) -> dict:
    return load()["songs"].get(song_key(path), {})


def save_song_preset(path: Path | str, **kw) -> dict:
    with editing():
        data = load()
        preset = data["songs"].setdefault(song_key(path), {})
        preset.update({k: v for k, v in kw.items() if k in SONG_KEYS and v is not None})
        save(data)
    return preset
