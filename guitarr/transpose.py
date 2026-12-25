"""Chord charts in another key, and the capo that leaves the easiest chords. It works on the chart's text, so your
sections, lyrics and comments stay as they are."""
from __future__ import annotations

import re

from . import catalog, theory

MAX_CAPO = 7
SAME = ("%", "-", "NC", "N.C.")
BARRE, HARD = 5.0, 20.0                    # what a barre chord and one without a known shape cost (an open chord: 1–2)


def chord(name: str, semitones: int) -> str:
    """A chord symbol moved, with the name the dictionary uses when there are two (C#m, not Dbm)."""
    if semitones % 12 == 0:
        return name
    m = re.fullmatch(r"([A-G][#b]?)([^/]*)(?:/([A-G][#b]?))?", name)
    if not m:
        raise catalog.CatalogError(f"Unknown chords: {name}", "chart_unknown", chords=name)
    move = lambda note: catalog._simple(theory.transpose(note, theory.BY_SEMITONES[semitones % 12]))
    new = move(m.group(1)) + m.group(2) + (f"/{move(m.group(3))}" if m.group(3) else "")
    known = catalog.find_chord(new)
    return known["id"] if known else new


def text(src: str, semitones: int = 0, capo: int | None = None) -> str:
    """The chart's text with its chords moved, and its `capo:` line changed when given."""
    out, had = [], False
    for raw in src.splitlines():
        s = raw.strip()
        head = re.match(r"^([a-z]+)\s*:", s, re.I)
        if head and head.group(1).lower() in catalog.HEADER_KEYS and "|" not in s:
            if head.group(1).lower() == "capo" and capo is not None:
                if capo and not had:
                    out.append(f"capo: {capo}")
                had = True
                continue
        elif s and not s.startswith(("#", ">")) and not re.fullmatch(r"\[.+\]", s):
            m = re.search(r"\s#(?:\s|$)", raw)                    # a comment at the end
            body, rest = (raw[:m.start()], raw[m.start():]) if m else (raw, "")
            raw = re.sub(r"[^\s|]+", lambda t: t.group() if t.group() in SAME else chord(t.group(), semitones), body) + rest
        out.append(raw)
    if capo and not had:                                   # it had none: before the first line that isn't a header
        k = next((i for i, line in enumerate(out) if not re.match(r"^\s*(?:[a-z]+\s*:|#|$)", line, re.I)), len(out))
        while k and not out[k - 1].strip():
            k -= 1
        out.insert(k, f"capo: {capo}")
    return "\n".join(out) + ("\n" if src.endswith("\n") else "")


def cost(name: str) -> float:
    c = catalog.find_chord(name)
    if c is None:
        return HARD
    level = c.get("level") or 9
    return BARRE if c.get("barre") else 1.0 if level <= 2 else 1.5 if level <= 5 else 2.0


def capos(src: str) -> list[dict]:
    """The same song (it sounds in the same key) with the capo on each fret, the easiest chords first:
    [{capo, chords, barres, current, text}]. Only the ones easier than what you have, and what you have."""
    c = catalog.parse_chart(src)
    names = list(dict.fromkeys(b["chord"] for b in c["bars"] if b["chord"]))
    rows = []
    for k in range(MAX_CAPO + 1):
        moved = [chord(n, c["capo"] - k) for n in names]
        rows.append(dict(capo=k, chords=moved, barres=sum(bool((catalog.find_chord(n) or {}).get("barre")) for n in moved),
                         current=k == c["capo"], cost=round(sum(cost(n) for n in moved) / max(1, len(moved)) + 0.05 * k, 3)))
    now = next((r["cost"] for r in rows if r["current"]), HARD)
    rows = sorted((r for r in rows if r["cost"] < now), key=lambda r: r["cost"])[:3] + [r for r in rows if r["current"]]
    return [dict(r, text=text(src, c["capo"] - r["capo"], r["capo"])) for r in rows]
