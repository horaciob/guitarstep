"""Exercises that are drawn fresh every time, and the ones you pass by answering.

- quiz: multiple-choice questions (theory, reading tab, ear training). The server keeps the answers.
- pick: select notes on the fretboard ("every G between frets 2 and 7"); checked by position, pitch class or the
  exact pitch of a note written on the staff.
- tap: read one bar of rhythm and tap it (Space or a click) over the count-in; graded in milliseconds.
- find_note / play_interval / rhythm: targets you play, graded by the listener like any other exercise.

Prompts and choices are {code, params} so the UI can show them in any language (`quiz.<code>`).
A draw lives in memory until it is finished (or replaced by a newer draw of the same exercise).
"""
from __future__ import annotations

import random
import re
import secrets
import threading
from functools import lru_cache

from . import config
from . import rhythm as rh
from . import theory as th

_lock = threading.Lock()
_draws: dict[str, dict] = {}                      # token → {lesson, exercise, need, items, answers}
_latest: dict[tuple, dict] = {}                   # (user, lesson, exercise) → the last listener draw {notes, prompts}
_facts_seen: dict[str | None, list[dict]] = {}    # user → facts answered since the server last collected them
MAX_DRAWS = 64                                    # per user


class QuizError(ValueError):
    pass


def _mine(*key) -> tuple:
    """A key of the current user (as a web service several share this memory; the local app has one, None)."""
    return (config.user_id(), *key)


def _keep(token: str, draw: dict) -> None:
    """Holds a draw until it's finished; past MAX_DRAWS of the same user, their oldest goes."""
    with _lock:
        mine = [t for t, d in _draws.items() if d["user"] == config.user_id()]
        if len(mine) >= MAX_DRAWS:
            del _draws[mine[0]]
        _draws[token] = dict(draw, user=config.user_id())


def L(code: str, **params) -> dict:
    return dict(code=code, params=params)


# ---------------------------------------------------------------- building blocks
SIMPLE = ["m2", "M2", "m3", "M3", "P4", "A4", "P5", "m6", "M6", "m7", "M7", "P8"]
NATURALS = ["C", "D", "E", "F", "G", "A", "B"]
KEYS = ["C", "G", "D", "A", "E", "F", "Bb", "Eb"]
ROOTS = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
ENHARMONIC = [("C#", "Db"), ("D#", "Eb"), ("F#", "Gb"), ("G#", "Ab"), ("A#", "Bb"), ("E", "Fb"), ("B", "Cb"), ("E#", "F"), ("B#", "C")]
OPEN_NAMES = {6: "E", 5: "A", 4: "D", 3: "G", 2: "B", 1: "E"}


def _choices(rng: random.Random, answer, pool, n: int = 4, label=lambda x: x):
    """`answer` plus n-1 different options from `pool`, shuffled. Ids are positions, labels what you see."""
    others = [p for p in dict.fromkeys(pool) if p != answer]
    rng.shuffle(others)
    opts = [answer] + others[:n - 1]
    rng.shuffle(opts)
    return [dict(id=str(i), label=label(o)) for i, o in enumerate(opts)], str(opts.index(answer))


def _iv(x):
    return L("iv", name=x)


def _q(prompt: dict, choices, answer: str, **extra) -> dict:
    return dict(type="choice", prompt=prompt, choices=choices, answer=answer, **extra)


def _fact(item: dict, key: str, label) -> dict:
    """Names what a question checks ("interval:m7", "read:42") so a miss can come back on its own (weak spots).
    label is what the UI shows: a plain string or {code, params}."""
    item["fact"] = dict(key=key, label=label)
    return item


# ---------------------------------------------------------------- quiz generators (one question each)
def q_interval_frets(rng, ex):
    pool = ex.get("intervals", SIMPLE)
    iv = rng.choice(pool)
    a = rng.randint(0, 12 - th.INTERVALS[iv][1] if th.INTERVALS[iv][1] <= 12 else 0)
    ch, ans = _choices(rng, iv, pool if len(pool) >= 4 else SIMPLE, label=_iv)
    return _fact(_q(L("interval_frets", a=a, b=a + th.INTERVALS[iv][1]), ch, ans), f"interval_shape:{iv}", _iv(iv))


def q_interval_notes(rng, ex):
    """From one note name up to another: the letters give the number, the half steps the quality."""
    pool = ex.get("intervals", [iv for iv in SIMPLE if iv not in ("A4", "P8")])
    iv, root = rng.choice(pool), rng.choice(ex.get("roots", NATURALS))
    ch, ans = _choices(rng, iv, pool, label=_iv)
    return _q(L("interval_notes", low=root, high=th.transpose(root, iv)), ch, ans)


def q_interval_flip(rng, ex):
    pool = [iv for iv in SIMPLE if iv not in ("A4", "P8")]
    iv = rng.choice(pool)
    ch, ans = _choices(rng, th.BY_SEMITONES[12 - th.INTERVALS[iv][1]], pool, label=_iv)
    return _q(L("interval_flip", iv=iv), ch, ans)


def q_chord_degree(rng, ex):
    """Which note is the 3rd, the 5th or the 7th of a chord?"""
    sym = th.chord_symbol(rng.choice(ex.get("roots", ["C", "G", "D", "A", "E", "F"])), rng.choice(ex.get("qualities", ["maj", "min"])))
    tones = th.chord(sym)["tones"]
    tone = rng.choice(tones[1:])
    others = [x["note"] for x in tones if x is not tone]
    others += [n for n in th.PLAIN if th.pc(n) not in {x["pc"] for x in tones}]
    ch, ans = _choices(rng, tone["note"], others)
    return _q(L("chord_degree", chord=sym, degree=tone["degree"]), ch, ans)


def q_interval_ear(rng, ex):
    pool = ex.get("intervals", SIMPLE)
    iv = rng.choice(pool)
    root = rng.randint(48, 59)                       # any of the 12 notes as the lower one
    mode = ex.get("mode", "melodic")                 # melodic (one after the other), harmonic (together) or both
    melodic = mode == "melodic" or (mode == "both" and rng.random() < 0.5)
    n = len(pool) if ex.get("all_choices") else min(4, len(pool))
    ch, ans = _choices(rng, iv, pool, n=n, label=_iv)
    return _fact(_q(L("interval_ear"), ch, ans, play=[root, root + th.INTERVALS[iv][1]], melodic=melodic),
                 f"interval_ear:{iv}", _iv(iv))


# the interval ear cycle: modules of two intervals that are easy to mix up (or that complete each other)
EAR_MODULES = {"3-5": ["M3", "P5"], "2-4": ["M2", "P4"], "6-8": ["M6", "P8"], "7ths": ["m7", "M7"],
               "m3-m6": ["m3", "m6"], "m2-tt": ["m2", "A4"], "all": SIMPLE}


def q_enharmonic(rng, ex):
    a, b = rng.choice(ENHARMONIC[:5])
    note, other = (a, b) if rng.random() < 0.5 else (b, a)
    pool = [x for pair in ENHARMONIC[:5] for x in pair] + NATURALS
    ch, ans = _choices(rng, other, [p for p in pool if th.pc(p) != th.pc(note)] + [other])
    return _q(L("enharmonic", note=note), ch, ans)


def q_half_step(rng, ex):
    note = rng.choice(NATURALS)
    whole = rng.random() < 0.5
    target = th.plain_name(th.pc(note) + (2 if whole else 1))
    ch, ans = _choices(rng, target, [th.plain_name(th.pc(note) + k) for k in (1, 2, 3, -1)])
    return _q(L("whole_step" if whole else "half_step", note=note), ch, ans)


def q_tab_read(rng, ex):
    s, f = rng.randint(1, 6), rng.randint(0, 9)
    opts = {(s, f), (7 - s if 7 - s != s else (s % 6) + 1, f), (s, f + 1 if f < 9 else f - 1), ((s % 6) + 1, f)}
    pool = list(opts)
    ch, ans = _choices(rng, (s, f), pool, label=lambda x: L("string_fret", string=x[0], fret=x[1]))
    return _q(L("tab_read"), ch, ans, tab=dict(string=s, fret=f))


def q_open_string(rng, ex):
    s = rng.randint(1, 6)
    ch, ans = _choices(rng, OPEN_NAMES[s], ["E", "A", "D", "G", "B", "C", "F"])
    return _q(L("open_string", string=s), ch, ans)


def q_scale_degree(rng, ex):
    key = rng.choice(ex.get("keys", KEYS))
    name = rng.choice(ex.get("scales", ["major"]))
    sc = th.scale(key, name)
    k = rng.randrange(1, len(sc))
    right = sc[k]["note"]
    letter, acc = th.parse_note(right)
    wrong = []
    for d in (-1, 1):                                    # the same pitch with the wrong letter
        alt = th.LETTERS[(th.LETTERS.index(letter) + d) % 7]
        diff = (th.pc(right) - th.LETTER_PC[alt]) % 12
        diff = diff - 12 if diff > 6 else diff
        if -2 <= diff <= 2:
            wrong.append(th.note_name(alt, diff))
    pool = wrong + [s["note"] for s in sc if s["note"] != right]
    ch, ans = _choices(rng, right, pool)
    return _q(L("scale_degree", key=key, scale=name, degree=sc[k]["degree"]), ch, ans)


def q_relative_minor(rng, ex):
    key = rng.choice(ex.get("keys", KEYS))
    if rng.random() < 0.5:
        right = th.relative_minor(key)
        ch, ans = _choices(rng, right + "m", [th.transpose(key, iv) + "m" for iv in ("M2", "M3", "P4", "P5", "M6", "M7")])
        return _q(L("relative_minor", key=key), ch, ans)
    minor = th.relative_minor(key)
    ch, ans = _choices(rng, key, [th.transpose(minor, iv) for iv in ("m2", "M2", "m3", "P4", "P5", "m6")])
    return _q(L("relative_major", key=minor + "m"), ch, ans)


def q_hear_quality(rng, ex):
    kinds = ex.get("qualities", ["maj", "min"])
    q = rng.choice(kinds)
    root = rng.randint(48, 57)
    pitches = [root + th.INTERVALS[iv][1] for iv in th.CHORDS[q][1]]
    if ex.get("as_scale"):
        name = "major" if q == "maj" else "natural_minor"
        pitches = [root + th.INTERVALS[iv][1] for iv in th.SCALES[name]] + [root + 12]
    ch, ans = _choices(rng, q, kinds, n=min(len(kinds), 6), label=lambda x: L("quality", q=x))
    extra = {}
    if not ex.get("as_scale"):                          # after you answer, the shape of what you heard
        sym = th.chord_symbol(th.plain_name(root), q)
        kind = "triad" if len(th.CHORDS[q][1]) == 3 else "drop2"
        v = min(th.voicings(sym, kind), key=lambda v: (abs(v["position"] - 4), v["position"]))
        extra["reveal"] = dict(name=sym, frets=v["frets"])
    return _fact(_q(L("hear_scale" if ex.get("as_scale") else "hear_quality"), ch, ans, play=pitches, melodic=bool(ex.get("as_scale")), **extra),
                 f"quality_ear:{q}", L("quality", q=q))


def q_mode_color(rng, ex):
    mode = rng.choice(ex.get("modes", list(th.MODE_COLOR)))
    right = th.DEGREE[th.MODE_COLOR[mode]]
    ch, ans = _choices(rng, right, ["#4", "b7", "6", "b2", "b5", "b3", "b6"])
    return _q(L("mode_color", mode=mode), ch, ans)


def _notes(sym):
    return " ".join(t["note"] for t in th.chord(sym)["tones"])


def q_chord_tones(rng, ex):
    root = rng.choice(ex.get("roots", ["C", "G", "D", "A", "E", "F", "Bb"]))
    q = rng.choice(ex.get("qualities", ["maj", "min", "7", "maj7", "m7"]))
    sym = th.chord_symbol(root, q)
    swaps = {"maj": ["min", "aug", "sus4"], "min": ["maj", "dim", "sus2"], "7": ["maj7", "m7", "6"], "maj7": ["7", "m7", "6"],
             "m7": ["m7b5", "7", "mmaj7"], "m7b5": ["m7", "dim7", "7"], "dim7": ["m7b5", "m7", "7"], "sus2": ["sus4", "maj", "min"],
             "sus4": ["sus2", "maj", "7sus4"], "6": ["maj7", "m6", "7"], "m6": ["6", "m7", "min"], "mmaj7": ["m7", "maj7", "m6"],
             "aug": ["maj", "dim", "7"], "dim": ["min", "m7b5", "aug"]}
    pool = [_notes(th.chord_symbol(root, s)) for s in swaps.get(q, ["maj", "min", "7"])]
    ch, ans = _choices(rng, _notes(sym), pool)
    return _q(L("chord_tones", chord=sym), ch, ans)


def _formula(q):
    return " ".join(th.DEGREE[iv] for iv in th.CHORDS[q][1])


def q_chord_formula(rng, ex):
    q = rng.choice(ex.get("qualities", ["maj7", "7", "m7", "m7b5", "dim7"]))
    pool = [_formula(x) for x in ex.get("qualities", []) + ["maj", "min", "7", "maj7", "m7", "m7b5", "dim7", "6", "9", "13", "7b9"] if x != q]
    ch, ans = _choices(rng, _formula(q), pool)
    return _q(L("chord_formula", chord=th.chord_symbol("C", q)), ch, ans)


def q_inversion(rng, ex):
    root = rng.choice(["C", "G", "D", "A", "F", "E"])
    q = rng.choice(["maj", "min"])
    tones = th.chord(th.chord_symbol(root, q))["tones"]
    k = rng.randrange(3)
    sym = th.chord_symbol(root, q)
    ch, ans = _choices(rng, k, [0, 1, 2], n=3,
                       label=lambda x: L("inv", k=x, name=sym + ("" if x == 0 else "/" + tones[x]["note"])))
    return _q(L("inversion", chord=sym, bass=tones[k]["note"]), ch, ans)


def q_roman(rng, ex):
    key = rng.choice(ex.get("keys", KEYS))
    name = ex.get("scale", "major")
    size = ex.get("size", "triads")
    hz = th.harmonize(key, name, size)
    c = rng.choice(hz)
    if rng.random() < 0.5:
        ch, ans = _choices(rng, c["symbol"], [x["symbol"] for x in hz])
        return _q(L("roman", key=key, scale=name, roman=c["roman"]), ch, ans)
    ch, ans = _choices(rng, c["roman"], [x["roman"] for x in hz])
    return _q(L("roman_reverse", key=key, scale=name, chord=c["symbol"]), ch, ans)


def q_pentatonic(rng, ex):
    minor = rng.choice(["A", "E", "D", "G", "B", "C"])
    right = th.transpose(minor, "m3")
    ch, ans = _choices(rng, right, [th.transpose(minor, iv) for iv in ("M2", "P4", "P5", "M3", "m7")])
    return _q(L("pentatonic", key=minor), ch, ans)


def q_symmetric(rng, ex):
    name, n = rng.choice([("whole_tone", 2), ("half_whole", 3), ("whole_half", 3)])
    ch, ans = _choices(rng, n, [1, 2, 3, 4, 5], label=lambda x: L("n_frets", count=x))
    return _q(L("symmetric", scale=name), ch, ans)


def q_bebop(rng, ex):
    key = rng.choice(["G", "C", "F", "D", "A", "Bb"])
    right = th.transpose(key, "M7")
    ch, ans = _choices(rng, right, [th.transpose(key, iv) for iv in ("m7", "m6", "A4", "m2", "M6")])
    return _q(L("bebop_added", key=key), ch, ans)


def q_altered(rng, ex):
    key = rng.choice(["G", "C", "D", "A", "E", "F"])
    ch, ans = _choices(rng, "b9 #9 #11 b13", ["9 11 13", "b9 11 13", "9 #11 13", "b9 #9 11 13"])
    return _q(L("altered_tones", chord=key + "7"), ch, ans)


def q_guide_tones(rng, ex):
    root = rng.choice(["C", "D", "G", "F", "Bb", "A", "E"])
    q = rng.choice(["maj7", "7", "m7"])
    c = th.chord(th.chord_symbol(root, q))
    n = {t["degree"].lstrip("b"): t["note"] for t in c["tones"]}
    right = f"{n['3']} {n['7']}"
    ch, ans = _choices(rng, right, [f"{n['1']} {n['5']}", f"{n['1']} {n['3']}", f"{n['5']} {n['7']}", f"{n['1']} {n['7']}"])
    return _q(L("guide_tones", chord=c["symbol"]), ch, ans)


def q_drop(rng, ex):
    n = rng.choice(ex.get("drops", [2, 3]))
    right = {2: "second", 3: "third"}[n]
    ch, ans = _choices(rng, right, ["top", "second", "third", "bottom"], label=lambda x: L("voice", which=x))
    return _q(L("drop_voice", n=n), ch, ans)


def q_extension(rng, ex):
    root = rng.choice(["C", "G", "D", "F", "Bb", "A"])
    ext, iv = rng.choice([("9", "M9"), ("11", "P11"), ("13", "M13"), ("b9", "m9"), ("#9", "A9"), ("#11", "A11"), ("b13", "m13")])
    right = th.transpose(root, iv)
    pool = [th.transpose(root, x) for x in ("M2", "P4", "M6", "m2", "A2", "A4", "m6", "M3", "P5")]
    ch, ans = _choices(rng, right, pool)
    return _q(L("extension", root=root, ext=ext), ch, ans)


def q_voice_lead(rng, ex):
    key = rng.choice(["C", "F", "G", "Bb", "D", "Eb"])
    ii, v, i = (th.transpose(key, "M2") + "m7", th.transpose(key, "P5") + "7", key + "maj7")
    a, b = rng.choice([(ii, v), (v, i)])
    seventh = th.tone(th.chord(a), "7")["note"]
    third = th.tone(th.chord(b), "3")["note"]
    pool = [t["note"] for t in th.chord(b)["tones"]] + [th.transpose(seventh, "M2")]
    ch, ans = _choices(rng, third, pool)
    return _q(L("voice_lead", a=a, b=b, note=seventh), ch, ans)


def q_tritone_sub(rng, ex):
    root = rng.choice(["G", "C", "D", "A", "E", "F", "Bb"])
    sym = root + "7"
    right = th.tritone_sub(sym)
    pool = [th.transpose(root, iv) + "7" for iv in ("P5", "P4", "M2", "m3", "M6")]
    ch, ans = _choices(rng, right, pool)
    return _q(L("tritone_sub", chord=sym), ch, ans)


def q_shared_tones(rng, ex):
    root = rng.choice(["G", "C", "D", "A", "F"])
    a = th.chord(root + "7")
    n = {t["degree"]: t["note"] for t in a["tones"]}
    right = f"{n['3']} {n['b7']}"
    ch, ans = _choices(rng, right, [f"{n['1']} {n['5']}", f"{n['1']} {n['3']}", f"{n['5']} {n['b7']}"])
    return _q(L("shared_tones", a=a["symbol"], b=th.tritone_sub(a["symbol"])), ch, ans)


def _ii_v_i(key, minor):
    if minor:
        return f"{th.transpose(key, 'M2')}m7b5 – {th.transpose(key, 'P5')}7b9 – {key}m6"
    return f"{th.transpose(key, 'M2')}m7 – {th.transpose(key, 'P5')}7 – {key}maj7"


def q_ii_v_i(rng, ex):
    minor = rng.random() < 0.5 if ex.get("mode") == "both" else ex.get("mode") == "minor"
    key = rng.choice(ex.get("keys", ["C", "F", "G", "Bb", "D", "Eb", "A"]))
    right = _ii_v_i(key, minor)
    pool = [_ii_v_i(key, not minor), _ii_v_i(th.transpose(key, "P5"), minor), _ii_v_i(th.transpose(key, "P4"), minor),
            _ii_v_i(th.transpose(key, "M2"), minor)]
    ch, ans = _choices(rng, right, pool)
    return _q(L("ii_v_i_minor" if minor else "ii_v_i_major", key=key + ("m" if minor else "")), ch, ans)


def q_turnaround(rng, ex):
    key = rng.choice(["C", "F", "G", "Bb", "D"])
    I, ii, iii, V = key + "maj7", th.transpose(key, "M2") + "m7", th.transpose(key, "M3") + "m7", th.transpose(key, "P5") + "7"
    vi, VI = th.transpose(key, "M6") + "m7", th.transpose(key, "M6") + "7"
    forms = {"1": f"{I} – {vi} – {ii} – {V}", "3": f"{iii} – {VI} – {ii} – {V}",
             "x": f"{I} – {th.transpose(key, 'm3')}7 – {ii} – {th.tritone_sub(V)}"}
    which = rng.choice(["1", "3", "x"])
    pool = list(forms.values()) + [f"{I} – {ii} – {vi} – {V}", f"{ii} – {V} – {I} – {vi}"]
    ch, ans = _choices(rng, forms[which], pool)
    return _q(L(f"turnaround_{which}", key=key), ch, ans)


# ---------------------------------------------------------------- reading rhythm
FIGURES = ["w", "h", "q", "e", "s"]
DICTATION = ["q q q q", "h h", "e e e e q q", "q e e q e e", "q rq q rq", "h e e q", "e e rq e e rq", "q q h"]
SUMS = ["q e e", "h q", "e e e e", "q. e", "h e e", "q q rq", "e e q q", "s s s s q", "h.", "q rq e e"]


def _beats(x: float) -> dict:
    whole, frac = int(x), round(x - int(x), 3)
    return L("beats_n", n=f"{whole if whole else ''}{dict([(0.5, '½'), (0.25, '¼'), (0.75, '¾')]).get(frac, '')}" or "0",
             count=x)


def q_figure_value(rng, ex):
    """How long a note lasts: beats of one figure, how many small ones fit in a big one, or a short sum."""
    ask = rng.choice(ex.get("asks", ["beats", "fit", "sum"]))
    if ask == "beats":
        fig = rng.choice(FIGURES)
        dotted = fig in "hq" and rng.random() < 0.3
        val = rh.BEATS[fig] * (1.5 if dotted else 1)
        pool = [4, 2, 1, 0.5, 0.25, 3, 1.5, 0.75]
        ch, ans = _choices(rng, val, pool, label=_beats)
        return _q(L("figure_beats_dotted" if dotted else "figure_beats", fig=fig), ch, ans,
                  rhythm=dict(pattern=fig + ("." if dotted else "")))
    if ask == "fit":
        big, small = sorted(rng.sample(FIGURES, 2), key=lambda f: -rh.BEATS[f])
        n = int(rh.BEATS[big] / rh.BEATS[small])
        ch, ans = _choices(rng, n, [2, 3, 4, 8, 16, 6], label=lambda x: str(x))
        return _q(L("figure_fit", big=big, small=small), ch, ans)
    pat = rng.choice(SUMS)
    ch, ans = _choices(rng, rh.total_beats(pat), [1, 1.5, 2, 2.5, 3, 4], label=_beats)
    return _q(L("figure_sum"), ch, ans, rhythm=dict(pattern=pat))


def q_rhythm_dictation(rng, ex):
    """The app plays one bar; choose which of the written bars it was."""
    pool = ex.get("patterns") or DICTATION
    pat = rng.choice(pool)
    opts = rh.lookalikes(rng, pat, pool, n=min(4, len(set(pool))))
    ch = [dict(id=str(i), label=L("pattern", p=o), rhythm=dict(pattern=o)) for i, o in enumerate(opts)]
    return _q(L("rhythm_dictation"), ch, str(opts.index(pat)), hear_rhythm=dict(pattern=pat, bpm=float(ex.get("bpm", 70))))


# ---------------------------------------------------------------- the neck, note by note
def q_name_note(rng, ex):
    """A dot on the neck: what note is it?"""
    lo, hi = ex.get("frets", [0, 12])
    strings = ex.get("strings", [6, 5, 4, 3, 2, 1])
    naturals = ex.get("notes", "naturals") == "naturals"
    pool = [(s_, f) for s_ in strings for f in range(lo, hi + 1) if not naturals or th.plain_name(th.fret_pitch(s_, f)) in NATURALS]
    s_, f = rng.choice(pool)
    name = th.plain_name(th.fret_pitch(s_, f))
    names = NATURALS if naturals else NATURALS + ["C#", "Eb", "F#", "Ab", "Bb"]
    ch, ans = _choices(rng, name, names, label=lambda x: x)
    view_lo = max(0, min(lo, f - 2)) if hi - lo > 12 else lo
    return _fact(_q(L("name_note"), ch, ans,
              neck=dict(lo=view_lo, hi=max(hi, view_lo + 4), marks=[dict(string=s_, fret=f, text="?", kind="mark")])),
                 f"neck:{s_}:{f}", L("fact_neck", note=name, string=s_, fret=f))


# ---------------------------------------------------------------- reading standard notation
SHARPS = ["C#", "D#", "F#", "G#", "A#"]
FLATS = ["Db", "Eb", "Gb", "Ab", "Bb"]


def staff_target(rng, ex, last=None) -> tuple[int, int, int, bool]:
    """A position to read: (string, fret, pitch, spelled with flats). The pool is naturals or every note."""
    lo, hi = ex.get("frets", [0, 5])
    strings = ex.get("strings", [6, 5, 4, 3, 2, 1])
    naturals = ex.get("notes", "naturals") == "naturals"
    pool = [(s, f) for s in strings for f in range(lo, hi + 1)
            if not naturals or th.plain_name(th.fret_pitch(s, f)) in NATURALS]
    pool = [x for x in pool if th.fret_pitch(*x) != last] or pool        # never the same note twice in a row
    s, f = rng.choice(pool)
    return s, f, th.fret_pitch(s, f), (not naturals) and rng.random() < 0.5


def _staff(pitch: int, flats: bool) -> dict:
    n = th.staff_note(pitch, flats)
    return dict(step=n["step"], acc=n["acc"])


def q_read_note(rng, ex):
    """A note on the staff: what's its name?"""
    s, f, pitch, flats = staff_target(rng, ex)
    name = th.staff_note(pitch, flats)["name"]
    pool = NATURALS + (FLATS if flats else SHARPS) if ex.get("notes", "naturals") != "naturals" else NATURALS
    ch, ans = _choices(rng, name, pool, label=lambda x: x)
    return _fact(_q(L("read_note"), ch, ans, staff=[_staff(pitch, flats)], reveal=L("found_at", string=s, fret=f)),
                 f"read:{name}{pitch // 12 - 1}", L("fact_read", note=name))


STAFF_FACTS = [("staff_lines", ["4", "5", "6", "7"], "5"), ("staff_higher", ["higher", "lower", "louder", "longer"], "higher"),
               ("staff_clef", ["treble", "bass", "alto", "none"], "treble"),
               ("staff_ledger", ["bar", "beyond", "tempo", "string"], "beyond"),
               ("staff_eight", ["eight_bars", "octave_lower", "eight_notes", "fret_eight"], "octave_lower")]


def q_staff_fact(rng, ex):
    """How the staff works: lines, height, the clef, ledger lines and the small 8."""
    code, opts, right = rng.choice(STAFF_FACTS)
    ch, ans = _choices(rng, right, opts, label=lambda x: L(f"{code}_{x}") if not x.isdigit() else x)
    return _q(L(code), ch, ans)


# ---------------------------------------------------------------- harmonic function
FUNCTION = {1: "tonic", 3: "tonic", 6: "tonic", 2: "subdominant", 4: "subdominant", 5: "dominant", 7: "dominant"}
MAJOR_KEYS = ["C", "G", "D", "A", "E", "F", "Bb"]
MINOR_KEYS = ["A", "E", "D", "B", "G", "C"]


def _minor_name(mode: str) -> str:
    return "natural_minor" if mode == "minor" else "major"


def _voiced(root: int, quality: str) -> list[int]:
    """A chord to listen to: the root low, then the triad close above it."""
    ivs = th.CHORDS[quality][1]
    return [root - 12] + [root + th.INTERVALS[iv][1] for iv in ivs]


def q_function(rng, ex):
    """Tonic (home), subdominant (away) or dominant (tension) for a chord of the key."""
    key = rng.choice(ex.get("keys", MAJOR_KEYS))
    hz = th.harmonize(key, "major")
    c = rng.choice(hz)
    by_name = rng.random() < 0.5
    ch, ans = _choices(rng, FUNCTION[c["degree"]], ["tonic", "subdominant", "dominant"], n=3, label=lambda x: L(f"fn_{x}"))
    return _q(L("function_of", key=key, chord=c["symbol"] if by_name else c["roman"]), ch, ans)


def q_hear_degree(rng, ex):
    """The tonic chord, then another chord of the key: which degree is it?"""
    mode = ex.get("mode", "major")
    hz = th.harmonize("C", _minor_name(mode))
    degrees = ex.get("degrees", [1, 4, 5])
    d = rng.choice(degrees)
    tonic = rng.randint(52, 59)
    seq = [_voiced(tonic, hz[0]["quality"])]
    c = hz[d - 1]
    r = tonic + (th.pc(c["notes"][0]) - th.pc(hz[0]["notes"][0])) % 12
    if r > 60:
        r -= 12
    seq.append(_voiced(r, c["quality"]))
    ch, ans = _choices(rng, c["roman"], [hz[k - 1]["roman"] for k in degrees], n=min(4, len(degrees)), label=lambda x: x)
    return _fact(_q(L("hear_degree_minor" if mode == "minor" else "hear_degree"), ch, ans, play_chords=seq),
                 f"degree_ear:{mode}:{c['roman']}", L("fact_degree", roman=c["roman"]))


CADENCES = {"authentic": (5, 1), "plagal": (4, 1), "half": (2, 5), "deceptive": (5, 6)}


def q_cadence(rng, ex):
    """Name the cadence: V→I authentic, IV→I plagal, ending on V half, V→vi deceptive. With `ear`, you hear it."""
    key = rng.choice(ex.get("keys", MAJOR_KEYS))
    name = rng.choice(list(CADENCES))
    a, b = CADENCES[name]
    if name == "half":
        a = rng.choice([1, 2, 4])
    hz = th.harmonize(key, "major")
    sym = lambda k: hz[k - 1]["symbol"] + ("7" if k == 5 and hz[k - 1]["quality"] == "maj" else "")
    ch, ans = _choices(rng, name, list(CADENCES), label=lambda x: L(f"cad_{x}"))
    if ex.get("ear"):
        tonic = rng.randint(52, 59)
        off = lambda k: (th.pc(hz[k - 1]["notes"][0]) - th.pc(key)) % 12
        chord_at = lambda k: _voiced(tonic + off(k) - (12 if off(k) > 6 else 0), hz[k - 1]["quality"])
        return _fact(_q(L("cadence_ear"), ch, ans, play_chords=[chord_at(1), chord_at(a), chord_at(b)]),
                     f"cadence_ear:{name}", L(f"cad_{name}"))
    return _q(L("cadence_name", key=key, a=sym(a), b=sym(b)), ch, ans)


def _simple(note: str) -> str:
    """No double sharps or flats in a chord symbol (E## → F#)."""
    return th.plain_name(th.pc(note)) if abs(th.parse_note(note)[1]) > 1 else note


def q_secondary(rng, ex):
    """V7 of a chord of the key: the dominant seventh a fifth above it, or where a dominant wants to go."""
    key = rng.choice(ex.get("keys", MAJOR_KEYS))
    hz = th.harmonize(key, "major")
    target = rng.choice([hz[k] for k in (1, 2, 3, 4, 5)])           # ii iii IV V vi
    dom = _simple(th.transpose(target["notes"][0], "P5")) + "7"
    if rng.random() < 0.5:
        pool = [_simple(th.transpose(c["notes"][0], "P5")) + "7" for c in hz[:6]] + [c["notes"][0] + "7" for c in hz[:6]]
        ch, ans = _choices(rng, dom, pool, label=lambda x: x)
        return _q(L("secondary_of", key=key, roman=target["roman"], chord=target["symbol"]), ch, ans)
    ch, ans = _choices(rng, target["symbol"], [c["symbol"] for c in hz[:6]], label=lambda x: x)
    return _q(L("secondary_goes", key=key, chord=dom), ch, ans)


BORROWED = {"iv": 3, "bVII": 6, "bVI": 5, "bIII": 2}


def q_borrowed(rng, ex):
    """Chords borrowed from the parallel minor: iv, ♭VII, ♭VI, ♭III."""
    key = rng.choice(ex.get("keys", MAJOR_KEYS))
    roman_ = rng.choice(list(BORROWED))
    minor = th.harmonize(key, "natural_minor")
    major = th.harmonize(key, "major")
    k = BORROWED[roman_]
    right = minor[k]["symbol"]
    pool = [right, major[k]["symbol"], major[(k + 1) % 7]["symbol"], minor[(k + 2) % 7]["symbol"], major[(k + 3) % 7]["symbol"]]
    ch, ans = _choices(rng, right, pool, label=lambda x: x)
    return _q(L("borrowed_which", key=key, roman=roman_), ch, ans)


PROGRESSIONS = {"major": ["I–V–vi–IV", "I–IV–V–I", "ii–V–I", "I–vi–IV–V", "vi–IV–I–V"],
                "minor": ["i–VI–III–VII", "i–iv–v–i", "i–VII–VI–VII", "i–iv–VII–III"]}


def q_progression(rng, ex):
    """Chords in a key → the degrees they are (the progressions half the songs you know are made of)."""
    mode = rng.choice(ex.get("modes", ["major", "minor"]))
    key = rng.choice(MAJOR_KEYS if mode == "major" else MINOR_KEYS)
    hz = th.harmonize(key, _minor_name(mode))
    romans = [c["roman"] for c in hz]
    prog = rng.choice(PROGRESSIONS[mode])
    chords = [hz[romans.index(r)]["symbol"] for r in prog.split("–")]
    ch, ans = _choices(rng, prog, PROGRESSIONS[mode], label=lambda x: x)
    return _q(L("progression_of", key=key + ("m" if mode == "minor" else ""), chords=" – ".join(chords)), ch, ans)


# ---------------------------------------------------------------- technique
# (question, its options, the right one): the text lives in quiz.tech_<question> and quiz.tech_<question>_<option>
TECHNIQUE = {
    "picking": [("economy", ["up", "down", "finger", "either"], "down"),
                ("third_sixteenth", ["down", "up", "muted", "hammer"], "down"),
                ("skip_care", ["silent", "upstrokes", "harder", "retune"], "silent"),
                ("rests_moving", ["noise", "direction", "rest", "no_need"], "direction"),
                ("motion", ["shoulder", "wrist", "fingers", "big"], "wrist")],
    "legato": [("strokes", ["one", "two", "three", "none"], "one"),
               ("hammer_where", ["middle", "behind", "on_top", "anywhere"], "behind"),
               ("pull_where", ["straight", "sideways", "away", "none"], "sideways"),
               ("enemy", ["ringing", "thick_pick", "metronome", "tuning"], "ringing"),
               ("volume", ["quieter", "even", "muted", "end"], "even")],
    "bends": [("whole_step", ["f8", "f9", "f10", "f7"], "f9"),
              ("half_step", ["f10", "f11", "f12", "f9"], "f11"),
              ("check", ["size", "compare", "no_need", "metronome"], "compare"),
              ("force", ["finger3", "wrist", "arm", "thumb"], "wrist"),
              ("vibrato", ["small_bends", "slide", "harmonic", "ghost"], "small_bends")],
    "tapping": [("tap_sounds", ["hammer", "bend", "mute", "upstroke"], "hammer"),
                ("middle_finger", ["stronger", "keep_pick", "brighter", "habit"], "keep_pick"),
                ("speed", ["max", "step_up", "no_click", "legato"], "step_up"),
                ("chug", ["vibrato", "palm_mute", "sweep", "slide"], "palm_mute"),
                ("sweep_notes", ["together", "separate", "muted", "bent"], "separate"),
                ("barre_finger", ["middle", "near_fret", "on_fret", "tip"], "near_fret")],
    "clean": [
              ("buzz", ["far_fret", "too_hard", "pick_soft", "tuning"], "far_fret"),
              ("dead_note", ["leaning", "too_close", "thumb_low", "new_strings"], "leaning"),
              ("on_fret", ["muted", "sharp", "louder", "fine"], "muted"),
              ("order", ["fret_first", "together", "pick_first", "either"], "fret_first"),
              ("stuck", ["slow_isolate", "faster", "skip", "whole_again"], "slow_isolate")],
    "metal": [
              ("pm_place", ["bridge", "neck", "pickup", "middle"], "bridge"),
              ("gallop", ["e_ss", "ss_e", "eee", "dotted"], "e_ss"),
              ("downpick", ["weight", "only_fast", "quieter", "bends"], "weight"),
              ("tritone", ["f6", "f5", "f7", "f4"], "f6"),
              ("pinch", ["thumb", "bend", "tap", "slide"], "thumb"),
              ("tremolo", ["wrist", "arm", "fingers", "legato"], "wrist")],
    "flamenco": [
              ("rasgueo", ["fan", "pick", "thumb_only", "palm"], "fan"),
              ("andalusian", ["am_g_f_e", "am_dm_e", "c_g_am_f", "e_a_b"], "am_g_f_e"),
              ("picado", ["i_m", "thumb", "pima", "pick"], "i_m"),
              ("phrygian_dom", ["gsharp", "fsharp", "dsharp", "bflat"], "gsharp"),
              ("compas12", ["accents", "even", "waltz", "fours"], "accents"),
              ("golpe", ["ring_plate", "thumb_bass", "palm_body", "pick_tap"], "ring_plate"),
              ("apagado", ["release", "lift_far", "harder", "next_chord"], "release"),
              ("index_up", ["to_fourth", "all_six", "bass_only", "silent"], "to_fourth")],
    "flamenco_harmony": [
              ("degrees_down", ["down", "up", "fifths", "random"], "down"),
              ("resolution", ["f_e", "g_e", "am_e", "b7_e"], "f_e"),
              ("por_medio", ["dm_c_bb_a", "am_g_f_e", "d_c_b_a", "gm_f_e_d"], "dm_c_bb_a"),
              ("secondary", ["c7", "g7", "b7", "e7"], "c7"),
              ("half_cadence", ["g_c", "f_e", "dm_e", "am_e"], "g_c")],
    "palos": [
              ("solea_beats", ["b12", "b8", "b5", "b4"], "b12"),
              ("siguiriya", ["five_uneven", "twelve_even", "eight", "free"], "five_uneven"),
              ("tangos", ["eight", "twelve", "five", "six"], "eight"),
              ("alegrias", ["major", "mode_e", "minor_only", "free"], "major"),
              ("por_medio_palo", ["siguiriya", "alegrias", "farruca", "zapateado"], "siguiriya"),
              ("from12", ["on_12", "on_1", "on_6", "on_10"], "on_12")],
    "rock": [
              ("boogie", ["fifth_sixth", "octave", "third", "seventh"], "fifth_sixth"),
              ("power_chord", ["root_fifth", "root_third", "triad", "seventh"], "root_fifth"),
              ("blue_note", ["b5", "b3", "b7", "b2"], "b5"),
              ("stop", ["both_hands", "let_ring", "louder", "slower"], "both_hands"),
              ("call_response", ["question", "faster", "same", "random"], "question")],
    "tango": [
              ("marcato", ["four", "two", "three", "off"], "four"),
              ("sincopa", ["anticipate", "delay", "triplet", "silence"], "anticipate"),
              ("milonga", ["332", "44", "2222", "333"], "332"),
              ("dominant", ["e7", "g", "dm", "f"], "e7"),
              ("arrastre", ["drag", "staccato", "bend", "harmonic"], "drag")],
}


def q_technique(rng, ex):
    """How the hands do it: picking, legato, bends, tapping (or a mix of topics)."""
    topics = ex.get("topics") or list(TECHNIQUE)
    code, opts, right = rng.choice([f for tp in topics for f in TECHNIQUE[tp]])
    ch, ans = _choices(rng, right, opts, label=lambda x: L(f"tech_{code}_{x}"))
    return _q(L(f"tech_{code}"), ch, ans)


# ---------------------------------------------------------------- key signatures
KEY_SIGNATURES = {"C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5, "F#": 6,
                  "F": -1, "Bb": -2, "Eb": -3, "Ab": -4, "Db": -5, "Gb": -6}   # + sharps, - flats


def _sig_label(n: int) -> dict:
    return L("keysig_none") if n == 0 else L("keysig_sharps" if n > 0 else "keysig_flats", count=abs(n))


def q_key_signature(rng, ex):
    """How many sharps or flats a major key has, or which major key a signature belongs to."""
    keys = ex.get("keys", list(KEY_SIGNATURES))
    key = rng.choice(keys)
    n = KEY_SIGNATURES[key]
    if rng.random() < 0.5:
        near = [m for m in range(-6, 7) if m != n and abs(m - n) <= 3]
        ch, ans = _choices(rng, n, near, label=_sig_label)
        return _fact(_q(L("keysig_count", key=key), ch, ans), f"keysig:{key}", key)
    ch, ans = _choices(rng, key, list(KEY_SIGNATURES))
    sig = f"{abs(n)} ♯" if n > 0 else f"{abs(n)} ♭" if n < 0 else "0 ♯/♭"
    return _fact(_q(L("keysig_key", sig=sig), ch, ans), f"keysig:{key}", key)


# ---------------------------------------------------------------- CAGED
def q_caged(rng, ex):
    """The order of the shapes, which chord a moved shape makes, and which string holds each root."""
    ask = rng.choice(ex.get("asks", ["next", "chord", "string"]))
    order = th.CAGED_ORDER
    if ask == "next":
        k = rng.randrange(5)
        ch, ans = _choices(rng, order[(k + 1) % 5], list(order), label=lambda x: L("shape_of", shape=x))
        return _q(L("caged_next", shape=order[k]), ch, ans)
    if ask == "chord":
        shape = rng.choice("EA")
        string, fret = th.CAGED[shape]["string"], rng.randint(1, 10)
        name = th.plain_name(th.fret_pitch(string, fret))
        ch, ans = _choices(rng, name, NATURALS + ["Bb", "Eb", "F#", "Ab", "C#"], label=lambda x: x)
        return _q(L("caged_chord", shape=shape, string=string, fret=fret), ch, ans)
    shape = rng.choice(order)
    ch, ans = _choices(rng, th.CAGED[shape]["string"], [6, 5, 4, 3], label=lambda x: L("string_n", n=x))
    return _q(L("caged_string", shape=shape), ch, ans)


# ---------------------------------------------------------------- what the theory notes said
def same_word(term: str | None, aliases) -> list[str]:
    """The term and the aliases that are forms of it (plurals: "interval", "intervals"), not synonyms
    ("tension" for "extension"): a blank must ask for the word the sentence really uses."""
    if not term:
        return []
    stem = term.lower()[:max(3, len(term) - 2)]
    return [term] + [a for a in aliases or [] if a.lower().startswith(stem)]


def _forms_re(forms) -> re.Pattern | None:
    forms = sorted({f for f in forms if f}, key=len, reverse=True)
    return re.compile(r"(?<![\w])(" + "|".join(re.escape(f) for f in forms) + r")(?![\w])", re.I) if forms else None


def theory_notes(lessons: list[dict]) -> tuple[tuple[str, str], ...]:
    """(exercise key, English 📖 note) of every exercise in these lessons."""
    return tuple((ex.get("from") or f"{ls['id']}/{ex['id']}", ex["theory"])
                 for ls in lessons for ex in ls["exercises"] if ex.get("theory") and ex.get("quiz") != "theory")


@lru_cache(maxsize=64)
def theory_pool(notes: tuple[tuple[str, str], ...]) -> tuple[list[tuple[str, str, str]], list[str]]:
    """(exercise key, English theory, glossary term) for every 📖 note that names a glossary term in
    English and in Spanish (so the blank works in both), and the terms they use."""
    from . import catalog
    terms, es = catalog.glossary()["terms"], catalog.translated_content("es")
    es_terms, es_theory = es.get("glossary", {}), es.get("ex_theory", {})
    pats = {tid: (_forms_re(same_word(g["term"], g.get("aliases"))),
                  _forms_re(same_word(es_terms.get(tid, {}).get("term"), es_terms.get(tid, {}).get("aliases"))))
            for tid, g in terms.items()}
    pool = []
    for key, en in notes:
        sp = es_theory.get(key, "")
        if not sp:
            continue
        found = [tid for tid, (pe, ps) in pats.items() if pe and ps and pe.search(en) and ps.search(sp)]
        pool += [(key, en, tid) for tid in found]
    return pool, sorted({tid for _, _, tid in pool})


# terms that could fill the same blank ("every minor scale" / "every minor pentatonic"): a wrong option
# always comes from another family, so exactly one choice fits
TERM_FAMILY = {
    **dict.fromkeys(["half_step", "whole_step", "interval", "octave", "tritone", "enharmonic"], "distance"),
    **dict.fromkeys(["scale", "major_scale", "pentatonic", "mode", "relative_minor", "diatonic"], "scale"),
    **dict.fromkeys(["triad", "seventh_chord", "slash_chord", "inversion", "voicing", "drop2", "shell", "extension"], "chord"),
    **dict.fromkeys(["root", "degree", "chord_tone", "guide_tones", "dominant"], "role"),
    **dict.fromkeys(["ii_v_i", "turnaround", "roman_numeral"], "progression"),
    **dict.fromkeys(["approach_note", "enclosure", "voice_leading"], "line"),
}


def q_theory(rng, ex):
    """A sentence from a 📖 note of the level with one glossary term left blank: which word goes there?"""
    from . import catalog
    wanted = set(ex.get("lessons") or ())
    pool, used = theory_pool(theory_notes([ls for ls in catalog.all_lessons() if ls["id"] in wanted]))
    if not pool:
        raise QuizError("No theory notes to ask about")
    terms = catalog.glossary()["terms"]
    key, en, tid = rng.choice(pool)
    in_sentence = {t for k, e, t in pool if k == key}               # a term already in the sentence can't be a wrong option
    fam = TERM_FAMILY.get(tid, tid)
    fits = lambda t: t not in in_sentence and TERM_FAMILY.get(t, t) != fam
    others = [t for t in used if fits(t)]
    if len(others) < 3:
        others += [t for t in terms if fits(t) and t not in others]
    label = lambda x: L("term", id=x, en=terms[x]["term"])
    ch, ans = _choices(rng, tid, [tid] + others, label=label)
    g = terms[tid]
    return _q(L("theory_cloze", key=key, en=en, term=tid, term_en=g["term"], aliases_en=same_word(g["term"], g.get("aliases"))[1:]), ch, ans)


QUIZ = {f.__name__[2:]: f for f in [q_theory, q_name_note, q_technique, q_key_signature, q_function, q_hear_degree, q_cadence, q_secondary, q_borrowed, q_progression, q_caged, q_read_note, q_staff_fact, q_figure_value, q_rhythm_dictation, q_tritone_sub, q_shared_tones, q_ii_v_i, q_turnaround,q_interval_frets, q_interval_notes, q_interval_flip, q_chord_degree, q_interval_ear, q_enharmonic, q_half_step, q_tab_read, q_open_string,
                                     q_scale_degree, q_relative_minor, q_hear_quality, q_mode_color, q_chord_tones,
                                     q_chord_formula, q_inversion, q_roman, q_pentatonic, q_symmetric, q_bebop, q_altered,
                                     q_guide_tones, q_drop, q_extension, q_voice_lead]}


# ---------------------------------------------------------------- pick on the fretboard
def pick_item(rng, ex) -> dict:
    lo, hi = ex.get("frets", [0, 12])
    strings = ex.get("strings", [6, 5, 4, 3, 2, 1])
    what = ex["pick"]
    if what == "note":
        note = rng.choice(ex.get("notes", NATURALS))
        want = {th.pc(note)}
        prompt, mode = L("pick_note", note=note, lo=lo, hi=hi), "all"
    elif what == "degree":
        key = rng.choice(ex.get("keys", KEYS))
        sc = th.scale(key, ex.get("scale", "major"))
        deg = rng.choice([s for s in sc if s["degree"] in ex.get("degrees", ["1", "3", "5"])])
        want = {deg["pc"]}
        prompt, mode = L("pick_degree", degree=deg["degree"], key=key, note=deg["note"], lo=lo, hi=hi), "all"
    elif what == "chord":
        sym = rng.choice(ex.get("chords", ["C", "G", "D", "A", "E", "Am", "Em", "Dm"]))
        want = {t["pc"] for t in th.chord(sym)["tones"]}
        formula = " ".join(t["degree"] for t in th.chord(sym)["tones"])
        prompt = L("pick_chord", chord=sym, lo=lo, hi=hi) if formula in ("1 3 5", "1 b3 5") else L("pick_formula", chord=sym, formula=formula, lo=lo, hi=hi)
        mode = "pcs"
    elif what == "interval":                        # from a marked note, the exact note an interval above it
        iv = rng.choice(ex.get("intervals", ["M3", "P4", "P5"]))
        s, f = rng.choice(strings), rng.randint(lo + 3, hi - 3)
        pitch = th.fret_pitch(s, f) + th.INTERVALS[iv][1]
        places = sorted((s2, f2) for s2 in range(1, 7) for f2 in range(f - 3, f + 4) if th.fret_pitch(s2, f2) == pitch)
        return dict(type="pick", prompt=L("pick_interval", iv=iv, note=th.plain_name(th.fret_pitch(s, f))), frets=[f - 3, f + 3],
                    strings=[6, 5, 4, 3, 2, 1], mode="pitch", want=[pitch], expected=[list(x) for x in places], need=1, root=[s, f])
    elif what == "scale":
        key = rng.choice(ex.get("keys", KEYS))
        name = ex.get("scale", "major")
        want = {s["pc"] for s in th.scale(key, name)}
        prompt, mode = L("pick_scale", key=key, scale=name, lo=lo, hi=hi), "all"
    elif what == "caged":                           # every chord tone inside one CAGED shape
        quality = ex.get("quality", "maj")
        for _ in range(50):
            root, shape = rng.choice(ex.get("keys", ROOTS)), rng.choice(ex.get("caged", th.CAGED_ORDER))
            try:
                c = th.caged(root, quality, shape)
                break
            except th.TheoryError:
                continue
        lo, hi = c["lo"], c["hi"]
        want = {t["pc"] for t in th.chord(th.chord_symbol(root, quality))["tones"]}
        prompt, mode = L("pick_caged", chord=th.chord_symbol(root, quality), shape=shape + ("m" if quality == "min" else ""),
                         string=th.CAGED[shape]["string"], fret=c["root_fret"]), "all"
        strings = [6, 5, 4, 3, 2, 1]
    elif what == "staff":                           # read the note, click it at the exact height (not an octave off)
        _, _, pitch, flats = staff_target(rng, ex)
        expected = sorted((s, f) for s in strings for f in range(lo, hi + 1) if th.fret_pitch(s, f) == pitch)
        return dict(type="pick", prompt=L("pick_staff", lo=lo, hi=hi), frets=[lo, hi], strings=strings, mode="pitch",
                    want=[pitch], expected=[list(x) for x in expected], need=1, staff=[_staff(pitch, flats)])
    else:
        raise QuizError(f"Unknown pick: {what}")
    expected = sorted((s, f) for s, f, _ in th.positions(want, lo, hi, tuple(strings)))
    return dict(type="pick", prompt=prompt, frets=[lo, hi], strings=strings, mode=mode, want=sorted(want),
                expected=[list(x) for x in expected], need=len(want) if mode == "pcs" else len(expected))


def _check_pick(item: dict, answer) -> bool:
    try:
        sel = {(int(s), int(f)) for s, f in answer}
    except (TypeError, ValueError):
        return False
    lo, hi = item["frets"]
    if any(not (lo <= f <= hi) or s not in item["strings"] for s, f in sel):
        return False
    pcs = {th.fret_pitch(s, f) % 12 for s, f in sel}
    if item["mode"] == "all":
        return sel == {tuple(x) for x in item["expected"]}
    if item["mode"] == "pitch":                      # one exact pitch: any string that has it counts
        return bool(sel) and all(th.fret_pitch(s, f) == item["want"][0] for s, f in sel)
    return pcs == set(item["want"])                      # every chord tone at least once, nothing else


# ---------------------------------------------------------------- tap a rhythm
def tap_items(rng, ex) -> list[dict]:
    """One bar per item, in order of the list and then at random, never the same bar twice in a row."""
    pats, n = list(ex["patterns"]), int(ex.get("count", len(ex["patterns"])))
    out, last = [], None
    for i in range(n):
        p = pats[i] if i < len(pats) else rng.choice([x for x in pats if x != last] or pats)
        last = p
        out.append(dict(type="tap", prompt=L("tap_prompt"), rhythm=dict(pattern=p, bpm=float(ex.get("bpm", 70)), beats=4)))
    return out


def _check_tap(item: dict, answer) -> dict:
    r = rh.grade_taps(item["rhythm"]["pattern"], item["rhythm"]["bpm"], answer if isinstance(answer, list) else [])
    return r


# ---------------------------------------------------------------- melodic echo
ECHO_RHYTHMS = [[1, 1, 2], [1, 0.5, 0.5, 2], [0.5, 0.5, 1, 2], [1, 1, 1, 1], [0.5, 0.5, 0.5, 0.5, 2], [1, 0.5, 0.5, 1, 1],
                [1.5, 0.5, 2], [0.5, 0.5, 1, 1, 1]]


def echo_phrase(rng, ex) -> dict:
    """A short phrase made up on the spot: a few notes of a scale in a fret window, stepping mostly by scale
    degree, with one of a handful of simple rhythms. It always ends on the root."""
    key, name = ex.get("key", "A"), ex.get("scale", "minor_pentatonic")
    lo, hi = ex.get("frets", [5, 8])
    pcs = {s["pc"] for s in th.scale(key, name)}
    ok = sorted(p for p in th._playable(lo, hi) if p % 12 in pcs)
    pool = [r for r in ECHO_RHYTHMS if len(r) <= int(ex.get("max_notes", 5))] or ECHO_RHYTHMS[:1]
    rhythm = rng.choice(pool)
    roots = [i for i, p in enumerate(ok) if p % 12 == th.pc(key)]
    i = rng.choice(roots)
    path = [i]
    for _ in range(len(rhythm) - 2):
        i = max(0, min(len(ok) - 1, i + rng.choice([-2, -1, -1, 1, 1, 2])))
        path.append(i)
    path.append(min(roots, key=lambda r: abs(r - path[-1])))         # home at the end
    t, phrase = 0.0, []
    for k, beats in zip(path, rhythm):
        phrase.append(dict(pitch=ok[k], start=t, beats=beats))
        t += beats
    names = " ".join(th.plain_name(p["pitch"]) for p in phrase)
    return dict(prompt=L("echo_prompt", count=len(phrase)), notes=[p["pitch"] for p in phrase], timed=phrase,
                reveal=L("echo_was", notes=names))


# ---------------------------------------------------------------- notes to play (graded by the listener)
def play_items(rng, ex) -> list[dict]:
    n = int(ex.get("count", 5))
    out = []
    if ex["kind"] == "find_note":
        lo, hi = ex.get("frets", [0, 12])
        strings = ex.get("strings", [6, 5])
        notes = ex.get("notes", NATURALS)
        combos = [(s, note) for s in strings for note in notes
                  if any(th.fret_pitch(s, f) % 12 == th.pc(note) for f in range(lo, hi + 1))]
        if not combos:
            raise QuizError("No note of the list fits those strings and frets")
        last = None
        while len(out) < n:
            s, note = rng.choice(combos)
            if (s, note) == last and len(combos) > 1:       # don't ask the same thing twice in a row
                continue
            last = (s, note)
            frets = [f for f in range(lo, hi + 1) if th.fret_pitch(s, f) % 12 == th.pc(note)]
            out.append(dict(prompt=L("find_note", note=note, string=s), notes=[th.fret_pitch(s, frets[0])],
                            reveal=L("found_at", string=s, fret=frets[0])))
    elif ex["kind"] == "echo":
        out.append(echo_phrase(rng, ex))
    elif ex["kind"] == "rhythm":                          # read the bars, play them on one open string
        pats, k = list(ex["patterns"]), int(ex.get("count", 4))
        idx = [i % len(pats) for i in range(k)] if ex.get("in_order") else [rng.randrange(len(pats)) for _ in range(k)]
        bars = [pats[i] for i in idx]
        pitch, timed = int(ex.get("pitch", 40)), []
        for i, p in enumerate(bars):
            timed += rh.timed(p, pitch, start=4.0 * i)
        out.append(dict(prompt=L("rhythm_play", count=len(bars), string=6), notes=[x["pitch"] for x in timed], timed=timed,
                        bars=bars, reveal=L("rhythm_bars", count=len(bars)),
                        marks=[ex["marks"][i] for i in idx] if ex.get("marks") else None))
    elif ex["kind"] == "read_play":                       # read it on the staff, play it at that exact height
        last = None
        for _ in range(n):
            s, f, pitch, flats = staff_target(rng, ex, last)
            last = pitch
            out.append(dict(prompt=L("read_play"), notes=[pitch], staff=[_staff(pitch, flats)],
                            reveal=L("read_was", note=th.staff_note(pitch, flats)["name"], string=s, fret=f)))
    elif ex["kind"] == "tone_row":
        lo, hi = ex.get("frets", [0, 12])
        row = list(range(12))
        rng.shuffle(row)
        ok = th._playable(lo, hi)
        prev = min(ok) + 7
        pitches = []
        for pc in row:
            prev = th._near({pc}, prev, ok)
            pitches.append(prev)
        for s, f, p in th._place(pitches, lo, hi):
            out.append(dict(prompt=L("row_note", note=th.plain_name(p)), notes=[p], reveal=L("found_at", string=s, fret=f)))
    else:
        pool = ex.get("intervals", ["M3", "P5", "P8"])
        while len(out) < n:
            iv = rng.choice(pool)
            s = rng.choice(ex.get("strings", [6, 5]))
            f = rng.randint(*ex.get("frets", [1, 7]))
            root = th.fret_pitch(s, f)
            name = th.plain_name(root)
            target = th.transpose(name, iv)
            out.append(dict(prompt=L("play_interval", root=name, string=s, fret=f, iv=iv), notes=[root, root + th.INTERVALS[iv][1]],
                            reveal=L("interval_is", root=name, iv=iv, note=target)))
    return out


# ---------------------------------------------------------------- the draw lifecycle
def draw(lid: str, ex: dict, need: float, seed: int | None = None) -> dict:
    """A fresh draw for an exercise → what the UI shows (answers stay here)."""
    rng = random.Random(seed if seed is not None else secrets.randbits(32))
    kind, n = ex["kind"], int(ex.get("count", 6))
    if kind == "quiz":
        types = ex["quiz"] if isinstance(ex["quiz"], list) else [ex["quiz"]]
        unknown = [t for t in types if t not in QUIZ]
        if unknown:
            raise QuizError(f"Unknown quiz: {', '.join(unknown)}")
        items = [QUIZ[types[i % len(types)]](rng, ex) for i in range(n)]
    elif kind == "pick":
        items = [pick_item(rng, ex) for _ in range(n)]
    elif kind == "tap":
        items = tap_items(rng, ex)
    elif kind in PLAY_KINDS:
        items = play_items(rng, ex)
        timed = [n for it in items for n in it.get("timed", [])]
        with _lock:
            _latest[_mine(lid, ex["id"])] = dict(notes=[p for it in items for p in it["notes"]], items=items, timed=timed)
        out = dict(kind=kind, items=[dict(prompt=it["prompt"], reveal=it["reveal"], notes=len(it["notes"]),
                                          **({"staff": it["staff"]} if it.get("staff") else {})) for it in items])
        if timed and kind == "echo":                      # the phrase the app plays for you to echo
            out.update(phrase=timed, bpm=float(ex.get("bpm", 80)))
        if kind == "rhythm":                              # the bars to read while you play (and how to pick them)
            out.update(bars=[b for it in items for b in it["bars"]], bpm=float(ex.get("bpm", 70)),
                       marks=[m for it in items for m in (it["marks"] or [])] or None)
        return out
    else:
        raise QuizError(f"Exercise kind '{kind}' isn't drawn")
    token = secrets.token_urlsafe(12)
    _keep(token, dict(lesson=lid, exercise=ex["id"], need=need, items=items, answers={}))
    return dict(kind=kind, token=token, items=[_public(it) for it in items])


def _public(it: dict) -> dict:
    """What the UI may see of a question: never the answer (a dictation doesn't say which choice it played)."""
    out = {k: v for k, v in it.items() if k not in ("answer", "expected", "want", "fact")}
    if "hear_rhythm" in out:
        out["hear_rhythm"] = {**out["hear_rhythm"], "pattern": None, "onsets": rh.onsets(it["hear_rhythm"]["pattern"])}
    return out


def check(token: str, index: int, answer) -> dict:
    """Checks one answer (once: changing it later doesn't count) → {correct, answer}."""
    with _lock:
        d = _draws.get(token)
        if d is None:
            raise QuizError("This quiz expired: start it again")
        if not 0 <= index < len(d["items"]):
            raise QuizError("No such question")
        it = d["items"][index]
        if it["type"] == "tap":                         # partial credit: the bar's accuracy
            r = _check_tap(it, answer)
            d["answers"].setdefault(index, r["accuracy"] / 100)
            return dict(correct=r["accuracy"] >= rh.PASS_ITEM, **r)
        ok = _check_pick(it, answer) if it["type"] == "pick" else str(answer) == it["answer"]
        first = index not in d["answers"]
        d["answers"].setdefault(index, ok)
        if first and it.get("fact"):                    # only the first answer counts, for weak spots too
            _facts_seen.setdefault(config.user_id(), []).append(dict(it["fact"], ok=ok, lesson=d["lesson"], exercise=d["exercise"]))
        if it["type"] == "pick":
            return dict(correct=ok, answer=it["expected"] if it["mode"] in ("all", "pitch") else it["want"], mode=it["mode"])
        return dict(correct=ok, answer=it["answer"], **({"reveal": it["reveal"]} if it.get("reveal") else {}))


def take_facts() -> list[dict]:
    """The facts answered since the last call ({key, label, ok, lesson, exercise}); progress records them."""
    with _lock:
        return _facts_seen.pop(config.user_id(), [])


def finish(token: str, asked_only: bool = False) -> dict:
    """Ends a quiz → {lesson, exercise, need, score, asked} (unanswered questions count as wrong). asked_only: score
    only the questions that were checked (a running drill you stop whenever you like, like the interval cycle)."""
    with _lock:
        d = _draws.pop(token, None)
    if d is None:
        raise QuizError("This quiz expired: start it again")
    right = sum(float(ok) for ok in d["answers"].values())
    total = len(d["answers"]) if asked_only else len(d["items"])
    return dict(lesson=d["lesson"], exercise=d["exercise"], need=d["need"], asked=len(d["answers"]),
                score=round(100 * right / total, 1) if total else 0.0)


# ---------------------------------------------------------------- variations and testing out
_variants: dict[tuple, dict] = {}                 # (user, lesson, exercise) → the variation shown last
_testout_ok: dict[tuple, bool] = {}               # (user, lesson) → its questions passed
TESTOUT_NEED, TESTOUT_PLAY_NEED = 85, 90


def make_variant(lid: str, ex: dict) -> dict | None:
    """Builds (and remembers) the exercise in another key or position; the listener uses it next."""
    from . import catalog

    v = catalog.variation(ex)
    if v is not None:
        with _lock:
            _variants[_mine(lid, ex["id"])] = v
    return v


def variant_of(lid: str, ex: dict) -> dict:
    with _lock:
        v = _variants.get(_mine(lid, ex["id"]))
    return v or make_variant(lid, ex) or ex


def testout_start(lid: str, lesson: dict, seed: int | None = None) -> dict:
    """A check to skip a lesson: two questions from each of its quizzes, then its last exercise to play at
    a higher bar. → {token, items, final, need, play_need}."""
    rng = random.Random(seed if seed is not None else secrets.randbits(32))
    answer = [e for e in lesson["exercises"] if e["kind"] in ANSWER_KINDS]
    played = [e for e in lesson["exercises"] if e["kind"] not in ANSWER_KINDS]
    items = []
    for e in answer:
        two = {**e, "count": 2}
        items += (_quiz_items(rng, two))
    out = dict(final=played[-1]["id"] if played else None, need=TESTOUT_NEED, play_need=TESTOUT_PLAY_NEED, token=None, items=[])
    with _lock:
        _testout_ok.pop(_mine(lid), None)
    if items:
        token = secrets.token_urlsafe(12)
        _keep(token, dict(lesson=lid, exercise="__testout__", need=TESTOUT_NEED, items=items, answers={}))
        out.update(token=token, items=[_public(it) for it in items])
    else:
        with _lock:
            _testout_ok[_mine(lid)] = True                       # nothing to answer: only the playing part
    return out


def _quiz_items(rng, ex) -> list[dict]:
    n = int(ex.get("count", 6))
    if ex["kind"] == "pick":
        return [pick_item(rng, ex) for _ in range(n)]
    if ex["kind"] == "tap":
        return tap_items(rng, ex)[:n]
    types = ex["quiz"] if isinstance(ex["quiz"], list) else [ex["quiz"]]
    return [QUIZ[types[i % len(types)]](rng, ex) for i in range(n)]


def testout_answered(lid: str, score: float) -> bool:
    ok = score >= TESTOUT_NEED
    with _lock:
        _testout_ok[_mine(lid)] = ok
    return ok


def testout_ready(lid: str) -> bool:
    with _lock:
        return _testout_ok.get(_mine(lid), False)


PLAY_KINDS = ("find_note", "play_interval", "tone_row", "echo", "rhythm", "read_play")
ANSWER_KINDS = ("quiz", "pick", "tap")
# the echo of the tools: A minor pentatonic around fret 5, at 80 BPM
TOOLS_ECHO = dict(id="echo", kind="echo", key="A", scale="minor_pentatonic", frets=[5, 8], bpm=80, count=1)


def keep_phrase(eid: str, timed: list[dict]) -> None:
    """A phrase drawn somewhere else (dictation.py), for the session that will listen to it."""
    with _lock:
        _latest[_mine("__tools__", eid)] = dict(notes=[n["pitch"] for n in timed], items=[], timed=timed)


def drawn_timed(lid: str, ex: dict) -> list[dict]:
    """The rhythm of the latest echo phrase (drawing one if the UI didn't)."""
    drawn_notes(lid, ex)
    with _lock:
        return list(_latest[_mine(lid, ex["id"])]["timed"])


def drawn_notes(lid: str, ex: dict) -> list[int]:
    """The notes of the latest draw of a play-it exercise (drawing one if the UI didn't)."""
    with _lock:
        got = _latest.get(_mine(lid, ex["id"]))
    if got is None:
        draw(lid, ex, ex.get("min", 80))
        with _lock:
            got = _latest[_mine(lid, ex["id"])]
    return list(got["notes"])
