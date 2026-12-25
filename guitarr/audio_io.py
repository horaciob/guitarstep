"""Audio input/output: interface (sounddevice), simulated WAV input and metronome."""
from __future__ import annotations

import queue
import re
import sys
import threading
import time
import weakref
from pathlib import Path

import numpy as np

BLOCK = 256
# Device names that are NOT an audio interface (also matches Spanish-localized system names).
BUILTIN_HINTS = re.compile(r"macbook|built-?in|internal|micr[oó]fono|microphone|iphone|ipad|"
                           r"airpods|teams|zoom|blackhole|soundflower|aggregate|virtual", re.I)


STALL_S = 5.0          # an input that sends nothing for this long isn't there any more
_open: weakref.WeakSet = weakref.WeakSet()       # inputs and outputs in use
_ports = threading.RLock()                       # held while asking PortAudio: another request may be starting it again


class AudioError(Exception):
    """`code`: the text the page has for it (errors.<code>)."""

    def __init__(self, message: str, code: str = "audio"):
        super().__init__(message)
        self.code = code


def _sd(fresh: bool = False):
    """`fresh`: with what's plugged in now. PortAudio lists the devices when it starts, so it's started again; not while
    something is listening or sounding, which that would cut."""
    try:
        import sounddevice as sd
        if fresh:
            with _ports:
                if not _open:
                    if sd._initialized:
                        sd._terminate()
                    sd._initialize()
    except Exception as e:  # PortAudio not available
        raise AudioError(f"Could not open the audio system: {e}", "no_audio_system") from e
    return sd


def in_use() -> bool:
    return len(_open) > 0


def parse_device(d):
    if d is None or d == "":
        return None
    return int(d) if str(d).lstrip("-").isdigit() else d


def devices() -> dict:
    """What's plugged in now. Each one's `id` is what to save: its name, which stays when others come and go; its number
    in the list only when two have the same name."""
    with _ports:
        found = list(_sd(fresh=True).query_devices())
    ins, outs = [], []
    for i, d in enumerate(found):
        if d["max_input_channels"] > 0:
            ins.append(dict(index=i, name=d["name"], channels=d["max_input_channels"],
                            samplerate=int(d["default_samplerate"])))
        if d["max_output_channels"] > 0:
            outs.append(dict(index=i, name=d["name"], channels=d["max_output_channels"]))
    for ds in (ins, outs):
        names = [d["name"] for d in ds]
        for d in ds:
            d["id"] = d["name"] if names.count(d["name"]) == 1 else d["index"]
    return dict(inputs=ins, outputs=outs, suggested=suggest_input(ins))


def suggest_input(inputs: list[dict]) -> int | str | None:
    """The first input that looks like an audio interface (not the built-in microphone)."""
    for d in inputs:
        if not BUILTIN_HINTS.search(d["name"]):
            return d["id"]
    return None


def to_save(device, kind: str):
    """The `id` of a device given by its number (`kind`: "inputs" or "outputs"); a name stays as it is."""
    dev = parse_device(device)
    if not isinstance(dev, int):
        return dev
    try:
        return next((d["id"] for d in devices()[kind] if d["index"] == dev), dev)
    except AudioError:
        return dev


def list_devices() -> None:
    info = devices()
    print("Audio inputs (use --device N --channel C):\n")
    for d in info["inputs"]:
        star = "  ← looks like your interface" if d["id"] == info["suggested"] else ""
        print(f"  {d['index']:2d}  {d['name']:40s} {d['channels']} channels  {d['samplerate']} Hz{star}")
    print("\nOutputs (for the metronome, --output-device N):\n")
    for d in info["outputs"]:
        print(f"  {d['index']:2d}  {d['name']}")
    print("\nTip: `guitarr config --device N --channel C` saves it.")


class MicSource:
    def __init__(self, device, channel: int = 1, samplerate: int | None = None):
        dev = parse_device(device)
        self.q: queue.Queue = queue.Queue()
        self.adc0: float | None = None
        self.overflows = 0
        self.lost = False           # it stopped sending (unplugged): whoever listens gets the end of it
        self.heard_at = 0.0
        self._closed = threading.Event()
        ch = channel - 1

        def cb(indata, frames, t, status):
            self.heard_at = time.monotonic()
            if status.input_overflow:
                self.overflows += 1
            if self.adc0 is None:
                st = getattr(self, "stream", None)
                self.adc0 = t.inputBufferAdcTime or (t.currentTime - (st.latency if st else 0.0))
            self.q.put(indata[:, ch].copy())

        with _ports:
            sd = _sd(fresh=not isinstance(dev, int))        # a number is a place in the list we gave
            try:
                info = sd.query_devices(dev, "input")
            except (ValueError, sd.PortAudioError) as e:
                raise AudioError(f"Input device '{device}' not found. See: guitarr devices", "input_missing") from e
            if channel > info["max_input_channels"]:
                raise AudioError(f"'{info['name']}' has {info['max_input_channels']} inputs; "
                                 f"you asked for channel {channel}.", "bad_channel")
            self.sr = int(samplerate or info["default_samplerate"])
            self.name = info["name"]
            try:
                self.stream = sd.InputStream(device=dev, channels=channel, samplerate=self.sr,
                                             blocksize=BLOCK, dtype="float32", latency="low", callback=cb)
            except sd.PortAudioError as e:
                raise AudioError(f"Could not open '{self.name}': {e}", "input_failed") from e
            _open.add(self)

    def start(self):
        self.heard_at = time.monotonic()
        try:
            self.stream.start()
        except Exception as e:
            raise AudioError(f"Could not open '{self.name}': {e}", "input_failed") from e
        threading.Thread(target=self._watch, daemon=True).start()

    def _watch(self):
        while not self._closed.wait(0.5):
            if time.monotonic() - self.heard_at > STALL_S:
                self.lost = True
                self.q.put(None)
                return

    def lost_error(self) -> AudioError:
        return AudioError(f"No sound comes from '{self.name}' any more: check that it's plugged in.", "input_lost")

    def stop(self):
        self._closed.set()
        _close(self)


def _close(device) -> None:
    try:
        device.stream.stop()
        device.stream.close()
    except Exception:
        pass
    _open.discard(device)


class FileSource:
    """Plays a WAV as if it were the live input (to test without a guitar)."""
    lost = False

    def __init__(self, path: Path, realtime: bool = True):
        import soundfile as sf

        y, self.sr = sf.read(str(path), dtype="float32", always_2d=True)
        self.y = y.mean(axis=1)
        self.name = f"simulated: {Path(path).name}"
        self.realtime = realtime
        self.q: queue.Queue = queue.Queue()
        self.adc0 = 0.0
        self.overflows = 0
        self._stop = threading.Event()

    def start(self):
        def run():
            t_start = time.perf_counter()
            for i in range(0, len(self.y), BLOCK):
                if self._stop.is_set():
                    break
                self.q.put(self.y[i:i + BLOCK])
                if self.realtime:
                    lag = (i + BLOCK) / self.sr - (time.perf_counter() - t_start)
                    if lag > 0:
                        time.sleep(lag)
            self.q.put(np.zeros(int(self.sr * 0.6), np.float32))  # trailing silence
            self.q.put(None)

        threading.Thread(target=run, daemon=True).start()

    def stop(self):
        self._stop.set()


MAX_GAP_S = 120        # the longest silence a lost connection can leave (a session waits 10 s for it)


class StreamSource:
    """Audio pushed from elsewhere (a browser over a WebSocket) as if it were the live input.

    Each chunk carries the index of its first sample, so time is counted on the sender's
    audio clock: a lost chunk becomes silence instead of shifting everything after it."""
    lost = False

    def __init__(self, sr: int, name: str = "browser"):
        self.sr = int(sr)
        self.name = name
        self.q: queue.Queue = queue.Queue()
        self.adc0 = 0.0
        self.overflows = 0          # chunks lost on the way (filled with silence)
        self.n = 0                  # samples queued so far
        self._ended = False

    def push(self, start: int, samples: np.ndarray) -> None:
        if self._ended or start > self.n + MAX_GAP_S * self.sr:      # after hours of nothing: not a real place
            return
        if start > self.n:          # a gap: fill it so the clock stays right
            self.overflows += 1
            self.q.put(np.zeros(start - self.n, np.float32))
            self.n = start
        skip = self.n - start       # an overlap (resent chunk): drop what we already have
        if skip < len(samples):
            blk = np.nan_to_num(np.asarray(samples[skip:], np.float32))
            self.q.put(blk)
            self.n += len(blk)

    def end(self) -> None:
        if not self._ended:
            self._ended = True
            self.q.put(np.zeros(int(self.sr * 0.6), np.float32))  # trailing silence
            self.q.put(None)

    def start(self):
        pass

    def stop(self):
        self.end()


def output_rate(device) -> int:
    """The sample rate the metronome will play at."""
    dev = parse_device(device)
    with _ports:
        sd = _sd(fresh=not isinstance(dev, int))
        try:
            return int(sd.query_devices(dev, "output")["default_samplerate"])
        except (ValueError, sd.PortAudioError) as e:
            raise AudioError(f"Output device '{device}' not found.", "output_missing") from e


def names(device, output_device) -> tuple[str | None, str | None]:
    """The names of the input and of the metronome output (the system's when none is chosen)."""
    try:
        with _ports:
            sd = _sd()
            return sd.query_devices(parse_device(device), "input")["name"], sd.query_devices(parse_device(output_device), "output")["name"]
    except Exception:
        return None, None


class Metronome:
    """Clicks scheduled in input time (aligned with the ADC clock).

    `clicks` is a list of (time, accent) that can keep growing while it plays
    (for loops and speed changes). `tones` ({key: Hz}) replaces the two clicks: then each click's
    second field is a key of `tones`."""

    def __init__(self, device, src: MicSource, clicks: list[tuple[float, bool]], volume: float = 1.0,
                 backing: list[tuple[float, str]] | None = None, backing_volume: float = 0.5,
                 tones: dict | None = None, waves: dict | None = None):
        sd = _sd()
        dev = parse_device(device)
        try:
            info = sd.query_devices(dev, "output")
            sr = int(info["default_samplerate"])
        except (ValueError, sd.PortAudioError) as e:
            raise AudioError(f"Output device '{device}' not found.", "output_missing") from e
        nch = max(1, min(2, int(info.get("max_output_channels", 1) or 1)))   # both outputs (L and R) get the click
        self.sr, self.src = sr, src
        self.clicks = clicks
        self.idx = 0
        from .takeclick import click_waves, tone_waves
        self.wave = tone_waves(sr, tones, volume) if tones else click_waves(sr, volume)
        self.backing = backing if backing is not None else []
        self.bidx = 0
        self.sounds = BackingSounds(sr, backing_volume, waves)

        def mix(outdata, frames, lo, hi, items, start, wave_of):
            """Adds the items that sound in [lo, hi) and returns the first index still needed."""
            j, first = start, start
            while j < len(items) and items[j][0] < hi:
                ct, key = items[j]
                w = wave_of(key)
                off = int(round((ct - lo) * sr))
                a, b = max(0, off), min(frames, off + len(w))
                if b > a:
                    outdata[a:b, 0] += w[a - off:b - off]
                if ct + len(w) / sr < hi and first == j:
                    first = j + 1
                j += 1
            return first

        def cb(outdata, frames, t, status):
            outdata.fill(0)
            if self.src.adc0 is None:
                return
            st = getattr(self, "stream", None)
            dac = t.outputBufferDacTime or (t.currentTime + (st.latency if st else 0.0))
            lo = dac - self.src.adc0
            hi = lo + frames / sr
            self.idx = mix(outdata, frames, lo, hi, self.clicks, self.idx, self.wave.__getitem__)
            if self.backing:
                self.bidx = mix(outdata, frames, lo, hi, self.backing, self.bidx, self.sounds.get)
            if nch > 1:
                outdata[:, 1:] = outdata[:, :1]

        try:
            self.stream = sd.OutputStream(device=dev, channels=nch, samplerate=sr, blocksize=BLOCK,
                                          dtype="float32", latency="low", callback=cb)
        except sd.PortAudioError as e:
            raise AudioError(f"Could not open the metronome output: {e}", "output_failed") from e
        _open.add(self)

    def start(self):
        try:
            self.stream.start()
        except Exception as e:
            raise AudioError(f"Could not open the metronome output: {e}", "output_failed") from e

    def stop(self):
        _close(self)


class BackingSounds:
    """Synthesized drums and bass for the chart backing (made once per sound)."""

    def __init__(self, sr: int, volume: float = 0.5, waves: dict | None = None):
        """`waves`: sounds already made, at `sr` (the original recording, recording.py)."""
        self.sr, self.volume, self.cache, self.waves = sr, volume, {}, waves if waves is not None else {}

    def get(self, key: str) -> np.ndarray:
        if key in self.waves:
            return self.waves[key]
        w = self.cache.get(key)
        if w is None:
            w = self.cache[key] = (self.volume * self._make(key)).astype(np.float32)
        return w

    def _make(self, key: str) -> np.ndarray:
        sr, rng = self.sr, np.random.default_rng(7)
        if key == "kick":
            n = int(0.25 * sr); t = np.arange(n) / sr
            f = 45 + 75 * np.exp(-t / 0.03)
            return 0.9 * np.sin(2 * np.pi * np.cumsum(f) / sr) * np.exp(-t / 0.09)
        if key == "snare":
            n = int(0.18 * sr); t = np.arange(n) / sr
            noise = rng.standard_normal(n)
            noise = noise - np.convolve(noise, np.ones(4) / 4, mode="same")     # brighter
            return (0.35 * noise * np.exp(-t / 0.05) + 0.3 * np.sin(2 * np.pi * 185 * t) * np.exp(-t / 0.03))
        if key == "hat":
            n = int(0.05 * sr); t = np.arange(n) / sr
            noise = np.diff(rng.standard_normal(n + 1))
            return 0.12 * noise * np.exp(-t / 0.012)
        if key.startswith("bass:"):
            midi = int(key.split(":")[1])
            f = 440 * 2 ** ((midi - 69) / 12)
            n = int(0.7 * sr); t = np.arange(n) / sr
            env = np.minimum(1, t / 0.005) * np.exp(-t / 0.35)
            return 0.7 * env * (np.sin(2 * np.pi * f * t) + 0.35 * np.sin(4 * np.pi * f * t) + 0.12 * np.sin(6 * np.pi * f * t))
        return np.zeros(1)


def check_platform() -> str | None:
    if sys.platform != "darwin":
        return ("Note: metronome↔input sync is tested on macOS (CoreAudio). "
                "On other systems, calibrate the latency with `guitarr calibrate`.")
    return None
