"""Layered recordings (layers.py)."""
from __future__ import annotations

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import FileResponse, Response

from .. import catalog, latency, layers, quota, recording
from .common import _float, _int, _safe_name, fail, song_path

router = APIRouter()
MAX_UPLOAD = 130 * quota.MB


@router.get("/api/layers")
def layers_all():
    return layers.view()


@router.post("/api/layers")
def layers_new(body: dict):
    """{name, base: {kind: click | song | recording | chart, id, times}, bpm, beats_per_bar}"""
    b = body["base"] if isinstance(body.get("base"), dict) else {}
    kind, bpm, bpb = b.get("kind"), _float(body.get("bpm")), _int(body.get("beats_per_bar"))
    base = dict(kind=kind)
    if kind == "chart":
        c = _chart(str(b.get("id")))
        base.update(id=c["id"], times=max(1, min(8, _int(b.get("times")) or 2)))
        bpm, bpb = float(c["bpm"]), int(c.get("beats_per_bar") or 4)
    elif kind in ("song", "recording"):
        p = song_path(b.get("id") or "")
        base["id"] = _safe_name(b["id"])
        if kind == "recording" and not recording.info(p)["ready"]:
            fail(404, "no_recording", "This song has no recording")
        bpm = bpm or None
    return layers.create(body.get("name") or "", base, bpm, bpb)


def _chart(cid) -> dict:
    try:
        return catalog.get_chart(cid)
    except catalog.CatalogError as e:
        fail(404, e.code, str(e), e.params)


@router.get("/api/layers/{pid}")
def layers_get(pid: str):
    return layers.get(pid)


@router.put("/api/layers/{pid}")
def layers_update(pid: str, body: dict):
    return layers.update(pid, body)


@router.delete("/api/layers/{pid}")
def layers_remove(pid: str):
    layers.remove(pid)
    return layers.view()


@router.post("/api/layers/{pid}/tracks")
def track_add(pid: str, file: UploadFile = File(...), name: str = Form(""), at: float = Form(0.0), latency_ms: float = Form(0.0), input_name: str = Form("")):
    """`latency_ms`: what the browser says; what was measured with that input goes first."""
    if (file.size or 0) > MAX_UPLOAD:
        fail(400, "too_big", "That recording is too long")
    quota.check(file.size or 0)
    return layers.add(pid, file.file.read(), name, at, latency.for_browser(input_name, latency_ms))


@router.get("/api/layers/{pid}/tracks/{tid}")
def track_audio(pid: str, tid: str):
    return FileResponse(layers.file(pid, tid), media_type="audio/flac")


@router.delete("/api/layers/{pid}/tracks/{tid}")
def track_remove(pid: str, tid: str):
    return layers.remove_track(pid, tid)


@router.get("/api/charts/{cid}/band.wav")
def chart_band(cid: str, times: int = 2):
    return Response(layers.chart_band(_chart(cid), max(1, min(8, times))), media_type="audio/wav")
