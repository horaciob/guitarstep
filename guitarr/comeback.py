"""What you learned comes back before you forget it: songs you play well at full speed, and the bars you fixed or
memorized. They share the course's review calendar (progress.REVIEW_DAYS) and are done by just playing them."""
from __future__ import annotations

from datetime import date
from pathlib import Path
from urllib.parse import quote

from . import config, progress

PASS = 85                        # % right…
SPEED = 0.95                     # …at (nearly) full speed: you know it


def key(ref: str, track: str | None, a: int | None = None, z: int | None = None) -> str:
    return "|".join(["bars" if a else "song", ref, str(track or ""), *([f"{a}-{z}"] if a else [])])


def exists(ref: str) -> bool:
    kind, _, name = ref.partition(":")
    if kind == "chart":
        from . import catalog
        try:
            return bool(catalog.get_chart(name))
        except catalog.CatalogError:
            return False
    from . import private_songs
    name = Path(name).name
    return bool(name) and (config.SONGS_DIR / name).is_file() or private_songs.path(name) is not None


def route(ref: str, track: str | None = None, a: int | None = None, z: int | None = None, speed: float = 1.0, mode: str = "tempo") -> str:
    kind, _, name = ref.partition(":")
    q = [f"{kind}={quote(name, safe='')}"]
    if track:
        q.append(f"track={quote(str(track), safe='')}")
    if a:
        q.append(f"from={a}&to={z}")
    return "#/practice?" + "&".join([*q, f"mode={mode}", f"speed={round(speed * 100)}"])


def best_at_speed(report: dict) -> float | None:
    """The best score of a pass at full speed, or None when you didn't play it that fast."""
    if report.get("mode") != "tempo":
        return None
    passes = [p for p in report.get("passes") or [] if p.get("score") is not None]
    s = report.get("summary", {})
    if not passes and s.get("score") is not None and s.get("judged") == s.get("events"):
        passes = [dict(speed=report.get("final_speed") or report.get("speed"), score=s["score"])]
    return max((p["score"] for p in passes if (p.get("speed") or 0) >= SPEED), default=None)


def played(d: dict, ctx: dict, report: dict, today: date | None = None) -> str | None:
    """After a practice session: starts, moves or resets the reviews it settles. → the key of a song just learned."""
    ref, today = ctx.get("ref"), today or config.today()
    if not ref or ctx.get("level", 3) != 3:
        return None
    score, track, a, z = best_at_speed(report), ctx.get("track"), ctx.get("start_bar"), ctx.get("end_bar")
    ok = score is not None and score >= PASS
    t, new = today.isoformat(), None
    if not a and not z:
        k = key(ref, track)
        known = k in d["reviews"]
        if ok or known and score is not None and d["reviews"][k]["due"] <= t:
            progress._review(d, k, ok, today)
            d["reviews"][k]["what"] = dict(ref=ref, track=track, name=report.get("reference", {}).get("name") or ref.partition(":")[2])
            new = None if known else k
    for k, r in d["reviews"].items():               # the passages inside what you just played
        w = r.get("what") or {}
        if k.startswith("bars|") and w["ref"] == ref and (w.get("track") or None) == (track or None) and r["due"] <= t \
                and (a or 1) <= w["from"] and w["to"] <= (z or 10 ** 6) and score is not None:
            progress._review(d, k, ok, today)
    return new


def learned_bars(ref: str, track: str | None, a: int, z: int, name: str, today: date | None = None) -> None:
    """Bars you fixed (repair.py) or know by heart: they'll come back."""
    with progress._lock:
        d = progress._read()
        k = key(ref, track, a, z)
        progress._review(d, k, True, today)
        d["reviews"][k]["what"] = {"ref": ref, "track": track, "from": a, "to": z, "name": name}
        progress._write(d)


def view(today: date | None = None) -> list[dict]:
    """The songs and bars that will come back, the soonest first."""
    t = (today or config.today()).isoformat()
    out = []
    for k, r in progress.get()["reviews"].items():
        w = r.get("what")
        if w and not r.get("retired") and exists(w["ref"]):
            out.append(dict(w, key=k, due=r["due"], now=r["due"] <= t, step=r["step"] + 1, steps=len(progress.REVIEW_DAYS),
                            route=route(w["ref"], w.get("track"), w.get("from"), w.get("to"))))
    return sorted(out, key=lambda x: x["due"])


def drop(k: str) -> None:
    """You don't want it back."""
    with progress._lock:
        d = progress._read()
        if (d["reviews"].get(k) or {}).get("what"):
            d["reviews"].pop(k)
            progress._write(d)
