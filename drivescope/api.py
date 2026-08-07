"""FastAPI server: upload UI, single-file analyze, and multi-vehicle benchmarking."""
import asyncio
import os
import tempfile
import traceback
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, UploadFile, File, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .engine import analyze
from . import vehicle as vehicle_cfg
from . import vehicles as veh_reg
from . import benchmark as bench
from .cdl_parser import parse_cdl, preview_mapping
from .pedal_benchmark import load_catalog, list_metrics
from .json_util import json_safe
from .recording_open import recording_suffix, is_recording_file
from .uploads import stream_to_disk

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
app = FastAPI(title="DriveScope", version="0.3.1")
app.mount("/static", StaticFiles(directory=str(FRONTEND)), name="static")

RECORDING_EXTS = {".dat", ".mf4", ".mdf", ".mf3"}


@app.exception_handler(Exception)
async def unhandled_exception(request: Request, exc: Exception):
    if isinstance(exc, HTTPException):
        raise exc
    traceback.print_exc()
    return JSONResponse(status_code=500, content={"detail": str(exc)})


# ---- legacy global vehicle config (single profile) ----

@app.get("/api/vehicle")
def get_vehicle():
    return JSONResponse(vehicle_cfg.load())


@app.post("/api/vehicle")
async def set_vehicle(cfg: dict):
    return JSONResponse(vehicle_cfg.save(cfg))


# ---- vehicle registry (multi-vehicle) ----

@app.get("/api/vehicles")
def api_list_vehicles():
    return JSONResponse(veh_reg.list_vehicles())


@app.post("/api/vehicles")
async def api_create_vehicle(body: dict):
    name = body.get("name") or "Unnamed vehicle"
    return JSONResponse(veh_reg.create_vehicle(name, config=body.get("config"), notes=body.get("notes", "")))


@app.get("/api/vehicles/{vehicle_id}")
def api_get_vehicle(vehicle_id: str):
    v = veh_reg.get_vehicle(vehicle_id)
    if not v:
        raise HTTPException(404, "Vehicle not found")
    return JSONResponse(v)


@app.put("/api/vehicles/{vehicle_id}")
async def api_update_vehicle(vehicle_id: str, body: dict):
    try:
        return JSONResponse(veh_reg.update_vehicle(
            vehicle_id, name=body.get("name"), config=body.get("config"), notes=body.get("notes")))
    except KeyError:
        raise HTTPException(404, "Vehicle not found")


@app.delete("/api/vehicles/{vehicle_id}")
def api_delete_vehicle(vehicle_id: str):
    if not veh_reg.delete_vehicle(vehicle_id):
        raise HTTPException(404, "Vehicle not found")
    return JSONResponse({"ok": True})


@app.post("/api/vehicles/{vehicle_id}/cdl")
async def api_vehicle_cdl(vehicle_id: str, cdl: UploadFile = File(...)):
    try:
        content = await cdl.read()
        return JSONResponse(veh_reg.save_cdl(vehicle_id, content, cdl.filename or "channels.cdl"))
    except KeyError:
        raise HTTPException(404, "Vehicle not found")


# ---- benchmark sessions ----

@app.get("/api/pedal-benchmark/catalog")
def api_pedal_catalog():
    return JSONResponse(load_catalog())


@app.get("/api/pedal-benchmark/metrics")
def api_pedal_metrics():
    return JSONResponse(list_metrics())


@app.get("/api/benchmarks/{session_id}/pedal-benchmark")
def api_session_pedal_benchmark(session_id: str):
    try:
        return JSONResponse(bench.get_session_pedal_comparison(session_id))
    except KeyError:
        raise HTTPException(404, "Benchmark session not found")


@app.get("/api/benchmarks/{session_id}/vehicles/{session_vehicle_id}/recordings/{recording_id}/pedal-benchmark")
def api_recording_pedal_benchmark(session_id: str, session_vehicle_id: str, recording_id: str):
    result = bench.get_pedal_benchmark(session_id, session_vehicle_id, recording_id)
    if not result:
        raise HTTPException(404, "Pedal benchmark not found")
    return JSONResponse(result)


@app.get("/api/benchmarks")
def api_list_benchmarks():
    return JSONResponse(bench.list_sessions())


@app.post("/api/benchmarks")
async def api_create_benchmark(body: dict):
    name = body.get("name") or "Benchmark"
    return JSONResponse(bench.create_session(name, notes=body.get("notes", "")))


@app.get("/api/benchmarks/{session_id}")
def api_get_benchmark(session_id: str):
    try:
        return JSONResponse(bench.session_status(session_id))
    except KeyError:
        raise HTTPException(404, "Benchmark session not found")


@app.delete("/api/benchmarks/{session_id}")
def api_delete_benchmark(session_id: str):
    if not bench.delete_session(session_id):
        raise HTTPException(404, "Benchmark session not found")
    return JSONResponse({"ok": True})


@app.post("/api/benchmarks/{session_id}/vehicles")
async def api_bench_add_vehicle(session_id: str, body: dict):
    try:
        return JSONResponse(bench.add_vehicle_to_session(
            session_id, name=body.get("name") or "Vehicle", vehicle_id=body.get("vehicle_id")))
    except KeyError:
        raise HTTPException(404, "Benchmark session not found")
    except RuntimeError as e:
        raise HTTPException(409, str(e))


@app.patch("/api/benchmarks/{session_id}/vehicles/{session_vehicle_id}")
async def api_bench_link_vehicle(session_id: str, session_vehicle_id: str, body: dict):
    try:
        return JSONResponse(bench.link_vehicle_registry(
            session_id, session_vehicle_id, body.get("vehicle_id")))
    except KeyError:
        raise HTTPException(404, "Not found")
    except RuntimeError as e:
        raise HTTPException(409, str(e))


@app.delete("/api/benchmarks/{session_id}/vehicles/{session_vehicle_id}")
def api_bench_remove_vehicle(session_id: str, session_vehicle_id: str):
    try:
        return JSONResponse(bench.remove_vehicle_from_session(session_id, session_vehicle_id))
    except KeyError:
        raise HTTPException(404, "Not found")
    except RuntimeError as e:
        raise HTTPException(409, str(e))


@app.post("/api/benchmarks/{session_id}/vehicles/{session_vehicle_id}/recordings")
async def api_bench_upload_recording(
    session_id: str,
    session_vehicle_id: str,
    file: UploadFile = File(...),
):
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in RECORDING_EXTS:
        raise HTTPException(422, f"Unsupported file type '{ext}'. Use .dat or .mf4")
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=ext)
    tmp.close()
    try:
        await stream_to_disk(file, Path(tmp.name))
        rec = bench.add_recording(session_id, session_vehicle_id, file.filename or "recording.dat", Path(tmp.name))
        return JSONResponse(rec)
    except KeyError:
        raise HTTPException(404, "Session or vehicle not found")
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(422, f"Upload failed: {e}")
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


@app.delete("/api/benchmarks/{session_id}/vehicles/{session_vehicle_id}/recordings/{recording_id}")
def api_bench_remove_recording(session_id: str, session_vehicle_id: str, recording_id: str):
    try:
        return JSONResponse(bench.remove_recording(session_id, session_vehicle_id, recording_id))
    except KeyError:
        raise HTTPException(404, "Not found")
    except RuntimeError as e:
        raise HTTPException(409, str(e))


@app.post("/api/benchmarks/{session_id}/run")
def api_bench_run(session_id: str):
    try:
        return JSONResponse(bench.start_processing(session_id))
    except KeyError:
        raise HTTPException(404, "Benchmark session not found")
    except RuntimeError as e:
        raise HTTPException(409, str(e))


@app.get("/api/benchmarks/{session_id}/vehicles/{session_vehicle_id}/recordings/{recording_id}/result")
def api_bench_recording_result(session_id: str, session_vehicle_id: str, recording_id: str):
    result = bench.get_recording_result(session_id, session_vehicle_id, recording_id)
    if not result:
        raise HTTPException(404, "Result not found — recording may still be processing")
    return JSONResponse(result)


# ---- single-file analyze (streaming upload for large files) ----

@app.get("/", response_class=HTMLResponse)
def index():
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    css = (FRONTEND / "styles.css").read_text(encoding="utf-8")
    js = (FRONTEND / "app.js").read_text(encoding="utf-8")
    bench_js = (FRONTEND / "benchmark.js").read_text(encoding="utf-8")
    pedal_js = (FRONTEND / "pedal_charts.js").read_text(encoding="utf-8")
    html = html.replace('<link rel="stylesheet" href="/static/styles.css">', f"<style>\n{css}\n</style>")
    html = html.replace('<script src="/static/app.js"></script>', f"<script>\n{js}\n</script>")
    html = html.replace('<script src="/static/benchmark.js"></script>', f"<script>\n{bench_js}\n</script>")
    html = html.replace('<script src="/static/pedal_charts.js"></script>', f"<script>\n{pedal_js}\n</script>")
    return HTMLResponse(html, media_type="text/html; charset=utf-8")


@app.post("/api/channels/preview")
async def api_channels_preview(
    cdl: UploadFile = File(...),
    recording: Optional[UploadFile] = File(None),
):
    try:
        cdl_text = (await cdl.read()).decode("utf-8", errors="replace")
        mdf_channels: list[str] = []
        tmp_rec = None
        if recording and recording.filename:
            suffix = os.path.splitext(recording.filename)[1] or ".dat"
            tmp_rec = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
            tmp_rec.close()
            await stream_to_disk(recording, Path(tmp_rec.name))
            from asammdf import MDF
            mdf_channels = list(MDF(tmp_rec.name, channels=None).channels_db.keys())
        if not mdf_channels:
            cdl_data = parse_cdl(cdl_text, filename=cdl.filename or "upload.cdl")
            mdf_channels = list(cdl_data.get("channels") or [])
            for ch in (cdl_data.get("mappings") or {}).values():
                if ch not in mdf_channels:
                    mdf_channels.append(ch)
        result = preview_mapping(cdl_text, mdf_channels, filename=cdl.filename or "upload.cdl")
        result["cdl_file"] = cdl.filename
        result["n_mdf_channels"] = len(mdf_channels)
        return JSONResponse(json_safe(result))
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=422, detail=f"Could not parse CDL: {e}")
    finally:
        if tmp_rec:
            try:
                os.unlink(tmp_rec.name)
            except OSError:
                pass


@app.post("/api/analyze")
async def api_analyze(
    file: UploadFile = File(...),
    cdl: Optional[UploadFile] = File(None),
):
    fname = file.filename or ""
    if not is_recording_file(fname):
        raise HTTPException(
            status_code=422,
            detail="Upload a .dat or .mf4 recording file. "
                   "CDL files go in the 'Vehicle CDL' slot — not the main upload.",
        )
    suffix = recording_suffix(fname)
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
    tmp.close()
    tmp_cdl = None
    cdl_path = None
    try:
        size = await stream_to_disk(file, Path(tmp.name))
        if cdl and cdl.filename:
            tmp_cdl = tempfile.NamedTemporaryFile(delete=False, suffix=".cdl")
            tmp_cdl.close()
            await stream_to_disk(cdl, Path(tmp_cdl.name))
            cdl_path = tmp_cdl.name
        result = await asyncio.to_thread(analyze, path=tmp.name, cdl_path=cdl_path)
        result["file"] = fname or result["file"]
        result["size_bytes"] = size
        if cdl and cdl.filename:
            result["cdl_file"] = cdl.filename
        return JSONResponse(json_safe(result))
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=422, detail=f"Could not analyze file: {e}")
    finally:
        for p in (tmp.name, cdl_path):
            if p:
                try:
                    os.unlink(p)
                except OSError:
                    pass
