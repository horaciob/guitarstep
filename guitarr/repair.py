"""Exercises made from your mistakes: the changes and passages you keep missing in a song or chart, cut out of it.

A spot is a stretch of the song (`from`–`to`, in its seconds) around notes you missed, joined when they are next to
each other. It's practiced alone, looping, from a tempo you can manage up to the real one (the speed trainer)."""
from __future__ import annotations

from pathlib import Path

from . import history, library

SESSIONS = 8                     # how far back it looks
JOIN = 1.5                       # beats between two mistakes of the same passage
MAX_BEATS = 8                    # a passage longer than this isn't isolated any more
MISTAKES = ("wrong", "missed", "fixed")
MIN_SPEED, START = 0.5, 0.7      # the first time, at 70% of the speed you missed it at


def _sessions(ref: str) -> list[dict]:
    """The latest live sessions of a song (any track) or chart, oldest first."""
    kind, _, name = ref.partition(":")
    out = []
    for s in history.songs():
        path = s["path"] or ""
        if path == ref if kind == "chart" else not path.startswith("chart:") and Path(path).name == name:
            out += [x for x in history.load_sessions(s["id"]) if x.get("kind") == "live" and x.get("mode") in ("wait", "tempo")]
    return sorted(out, key=lambda x: x.get("date") or "")[-SESSIONS:]


def spots(ref: str, limit: int = 5) -> list[dict]:
    """What to work on, the most missed first: [{id, track, bar, from, to, label, times, speed, best_speed}].
    A bar you got right the last time you played it isn't there any more."""
    by_track: dict[str | None, list[dict]] = {}
    for s in _sessions(ref):
        by_track.setdefault((s.get("reference") or {}).get("track"), []).append(s)
    done, out = library.entry(ref).get("fixed", {}), []
    for track, ss in by_track.items():
        clean, seen = set(), {}
        for s in ss:
            for b in s.get("bars") or []:
                (clean.discard if b["errors"] else clean.add)(b["bar"])
            for it in s.get("issues") or []:
                if it["type"] not in MISTAKES or it.get("disputed"):
                    continue
                x = seen.setdefault(round(it["t"], 2), dict(t=it["t"], bar=it["bar"], beat=it["beat"], label=it["label"], times=0))
                x["times"] += 1
                x["speed"] = s.get("final_speed") or s.get("speed") or 1.0
                x["sec"] = it.get("beat_s") or 0.5
        group: list[dict] = []
        for x in sorted((x for x in seen.values() if x["bar"] not in clean), key=lambda x: x["t"]) + [None]:
            if x and group and x["t"] - group[-1]["t"] <= JOIN * x["sec"] and x["t"] - group[0]["t"] <= (MAX_BEATS - 2) * x["sec"]:
                group.append(x)
                continue
            if group:
                a, z = group[0], group[-1]
                sid = f"{track or ''}@{a['t']:.2f}"
                rec = done.get(sid, {}).get("best_speed")
                if (rec or 0) < 1:
                    out.append(dict(
                        id=sid, track=track, bar=a["bar"], to_bar=z["bar"], label=a["label"], count=len(group),
                        times=max(g["times"] for g in group), best_speed=rec,
                        speed=rec or max(MIN_SPEED, round(START * min(1.0, a["speed"]) * 20) / 20),
                        **{"from": round(a["t"], 3), "to": round(z["t"], 3)}))
            group = [x] if x else []
    out.sort(key=lambda s: (-s["times"], s["from"]))
    return out[:limit]
