"""A song ready by a date. Every bar climbs three steps: clean at 60%, at 80% and at full speed. What's left is shared
out among the days you have, keeping the last ones to play it whole, and it's worked out again from what you really
played each time you look: a day off makes the next ones longer, a good one makes them shorter."""
from __future__ import annotations

import math
from datetime import date, timedelta

from . import comeback, config, history, progress
from .errors import CodedError
from .library import PASS_SCORE

STEPS = (0.6, 0.8, 1.0)
CLEAN = (0.57, 0.77, 0.95)       # a bar clean at this speed has climbed the step
WHOLE = 0.2                      # the share of the time kept to play it whole
MAX_GOALS, MAX_DAYS = 3, 366
REPEATS = 8                      # times a bar is played, more or less, to climb a step
MIN_DAYS_PACE = 3                # days before saying when you'd get there at your pace


class GoalError(CodedError):
    pass


def add(ref: str, track: str | None, ref_track: str | None, name: str, by, bars: list[int], bar_s: float, today: date | None = None) -> None:
    today = today or config.today()
    try:
        day = date.fromisoformat(str(by))
    except ValueError:
        raise GoalError("goal_date", "Pick a date") from None
    if not today < day <= today + timedelta(days=MAX_DAYS):
        raise GoalError("goal_date", "Pick a date from tomorrow up to a year from now")
    if not bars:
        raise GoalError("goal_empty", "There's nothing to play there")
    with progress._lock:
        d = progress._read()
        same = lambda g: g["ref"] == ref and g.get("track") == track
        old = next((g for g in d["goals"] if same(g)), None)
        rest = [g for g in d["goals"] if not same(g)]
        if sum(comeback.exists(g["ref"]) for g in rest) >= MAX_GOALS:      # a deleted song's goal isn't shown: it doesn't count
            raise GoalError("goal_max", f"Up to {MAX_GOALS} goals at once: remove one first")
        d["goals"] = [*rest, dict(ref=ref, track=track, ref_track=ref_track, name=name, by=day.isoformat(),
                                  set=old["set"] if old else today.isoformat(), bars=bars, bar_s=round(bar_s, 3))]
        progress._write(d)


def remove(ref: str, track: str | None) -> None:
    with progress._lock:
        d = progress._read()
        d["goals"] = [g for g in d["goals"] if not (g["ref"] == ref and g.get("track") == track)]
        progress._write(d)


def _sessions(g: dict) -> list[dict]:
    sid = history.song_id(g["ref"] if g["ref"].startswith("chart:") else g["ref"].partition(":")[2], g.get("ref_track"))
    return [s for s in history.load_sessions(sid) if s.get("kind") == "live" and s.get("mode") in ("wait", "tempo")
            and not (s.get("reference") or {}).get("level")]


def climbed(bars: list[int], sessions: list[dict]) -> dict[int, int]:
    """bar → how many of the three steps it has climbed."""
    out = dict.fromkeys(bars, 0)
    for s in sessions:
        passes = [p for p in s.get("passes") or [] if p.get("speed") and p.get("score") is not None]
        if s.get("mode") == "wait":                   # without the metronome: the first step
            top = clean = CLEAN[0]
        else:
            speed = s.get("final_speed") or s.get("speed") or 0
            top = max((p["speed"] for p in passes), default=speed)
            clean = max((p["speed"] for p in passes if p["score"] >= PASS_SCORE), default=0)
        for b in s.get("bars") or []:
            if b["bar"] in out and b.get("notes"):
                v = clean if b["errors"] or b.get("timing") else top
                out[b["bar"]] = max(out[b["bar"]], sum(v >= c - 1e-6 for c in CLEAN))
    return out


def plan(g: dict, sessions: list[dict], today: date) -> dict:
    """Where you are, whether you'll make it and what to play today."""
    t, by, start = today.isoformat(), date.fromisoformat(g["by"]), date.fromisoformat(g["set"])
    bars, total = g["bars"], len(g["bars"]) * len(STEPS)
    now = climbed(bars, sessions)
    count = lambda x: sum(x.values())
    before = count(climbed(bars, [s for s in sessions if (s.get("date") or "")[:10] < t]))
    first = count(climbed(bars, [s for s in sessions if (s.get("date") or "")[:10] < g["set"]]))
    done, days = count(now), (by - today).days
    last = max(1, math.ceil(WHOLE * (by - start).days))        # the last days, to play it whole
    keep = min(last, max(0, days - 1))
    need = math.ceil(max(0, total - before) / max(1, days - keep)) if days > 0 else total - before
    gained, elapsed = done - before, (today - start).days
    ready_on = None
    if done < total and elapsed >= MIN_DAYS_PACE and done > first:
        ready_on = (today + timedelta(days=min(3650, math.ceil((total - done) * (elapsed + 1) / (done - first))))).isoformat()
    left = [b for b in bars if now[b] < len(STEPS)]
    out = dict(ref=g["ref"], track=g.get("track"), name=g["name"], by=g["by"], days=days, total=total, done=done, pct=int(100 * done / total),
               bars=len(bars), steps=[sum(v > i for v in now.values()) for i in range(len(STEPS))], need=need, gained=gained, ready_on=ready_on,
               state="ready" if not left else "over" if days < 0 else "behind" if ready_on and ready_on > g["by"] else "on_track")
    whole = not left or days <= last and before >= 0.8 * total
    if whole:
        played = [s for s in sessions if (s.get("date") or "").startswith(t) and not s.get("section") and s["summary"].get("judged") == s["summary"].get("events")]
        out["today"] = dict(whole=True, speed=100, done=bool(played), minutes=max(3, round(3 * len(bars) * g["bar_s"] / 60)),
                            route=comeback.route(g["ref"], g.get("track")))
        return out
    # the first bars still to climb, together, at the step the furthest behind of them needs
    width = min(8, max(2, math.ceil(need / 2)))
    piece = [b for b in left if b < left[0] + width]
    low = min(now[b] for b in piece)
    speed = STEPS[low]
    out["today"] = {"whole": False, "from": piece[0], "to": piece[-1], "speed": round(100 * speed), "done": gained >= need > 0,
                    "minutes": min(45, max(3, math.ceil(need * REPEATS * g["bar_s"] / 0.8 / 60))),
                    "route": comeback.route(g["ref"], g.get("track"), piece[0], piece[-1], speed)}
    return out


def view(today: date | None = None) -> list[dict]:
    today = today or config.today()
    return sorted((plan(g, _sessions(g), today) for g in progress.get()["goals"] if comeback.exists(g["ref"])), key=lambda g: g["by"])
