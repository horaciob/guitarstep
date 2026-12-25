"""Live session: ties together the audio source, detector, follower and metronome.

Used by both the terminal (tui.py) and the web UI (gui/server.py): `run()` runs the
loop and `snapshot()` exposes the state (thread-safe).
"""
from __future__ import annotations

import queue
import threading
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

from . import config, groove, latency, takeclick, touch
from .audio_io import FileSource, Metronome, MicSource
from .core import Reference
from .plan import active_seconds
from .dsp import CHROMA_LEN, CHROMA_OFF, HOP, MIN_GAP, NFFT, PITCH_LEN, PITCH_OFF, Detector, Recorder, db, yin
from .follow import (BendFollower, FreeFollower, ImprovFollower, Judge, Memory, RiffFollower, TempoFollower, Trainer, WaitFollower, describe, fmt_dt,
                     group_events, min_repeat_gap, pass_score, snapshot_events)

PITCH_WIN, PITCH_STEP = 2048, 0.03   # continuous pitch (bend mode): window (samples) and step (s)


@dataclass
class LiveOptions:
    mode: str = "wait"               # wait | tempo | bend | improv | free | riff
    speed: float = 1.0
    device: str | int | None = None
    channel: int = 1
    output_device: str | int | None = None
    samplerate: int | None = None
    click: bool = True
    count_in: int | None = None
    latency_ms: float = 0.0
    gate_db: float = -50.0
    sensitivity: float = 1.0
    timing_tol: float = 0.06
    window: float = 0.2
    loop: bool = False
    trainer: bool = False
    speed_step: float = 0.05
    target: float = 90.0
    max_speed: float = 1.0
    legato: bool = True
    count_extras: bool = True        # False for charts: filler strums don't count
    transpose: int = 0
    simulate: Path | None = None
    fast: bool = False
    backing: bool = False            # bass & drums with the metronome (chord charts)
    memory: bool = False             # the tab is hidden bar by bar (follow.Memory)
    record: object | None = None     # recording.Record: the original recording under you, instead of the metronome
    hum_hz: int | None = None        # mains hum to filter out (50 / 60), from the signal check
    hold: float = 1.0                # bend mode: seconds to hold the target
    improv_key: str = "A"            # improv mode: the scale the notes are heard against
    improv_scale: str = "minor_pentatonic"
    chord_thr: float = 0.78          # how alike a strum and the chord must sound (measured for your guitar: ear.py)
    one: bool = False                # stop after the first judged strum (recording strums on purpose)
    save_dir: Path | None = field(default_factory=lambda: config.TAKES_DIR)


TIMED = ("tempo", "improv", "riff")        # modes that play on the metronome
IDLE_S = 15 * 60       # nobody has played for this long: it ends as if you had stopped it (all it hears stays in memory)


class LiveSession:
    def __init__(self, ref: Reference, opts: LiveOptions, src=None):
        """`src`: an input that is already open (e.g. a StreamSource fed by a browser)."""
        self.id = uuid.uuid4().hex         # tells its messages from another session's
        self.ref, self.opts, self.grid = ref, opts, ref.grid
        self.events = group_events(ref.notes)
        self.judge = Judge(opts.transpose, opts.chord_thr, name_shift=-ref.capo)
        self.remote = src is not None
        if src is not None:
            self.src = src
        elif opts.simulate:
            self.src = FileSource(opts.simulate, realtime=not opts.fast)
        else:
            self.src = MicSource(opts.device, opts.channel, opts.samplerate)
        self.sr = self.src.sr
        self.rec = Recorder(self.sr)
        # in fast passages, shrink the minimum onset gap and the re-detection filter
        gap = min_repeat_gap(self.events, opts.speed if opts.mode == "tempo" else 1.0)
        self.det = Detector(self.rec, opts.gate_db, opts.sensitivity,
                            min_gap=float(np.clip(0.6 * gap, 0.035, MIN_GAP)), legato=opts.legato)
        self.repeat_gap = float(np.clip(0.6 * gap, 0.04, 0.1))
        # with audio from a browser the clicks are scheduled here and played there (see self.follower.clicks)
        self.use_click = opts.mode in TIMED and opts.click and not opts.simulate
        self.pitch_pos = 0
        if opts.mode == "wait":
            self.follower = WaitFollower(self.events, self.judge, opts.loop)
        elif opts.mode == "improv":
            self.follower = ImprovFollower(self.events, self.judge, opts.speed, self.grid, opts.improv_key,
                                           opts.improv_scale, click=self.use_click)
        elif opts.mode == "riff":
            self.follower = RiffFollower(self.events, self.judge, 1.0, 0.2, self.grid, click=self.use_click, count_extras=False)
        elif opts.mode == "free":
            self.follower = FreeFollower(self.events, self.judge)
        elif opts.mode == "bend":
            src = ref.notes[0].glide_from
            self.follower = BendFollower(self.events, self.judge, src if src is not None else ref.notes[0].pitch - 2,
                                         hold=opts.hold)
        else:
            trainer = Trainer(opts.speed_step, opts.target, opts.max_speed) if opts.trainer else None
            self.follower = TempoFollower(self.events, self.judge, opts.speed, opts.window, self.grid,
                                          loop=opts.loop, trainer=trainer, count_in=opts.count_in,
                                          click=self.use_click, timing_tol=opts.timing_tol,
                                          count_extras=opts.count_extras)
            self.follower.capo = getattr(ref, "capo", 0) or 0
            self.follower.record = opts.record
        if opts.memory and opts.mode in ("wait", "tempo"):
            self.follower.memory = Memory(self.grid, self.events)
            self.follower.loop = True
        # analysis lag: detector frame + pitch window after the onset
        need = max(PITCH_OFF + PITCH_LEN, CHROMA_OFF + CHROMA_LEN / self.sr)
        self.analysis_lag = (NFFT + 2 * HOP) / self.sr + need
        self.lock = threading.RLock()
        self._stop = threading.Event()
        self.log: deque = deque(maxlen=12)
        self.last: dict | None = None
        self.now = 0.0
        self.hum = None                    # built in run(), once the input's sample rate is known
        self.note_times: list[float] = []     # every detection, for the playing time
        self.judged_at: float | None = None   # when the first judged note was played (input clock)
        self.running = False
        self.report: dict | None = None
        self.take: Path | None = None         # where what was heard is, once it's saved
        self.error: str | None = None
        self.error_code: str | None = None    # its text in the page (errors.<code>)
        self.started = datetime.now()

    # ------------------------------------------------------------ control
    def stop(self) -> None:
        self._stop.set()

    def _say(self, msg: dict | None, t: float, on_message=None) -> None:
        if not msg:
            return
        self.last = msg
        self.log.append((round(t, 2), msg))
        if on_message:
            on_message(t, msg)

    def run(self, on_update=None, on_message=None) -> dict:
        """Main loop (blocking). `on_update()` is called ~20 times per second;
        `on_message(t, msg)` for every judgment message."""
        f, det, rec, src = self.follower, self.det, self.rec, self.src
        from .signalcheck import hum_filter
        self.hum = hum_filter(self.sr, self.opts.hum_hz)
        lat = self.opts.latency_ms / 1000
        metro = None
        prev = None
        self.running = True
        try:
            src.start()
            if self.use_click:
                f.schedule(1.0)  # 1 s for the audio to start, then the count-in
            if self.use_click and not self.remote:
                metro = Metronome(self.opts.output_device, src, f.clicks,
                                  backing=getattr(f, "backing", None) if self.opts.backing or self.opts.record else None,
                                  waves=self.opts.record.waves if self.opts.record else None)
            if metro:
                metro.start()
            last_ui = 0.0
            ended = False
            while not ended and not self._stop.is_set():
                try:
                    blk = src.q.get(timeout=0.05)
                except queue.Empty:
                    blk = np.zeros(0, np.float32)
                with self.lock:
                    while blk is not None:
                        if self.hum is not None:
                            blk = self.hum(blk)
                        rec.append(blk)
                        det.update_level(blk)
                        try:
                            blk = src.q.get_nowait()
                        except queue.Empty:
                            break
                    if blk is None:
                        ended = True
                    self.now = rec.n / self.sr
                    for d in det.process():
                        d.t -= lat
                        self.note_times.append(d.t)
                        if prev and d.midi is not None and prev.midi is not None and not d.legato \
                                and round(d.midi) == round(prev.midi) and d.t - prev.t < self.repeat_gap \
                                and d.db <= prev.db + 1:
                            continue  # the same note still ringing, detected again
                        prev = d
                        if f.mode in TIMED and f.t0 is None:
                            f.start(d.t)  # no metronome: your first note sets the start
                        said = f.on_detection(d)
                        if said and self.judged_at is None:
                            self.judged_at = d.t
                        self._say(said, d.t, on_message)
                    if f.mode == "bend":
                        for t, m in self._pitch_frames(lat):
                            self._say(f.on_pitch(t, m), t, on_message)
                    # on the last block all the audio has been analyzed
                    horizon = self.now - lat - (0 if ended else self.analysis_lag)
                    self._say(f.tick(horizon if not ended else self.now + 10), self.now, on_message)
                    if f.done and not self.opts.one:
                        ended = True
                    if not self.opts.simulate and self.now - (self.note_times[-1] if self.note_times else 0.0) > IDLE_S:
                        ended = True
                    if self.opts.one and self.judged_at is not None and self.now - self.judged_at > 1.7:
                        ended = True           # with what rang after the strum
                if on_update and (self.now - last_ui >= 0.05 or ended):
                    last_ui = self.now
                    on_update()
            if src.lost:
                gone = src.lost_error()
                if not rec.n:
                    raise gone
                self.error, self.error_code = str(gone), gone.code       # what you played before that counts
        except KeyboardInterrupt:  # Ctrl+C: finish normally (save the take and the report)
            pass
        except Exception as e:  # so the GUI can show it
            self.error, self.error_code = str(e), getattr(e, "code", None)
            raise
        finally:
            src.stop()
            if metro:
                metro.stop()
            self.running = False
        saved = None
        if not self.opts.simulate and self.opts.save_dir:
            saved = save_take(self.rec, self.opts.save_dir)
        if saved and self.use_click:
            # the clicks you heard, on the recording's clock (+ input latency: where your playing landed)
            end = self.rec.n / self.sr
            bpm = 60 / self.grid.beat_len(self.ref.notes[0].start)
            takeclick.save(saved, [(t + lat, a) for t, a in list(f.clicks) if 0 <= t + lat < end],
                           bpm=round(bpm * self.opts.speed, 1),
                           final_bpm=round(bpm * getattr(f, "speed", self.opts.speed), 1),
                           band=[(t + lat, k) for t, k in (f.backing if str(self.ref.path).startswith("chart:") else []) if 0 <= t + lat < end])
        with self.lock:
            self.report = self.build_report(saved)
        self.take = saved
        if saved:
            rec.data = np.zeros(0, np.float32)     # an hour is 700 MB, and it's on the disk
        return self.report

    def heard(self, start: float, end: float) -> np.ndarray:
        """A stretch of what was heard (seconds), when the session is over; nothing if its take was deleted."""
        a, b = max(0, int(start * self.sr)), max(0, int(end * self.sr))
        if self.take is None:
            return self.rec.audio()[a:b]
        import soundfile as sf
        try:
            return sf.read(self.take, start=a, stop=b, dtype="float32")[0]
        except (OSError, sf.SoundFileError):
            return np.zeros(0, np.float32)

    def _pitch_frames(self, lat: float) -> list[tuple[float, float | None]]:
        """Pitch every PITCH_STEP seconds of new audio (None when quiet or unclear)."""
        out = []
        step = int(PITCH_STEP * self.sr)
        while self.pitch_pos + PITCH_WIN <= self.rec.n:
            x = self.rec.data[self.pitch_pos:self.pitch_pos + PITCH_WIN]
            m = None
            if db(x) > self.opts.gate_db + 6:
                mm, conf = yin(x, self.sr, thresh=0.15)
                if mm is not None and conf >= 0.8:
                    m = mm + self.opts.transpose
            out.append(((self.pitch_pos + PITCH_WIN) / self.sr - lat, m))
            self.pitch_pos += step
        return out

    # ------------------------------------------------------------ state
    def snapshot(self, before: int = 6, after: int = 14) -> dict:
        with self.lock:
            f, evs = self.follower, self.events
            k = min(f.k, len(evs) - 1)
            lo, hi = max(0, k - before), min(len(evs), k + after)
            judged = [e for e in evs if e.status != "pending"]
            good = sum(e.status in ("ok", "octave") for e in judged)
            countdown = f.countdown(self.now) if f.mode in TIMED else None
            pos = f.position(self.now) if f.mode in TIMED else None
            bar, beat = self.grid.bar_of(evs[k].time)
            return dict(
                running=self.running, mode=f.mode, source=self.src.name,
                speed=getattr(f, "speed", 1.0), now=round(self.now, 2),
                level_db=round(self.det.level_db, 1), peak=round(self.det.peak, 3),
                clip=self.det.peak >= 0.98, gate_db=self.opts.gate_db, tuning=self.judge.tuning(),
                k=f.k, total=len(evs), bar=bar, beat=round(beat, 2),
                pos=None if pos is None else round(pos, 3),
                memory=f.memory.view() if getattr(f, "memory", None) else None,
                lane=[dict(i=i, label=e.label(), status=e.status, errors=e.errors, detail=e.detail, tab=e.tab,
                           pitches=e.pitches, time=round(e.time, 3), current=i == f.k,
                           dt=None if e.dt is None else round(e.dt * 1000)) for i, e in enumerate(evs[lo:hi], lo)],
                waiting_first=f.mode in TIMED and f.t0 is None, countdown=countdown,
                last=self.last, log=list(self.log),
                stats=dict(judged=len(judged), pct=round(100 * good / len(judged)) if judged else None,
                           errors=sum(e.status in ("wrong", "missed") or e.errors > 0 for e in judged),
                           extras=len(getattr(f, "extras", []))),
                passes=list(f.passes), error=self.error, error_code=self.error_code, done=self.report is not None,
                improv=self._improv_now() if f.mode == "improv" else None,
            )

    def _ref_now(self) -> float | None:
        f = self.follower
        if f.t0 is None:
            return None
        return f.ref_time(self.now)

    def _improv_now(self) -> dict:
        """The chord you're over now and the next one, and what your notes were so far."""
        f, ref_t = self.follower, self._ref_now()
        chord = f.chord_at(ref_t) if ref_t is not None else f.events[0].label()
        nxt = next((e.label() for e in f.events if ref_t is not None and e.time > ref_t + 0.05 and e.label() != chord), None)
        counts = {k: sum(n["cls"] == k for n in f.notes) for k in ("chord", "scale", "outside")}
        return dict(chord=chord, next=nxt, key=f.key, scale=f.scale, counts=counts)

    def _improv_report(self, saved: Path | None) -> dict:
        from . import improv

        f = self.follower
        ref_now = self._ref_now()
        end = f.section_end if ref_now is None else min(f.section_end, ref_now)
        beats = max(0.0, self.grid.beat_pos(end) - self.grid.beat_pos(f.bar0))
        summary = improv.report(f.notes, self.grid, beats)
        summary.update(key=f.key, scale=f.scale, judged=len(f.notes), played_s=active_seconds(self.note_times))
        return dict(kind="live", mode="improv", speed=self.opts.speed,
                    reference=dict(name=self.ref.name, path=self.ref.path, track=self.ref.track),
                    date=self.started.isoformat(timespec="seconds"), summary=summary, passes=[], issues=[], bars=[],
                    notes=[dict(t=round(n["t"], 3), midi=n["midi"], cls=n["cls"], chord=n["chord"]) for n in f.notes[:2000]],
                    take=str(saved) if saved else None, take_info=takeclick.info(saved) if saved else None,
                    overflows=self.src.overflows, simulated=bool(self.opts.simulate))

    def _free_report(self, saved: Path | None) -> dict:
        from . import dictation

        f = self.follower
        got = dictation.grade([e.pitches[0] for e in self.events], [n["midi"] for n in f.notes])
        summary = dict(events=len(self.events), judged=len(self.events) if f.notes else 0, score=got["score"] if f.notes else None,
                       played_s=active_seconds(self.note_times))
        return dict(kind="live", mode="free", speed=1.0, reference=dict(name=self.ref.name, path=self.ref.path, track=self.ref.track),
                    date=self.started.isoformat(timespec="seconds"), summary=summary, dictation=got, passes=[], issues=[], bars=[],
                    take=str(saved) if saved else None, take_info=None, overflows=self.src.overflows, simulated=bool(self.opts.simulate))

    def build_report(self, saved: Path | None) -> dict:
        f, grid, opts = self.follower, self.grid, self.opts
        if f.mode == "riff":
            n = len(f.notes)
            return dict(kind="live", mode="riff", speed=1.0, reference=dict(name=self.ref.name, path=self.ref.path, track=None),
                        date=self.started.isoformat(timespec="seconds"), summary=dict(events=n, judged=n, score=None, played_s=active_seconds(self.note_times)),
                        passes=[], issues=[], bars=[], take=str(saved) if saved else None, take_info=takeclick.info(saved) if saved else None,
                        overflows=self.src.overflows, simulated=bool(self.opts.simulate))
        if f.mode == "free":
            return self._free_report(saved)
        if f.mode == "improv":
            return self._improv_report(saved)
        evs = self.events
        # pending events with failed attempts (wait mode, stopped before getting them) count as wrong
        judged = [e for e in evs if e.status != "pending" or e.errors]
        speed = getattr(f, "speed", 1.0)
        if not judged and f.history:  # stopped right after a pass ended: use the last one
            judged = [_Ev(**d) for d in f.history[-1]]
            speed = f.passes[-1].get("speed") or 1.0             # the trainer has moved on to the next one
        status = lambda e: "wrong" if e.status == "pending" else e.status
        first = sum(e.status in ("ok", "octave") for e in judged)
        dts = [e.dt for e in judged if e.dt is not None and e.status in ("ok", "octave")]
        issues = []
        for e in judged:
            bar, beat = grid.bar_of(e.time)
            base = dict(t=round(e.time, 3), bar=bar, beat=round(beat, 2), label=e.label(), beat_s=round(grid.beat_len(e.time), 3))
            if e.heard or f.mode == "tempo":           # where it is in the recording, to keep it if you say it was right
                at = e.heard[0] if e.heard else e.due + (e.dt or 0)
                base["at"] = round(max(0.0, at + opts.latency_ms / 1000), 3)
            if status(e) in ("wrong", "missed"):
                issues.append(dict(base, type=status(e), detail=e.detail, msg=f"{e.label()}: {describe(e.detail)}"))
            elif e.status == "fixed":
                issues.append(dict(base, type="fixed", detail=e.detail, attempts=e.errors,
                                   msg=f"{e.label()}: {e.errors} wrong attempt(s) before getting it "
                                       f"(last: {describe(e.detail)})"))
            elif f.mode == "tempo" and e.dt is not None and abs(e.dt) > opts.timing_tol:
                issues.append(dict(base, type="timing", msg=f"{e.label()}: {fmt_dt(e.dt)}",
                                   dt_ms=round(e.dt * 1000)))
        # bars: accumulated over every pass
        bars: dict[int, dict] = {}
        # the pass you were in; one that finished on its own is in the history already
        cut_short = not getattr(f, "finished", False) and any(e.status != "pending" for e in evs)
        all_passes = list(f.history) + ([snapshot_events(evs)] if cut_short else [])
        for p in all_passes:
            for e in p:
                if e["status"] == "pending":
                    continue
                b = grid.bar_index(e["time"])
                d = bars.setdefault(b, dict(bar=b, notes=0, errors=0, timing=0))
                d["notes"] += 1
                if e["status"] in ("wrong", "missed", "fixed") or e["errors"]:
                    d["errors"] += 1
                elif f.mode == "tempo" and e["dt"] is not None and abs(e["dt"]) > opts.timing_tol:
                    d["timing"] += 1
        extras = len(getattr(f, "extras", []))
        tun = self.judge.tuning()
        summary = dict(
            events=len(evs), judged=len(judged), first_try=first,
            first_try_pct=round(100 * first / len(judged), 1) if judged else None,
            fixed=sum(e.status == "fixed" for e in judged),
            wrong=sum(status(e) == "wrong" for e in judged),
            missed=sum(e.status == "missed" for e in judged), extras=extras,
            timing_mean_ms=round(1000 * float(np.mean(dts)), 1) if dts else None,
            timing_std_ms=round(1000 * float(np.std(dts)), 1) if dts else None,
            timing_ms=[round(1000 * x) for x in dts[:2000]] if f.mode == "tempo" else [],   # early (−) / late (+)
            tuning_cents=None if tun is None else round(tun, 1),
            score=None, played_s=active_seconds(self.note_times),
        )
        if f.mode == "tempo" and dts:
            rows = groove.timing_by_position(grid, [(e.time, e.dt) for e in judged
                                                    if e.dt is not None and e.status in ("ok", "octave")])
            summary["groove"] = dict(timing=rows, tip=groove.tip(rows), dynamics=None)
            summary["timing_verdict"] = latency.verdict([1000 * x for x in dts], latency.info().get("method"))
        if f.mode == "bend":
            summary["bend"] = bend_summary(judged)
        if any(e.status != "pending" for e in evs):
            summary["score"] = pass_score(judged, getattr(f, "pass_extras", 0) if f.mode == "tempo" else 0,
                                          opts.timing_tol)
        elif f.passes:
            summary["score"] = f.passes[-1]["score"]
        return dict(
            kind="live", mode=f.mode, speed=opts.speed, final_speed=getattr(f, "speed", None),
            reference=dict(name=self.ref.name, path=self.ref.path, track=self.ref.track),
            date=self.started.isoformat(timespec="seconds"), summary=summary, passes=list(f.passes),
            issues=issues, bars=[bars[b] for b in sorted(bars)],
            memory=f.memory.view() if getattr(f, "memory", None) else None,
            touch=self._touch(all_passes), strumming=self._strumming(),
            take=str(saved) if saved else None, take_info=takeclick.info(saved) if saved else None,
            audio=str(saved or opts.simulate or "") or None, spans=self._spans(judged, speed) if saved or opts.simulate else [],
            overflows=self.src.overflows,
            simulated=bool(opts.simulate),
        )

    def _touch(self, passes: list[list[dict]]) -> dict | None:
        """Loudness, palm mutes and strings left sounding (touch.py), over every pass."""
        if self.follower.mode not in ("wait", "tempo") or self.opts.one:
            return None
        whole = [p for p in passes if len(p) == len(self.events)]
        return touch.report(self.events, whole, self.grid, self.ref.notes, self.rec.audio(), self.sr, [p + self.ref.capo for p in self.ref.tuning],
                            -self.opts.transpose, self.opts.latency_ms / 1000)

    def _strumming(self) -> dict | None:
        f = self.follower
        if f.mode != "tempo" or not self.ref.strum:
            return None
        by_pass: dict[int, list] = {}
        for k, t in f.strokes:
            if f.bar0 - 0.1 <= t < f.section_end - 0.1:
                by_pass.setdefault(k, []).append(t)
        return touch.strumming(list(by_pass.values()), self.grid, self.ref.strum, self.ref.swing)

    def _spans(self, judged, speed: float) -> list[dict]:
        """Where each bar of the last pass is in the recording: [{bar, from, to (seconds of the take), speed}]."""
        if self.follower.mode not in ("tempo", "wait"):
            return []
        g, lat, end = self.grid, self.opts.latency_ms / 1000, self.rec.n / self.sr
        bars: dict[int, list] = {}
        for e in judged:
            bars.setdefault(g.bar_index(e.time), []).append(e)
        out = []
        for b, evs in sorted(bars.items()):
            if self.follower.mode == "tempo":
                a = evs[0].due - (evs[0].time - g.bar_time(b)) / speed
                z = a + (g.bar_time(b + 1) - g.bar_time(b)) / speed
            else:                                     # at your pace: from the first note you tried to the last
                heard = [e.heard for e in evs if e.heard]
                if not heard:
                    continue
                a, z = min(h[0] for h in heard) - 0.1, max(h[1] for h in heard) + 0.8
            a, z = max(0.0, a + lat), min(end, z + lat)
            if z - a > 0.1:
                out.append({"bar": b, "from": round(a, 3), "to": round(z, 3), "speed": speed})
        return out


def bend_summary(judged) -> dict | None:
    """Where your held bends land on average, and your average vibrato."""
    held = [e.detail for e in judged if e.status == "ok" and e.detail and "cents" in e.detail]
    if not held:
        return None
    vib = [d for d in held if d.get("kind") == "bend_vib"]
    return dict(n=len(held), mean_cents=round(float(np.mean([d["cents"] for d in held]))),
                vib_n=len(vib), width=round(float(np.mean([d["width"] for d in vib]))) if vib else None,
                rate=round(float(np.mean([d["rate"] for d in vib])), 1) if vib else None)


class _Ev:
    """Event rebuilt from a pass history (for the report)."""

    def __init__(self, time, label, status, errors, detail, dt, due=0.0, heard=None):
        self.due, self.heard = due, heard
        self.time, self._label, self.status, self.errors, self.detail, self.dt = time, label, status, errors, detail, dt

    def label(self) -> str:
        return self._label


def save_take(rec: Recorder, folder: Path) -> Path | None:
    import soundfile as sf

    if rec.n < rec.sr:
        return None
    path = folder / f"take-{datetime.now():%Y%m%d-%H%M%S}.wav"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        sf.write(path, rec.audio(), rec.sr)
    except (OSError, sf.SoundFileError):          # no space left: what you played still counts
        path.unlink(missing_ok=True)
        return None
    return path
