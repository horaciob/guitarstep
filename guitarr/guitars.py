"""Your guitars: an electric through the interface and a classical in front of the microphone need different settings.
The one in use has its settings where they always are (Settings: gate, sensitivity, hum, input, tuning); choosing
another keeps them with the first and brings back the second's. One document (`guitars`)."""
from __future__ import annotations

import uuid

from . import config, store
from .errors import CodedError

_lock = store.Lock("guitars")
MAX = 12
AUDIO = ("device", "channel", "samplerate", "gate_db", "sensitivity", "hum_hz")
CHORD_THR = 0.78                       # how alike a strum and the chord must sound (follow.Judge), until yours is measured
# where a new one starts from; "Check my signal" measures the real one. A microphone hears the room (higher gate);
# nylon strings and fingers start softer (more sensitivity).
KINDS = dict(electric=dict(gate_db=-50, sensitivity=1.0), acoustic=dict(gate_db=-45, sensitivity=1.0),
             classical=dict(gate_db=-48, sensitivity=1.3), bass=dict(gate_db=-50, sensitivity=1.0))


def _read() -> dict:
    d = store.read("guitars") or {}
    d.setdefault("list", [])
    d.setdefault("active", None)
    return d


def _find(d: dict, gid) -> dict:
    g = next((g for g in d["list"] if g["id"] == gid), None)
    if g is None:
        raise CodedError("no_guitar", "That guitar isn't there any more")
    return g


def view() -> dict:
    d = _read()
    return dict(active=d["active"], kinds=list(KINDS), guitars=[{k: g.get(k) for k in ("id", "name", "kind", "chord_thr")} for g in d["list"]])


def active_id() -> str:
    """The folder name for what belongs to the guitar in use."""
    return _read()["active"] or "main"


def chord_thr() -> float:
    d = _read()
    g = next((g for g in d["list"] if g["id"] == d["active"]), None)
    return (g or d).get("chord_thr") or CHORD_THR


def set_chord_thr(v: float | None) -> None:
    with _lock:
        d = _read()
        g = next((g for g in d["list"] if g["id"] == d["active"]), d)
        g["chord_thr"] = v
        store.write("guitars", d)


def fix_audio(fix) -> None:
    """Applies `fix(audio) -> changed` to the settings kept with each guitar."""
    with _lock:
        d = _read()
        if any([fix(g["settings"]["audio"]) for g in d["list"]]):
            store.write("guitars", d)


def _name(d: dict, name, but: str | None = None) -> str:
    name = " ".join(str(name or "").split())[:60]
    if not name:
        raise CodedError("empty_name", "Give it a name")
    if any(g["name"].casefold() == name.casefold() and g["id"] != but for g in d["list"]):
        raise CodedError("duplicate_name", "There's already one with that name")
    return name


def _now() -> dict:
    data = config.load()
    return dict(audio={k: data["audio"][k] for k in AUDIO if k in data["audio"]}, tuning=config.instrument()["tuning"])


def _use(d: dict, g: dict) -> None:
    """Brings back a guitar's settings (what it doesn't say stays as it is)."""
    with config.editing():
        data = config.load()
        for k in AUDIO:
            data["audio"].pop(k, None)
        data["audio"].update(g["settings"]["audio"])
        data["instrument"] = {**config.INSTRUMENT_DEFAULTS, **data.get("instrument", {}), "tuning": g["settings"]["tuning"]}
        config.save(data)
    d["active"] = g["id"]


def add(name, kind) -> dict:
    """The first one takes the settings you have now; the next ones start from their kind's, on the same input."""
    if str(kind) not in KINDS:
        raise CodedError("bad_kind", "Choose what kind of guitar it is")
    with _lock:
        d = _read()
        if len(d["list"]) >= MAX:
            raise CodedError("too_many_guitars", f"You can keep up to {MAX} guitars")
        name, now = _name(d, name), _now()
        first = not d["list"]
        g = dict(id=uuid.uuid4().hex[:8], name=name, kind=kind, settings=now)
        if first:
            g["chord_thr"] = d.pop("chord_thr", None)
            _adopt(g["id"])
        else:
            _find(d, d["active"])["settings"] = now
            tuning = "bass_4" if kind == "bass" else "standard"
            g["settings"] = dict(audio={**now["audio"], **KINDS[kind]}, tuning=tuning)
        d["list"].append(g)
        _use(d, g)
        store.write("guitars", d)
    return view()


def _adopt(gid: str) -> None:
    """The strums recorded before you named your first guitar are its own."""
    old = config.HOME / "strums" / "main"
    if old.is_dir():
        old.rename(old.with_name(gid))


def choose(gid: str) -> dict:
    with _lock:
        d = _read()
        g = _find(d, gid)
        if d["active"] != gid:
            _find(d, d["active"])["settings"] = _now()
            _use(d, g)
            store.write("guitars", d)
    return view()


def rename(gid: str, name) -> dict:
    with _lock:
        d = _read()
        g = _find(d, gid)
        g["name"] = _name(d, name, gid)
        store.write("guitars", d)
    return view()


def remove(gid: str) -> dict:
    """Removing the one in use leaves its settings and goes to the next one's."""
    with _lock:
        d = _read()
        g = _find(d, gid)
        d["list"].remove(g)
        if d["active"] == gid:
            d["active"] = None
            if d["list"]:
                _use(d, d["list"][0])
        store.write("guitars", d)
    from . import ear
    ear.forget(gid)
    return view()
