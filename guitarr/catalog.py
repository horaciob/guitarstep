"""Learning content: chord dictionary, chord charts and the course.

- guitarr/data/chords.json   : fingerings (6th→1st string, -1 = not played)
- guitarr/data/charts/*.txt  : built-in exercises, in the text format below
- ~/.guitarr/charts/*.txt    : your own charts
- guitarr/data/course.json   : levels → lessons → exercises you pass by playing

Lick tabs (course exercises of kind "lick") are space-separated tokens, "string:fret"
followed by what the fretting hand does next, as in written tab:

    3:5h7   hammer-on to fret 7      3:7p5   pull-off to fret 5
    3:5/7   slide up to fret 7       3:7\\5   slide down to fret 5
    3:7b9   bend up to fret 9's pitch (the picked fret 7 isn't a note of its own)
    3:7b9r7 bend and release         2:5~    vibrato (doesn't change the notes)

Chart format (plain text):

    title: Pop in G
    bpm: 90
    time: 4/4            # optional (4/4)
    capo: 2              # optional
    strum: D.DU.UDU      # optional: D down, U up, . rest, _ hold (tie), ^ next chord early (anticipation)
    swing: light         # optional: light, medium, hard or a ratio 0.5–0.75 (offbeat eighths come later)
    voicing: shell       # optional: shell, drop2, drop3 or triad voices every chord (any chord symbol)
    level: 2             # optional (built-in charts take it from the lesson that uses them)
    note: a tip          # optional

    [Verse]
    G | D | Em | C       # one bar per cell; "C G" = two chords in one bar
    G | % | Em | -       # % repeats the previous chord, - is a silent bar
"""
from __future__ import annotations

import contextlib
import json
import re
from functools import lru_cache
from pathlib import Path

from . import config, db, store

DATA_DIR = Path(__file__).parent / "data"
OPEN_STRINGS = [40, 45, 50, 55, 59, 64]  # 6th ... 1st
HEADER_KEYS = {"title", "artist", "level", "bpm", "time", "capo", "strum", "note", "voicing", "swing", "tuning", "tone"}


class CatalogError(Exception):
    """Message ready to show; the page has its own text for each code, with `params` in it."""

    def __init__(self, message: str, code: str = "catalog", **params):
        super().__init__(message)
        self.code, self.params = code, params

    def detail(self) -> dict:
        return dict(code=self.code, message=str(self), params=self.params)


# ---------------------------------------------------------------- glossary
@lru_cache(maxsize=None)
def glossary() -> dict:
    """{"terms": {id: {term, aliases, text}}}: the words the lessons link to (English; Spanish in es.json)."""
    return json.loads((DATA_DIR / "glossary.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def translated_content(lang: str) -> dict:
    """The learning content of a locale file (its "content" part), for checks made on the server."""
    path = Path(__file__).parent / "gui/static/locales" / f"{lang}.json"
    return json.loads(path.read_text(encoding="utf-8")).get("content", {})


# ---------------------------------------------------------------- chords
@lru_cache(maxsize=None)
def _chords_data() -> dict:
    return json.loads((DATA_DIR / "chords.json").read_text(encoding="utf-8"))


def chord_groups() -> list[dict]:
    return _chords_data()["groups"]


@lru_cache(maxsize=None)
def chords() -> list[dict]:
    """The chord library. A chord is in its quality group (major, minor, sevenths...) and also in "barre" when it is
    played with a barre, so F shows up with the major chords and with the barre chords. `level` and `lesson` say where
    the course teaches it (None if no lesson does)."""
    taught = taught_at()["chords"]
    out = []
    for c in _chords_data()["chords"]:
        level, lesson, title = taught.get(c["id"], (None, None, None))
        out.append({**c, "groups": [c["group"]] + (["barre"] if c.get("barre") else []), "level": level, "lesson": lesson,
                    "lesson_title": title})
    return out


@lru_cache(maxsize=None)
def taught_at() -> dict:
    """Where the course first teaches each chord (a lesson's "chords") and first uses each built-in chart: the course
    is the one source of truth for levels, so reordering levels never leaves a chord or a chart behind."""
    chords_at, charts_at = {}, {}
    for lvl in all_levels():
        for ls in lvl["lessons"]:
            for c in ls.get("chords") or []:
                chords_at.setdefault(c, (lvl["number"], ls["id"], ls["title"]))
            for ex in ls["exercises"]:
                if ex["kind"] == "chart":
                    charts_at.setdefault(ex["chart"], lvl["number"])
    return dict(chords=chords_at, charts=charts_at)


def get_chord(cid: str) -> dict | None:
    return next((c for c in chords() if c["id"] == cid), None)


# shapes that move along the neck, from the root on the 6th or 5th string (frets from the root's, 6th string first)
_X = None                # not played: -1 once it has its fret
MOVABLE = {
    "maj": ([0, 2, 2, 1, 0, 0], [_X, 0, 2, 2, 2, 0]), "min": ([0, 2, 2, 0, 0, 0], [_X, 0, 2, 2, 1, 0]),
    "7": ([0, 2, 0, 1, 0, 0], [_X, 0, 2, 0, 2, 0]), "m7": ([0, 2, 0, 0, 0, 0], [_X, 0, 2, 0, 1, 0]),
    "maj7": ([0, _X, 1, 1, 0, _X], [_X, 0, 2, 1, 2, 0]), "sus4": ([0, 2, 2, 2, 0, 0], [_X, 0, 2, 2, 3, 0]),
    "sus2": (None, [_X, 0, 2, 2, 0, 0]), "5": ([0, 2, 2, _X, _X, _X], [_X, 0, 2, 2, _X, _X]),
    "dim": (None, [_X, 0, 1, 2, 1, _X]), "m7b5": (None, [_X, 0, 1, 0, 1, _X]), "9": (None, [_X, 0, -1, 0, 0, 0]),
}


@lru_cache(maxsize=2000)
def find_chord(name: str) -> dict | None:
    """A chord to play: the dictionary's (also by its other name, A# for Bb), or a shape moved to its fret."""
    from . import theory as th

    known = get_chord(name)
    if known:
        return known
    split = lambda s: re.fullmatch(r"([A-G][#b]?)([^/]*)", s)
    m = split(name)
    if not m:
        return None
    same, root = lambda q: th.ALIASES.get(q, q), th.pc(m.group(1))
    quality = same(m.group(2))
    for d in chords():
        p = split(d["id"])
        if same(p.group(2)) == quality and th.pc(p.group(1)) == root:
            return d
    best = None
    for shape, (string, opened) in zip(MOVABLE.get(quality, ()), ((6, 4), (5, 9))):
        if shape is None:
            continue
        fret = (root - opened) % 12
        if fret + min(f for f in shape if f is not None) < 0:
            fret += 12
        if best is None or fret < best[0]:
            best = (fret, string, shape)
    if best is None:
        return None
    fret, string, shape = best
    barre = dict(fret=fret, from_string=string, to_string=1) if fret and quality not in ("5", "dim", "m7b5", "9", "maj7") else None
    return dict(id=name, frets=[-1 if f is None else f + fret for f in shape], barre=barre, level=None, moved=True)


def chord_pitches(chord: dict, capo: int = 0) -> list[int]:
    return [OPEN_STRINGS[i] + capo + f for i, f in enumerate(chord["frets"]) if f is not None and f >= 0]


# ---------------------------------------------------------------- charts
saving = store.Lock("charts")          # around choosing a free id and saving with it


def user_dir() -> Path:
    return config.HOME / "charts"


def slug(text: str) -> str:
    s = re.sub(r"[^\w\-]+", "-", text.lower(), flags=re.UNICODE).strip("-")
    return s[:60] or "chart"


def parse_chart(text: str, cid: str = "chart") -> dict:
    """Text → chart (dict). Errors mention the line number."""
    meta: dict = {}
    bars: list[dict] = []
    section = None
    prev = None
    unknown: list[str] = []
    cells: list[int] = []          # first bar of each cell of the last chord line (lyrics attach there)
    for ln, raw in enumerate(text.splitlines(), start=1):
        if raw.lstrip().startswith(">"):                  # lyrics for the chord line above, one cell per bar
            words = [w.strip() for w in raw.lstrip()[1:].split("|")]
            if not cells:
                raise CatalogError(f"Line {ln}: lyrics ('>') need a line of chords above them", "chart_lyrics_first", line=ln)
            if len(words) > len(cells):
                raise CatalogError(f"Line {ln}: {len(words)} lyric cells for {len(cells)} bars", "chart_lyrics_many", line=ln, words=len(words), bars=len(cells))
            for k, first in enumerate(cells):
                bars[first]["lyric"] = words[k] if k < len(words) else ""
            cells = []
            continue
        # "#" starts a comment at the beginning of a line or after a space; inside a chord (C#m7) it's a sharp
        line = "" if raw.lstrip().startswith("#") else re.split(r"\s#(?:\s|$)", raw, maxsplit=1)[0].strip()
        if not line:
            continue
        m = re.match(r"^([a-z]+)\s*:\s*(.*)$", line, re.I)
        if m and m.group(1).lower() in HEADER_KEYS and "|" not in line:
            meta[m.group(1).lower()] = m.group(2).strip()
            continue
        m = re.match(r"^\[(.+)\]$", line)
        if m:
            section = m.group(1).strip()
            continue
        bpb = _beats_per_bar(meta.get("time", "4/4"), ln)
        cells = []
        for cell in [c.strip() for c in line.split("|")]:
            if not cell:
                continue
            cells.append(len(bars))
            names = cell.split()
            per = bpb / len(names)
            for name in names:
                if name == "%":
                    if prev is None:
                        raise CatalogError(f"Line {ln}: '%' with no chord before it", "chart_repeat_first", line=ln)
                    name = prev
                if name in ("-", "NC", "N.C."):
                    bars.append(dict(chord=None, beats=per, frets=[], section=section))
                else:
                    ch = find_chord(name)
                    if ch is None and name not in unknown:
                        unknown.append(name)
                    bars.append(dict(chord=name, beats=per, frets=ch["frets"] if ch else [], section=section))
                    prev = name
                section = None
    if not bars:
        raise CatalogError("The chart has no bars (lines with chords separated by |).", "chart_empty")
    try:
        bpm = float(meta.get("bpm", 90))
        capo = int(meta.get("capo", 0) or 0)
        level = int(meta.get("level", 0) or 0)
    except ValueError as e:
        raise CatalogError(f"Invalid header: {e}", "chart_header") from e
    if not 20 <= bpm <= 300:
        raise CatalogError("bpm must be between 20 and 300", "chart_bpm")
    if not 0 <= capo <= 12:
        raise CatalogError("capo must be between 0 and 12", "chart_capo")
    voicing = meta.get("voicing", "").lower()
    if voicing:
        unknown = _voice_chart(bars, voicing)
    return dict(id=cid, title=meta.get("title") or cid, artist=meta.get("artist"), bpm=bpm,
                beats_per_bar=_beats_per_bar(meta.get("time", "4/4"), 0), capo=capo, level=level,
                strum=meta.get("strum", ""), note=meta.get("note", ""), bars=bars, missing=unknown,
                swing=_swing(meta.get("swing", "")), voicing=voicing or None, tuning=_tuning(meta.get("tuning", "")),
                tone=meta.get("tone") or None)


SWING = {"": 0.0, "straight": 0.0, "off": 0.0, "light": 0.6, "medium": 0.64, "hard": 0.67}


def _tuning(v: str) -> str:
    """`tuning: drop_d` (any tuning the app knows); empty = standard."""
    from .core import TUNINGS

    v = (v or "standard").strip().lower().replace(" ", "_").replace("-", "_")
    if v not in TUNINGS:
        raise CatalogError(f"tuning: one of {', '.join(TUNINGS)} (not '{v}')", "chart_tuning", value=v, options=", ".join(TUNINGS))
    return v


def _swing(v: str) -> float:
    """Where the offbeat eighth falls inside the beat: 0 = straight (0.5), light 0.6, hard 0.67 (triplet feel)."""
    v = v.strip().lower()
    if v in SWING:
        return SWING[v]
    try:
        r = float(v)
    except ValueError as e:
        raise CatalogError(f"swing: write light, medium, hard or a number between 0.5 and 0.75 (not '{v}')", "chart_swing") from e
    if not 0.5 <= r <= 0.75:
        raise CatalogError("swing must be between 0.5 and 0.75", "chart_swing")
    return 0.0 if r == 0.5 else r


def _voice_chart(bars: list[dict], voicing: str) -> list[str]:
    """`voicing: shell|drop2|drop3|triad` voices every chord with the theory engine, each one close to the last
    (so jazz charts don't depend on the chord dictionary). Returns the chords it couldn't voice."""
    from . import theory as th

    names = [b["chord"] for b in bars if b["chord"]]
    seq = [n for i, n in enumerate(names) if i == 0 or n != names[i - 1]]
    bad = []
    for n in dict.fromkeys(seq):
        try:
            th.voicings(n, voicing)
        except (th.TheoryError, KeyError):
            bad.append(n)
    if bad:
        return bad
    shapes = th.voice_lead(seq, voicing, "smooth", start=3)
    it = iter(shapes)
    cur, last = None, None
    for b in bars:
        if not b["chord"]:
            continue
        if b["chord"] != last:
            cur = next(it)["frets"]
            last = b["chord"]
        b["frets"] = cur
    return []


def _beats_per_bar(sig: str, ln: int) -> int:
    m = re.match(r"^\s*(\d+)\s*/\s*(\d+)\s*$", sig or "4/4")
    if not m or not 1 <= int(m.group(1)) <= 12:
        raise CatalogError(f"Line {ln}: invalid time signature '{sig}' (e.g. 4/4, 3/4, 6/8)", "chart_time", value=sig)
    return int(m.group(1))


def _user_charts() -> dict[str, str]:
    """Your charts: {id: text}. Files in user_dir(), or rows of `user_charts` as a web service (where
    the files kept before the database are moved in on first use)."""
    if not store.in_db():
        return dict(_chart_files())
    with db.pool().connection() as conn:
        if user_dir().is_dir():
            store.lock_moving_in(conn, "charts")
        if user_dir().is_dir():                # still there once it's ours to move
            for cid, text in _chart_files():
                _put_chart(conn, cid, text)
            user_dir().rename(user_dir().with_name(user_dir().name + ".imported"))
        rows = conn.execute("SELECT id, text FROM user_charts WHERE user_id = %s ORDER BY id", (config.user_id(),)).fetchall()
    return {r["id"]: r["text"] for r in rows}


def _chart_files():
    """(id, text) of the charts in user_dir(), where you can leave files of your own: one that isn't UTF-8 is read
    with marks where it can't be, and the hidden ones a Mac leaves ("._name.txt") aren't charts."""
    for p in sorted(user_dir().glob("*.txt")) if user_dir().is_dir() else ():
        if p.is_file() and not p.name.startswith("."):
            with contextlib.suppress(FileNotFoundError):              # deleted meanwhile
                yield p.stem, p.read_text(encoding="utf-8", errors="replace")


def _put_chart(conn, cid: str, text: str) -> None:
    conn.execute("INSERT INTO user_charts (user_id, id, text) VALUES (%s, %s, %s) "
                 "ON CONFLICT (user_id, id) DO UPDATE SET text = EXCLUDED.text, updated_at = now()",
                 (config.user_id(), cid, text))


def _chart_texts() -> dict[str, tuple[str, bool]]:
    """{id: (text, yours)}: the built-in charts, then yours."""
    out = {p.stem: (p.read_text(encoding="utf-8"), False) for p in sorted((DATA_DIR / "charts").glob("*.txt"))}
    out.update({cid: (text, True) for cid, text in _user_charts().items()})
    return out


def charts() -> list[dict]:
    rows = []
    for cid, (text, mine) in _chart_texts().items():
        try:
            c = parse_chart(text, cid)
        except CatalogError as e:
            rows.append(dict(id=cid, title=cid, mine=mine, error=str(e), detail=e.detail()))
            continue
        chords_used = list(dict.fromkeys(b["chord"] for b in c["bars"] if b["chord"]))
        level = c["level"] if mine else taught_at()["charts"].get(cid, c["level"])     # built-in: the course decides
        rows.append(dict(id=cid, title=c["title"], artist=c["artist"], level=level, bpm=c["bpm"],
                         capo=c["capo"], beats_per_bar=c["beats_per_bar"], strum=c["strum"], note=c["note"],
                         chords=chords_used, bars=len(c["bars"]), missing=c["missing"], mine=mine, tuning=c["tuning"]))
    rows.sort(key=lambda r: (r.get("mine", False), r.get("level") or 0, r["id"]))
    return rows


def chart_text(cid: str) -> tuple[str, bool]:
    cid = str(cid)
    mine = _user_charts().get(cid)
    if mine is not None:
        return mine, True
    p = DATA_DIR / "charts" / f"{cid}.txt"
    if "/" in cid or "\\" in cid or not p.is_file():
        raise CatalogError(f"Chart '{cid}' not found (see: guitarr charts)", "chart_missing")
    return p.read_text(encoding="utf-8"), False


def get_chart(cid: str) -> dict:
    text, _ = chart_text(cid)
    return parse_chart(text, cid)


def save_chart(text: str, cid: str | None = None, like: str | None = None) -> dict:
    """Saves one of your charts: with its id, over the one there is; without, as a new one with an id from `like` or its title."""
    c = parse_chart(text, cid or "new")
    if c["missing"]:
        raise CatalogError(f"Unknown chords: {', '.join(c['missing'])} (see the chord dictionary)", "chart_unknown", chords=", ".join(c["missing"]))
    new, cid = cid is None, cid or slug(like or c["title"])
    if (DATA_DIR / "charts" / f"{cid}.txt").exists():             # a built-in one
        cid = f"{cid}-mine"
    with saving:
        if new:                                                   # never over another one with the same title
            cid = free_id(cid)
        restore_chart(cid, text.strip() + "\n")
    return dict(id=cid, title=c["title"])


def free_id(cid: str) -> str:
    """`cid`, or "cid-2", "cid-3"… when you have one with that id."""
    taken, base, k = _user_charts(), cid, 2
    while cid in taken:
        cid, k = f"{base}-{k}", k + 1
    return cid


def user_charts() -> dict[str, str]:
    """Your charts as {id: text} (for a backup)."""
    return _user_charts()


def restore_chart(cid: str, text: str) -> None:
    if store.in_db():
        _user_charts()            # moves files kept before the database in first
        with db.pool().connection() as conn:
            _put_chart(conn, cid, text)
    else:
        config.write_text_atomic(user_dir() / f"{cid}.txt", text)


def delete_chart(cid: str) -> None:
    with saving:
        if cid not in _user_charts():
            raise CatalogError("Only your own charts can be deleted.", "chart_not_yours")
        if store.in_db():
            with db.pool().connection() as conn:
                conn.execute("DELETE FROM user_charts WHERE user_id = %s AND id = %s", (config.user_id(), cid))
        else:
            (user_dir() / f"{cid}.txt").unlink()


def chart_from_chord(cid: str, times: int = 1) -> dict:
    ch = get_chord(cid)
    if ch is None:
        raise CatalogError(f"Unknown chord '{cid}'", "chart_unknown", chords=str(cid))
    return dict(id=f"chord-{cid}", title=ch["id"], bpm=60, beats_per_bar=1, capo=0,
                bars=[dict(chord=cid, beats=1, frets=ch["frets"]) for _ in range(times)])


def chart_alternating(names: list[str], times: int) -> dict:
    bars = []
    for _ in range(times):
        for n in names:
            ch = get_chord(n)
            if ch is None:
                raise CatalogError(f"Unknown chord '{n}'", "chart_unknown", chords=str(n))
            bars.append(dict(chord=n, beats=1, frets=ch["frets"]))
    return dict(id="change-" + "-".join(names), title=" ↔ ".join(names), bpm=60, beats_per_bar=1, capo=0, bars=bars)


# ---------------------------------------------------------------- licks and bends
_TOKEN = re.compile(r"^([1-6]):(\d+)((?:[hpbr/\\]\d+|~)*)$")
_OP = re.compile(r"([hpbr/\\])(\d+)|~")
TECH = {"h": "hammer", "p": "pull", "/": "slide", "\\": "slide", "b": "bend", "r": "release"}


def _pitch(string: int, fret: int) -> int:
    return OPEN_STRINGS[6 - string] + fret


def _shift_token(string: int, frets: list[int], shift: int) -> list[int]:
    """Moves a token's frets by `shift` semitones, an octave up or down if it falls off the neck."""
    out = [f + shift for f in frets]
    if min(out) < 0:
        out = [f + 12 for f in out]
    elif max(out) > 20:
        out = [f - 12 for f in out]
    return out


_PART = re.compile(r"^([1-6]):(\d+)(~?)$")


def _together(tok: str, shift: int) -> list[dict]:
    """'6:3+1:3': notes picked at the same time (a pinch, a double stop). The first one is the
    step; the others carry together=True. Plain notes only (a ~ is fine)."""
    parts = [_PART.match(x) for x in tok.split("+")]
    if not all(parts):
        raise CatalogError(f"Lick: can't read '{tok}' (notes together are plain, e.g. 6:3+1:3 or 3:7+2:8~)")
    strings = [int(m.group(1)) for m in parts]
    if len(set(strings)) != len(strings):
        raise CatalogError(f"Lick: '{tok}' plays one string twice")
    frets = _shift_token(0, [int(m.group(2)) for m in parts], shift)
    return [dict(string=st, fret=f, pitch=_pitch(st, f), tech="pick", glide_from=None, vibrato=bool(m.group(3)),
                 **(dict(together=True) if k else {}))
            for k, (st, f, m) in enumerate(zip(strings, frets, parts))]


def parse_lick(tab: str, shift: int = 0) -> list[dict]:
    """Lick tab → steps (string, fret, pitch, tech, glide_from, vibrato). Errors name the token.
    Notes joined with + sound together: the extra ones carry together=True."""
    steps: list[dict] = []
    for tok in tab.split():
        if "+" in tok:
            steps += _together(tok, shift)
            continue
        m = _TOKEN.match(tok)
        if not m:
            raise CatalogError(f"Lick: can't read '{tok}' (e.g. 3:5, 3:5h7, 3:7b9r7, 2:5~, 6:3+1:3)")
        string = int(m.group(1))
        ops = [(o.group(1), int(o.group(2))) if o.group(1) else ("~", None) for o in _OP.finditer(m.group(3))]
        frets = _shift_token(string, [int(m.group(2))] + [f for op, f in ops if f is not None], shift)
        fi = iter(frets)
        fret = next(fi)
        cur = _pitch(string, fret)
        if not ops or ops[0][0] != "b":
            steps.append(dict(string=string, fret=fret, pitch=cur, tech="pick", glide_from=None, vibrato=False))
        for op, _ in ops:
            if op == "~":
                if steps:
                    steps[-1]["vibrato"] = True
                continue
            to = next(fi)
            p = _pitch(string, to)
            if op == "b" and p <= cur:
                raise CatalogError(f"Lick: '{tok}' bends down")
            glide = cur if op in ("b", "r", "/", "\\") else None
            # a bend is still fretted where you picked it; everything else moves the finger
            shown = fret if op == "b" else to
            steps.append(dict(string=string, fret=shown, pitch=p, tech=TECH[op], glide_from=glide, vibrato=False))
            cur = p
            if op != "b":
                fret = to
    if not steps:
        raise CatalogError("Lick: no notes")
    return steps


def bend_steps(ex: dict) -> list[dict]:
    """A bend exercise: the same bend, once per try."""
    s, f, up = int(ex["string"]), int(ex["fret"]), int(ex.get("bend", 2))
    if not 1 <= up <= 3:
        raise CatalogError("A bend goes up 1 to 3 semitones")
    one = dict(string=s, fret=f, pitch=_pitch(s, f) + up, tech="bend", glide_from=_pitch(s, f), vibrato=False)
    return [dict(one) for _ in range(int(ex.get("tries", 10)))]


def exercise_steps(ex: dict) -> list[dict] | None:
    """Tab steps of a lick, bend, scale, arpeggio or guide-tone line exercise (None for other kinds)."""
    if ex["kind"] == "lick":
        return parse_lick(ex["tab"], int(ex.get("shift", 0)))
    if ex["kind"] == "bend":
        return bend_steps(ex)
    if ex["kind"] in RUN_KINDS:
        return [dict(string=s, fret=f, pitch=p, tech="pick", glide_from=None, vibrato=False) for s, f, p in _run(ex)]
    return None


# kinds you play: scale/arpeggio/line runs and chord shapes are built by the theory engine
RUN_KINDS = ("scale", "arpeggio", "line", "caged")
ANSWER_KINDS = ("quiz", "pick", "tap")          # passed by answering (or tapping), not by the listener
SHAPE_KINDS = ("shape", "voiced")


def _run(ex: dict) -> list[tuple[int, int, int]]:
    from . import theory as th

    lo, hi = (ex.get("frets") or [0, 12])
    try:
        if ex["kind"] == "scale":
            return th.scale_path(ex["key"], ex["scale"], lo, hi, ex.get("direction", "up"), ex.get("string"),
                                 int(ex.get("nps", 0)), int(ex.get("octaves", 1)))
        if ex["kind"] == "arpeggio":
            return th.arpeggio_path(ex["chord"], lo, hi, ex.get("direction", "up"), int(ex.get("octaves", 1)))
        if ex["kind"] == "caged":                       # one shape, or several in a row up the neck
            ch = th.parse_chord(ex["chord"])
            shapes = th.caged_along(ch["root"], ch["quality"], ex.get("caged", "CAGED"))
            run = []
            for c in shapes:
                path = c["path"] + c["path"][-2::-1] if ex.get("direction") == "updown" else c["path"]
                run += path
            if not run:
                raise th.TheoryError("no shape fits")
            return run
        style = ex.get("style", "guide")
        if style == "guide":
            return th.guide_line(ex["progression"], lo, hi, int(ex.get("per_chord", 1)))
        return th.jazz_line(ex["progression"], style, lo, hi, str(ex.get("start", "3")), ex.get("direction", "up"))
    except (th.TheoryError, StopIteration) as e:
        raise CatalogError(f"Can't build {ex['kind']} '{ex.get('id')}': {e}") from e


def exercise_shapes(ex: dict) -> list[dict] | None:
    """[{name, frets}] for chord-shape exercises: one shape, or a voiced progression (None for other kinds)."""
    from . import theory as th

    if ex["kind"] not in SHAPE_KINDS:
        return None
    try:
        if ex.get("shapes"):                                   # written out by hand
            return [dict(name=s["name"], frets=list(s["frets"])) for s in ex["shapes"]]
        if ex["kind"] == "shape":
            near = int(ex.get("near", 3))
            all_v = th.voicings(ex["chord"], ex["voicing"])
            out = []
            for inv in ex.get("inversions", [ex.get("inversion")]):
                vs = [v for v in all_v if v["strings"] == ex.get("strings", v["strings"]) and (inv is None or v["inversion"] == int(inv))]
                if not vs:
                    raise th.TheoryError(f"no {ex['voicing']} of {ex['chord']} on {ex.get('strings')}")
                v = min(vs, key=lambda v: (abs(v["position"] - near), v["position"]))
                name = ex["chord"]
                if ex.get("inversions") and v["inversion"]:          # several inversions: name each by its bass
                    c = th.chord(ex["chord"])
                    name += "/" + th.tone(c, v["order"][0])["note"]
                out.append(dict(name=name, frets=v["frets"]))
            return out
        prog = ex["progression"]
        if ex["voicing"] == "guide":
            shapes = th.guide_tones(prog, tuple(ex.get("strings", (4, 3))))
        else:
            sets = tuple(ex["sets"]) if ex.get("sets") else None
            shapes = th.voice_lead(prog, ex["voicing"], ex.get("lead", "smooth"), int(ex.get("near", 3)), sets)
        return [dict(name=s["name"], frets=s["frets"]) for s in shapes]
    except (th.TheoryError, ValueError) as e:
        raise CatalogError(f"Can't build shapes for '{ex.get('id')}': {e}") from e


def chart_from_shapes(shapes: list[dict], times: int) -> dict:
    """Each shape once per round, one beat each (graded like a chord change)."""
    bars = [dict(chord=s["name"], beats=1, frets=s["frets"]) for _ in range(times) for s in shapes]
    return dict(id="shapes-" + "-".join(s["name"] for s in shapes), title=" → ".join(s["name"] for s in shapes),
                bpm=60, beats_per_bar=1, capo=0, bars=bars)


# ---------------------------------------------------------------- course
@lru_cache(maxsize=None)
def course() -> dict:
    data = json.loads((DATA_DIR / "course.json").read_text(encoding="utf-8"))
    data.setdefault("optional", [])
    for lvl in data["levels"] + data["optional"]:
        recap = _recap(lvl)
        if recap:
            lvl["lessons"].append(recap)
        for ls in lvl["lessons"]:            # a suggested rig sound: the lesson's own, else its level's
            if lvl.get("tone"):
                ls.setdefault("tone", lvl["tone"])
    return data


RECAP_MIN_LESSONS = 3
RECAP_MAX = 8
RECAP_MIN_THEORY = 6      # sentences with a glossary term in a level's notes, to ask about them


def _recap(lvl: dict) -> dict | None:
    """The last lesson of a level: a mixed review with one exercise from each lesson (a quiz when the lesson has
    one, so you check you understood; otherwise the last thing you played). Generated, so it never goes stale."""
    src = [ls for ls in lvl["lessons"] if not ls.get("recap")]
    if len(src) < RECAP_MIN_LESSONS:
        return None
    picks = []
    for ls in src:
        exs = ls["exercises"]
        ex = next((e for e in exs if e["kind"] in ANSWER_KINDS), None) or exs[-1]
        picks.append({**ex, "id": f"{ls['id']}--{ex['id']}", "from": f"{ls['id']}/{ex['id']}"})
    from . import quiz
    src_ids = [ls["id"] for ls in src]
    theory = len(quiz.theory_pool(quiz.theory_notes(src))[0]) >= RECAP_MIN_THEORY
    room = RECAP_MAX - theory
    if len(picks) > room:                            # spread the picks over the whole level
        step = len(picks) / room
        picks = [picks[int(i * step)] for i in range(room)]
    if theory:                                       # and what the 📖 notes of the level said
        picks.append(dict(id="theory-check", from_="recap/theory-check", kind="quiz", quiz="theory", count=5, min=80,
                          lessons=src_ids, title="What the 📖 notes said",
                          theory="Each question is a sentence from this level's 📖 notes with one word left out. If you hesitate, open the exercise it comes from and read it again."))
        picks[-1]["from"] = picks[-1].pop("from_")
    return dict(id=f"recap-{lvl['id']}", title=f"Level {lvl.get('badge') or lvl['number']} recap", minutes=5 + 3 * len(picks), recap=True,
                theory=[], tips=[], tutorials=[], exercises=picks)


# the five steps of a lesson: discover → understand → guided practice → independent practice → vary and apply
STAGES = ("discover", "understand", "guided", "independent", "apply")
FADEABLE = ("lick", "scale", "arpeggio", "line", "shape", "voiced", "notes", "caged")


def exercise_stage(ex: dict) -> str:
    """Which step of the lesson an exercise belongs to (an explicit "stage" in course.json wins)."""
    if ex.get("stage") in STAGES:
        return ex["stage"]
    if ex["kind"] in ANSWER_KINDS:
        return "understand"
    if ex["kind"] == "chart":
        return "apply"
    return "guided"


def _shift_window(frets, by: int) -> list[int]:
    lo, hi = frets or [0, 12]
    if hi + by > 15:
        by -= 12
    if lo + by < 0:
        by += 12
    return [lo + by, hi + by]


def _transpose_symbol(sym: str, interval: str) -> str:
    from . import theory as th

    c = th.parse_chord(sym)
    root = th.transpose(c["root"], interval)
    bass = th.transpose(c["bass"], interval) if c["bass"] else None
    return th.chord_symbol(_simple(root), c["quality"], _simple(bass) if bass else None)


def _simple(note: str) -> str:
    """Double sharps/flats read badly in a chord symbol: E## → F#, Cbb → Bb."""
    from . import theory as th

    letter, acc = th.parse_note(note)
    return th.plain_name(th.pc(note)) if abs(acc) > 1 else note


def variation(ex: dict) -> dict | None:
    """The same exercise a 4th higher (another key, another position), or None when it can't move.
    Checks that you learned the relationship, not a picture."""
    from . import theory as th

    k = ex["kind"]
    try:
        if k == "scale":
            key = _simple(th.transpose(ex["key"], "P4"))
            return {**ex, "key": key, "frets": _shift_window(ex.get("frets"), 5), "_label": dict(code="in_key", key=key)}
        if k == "arpeggio":
            ch = _transpose_symbol(ex["chord"], "P4")
            return {**ex, "chord": ch, "frets": _shift_window(ex.get("frets"), 5), "_label": dict(code="over", chords=ch)}
        if k == "caged":                                # the same shapes of another chord
            ch = _transpose_symbol(ex["chord"], "P4")
            return {**ex, "chord": ch, "_label": dict(code="over", chords=ch)}
        if k in ("line", "voiced") and ex.get("progression"):
            prog = [_transpose_symbol(s, "P4") for s in ex["progression"]]
            out = {**ex, "progression": prog, "_label": dict(code="over", chords=" → ".join(prog))}
            if ex.get("frets"):
                out["frets"] = _shift_window(ex["frets"], 5)
            if k == "voiced":
                out["near"] = (int(ex.get("near", 3)) + 5) % 12
            return out
        if k == "shape" and ex.get("chord"):
            ch = _transpose_symbol(ex["chord"], "P4")
            return {**ex, "chord": ch, "near": (int(ex.get("near", 3)) + 5) % 12, "_label": dict(code="over", chords=ch)}
        if k == "lick":
            frets = [int(f) for f in re.findall(r":(\d+)", ex["tab"])]
            by = -2 if min(frets) >= 2 else 2
            return {**ex, "shift": int(ex.get("shift", 0)) + by, "_label": dict(code="moved", frets=by)}
    except (th.TheoryError, KeyError, ValueError):
        return None
    return None


def chart_sections(chart: dict) -> list[dict]:
    """[{name, from, to}] — each section of a chart with its bar numbers (bars counted in beats per bar)."""
    bpb, acc, out = chart["beats_per_bar"], 0.0, []
    for b in chart["bars"]:
        bar = int(acc // bpb) + 1
        if b.get("section"):
            if out:
                out[-1]["to"] = max(out[-1]["from"], bar - 1)
            out.append(dict(name=b["section"], **{"from": bar, "to": bar}))
        acc += b["beats"]
    if out:
        out[-1]["to"] = max(out[-1]["from"], int((acc - 1e-6) // bpb) + 1)
    # sections with the same name (A, A) get a number so each one is its own row
    seen: dict[str, int] = {}
    for s in out:
        seen[s["name"]] = seen.get(s["name"], 0) + 1
        s["key"] = s["name"] if seen[s["name"]] == 1 else f"{s['name']} ({seen[s['name']]})"
    return out


def lessons() -> list[dict]:
    """The main course, in order (what progress, the plan and "next lesson" count)."""
    return [ls for lvl in course()["levels"] for ls in lvl["lessons"]]


def all_levels() -> list[dict]:
    """The main course, then the optional courses (each optional level has a "track", like "metal")."""
    return course()["levels"] + course()["optional"]


def all_lessons() -> list[dict]:
    return [ls for lvl in all_levels() for ls in lvl["lessons"]]


def track_lessons(lid: str) -> list[dict]:
    """The lessons of the course (main or one optional track) that `lid` belongs to, in order."""
    for group in [course()["levels"]] + [[lv for lv in course()["optional"] if lv.get("track") == t]
                                         for t in dict.fromkeys(lv.get("track") for lv in course()["optional"])]:
        out = [ls for lvl in group for ls in lvl["lessons"]]
        if any(ls["id"] == lid for ls in out):
            return out
    return lessons()


# the Theory page: three paths through the course's lessons, each with its playground
THEORY_PATHS = {
    "intervals": ["sharps-flats", "octave-shapes", "intervals", "interval-names", "interval-shapes", "interval-ear", "degree-map"],
    "chords": ["build-triads", "inside-open-chords", "four-triads", "triad-inversions", "sus-sixth", "seventh-family",
               "build-any-chord", "extensions", "diatonic-triads"],
    "caged": ["caged-idea", "e-shape", "a-shape", "d-shape", "c-shape", "g-shape", "caged-connect", "caged-progression",
              "caged-scales", "caged-minor"],
}


def playground_of(lid: str) -> str | None:
    """The playground where a lesson's idea can be tried."""
    return next((k for k, ids in THEORY_PATHS.items() if lid in ids), None)


def lesson_chords(ls: dict) -> list[str]:
    """The lesson's own chords, then every chord its exercises use (charts included), each once."""
    out = list(ls.get("chords") or [])
    for ex in ls["exercises"]:
        if ex["kind"] == "chord":
            out.append(ex["chord"])
        elif ex["kind"] == "change":
            out += ex["chords"]
        elif ex["kind"] == "chart":
            out += [b["chord"] for b in get_chart(ex["chart"])["bars"] if b["chord"]]
    return [c for c in dict.fromkeys(out) if get_chord(c)]


def get_lesson(lid: str) -> dict:
    ls = next((x for x in all_lessons() if x["id"] == lid), None)
    if ls is None:
        raise CatalogError(f"Lesson '{lid}' not found")
    return ls


def get_exercise(lid: str, eid: str) -> dict:
    ex = next((e for e in get_lesson(lid)["exercises"] if e["id"] == eid), None)
    if ex is None:
        raise CatalogError(f"Exercise '{eid}' not found in '{lid}'")
    return ex


def exercise_setup(lid: str, eid: str, variant: bool = False):
    """→ (RefOptions, mode, speed, minimum score) to listen to an exercise (or to its variation)."""
    from .reference import RefOptions

    ex = get_exercise(lid, eid)
    if variant:
        from . import quiz
        ex = quiz.variant_of(lid, ex)
    kind = ex["kind"]
    if kind == "notes":
        return RefOptions(notes=list(ex["notes"])), "wait", 1.0, ex.get("min", 80)
    if kind == "chord":
        return RefOptions(chart=chart_from_chord(ex["chord"], ex.get("times", 4))), "wait", 1.0, ex.get("min", 75)
    if kind == "change":
        return RefOptions(chart=chart_alternating(ex["chords"], ex.get("times", 4))), "wait", 1.0, ex.get("min", 75)
    if kind == "chart":
        return RefOptions(chart=get_chart(ex["chart"])), "tempo", ex.get("speed", 1.0), ex.get("min", 80)
    if kind == "lick":
        return RefOptions(tab=exercise_steps(ex)), "wait", 1.0, ex.get("min", 80)
    if kind == "bend":
        return RefOptions(tab=exercise_steps(ex)), "bend", 1.0, ex.get("min", 70)
    if kind in RUN_KINDS:
        return RefOptions(tab=exercise_steps(ex)), "wait", 1.0, ex.get("min", 80)
    if kind in SHAPE_KINDS:
        return RefOptions(chart=chart_from_shapes(exercise_shapes(ex), int(ex.get("times", 2)))), "wait", 1.0, ex.get("min", 75)
    if kind in ("find_note", "play_interval", "tone_row", "read_play"):
        from . import quiz
        return RefOptions(notes=quiz.drawn_notes(lid, ex)), "wait", 1.0, ex.get("min", 80)
    if kind in ("echo", "rhythm"):                      # pitches and rhythm: played on the metronome
        from . import quiz
        return RefOptions(timed=quiz.drawn_timed(lid, ex), bpm=float(ex.get("bpm", 80))), "tempo", 1.0, ex.get("min", 75)
    raise CatalogError(f"Unknown exercise kind: {kind}")


# ---------------------------------------------------------------- terminal
def print_charts(cid: str | None = None) -> None:
    if cid is None:
        print("Charts (play one with: guitarr live --chart ID --mode tempo):\n")
        for c in charts():
            if c.get("error"):
                print(f"  {c['id']:26s} ⚠️  {c['error']}")
                continue
            tag = "  (yours)" if c["mine"] else ""
            capo = f" capo {c['capo']}" if c["capo"] else ""
            print(f"  {c['id']:26s} {c['title']}  ♩={c['bpm']:g}{capo}  [{' '.join(c['chords'])}]{tag}")
        print(f"\nYour charts live in {user_dir()} (format: `guitarr charts --format`)")
        return
    c = get_chart(cid)
    print(f"{c['title']}  ♩={c['bpm']:g}  {c['beats_per_bar']}/4" + (f"  capo {c['capo']}" if c["capo"] else "")
          + (f"  strum {c['strum']}" if c["strum"] else ""))
    if c["note"]:
        print(f"  {c['note']}")
    line: list[str] = []
    acc = 0.0
    for b in c["bars"]:
        if b.get("section"):
            if line:
                print("  " + " | ".join(line))
                line = []
            print(f"\n[{b['section']}]")
        name = b["chord"] or "-"
        if acc and line:
            line[-1] += f" {name}"
        else:
            line.append(name)
        acc = (acc + b["beats"]) % c["beats_per_bar"]
    if line:
        print("  " + " | ".join(line))


# ---------------------------------------------------------------- what to do next, and why
def next_step(lid: str, eid: str, award: dict, prog: dict) -> dict:
    """After a take or a quiz: one suggestion as {code, params} (the UI says it in any language)."""
    ls = get_lesson(lid)
    ex = next(e for e in ls["exercises"] if e["id"] == eid)
    key = f"{lid}/{eid}"
    score, need = award.get("score"), award.get("need", ex.get("min", 80))
    if award.get("variant"):
        return dict(code="variant_done" if award.get("passed") else "variant_retry")
    if not award.get("passed"):
        if score is None:
            return dict(code="not_heard")
        if ex["kind"] in ANSWER_KINDS:
            return dict(code="quiz_retry", params=dict(need=need))
        if score < 50:
            return dict(code="retry_slower" if ex["kind"] == "chart" else "retry_with_help")
        return dict(code="almost", params=dict(missing=round(need - score)))
    if award.get("lesson_done"):
        lessons_ = track_lessons(lid)
        i = next(k for k, x in enumerate(lessons_) if x["id"] == lid)
        nxt = lessons_[i + 1] if i + 1 < len(lessons_) else None
        return dict(code="next_lesson", params=dict(lesson=nxt["id"], title=nxt["title"])) if nxt else dict(code="all_done")
    if ex["kind"] in FADEABLE and (prog["guidance"].get(key) or 0) < 2:
        return dict(code="less_help", params=dict(level=(prog["guidance"].get(key) or 0) + 1))
    if variation(ex) is not None and prog["variations"].get(key, -1) < need:
        return dict(code="try_variation")
    after = next((e for e in ls["exercises"] if prog["exercises"].get(f"{lid}/{e['id']}", -1) < e.get("min", 80)), None)
    if after:
        return dict(code="next_exercise", params=dict(exercise=after["id"], title=after["title"]))
    return dict(code="lesson_review")
