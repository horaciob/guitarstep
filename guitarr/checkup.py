"""The monthly checkup: the same short test every month, so what changes is you. Each part is one of the app's own
exercises with everything fixed; a month keeps the best of your tries."""
from __future__ import annotations

from datetime import date

from . import config

# part → (what is asked of the listener, the unit of its result, True when less is better)
PARTS = {
    "rhythm": (dict(rhythm=dict(bpm=80, bars=8, chord="Em")), "ms", True),
    "changes": (dict(drill=dict(chords=["G", "C"], seconds=60)), "changes", False),
    "fingers": (dict(warmup=dict(drill="pentatonic", key="A", position=0, bpm=80)), "pct", False),
    "neck": (dict(neck=dict(strings=[6, 5], accidentals=False, seconds=60)), "notes", False),
    "ear": (dict(dictation=dict(level=3)), "pct", False),
}
SAME = dict(ms=3, changes=2, pct=5, notes=2)           # a smaller difference than this is the same result


def month(today: date | None = None) -> str:
    return (today or config.today()).isoformat()[:7]


def result(part: str, summary: dict, out: dict) -> float | None:
    """The number of a part, from its report and what on_session said of it; None when it doesn't count."""
    if part == "rhythm":
        st = out.get("rhythm") or {}
        return st.get("std") if 2 * st.get("n", 0) >= (summary.get("events") or 1) and summary.get("judged") == summary.get("events") else None
    if part == "changes":
        return out.get("changes") if summary.get("judged") else None
    if part == "neck":
        return out.get("found") if summary.get("judged") else None
    if part in ("fingers", "ear") and summary.get("judged") != summary.get("events"):
        return None
    return round(summary["score"]) if summary.get("score") is not None else None


def record(d: dict, part: str, value: float | None, today: date | None = None) -> dict | None:
    if value is None:
        return None
    m, less = d["checkups"].setdefault(month(today), {}), PARTS[part][2]
    best = m.get(part)
    m[part] = value if best is None else (min if less else max)(best, value)
    return dict(part=part, value=value, best=m[part])


def view(d: dict, today: date | None = None) -> dict:
    m = month(today)
    months = sorted(d["checkups"])
    now, past = d["checkups"].get(m, {}), [k for k in months if k < m]
    rows = []
    for part, (_, unit, less) in PARTS.items():
        prev = next((d["checkups"][k][part] for k in reversed(past) if part in d["checkups"][k]), None)
        v, change = now.get(part), None
        if v is not None and prev is not None:
            diff = (prev - v) if less else (v - prev)
            change = "same" if abs(diff) < SAME[unit] else "better" if diff > 0 else "worse"
        rows.append(dict(part=part, unit=unit, less=less, now=v, before=prev, change=change))
    return dict(month=m, parts=rows, done=sum(r["now"] is not None for r in rows), due=bool(past) and any(r["now"] is None for r in rows),
                months=[dict(month=k, **{p: d["checkups"][k].get(p) for p in PARTS}) for k in months[-12:]])
