"""FastAPI server: serves the upload UI and the /api/analyze endpoint."""
import tempfile, os, traceback
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from .engine import analyze
from . import vehicle as vehicle_cfg
from .cdl_parser import parse_cdl, preview_mapping

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
app = FastAPI(title="DriveScope", version="0.2.0")
app.mount("/static", StaticFiles(directory=str(FRONTEND)), name="static")


@app.get("/api/vehicle")
def get_vehicle():
    return JSONResponse(vehicle_cfg.load())


@app.post("/api/vehicle")
async def set_vehicle(cfg: dict):
    return JSONResponse(vehicle_cfg.save(cfg))


@app.get("/", response_class=HTMLResponse)
def index():
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    css = (FRONTEND / "styles.css").read_text(encoding="utf-8")
    js = (FRONTEND / "app.js").read_text(encoding="utf-8")
    # inline assets so the whole page is a single UTF-8 document (avoids static
    # files being served without charset=utf-8 on some platforms -> mojibake).
    html = html.replace('<link rel="stylesheet" href="/static/styles.css">', f"<style>\n{css}\n</style>")
    html = html.replace('<script src="/static/app.js"></script>', f"<script>\n{js}\n</script>")
    return HTMLResponse(html, media_type="text/html; charset=utf-8")


@app.post("/api/channels/preview")
async def api_channels_preview(
    cdl: UploadFile = File(...),
    recording: Optional[UploadFile] = File(None),
):
    """Parse a .cdl file and preview signal assignments (optionally against a recording)."""
    try:
        cdl_text = (await cdl.read()).decode("utf-8", errors="replace")
        mdf_channels: list[str] = []
        tmp_rec = None
        if recording and recording.filename:
            suffix = os.path.splitext(recording.filename)[1] or ".dat"
            tmp_rec = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
            tmp_rec.write(await recording.read())
            tmp_rec.flush()
            tmp_rec.close()
            from asammdf import MDF
            mdf_channels = list(MDF(tmp_rec.name, channels=None).channels_db.keys())
        if not mdf_channels:
            # Parse CDL channel list for preview without recording
            cdl_data = parse_cdl(cdl_text, filename=cdl.filename or "upload.cdl")
            mdf_channels = list(cdl_data.get("channels") or [])
            for ch in (cdl_data.get("mappings") or {}).values():
                if ch not in mdf_channels:
                    mdf_channels.append(ch)
        result = preview_mapping(cdl_text, mdf_channels, filename=cdl.filename or "upload.cdl")
        result["cdl_file"] = cdl.filename
        result["n_mdf_channels"] = len(mdf_channels)
        return JSONResponse(result)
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
    suffix = os.path.splitext(file.filename or "")[1] or ".dat"
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
    tmp_cdl = None
    try:
        tmp.write(await file.read())
        tmp.flush()
        tmp.close()
        cdl_path = None
        if cdl and cdl.filename:
            cdl_suffix = os.path.splitext(cdl.filename)[1] or ".cdl"
            tmp_cdl = tempfile.NamedTemporaryFile(delete=False, suffix=cdl_suffix)
            tmp_cdl.write(await cdl.read())
            tmp_cdl.flush()
            tmp_cdl.close()
            cdl_path = tmp_cdl.name
        result = analyze(tmp.name, cdl_path=cdl_path)
        result["file"] = file.filename or result["file"]
        if cdl and cdl.filename:
            result["cdl_file"] = cdl.filename
        return JSONResponse(result)
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=422, detail=f"Could not analyze file: {e}")
    finally:
        for p in (tmp.name, tmp_cdl.name if tmp_cdl else None):
            if p:
                try:
                    os.unlink(p)
                except OSError:
                    pass
