"""The chord judge, fitted to your guitar. Its threshold was set with synthesized strums; here it's measured with
strums of yours whose chord is known: the ones you record on purpose (right chords and wrong ones), and the ones you
say it got wrong ("I played it right"). They stay in strums/<guitar>/<chord asked>/<chord played>-….wav, the layout
of `guitarr judge-check`."""
from __future__ import annotations

import re
import shutil
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import catalog, config, guitars, quota
from .errors import CodedError

OK, OTHER = "ok", "_other"                    # _other: what isn't a chord of the dictionary (kept to study it)
MAX_CLIPS = 300
MIN_RIGHT, MIN_WRONG = 6, 4                   # with fewer, a threshold would be a guess
THRESHOLDS = [round(0.66 + 0.01 * k, 2) for k in range(23)]          # 0.66 … 0.88
BEFORE, AFTER = 0.25, 1.6                     # what's kept around a strum (s)
# asked → played. Twice right and once wrong: the swaps are the hard ones (major for minor, two notes in common)
SCRIPT = [(c, c) for c in ("Em", "Am", "E", "A", "D", "G", "C", "Dm")] * 2 + [
    ("Em", "E"), ("E", "Em"), ("Am", "A"), ("A", "Am"), ("D", "Dm"), ("Dm", "D"), ("G", "Em"), ("C", "Am")]


def folder(gid: str | None = None) -> Path:
    return config.HOME / "strums" / (gid or guitars.active_id())


def clips() -> list[tuple[str, str, Path]]:
    """[(asked, played, file)] of the guitar in use."""
    out = []
    for p in sorted(folder().glob("*/*.wav")):
        played = p.stem.rsplit("-", 1)[0]
        if p.parent.name != OTHER:
            out.append((_chord(p.parent.name), _chord(p.parent.name if played == OK else played), p))
    return out


# "/" can't be in a file name, and "#" reads badly in some tools
_file = lambda chord: chord.replace("#", "sharp").replace("/", "over")
_chord = lambda name: name.replace("sharp", "#").replace("over", "/")


def keep(asked: str, played: str, audio: np.ndarray, sr: int) -> Path:
    """Keeps a strum: `played` is what it really was."""
    import soundfile as sf

    n = len(list(folder().glob("*/*.wav")))
    if n >= MAX_CLIPS:
        raise CodedError("too_many_strums", f"You already have {MAX_CLIPS} strums of this guitar")
    quota.check(len(audio) * 2)
    if not re.fullmatch(r"[\w#/()+-]{1,20}", asked) or catalog.find_chord(asked) is None:
        asked, played = OTHER, re.sub(r"[^\w#+-]", "", asked)[:40] or "note"
    d = folder() / _file(asked)
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{OK if played == asked else _file(played)}-{datetime.now():%Y%m%d%H%M%S%f}.wav"
    sf.write(p, audio, sr)
    return p


def around(session, at: float) -> np.ndarray:
    """The strum of a session at `at` (seconds of its recording)."""
    return session.heard(at - BEFORE, at + AFTER)


@lru_cache(maxsize=2 * MAX_CLIPS)
def _heard(path: str, asked: str):
    """What the listener makes of a strum before judging it: (the chord's event, the detection), or None."""
    from .reference import RefOptions, load_reference
    from .session import LiveOptions, LiveSession

    ref = load_reference(RefOptions(chart=catalog.chart_from_chord(asked)), log=lambda m: None)
    s = LiveSession(ref, LiveOptions(mode="wait", simulate=Path(path), fast=True, legato=False, count_extras=False))
    first, judge = [], s.judge

    def spy(ev, det):
        first.append((ev, det))
        return judge(ev, det)
    s.follower.judge = _Spy(judge, spy)
    s.run()
    return first[0] if first else None


class _Spy:
    def __init__(self, judge, call):
        self._judge, self._call = judge, call

    def __call__(self, ev, det):
        return self._call(ev, det)

    def __getattr__(self, name):
        return getattr(self._judge, name)


def _score(heard: list, thr: float) -> dict:
    from .follow import Judge

    j = Judge(chord_thr=thr)
    said = [(asked == played, j(ev, det)[0] == "ok") for asked, played, (ev, det) in heard]
    right, wrong = [ok for same, ok in said if same], [ok for same, ok in said if not same]
    return dict(thr=thr, right=len(right), false_mistakes=right.count(False), wrong=len(wrong), caught=wrong.count(False))


def measure() -> dict:
    """How the judge does with your strums now, and with the threshold that suits them: a chord you played right and
    was marked wrong counts double (it's the mistake that makes you distrust it)."""
    rows = [(a, p, _heard(str(f), a)) for a, p, f in clips()]
    heard = [r for r in rows if r[2]]
    now = _score(heard, guitars.chord_thr())
    out = dict(strums=len(rows), silent=len(rows) - len(heard), now=now, best=None,
               need=dict(right=max(0, MIN_RIGHT - now["right"]), wrong=max(0, MIN_WRONG - now["wrong"])))
    if not any(out["need"].values()):
        cost = lambda s: 2 * s["false_mistakes"] + s["wrong"] - s["caught"]
        best = min((_score(heard, t) for t in THRESHOLDS), key=lambda s: (cost(s), abs(s["thr"] - guitars.CHORD_THR)))
        out["best"] = best if cost(best) < cost(now) else now
    return out


def fit() -> dict:
    """Uses the threshold that suits your strums. → {before, after}"""
    m = measure()
    if m["best"] is None:
        raise CodedError("few_strums", f"Record at least {MIN_RIGHT} right chords and {MIN_WRONG} wrong ones first")
    guitars.set_chord_thr(m["best"]["thr"])
    return dict(before=m["now"], after=m["best"])


def notes() -> dict | None:
    """The single-note judge with the notes you said it got wrong: how many it still misses, and what it hears instead.
    {n, right, heard: {octave | near | other | nothing: how many}, cents (how far off your notes are, when they agree)}"""
    from .core import NOTE_NAMES
    said, cents = [], []
    for p in sorted((folder() / OTHER).glob("*.wav")):
        m = re.fullmatch(r"([A-G]#?)(-?\d)", _chord(p.stem.rsplit("-", 1)[0]))
        if not m:
            continue                                  # two notes at once, or moved by a capo
        want = NOTE_NAMES.index(m[1]) + 12 * (int(m[2]) + 1)
        got = _heard_note(str(p), want)
        if got is None:
            said.append("nothing")
            continue
        res, midi = got
        off = None if midi is None else midi - want
        said.append("right" if res in ("ok", "octave") and (off is None or abs(off) < 1) else "octave" if off is not None and round(off) % 12 == 0
                    else "near" if off is not None and abs(off) < 1.5 else "other" if off is not None else "nothing")
        if off is not None and abs(off) < 1.5:
            cents.append(100 * off)
    if not said:
        return None
    lean = float(np.median(cents)) if len(cents) >= 3 else None
    return dict(n=len(said), right=said.count("right"), heard={k: said.count(k) for k in ("octave", "near", "other", "nothing") if k in said},
                cents=None if lean is None or abs(lean) < 15 else round(lean))


@lru_cache(maxsize=2 * MAX_CLIPS)
def _heard_note(path: str, want: int):
    """(what the judge says of the clip's loudest stroke, the pitch it heard), or None."""
    from .reference import load_note_sequence
    from .session import LiveOptions, LiveSession

    s = LiveSession(load_note_sequence([want]), LiveOptions(mode="wait", simulate=Path(path), fast=True, legato=False))
    heard, judge = [], s.judge

    def spy(ev, det):
        r = judge(ev, det)
        heard.append((det.db, r[0], det.midi))
        return r
    s.follower.judge = _Spy(judge, spy)
    s.run()
    return max(heard, key=lambda x: x[0])[1:] if heard else None


def forget(gid: str | None = None) -> None:
    shutil.rmtree(folder(gid), ignore_errors=True)


def view() -> dict:
    got = clips()
    other = len(list((folder() / OTHER).glob("*.wav")))
    done, script = [(a, p) for a, p, _ in got], []
    for a, p in SCRIPT:                                      # what's left to record, in order
        if (a, p) in done:
            done.remove((a, p))
        else:
            script.append(dict(asked=a, played=p))
    return dict(count=len(got), right=sum(a == p for a, p, _ in got), wrong=sum(a != p for a, p, _ in got), other=other, script=script,
                total=len(SCRIPT), thr=guitars.chord_thr(), default_thr=guitars.CHORD_THR, folder=None if config.user_id() else str(folder()))
