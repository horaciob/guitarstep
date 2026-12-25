"""Playing over the original recording. A song that is a recording already has its times; a score (MIDI, Guitar Pro…)
gets the recording you attach to it, and here it's found where each beat of the score is in it, whatever its tempo does
and even if it's in another key (tuned half a step down, for instance).

The files: recordings/<song file>/recording.<audio ext>, and beside it recording.json with
    {map: [[second of the score, second of the recording]…], semitones: what to raise the recording to match the score,
     quality: 0–1, file: its name, nudge_ms: your own correction}"""
from __future__ import annotations

import contextlib
import functools
import importlib.util
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from . import config, store
from .core import Reference
from .errors import CodedError

SR = 22050
FPS = 10.0                          # the search; then each beat is refined with the attacks
FINE = 100.0
LAG = 0.019                         # how late the attack detector sees an attack inside a mix (measured: tests/test_recording.py)
MAX_S = 15 * 60
SHIFTS = [0, -1, 1, -2, 2, -3, 3, -4, 4, -5, 5, 6]
POOR = 0.45                         # under this it isn't the same song, or another version of it
KEEP_CLIPS = 24
_lock = store.Lock("recordings")


# ---------------------------------------------------------------- finding the score in the recording
def _unit(c: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(c, axis=0, keepdims=True)
    return np.where(n > 1e-6, c / np.maximum(n, 1e-6), 1 / np.sqrt(12))


def _score_chroma(notes: list[tuple[float, float, int, float]], length: float) -> np.ndarray:
    c = np.zeros((12, int(length * FPS) + 1))
    for a, b, p, v in notes:
        i, j = int(a * FPS), max(int(a * FPS) + 1, int(b * FPS))
        c[p % 12, i:j] += v * np.exp(-np.arange(min(j, c.shape[1]) - i) / FPS / 1.5) if i < c.shape[1] else 0
    return c


def _dtw(score: np.ndarray, audio: np.ndarray):
    """(cost per step, path score→audio): the whole score, somewhere inside the recording."""
    import librosa
    if audio.shape[1] <= score.shape[1]:                  # librosa looks for the shorter one inside the longer one
        audio = np.pad(audio, ((0, 0), (0, score.shape[1] + 1 - audio.shape[1])))
    d, wp = librosa.sequence.dtw(X=_unit(score), Y=_unit(audio), metric="cosine", subseq=True,
                                 step_sizes_sigma=np.array([[1, 1], [1, 2], [2, 1]]), weights_mul=np.array([1.0, 1.0, 1.5]))
    end = wp[0]
    return float(d[end[0], end[1]]) / len(wp), wp[::-1]


def align(notes: list[tuple[float, float, int, float]], beats: np.ndarray, y: np.ndarray, sr: int = SR) -> dict:
    """`notes` of the score (start, end, pitch, how loud), its `beats`, and the recording (mono)."""
    import librosa

    end = max(n[1] for n in notes)
    lead = min(n[0] for n in notes)
    hop = int(round(sr / FPS))
    hop -= hop % 64
    fps = sr / hop
    chroma = librosa.feature.chroma_cqt(y=librosa.effects.harmonic(y, margin=2), sr=sr, hop_length=hop)
    score = _score_chroma([(a * fps / FPS, b * fps / FPS, p, v) for a, b, p, v in notes], (end + 0.5) * fps / FPS)
    score = score[:, int(lead * fps):]                    # rests before the first note aren't in the music
    half = lambda c: c[:, :c.shape[1] // 4 * 4].reshape(12, -1, 4).mean(axis=2)
    small_a, small_s = half(chroma), half(score)
    if small_a.shape[1] < small_s.shape[1] // 2 or small_s.shape[1] < 3:
        raise CodedError("recording_short", "The recording is much shorter than the song")
    # the recording sounds k semitones over the score: the score's chroma is raised by k to compare
    costs = {k: _dtw(np.roll(small_s, k, axis=0), small_a)[0] for k in SHIFTS}
    best = min(costs, key=lambda k: costs[k] + (0.0 if k == 0 else 0.004))
    cost, path = _dtw(np.roll(score, best, axis=0), chroma)
    s, inv = np.unique(path[:, 0], return_inverse=True)
    a = np.bincount(inv, weights=path[:, 1]) / np.bincount(inv)
    s_t, a_t = s / fps + lead, a / fps
    inside = beats[(beats >= s_t[0] - 0.05) & (beats <= s_t[-1] + 0.05)]
    if len(inside) < 2:
        inside = np.array([s_t[0], s_t[-1]])
    first = _ends(_smooth(np.interp(inside, s_t, a_t), inside), inside)
    fine = _refine(notes, inside, first, y, sr)
    return dict(map=[[round(float(u), 4), round(float(v), 4)] for u, v in zip(inside, fine)], semitones=-best, quality=round(max(0.0, 1 - 2 * cost), 3))


def _smooth(v: np.ndarray, at: np.ndarray, width: int = 9) -> np.ndarray:
    """A line fitted around each beat: a tempo that breathes stays, a jump of one frame doesn't."""
    out = v.copy()
    for i in range(len(v)):
        lo, hi = max(0, i - width // 2), min(len(v), i + width // 2 + 1)
        if hi - lo >= 3:
            p, q = np.polyfit(at[lo:hi], v[lo:hi], 1)
            out[i] = p * at[i] + q
    return out


def _ends(v: np.ndarray, at: np.ndarray, k: int = 6) -> np.ndarray:
    """The search can stretch the first and last beats into an intro or an ending that isn't in the score: there, the
    tempo of the beats next to them."""
    if len(v) >= 4 * k:
        a, b = np.polyfit(at[k:3 * k], v[k:3 * k], 1), np.polyfit(at[-3 * k:-k], v[-3 * k:-k], 1)
        v = np.r_[np.polyval(a, at[:k]) + v[k] - np.polyval(a, at[k]), v[k:-k], np.polyval(b, at[-k:]) + v[-k - 1] - np.polyval(b, at[-k - 1])]
    return v


def _refine(notes, beats: np.ndarray, guess: np.ndarray, y: np.ndarray, sr: int) -> np.ndarray:
    """Moves each beat to where the attacks of the recording fit the score's around it (±0.2 s)."""
    import librosa

    hop = int(sr / FINE)
    env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop, n_fft=1024, center=True)
    fps = sr / hop
    env = env / (np.percentile(env, 98) + 1e-9)
    env = np.clip(env, 0, 1.5)
    on = np.array(sorted({round(n[0], 3) for n in notes}))
    reach = int(0.2 * fps)
    steps = np.arange(-reach, reach + 1)
    fit = np.zeros((len(beats), len(steps)))               # how well each beat's surroundings fit, moved by each step
    for i in range(len(beats)):
        lo, hi = beats[max(0, i - 4)], beats[min(len(beats) - 1, i + 4)]
        near = on[(on >= lo - 0.01) & (on <= hi + 0.01)]
        if len(near) >= 3:
            at = np.interp(near, beats, guess) * fps
            row = np.interp(at[:, None] + steps[None, :], np.arange(len(env)), env, left=0, right=0).mean(axis=0)
            fit[i] = row - np.median(row)
    # the best way through all the beats: moving from one to the next costs, so a stretch that fits half a beat away
    # doesn't pull the music around it
    jump = 0.02 * np.abs(steps[:, None] - steps[None, :])
    total, back = fit[0] - 0.002 * np.abs(steps), np.zeros(fit.shape, int)
    for i in range(1, len(beats)):
        came = total[:, None] - jump
        back[i] = np.argmax(came, axis=0)
        total = came[back[i], np.arange(len(steps))] + fit[i] - 0.002 * np.abs(steps)
    k, out = int(np.argmax(total)), np.zeros(len(beats))
    for i in range(len(beats) - 1, -1, -1):
        out[i] = steps[k] / fps
        k = back[i][k]
    return np.maximum.accumulate(_smooth(guess + out, beats, 5) - LAG + 1e-4 * np.arange(len(beats)))


# ---------------------------------------------------------------- the score's clock and the recording's
class Clock:
    """Seconds of the score ↔ seconds of the recording. Without a table (the song is the recording) they're the same."""

    def __init__(self, table: list | None = None, nudge_s: float = 0.0):
        self.table = np.array(table, float).T if table else None
        self.nudge = nudge_s

    def to(self, t: float) -> float:
        return (t if self.table is None else _line(t, self.table[0], self.table[1])) + self.nudge

    def back(self, t: float) -> float:
        return t - self.nudge if self.table is None else _line(t - self.nudge, self.table[1], self.table[0])


def _line(x: float, u: np.ndarray, v: np.ndarray) -> float:
    """Interpolated, and beyond both ends at the tempo there."""
    k = min(8, len(u) - 1)
    if x < u[0]:
        return float(v[0] + (x - u[0]) * (v[k] - v[0]) / (u[k] - u[0]))
    if x > u[-1]:
        return float(v[-1] + (x - u[-1]) * (v[-1] - v[-1 - k]) / (u[-1] - u[-1 - k]))
    return float(np.interp(x, u, v))


def score_notes(path: Path, ref: Reference) -> list[tuple[float, float, int, float]]:
    """Every pitched instrument when the file has them (the recording is the whole band); else the part."""
    from .gp import GP_EXT
    from .reference import MIDI_EXT, _pretty
    out = []
    if path.suffix.lower() in MIDI_EXT | GP_EXT:
        from .band import _as_midi
        with _as_midi(path) as (midi, _):
            for i in _pretty(midi).instruments:
                if not i.is_drum:
                    out += [(n.start, n.end, n.pitch, (0.4 + n.velocity / 127) * (1.5 if n.pitch < 52 else 1.0)) for n in i.notes]
    return out or [(n.start, n.end, n.pitch, 1.0) for n in ref.notes]


# ---------------------------------------------------------------- what's kept
def folder(song: str) -> Path:
    return config.HOME / "recordings" / song


def files(song: str) -> list[Path]:
    d = folder(song)
    return sorted(p for p in d.iterdir() if p.name.startswith("recording.")) if d.is_dir() else []


def _own(song_file: Path) -> bool:
    from .reference import AUDIO_EXT
    return song_file.suffix.lower() in AUDIO_EXT


def path_of(song_file: Path) -> Path | None:
    """The song itself when it's a recording, or the one attached to it."""
    if _own(song_file):
        return song_file
    return next((p for p in files(song_file.name) if p.suffix != ".json"), None)


def _sync(song: str) -> dict:
    try:
        return json.loads((folder(song) / "recording.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def info(song_file: Path) -> dict:
    """What the page needs to know; `map` tells it where the tab is while the recording plays."""
    p, own = path_of(song_file), _own(song_file)
    s = {} if own else _sync(song_file.name)
    if p is None or not (own or s.get("map")):
        return dict(ready=False, own=False)
    return dict(ready=True, own=own, file=None if own else s.get("file"), map=s.get("map"), semitones=s.get("semitones", 0),
                quality=s.get("quality"), poor=not own and s.get("quality", 1) < POOR, nudge_ms=s.get("nudge_ms", 0),
                separable=separable(), separated=without_guitar(p).exists())


def attach(song_file: Path, ref: Reference, audio: Path, shown: str) -> dict:
    """Finds the score in `audio` and keeps it as the song's recording (it replaces the one there was)."""
    import librosa
    try:
        y, _ = librosa.load(str(audio), sr=SR, mono=True, duration=MAX_S)
    except Exception as e:                   # whatever is wrong inside the file
        raise CodedError("recording_unreadable", "That recording can't be read") from e
    if len(y) < 3 * SR or float(np.abs(y).max()) < 1e-3:
        raise CodedError("recording_unreadable", "That recording is empty or too short")
    g, notes = ref.grid, score_notes(song_file, ref)
    n = g.beat_pos(max(x[1] for x in notes))
    beats = np.array([g.beat_time(k) for k in range(0, int(n) + 2)])
    found = align(notes, beats, y)
    with _lock:
        d = folder(song_file.name)
        d.mkdir(parents=True, exist_ok=True)
        keep = d / f"recording{audio.suffix.lower()}"
        for p in files(song_file.name):
            if p != audio:
                p.unlink()
        audio.replace(keep)
        config.write_json(d / "recording.json", dict(found, file=shown, nudge_ms=0))
    return info(song_file)


def nudge(song_file: Path, ms: float) -> dict:
    with _lock:
        s = _sync(song_file.name)
        if not s:
            raise CodedError("no_recording", "This song has no recording")
        config.write_json(folder(song_file.name) / "recording.json", dict(s, nudge_ms=round(max(-500.0, min(500.0, ms)))))
    return info(song_file)


def remove(song: str) -> None:
    with _lock:
        shutil.rmtree(folder(song), ignore_errors=True)


# ---------------------------------------------------------------- without the guitar
def separable() -> bool:
    return importlib.util.find_spec("demucs") is not None


def without_guitar(p: Path) -> Path:
    from .reference import _separated
    return _separated(p)[1].with_name("no_guitar.wav")


def separate(p: Path) -> None:
    from .reference import separate_guitar
    if not separable():
        raise CodedError("no_demucs", "Taking the guitar out needs Demucs: pip install 'guitarr[separate]'")
    if not without_guitar(p).exists():
        separate_guitar(p, log=lambda m: None)


# ---------------------------------------------------------------- another speed, another key
def clip(p: Path, speed: float = 1.0, semitones: int = 0, start: float = 0.0, end: float | None = None, sr: int = 44100,
         mono: bool = False) -> Path:
    """A stretch of the recording at `speed` and `semitones` away, as a FLAC (cached): neither changes the other."""
    import librosa
    import soundfile as sf

    from .reference import file_hash
    out = config.CACHE_DIR / "clips" / f"{file_hash(p, 'clip-v2', round(speed, 3), semitones, round(start, 3), end and round(end, 3), sr, mono)}.flac"
    if out.exists():
        out.touch()
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    for old in sorted(out.parent.glob("*.flac"), key=lambda f: -f.stat().st_mtime)[KEEP_CLIPS:]:
        old.unlink(missing_ok=True)
    # always the same decoder: others start an MP3 some tens of ms earlier or later
    y, _ = librosa.load(str(p), sr=sr, mono=mono, offset=max(0.0, start), duration=min(MAX_S, (end or MAX_S) - max(0.0, start)))
    y = np.atleast_2d(y)
    if not y.size:
        y = np.zeros((1, sr // 10), np.float32)
    if abs(speed - 1) > 1e-3 or semitones:
        y = _stretch(y, sr, speed, semitones)
    n = min(y.shape[1] // 2, int(0.008 * sr))
    y[:, :n] *= np.linspace(0, 1, n)
    y[:, y.shape[1] - n:] *= np.linspace(1, 0, n)
    y /= max(1.0, float(np.abs(y).max()))
    with tempfile.NamedTemporaryFile(dir=out.parent, suffix=".part", delete=False) as f:
        part = Path(f.name)
    try:
        sf.write(str(part), y.T, sr, format="FLAC")
        part.replace(out)
    finally:
        part.unlink(missing_ok=True)
    return out


def _stretch(y: np.ndarray, sr: int, speed: float, semitones: int) -> np.ndarray:
    out, shifted = _stretched(y, sr, speed, semitones)
    late = int(round(_late(sr, speed) * sr)) if shifted else 0
    return np.roll(np.pad(out, ((0, 0), (0, abs(late)))), -late, axis=1)[:, :out.shape[1]].copy()


@functools.lru_cache(maxsize=64)
def _late(sr: int, speed: float) -> float:
    """How late (or early, negative) ffmpeg's stretching puts an attack: tens of ms when it's very slow, and it
    depends on its version, so it's measured with one."""
    y, n = np.zeros((1, 3 * sr), np.float32), np.arange(int(0.25 * sr))
    y[0, sr:sr + len(n)] = np.random.default_rng(0).standard_normal(len(n)) * np.exp(-n / (0.015 * sr)) * 0.3
    rise = lambda x: int(np.argmax(np.diff(np.convolve(np.abs(x), np.ones(sr // 400) / (sr // 400), "same")[::sr // 1000]))) * (sr // 1000)
    return (rise(_stretched(y, sr, speed, 0)[0][0]) - rise(y[0]) / speed) / sr


def _stretched(y: np.ndarray, sr: int, speed: float, semitones: int) -> tuple[np.ndarray, bool]:
    """The stretched audio, and whether its attacks are shifted (ffmpeg's; librosa leaves them around their place)."""
    import librosa
    import soundfile as sf
    want = int(round(y.shape[1] / speed))
    with tempfile.TemporaryDirectory() as d:
        a, b = Path(d) / "a.wav", Path(d) / "b.wav"
        sf.write(str(a), y.T, sr, subtype="FLOAT")
        with contextlib.suppress(OSError, subprocess.CalledProcessError):       # no ffmpeg, or one without this filter
            subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(a), "-af",
                            f"rubberband=tempo={speed:.6f}:pitch={2 ** (semitones / 12):.8f}:channels=together", "-c:a", "pcm_f32le", str(b)],
                           check=True, capture_output=True)
            return librosa.util.fix_length(sf.read(str(b), dtype="float32", always_2d=True)[0].T, size=want).copy(), True
    if semitones:
        y = librosa.effects.pitch_shift(y, sr=sr, n_steps=semitones)
    return librosa.util.fix_length(librosa.effects.time_stretch(y, rate=speed), size=want).copy(), False


class Record:
    """The recording a session plays under you: ready before it's needed at each speed of the trainer."""

    def __init__(self, p: Path, clock: Clock, semitones: int, sr: int, mono: bool, volume: float = 0.5):
        self.path, self.clock, self.semitones, self.sr, self.mono, self.volume = p, clock, semitones, sr, mono, volume
        self.clips: dict[str, tuple[float, Path]] = {}      # speed → (second of the recording it starts at, file)
        self.waves: dict[str, np.ndarray] = {}              # the same, for the speakers of this computer

    @staticmethod
    def key(speed: float) -> str:
        return f"rec:{speed:.3f}"

    def prepare(self, first: float, last: float, speed: float) -> None:
        """From second `first` to `last` of the score, at `speed`."""
        k = self.key(speed)
        if k in self.clips:
            return
        a, b = max(0.0, self.clock.to(first)), self.clock.to(last)
        f = clip(self.path, speed, self.semitones, a, max(a + 0.1, b), self.sr, self.mono)
        if self.mono:
            import soundfile as sf
            self.waves[k] = self.volume * sf.read(str(f), dtype="float32")[0]
        self.clips[k] = (a, f)

    def at(self, bar_start: float, first: float, speed: float) -> list[tuple[float, str]]:
        """When it plays for a pass that starts at `bar_start`; nothing if that speed isn't ready yet."""
        k = self.key(speed)
        return [(bar_start + (self.clips[k][0] - self.clock.to(first)) / speed, k)] if k in self.clips else []
