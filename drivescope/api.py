"""FastAPI server: serves the upload UI and the /api/analyze endpoint."""
import tempfile, os, traceback
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from .engine import analyze
from . import vehicle as vehicle_cfg
from .cdl_parser import parse_cdl, summarize

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
app = FastAPI(title="DriveScope", version="0.2.0")
app.mount("/static", StaticFiles(directory=str(FRONTEND)), name="static")


@app.get("/api/vehicle")
def get_vehicle():
    return JSONResponse(vehicle_cfg.load())


@app.post("/api/vehicle")
async def set_vehicle(cfg: dict):
    return JSONResponse(vehicle_cfg.save(cfg))


@app.post("/api/cdl/preview")
async def cdl_preview(cdl: UploadFile = File(...)):
    """Parse a CDL file and return proposed signal assignments (no MDF required)."""
    try:
        text = (await cdl.read()).decode("utf-8", errors="replace")
        assignments = parse_cdl(text)
        if not assignments:
            raise HTTPException(status_code=422, detail="Could not parse CDL or no signal assignments found.")
        return JSONResponse({
            "filename": cdl.filename,
            **summarize(assignments),
        })
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=422, detail=f"Could not parse CDL: {e}")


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


@app.post("/api/analyze")
async def api_analyze(
    file: UploadFile = File(...),
    cdl: Optional[UploadFile] = File(None),
):
    suffix = os.path.splitext(file.filename or "")[1] or ".dat"
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
    cdl_assignments = None
    try:
        tmp.write(await file.read()); tmp.flush(); tmp.close()
        if cdl and cdl.filename:
            cdl_text = (await cdl.read()).decode("utf-8", errors="replace")
            cdl_assignments = parse_cdl(cdl_text)
            if not cdl_assignments:
                raise HTTPException(status_code=422, detail="CDL file parsed but no signal assignments were found.")
        result = analyze(tmp.name, cdl_assignments=cdl_assignments)
        result["file"] = file.filename or result["file"]
        if cdl and cdl.filename:
            result["cdl_file"] = cdl.filename
        return JSONResponse(result)
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=422, detail=f"Could not analyze file: {e}")
    finally:
        try: os.unlink(tmp.name)
        except OSError: pass
