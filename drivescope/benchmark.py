"""Benchmark sessions — multi-vehicle, multi-recording batch processing.

A benchmark session groups vehicles and their MDF recordings for comparative
analysis. Results are stored per-file with lightweight summaries; full analysis
JSON is saved for drill-down.

Storage: ~/.drivescope/benchmarks/<session_id>/
  manifest.json
  vehicles/<vehicle_id>/
    recordings/<rec_id>.dat
    results/<rec_id>.json      — full analyze() output
    results/<rec_id>.summary.json — lightweight summary for tables
"""
from __future__ import annotations

import json
import os
import threading
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from . import vehicles as veh_reg
from .engine import analyze, summarize
from .json_util import json_safe
from .pedal_benchmark import compute as pedal_compute
from .recording_open import open_recording, close_recording
from .uploads import CHUNK_SIZE

BENCHMARK_MAX_EVENTS = 8          # fewer events = faster batch processing
BENCHMARK_PEDAL_DT = 0.05         # coarser grid for pedal metrics in batch
BENCHMARK_WORKERS = max(1, min(4, int(os.environ.get("BENCHMARK_WORKERS", "2"))))

BENCHMARK_DIR = veh_reg.REGISTRY_DIR.parent / "benchmarks"

_lock = threading.Lock()
_manifest_lock = threading.Lock()
_active_jobs: dict[str, threading.Thread] = {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _session_dir(session_id: str) -> Path:
    return BENCHMARK_DIR / session_id


def _manifest_path(session_id: str) -> Path:
    return _session_dir(session_id) / "manifest.json"


def _load_manifest(session_id: str) -> dict:
    p = _manifest_path(session_id)
    if not p.exists():
        raise KeyError(f"Benchmark session not found: {session_id}")
    return json.loads(p.read_text(encoding="utf-8"))


def _save_manifest(session_id: str, manifest: dict) -> None:
    manifest["updated_at"] = _now()
    _manifest_path(session_id).write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def list_sessions() -> list[dict]:
    if not BENCHMARK_DIR.exists():
        return []
    out = []
    for d in sorted(BENCHMARK_DIR.iterdir(), reverse=True):
        if not d.is_dir():
            continue
        mp = d / "manifest.json"
        if not mp.exists():
            continue
        m = json.loads(mp.read_text(encoding="utf-8"))
        out.append(_public_manifest(m))
    return out


def _public_manifest(m: dict) -> dict:
    """Strip internal paths; add computed progress."""
    total = done = failed = 0
    for v in m.get("vehicles", []):
        for r in v.get("recordings", []):
            total += 1
            if r.get("status") == "completed":
                done += 1
            elif r.get("status") == "failed":
                failed += 1
    return {
        "id": m["id"],
        "name": m.get("name", m["id"]),
        "status": m.get("status", "draft"),
        "created_at": m.get("created_at"),
        "updated_at": m.get("updated_at"),
        "notes": m.get("notes", ""),
        "progress": {
            "total": total,
            "done": done,
            "failed": failed,
            "pending": total - done - failed,
            "current": m.get("current_file"),
        },
        "vehicles": [
            {
                "id": v["id"],
                "name": v.get("name", v["id"]),
                "vehicle_id": v.get("vehicle_id"),
                "recording_count": len(v.get("recordings", [])),
                "recordings": [
                    {
                        "id": r["id"],
                        "filename": r.get("filename"),
                        "size_bytes": r.get("size_bytes", 0),
                        "status": r.get("status", "pending"),
                        "summary": r.get("summary"),
                        "error": r.get("error"),
                    }
                    for r in v.get("recordings", [])
                ],
            }
            for v in m.get("vehicles", [])
        ],
    }


def create_session(name: str, notes: str = "") -> dict:
    BENCHMARK_DIR.mkdir(parents=True, exist_ok=True)
    sid = "bench-" + uuid.uuid4().hex[:10]
    d = _session_dir(sid)
    d.mkdir(parents=True)
    (d / "vehicles").mkdir()
    manifest = {
        "id": sid,
        "name": name,
        "notes": notes,
        "status": "draft",
        "created_at": _now(),
        "updated_at": _now(),
        "current_file": None,
        "vehicles": [],
    }
    _save_manifest(sid, manifest)
    return _public_manifest(manifest)


def get_session(session_id: str) -> dict:
    return _public_manifest(_load_manifest(session_id))


def delete_session(session_id: str) -> bool:
    d = _session_dir(session_id)
    if not d.exists():
        return False
    import shutil
    with _lock:
        _active_jobs.pop(session_id, None)
    shutil.rmtree(d)
    return True


def add_vehicle_to_session(
    session_id: str,
    name: str,
    vehicle_id: str | None = None,
) -> dict:
    manifest = _load_manifest(session_id)
    if manifest.get("status") == "running":
        raise RuntimeError("Cannot modify a running benchmark session")
    vid = "sv-" + uuid.uuid4().hex[:8]
    entry = {
        "id": vid,
        "name": name,
        "vehicle_id": vehicle_id,
        "recordings": [],
    }
    manifest.setdefault("vehicles", []).append(entry)
    d = _session_dir(session_id) / "vehicles" / vid
    (d / "recordings").mkdir(parents=True)
    (d / "results").mkdir(parents=True)
    _save_manifest(session_id, manifest)
    return get_session(session_id)


def link_vehicle_registry(session_id: str, session_vehicle_id: str, vehicle_id: str | None) -> dict:
    manifest = _load_manifest(session_id)
    if manifest.get("status") == "running":
        raise RuntimeError("Cannot modify a running benchmark session")
    sv = next((v for v in manifest["vehicles"] if v["id"] == session_vehicle_id), None)
    if not sv:
        raise KeyError(f"Session vehicle not found: {session_vehicle_id}")
    sv["vehicle_id"] = vehicle_id or None
    if vehicle_id:
        reg = veh_reg.get_vehicle(vehicle_id)
        if reg:
            sv["name"] = reg.get("name", sv["name"])
    _save_manifest(session_id, manifest)
    return get_session(session_id)


def remove_vehicle_from_session(session_id: str, session_vehicle_id: str) -> dict:
    manifest = _load_manifest(session_id)
    if manifest.get("status") == "running":
        raise RuntimeError("Cannot modify a running benchmark session")
    manifest["vehicles"] = [v for v in manifest.get("vehicles", []) if v["id"] != session_vehicle_id]
    import shutil
    vd = _session_dir(session_id) / "vehicles" / session_vehicle_id
    if vd.exists():
        shutil.rmtree(vd)
    _save_manifest(session_id, manifest)
    return get_session(session_id)


def add_recording(
    session_id: str,
    session_vehicle_id: str,
    filename: str,
    file_path: Path,
) -> dict:
    manifest = _load_manifest(session_id)
    if manifest.get("status") == "running":
        raise RuntimeError("Cannot add recordings while benchmark is running")
    sv = next((v for v in manifest["vehicles"] if v["id"] == session_vehicle_id), None)
    if not sv:
        raise KeyError(f"Session vehicle not found: {session_vehicle_id}")
    rid = "rec-" + uuid.uuid4().hex[:8]
    ext = Path(filename).suffix or ".dat"
    dest = _session_dir(session_id) / "vehicles" / session_vehicle_id / "recordings" / f"{rid}{ext}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if Path(file_path).resolve() != dest.resolve():
        import shutil
        shutil.move(str(file_path), str(dest))
    size = dest.stat().st_size
    rec = {
        "id": rid,
        "filename": filename,
        "stored_as": dest.name,
        "size_bytes": size,
        "status": "pending",
        "added_at": _now(),
        "summary": None,
        "error": None,
    }
    sv.setdefault("recordings", []).append(rec)
    _save_manifest(session_id, manifest)
    return rec


def remove_recording(session_id: str, session_vehicle_id: str, recording_id: str) -> dict:
    manifest = _load_manifest(session_id)
    if manifest.get("status") == "running":
        raise RuntimeError("Cannot modify a running benchmark session")
    sv = next((v for v in manifest["vehicles"] if v["id"] == session_vehicle_id), None)
    if not sv:
        raise KeyError(f"Session vehicle not found: {session_vehicle_id}")
    rec = next((r for r in sv.get("recordings", []) if r["id"] == recording_id), None)
    if rec:
        vd = _session_dir(session_id) / "vehicles" / session_vehicle_id
        for sub in ("recordings", "results"):
            for p in (vd / sub).glob(f"{recording_id}*"):
                p.unlink(missing_ok=True)
    sv["recordings"] = [r for r in sv.get("recordings", []) if r["id"] != recording_id]
    _save_manifest(session_id, manifest)
    return get_session(session_id)


def get_pedal_benchmark(session_id: str, session_vehicle_id: str, recording_id: str) -> dict | None:
    p = _session_dir(session_id) / "vehicles" / session_vehicle_id / "results" / f"{recording_id}.pedal_benchmark.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def get_session_pedal_comparison(session_id: str) -> dict:
    """Build multi-vehicle pedal benchmark comparison for chart overlay."""
    from .pedal_benchmark import load_catalog, merge_curves_for_comparison
    manifest = _load_manifest(session_id)
    recordings = []
    for sv in manifest.get("vehicles", []):
        for rec in sv.get("recordings", []):
            if rec.get("status") != "completed":
                continue
            pb = get_pedal_benchmark(session_id, sv["id"], rec["id"])
            if not pb:
                continue
            recordings.append({
                "id": rec["id"],
                "filename": rec.get("filename"),
                "label": rec.get("filename"),
                "vehicle_name": sv.get("name"),
                "pedal_benchmark": pb,
            })
    return merge_curves_for_comparison(recordings)


def get_recording_result(session_id: str, session_vehicle_id: str, recording_id: str) -> dict | None:
    p = _session_dir(session_id) / "vehicles" / session_vehicle_id / "results" / f"{recording_id}.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def _resolve_cdl(session_vehicle: dict) -> str | None:
    """Return CDL path for a session vehicle entry."""
    reg_id = session_vehicle.get("vehicle_id")
    if reg_id:
        p = veh_reg.cdl_path(reg_id)
        if p:
            return str(p)
    # session-local CDL
    return None


def _process_recording(session_id: str, session_vehicle_id: str, recording_id: str) -> None:
    with _manifest_lock:
        manifest = _load_manifest(session_id)
        sv = next((v for v in manifest["vehicles"] if v["id"] == session_vehicle_id), None)
        rec = next((r for r in (sv or {}).get("recordings", []) if r["id"] == recording_id), None)
        if not sv or not rec:
            return
        if rec.get("status") == "completed":
            return
        rec_filename = rec.get("filename")
        vehicle_id = sv.get("vehicle_id")
        vehicle_name = sv.get("name")
        cdl = _resolve_cdl(sv)
        rec["status"] = "processing"
        manifest["current_file"] = rec_filename
        _save_manifest(session_id, manifest)

    sid_v = session_vehicle_id
    rid = recording_id
    vd = _session_dir(session_id) / "vehicles" / sid_v
    rec_files = list((vd / "recordings").glob(f"{rid}*"))
    if not rec_files:
        with _manifest_lock:
            manifest = _load_manifest(session_id)
            sv = next(v for v in manifest["vehicles"] if v["id"] == sid_v)
            rec = next(r for r in sv["recordings"] if r["id"] == rid)
            rec["status"] = "failed"
            rec["error"] = "Recording file not found on disk"
            _save_manifest(session_id, manifest)
        return
    rec_path = rec_files[0]

    try:
        vcfg = veh_reg.config_for(vehicle_id) if vehicle_id else None
        recording = open_recording(str(rec_path), cdl_path=cdl)
        try:
            result = analyze(
                recording=recording, vehicle_cfg=vcfg,
                max_events=BENCHMARK_MAX_EVENTS, include_signals=False,
            )
            result["file"] = rec_filename
            result["benchmark"] = {
                "session_id": session_id,
                "session_vehicle_id": sid_v,
                "recording_id": rid,
                "vehicle_name": vehicle_name,
            }
            summary = summarize(result)
            pedal_result = pedal_compute(recording=recording, dt=BENCHMARK_PEDAL_DT)
            summary["pedal_benchmark"] = {
                "n_tip_ins": pedal_result.get("n_tip_ins", 0),
                "n_metrics": len(pedal_result.get("curves") or {}),
            }
        finally:
            close_recording(recording)

        results_dir = vd / "results"
        results_dir.mkdir(exist_ok=True)
        (results_dir / f"{rid}.json").write_text(
            json.dumps(json_safe(result), separators=(",", ":")), encoding="utf-8")
        (results_dir / f"{rid}.summary.json").write_text(
            json.dumps(json_safe(summary), indent=2), encoding="utf-8")
        (results_dir / f"{rid}.pedal_benchmark.json").write_text(
            json.dumps(json_safe(pedal_result), separators=(",", ":")), encoding="utf-8")

        with _manifest_lock:
            manifest = _load_manifest(session_id)
            sv = next(v for v in manifest["vehicles"] if v["id"] == sid_v)
            rec = next(r for r in sv["recordings"] if r["id"] == rid)
            rec["summary"] = summary
            rec["pedal_benchmark"] = {
                "n_tip_ins": pedal_result.get("n_tip_ins", 0),
                "curves": bool(pedal_result.get("curves")),
            }
            rec["status"] = "completed"
            rec["error"] = None
            processing = [
                r.get("filename")
                for v in manifest["vehicles"]
                for r in v.get("recordings", [])
                if r.get("status") == "processing"
            ]
            manifest["current_file"] = processing[0] if len(processing) == 1 else (
                f"{len(processing)} files" if processing else None)
            _save_manifest(session_id, manifest)
    except Exception as e:
        traceback.print_exc()
        with _manifest_lock:
            manifest = _load_manifest(session_id)
            sv = next(v for v in manifest["vehicles"] if v["id"] == sid_v)
            rec = next(r for r in sv["recordings"] if r["id"] == rid)
            rec["status"] = "failed"
            rec["error"] = str(e)
            rec["summary"] = None
            _save_manifest(session_id, manifest)


def _run_session(session_id: str) -> None:
    try:
        manifest = _load_manifest(session_id)
        manifest["status"] = "running"
        manifest["started_at"] = _now()
        _save_manifest(session_id, manifest)

        pending = [
            (sv["id"], rec["id"])
            for sv in manifest.get("vehicles", [])
            for rec in sv.get("recordings", [])
            if rec.get("status") != "completed"
        ]
        workers = min(BENCHMARK_WORKERS, max(1, len(pending)))
        if workers == 1:
            for sid_v, rid in pending:
                _process_recording(session_id, sid_v, rid)
        else:
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="bench") as pool:
                futures = [
                    pool.submit(_process_recording, session_id, sid_v, rid)
                    for sid_v, rid in pending
                ]
                for fut in as_completed(futures):
                    fut.result()

        manifest = _load_manifest(session_id)
        manifest["status"] = "completed"
        manifest["current_file"] = None
        manifest["completed_at"] = _now()
        manifest["aggregate"] = _aggregate(manifest)
        _save_manifest(session_id, manifest)
    except Exception as e:
        traceback.print_exc()
        try:
            manifest = _load_manifest(session_id)
            manifest["status"] = "failed"
            manifest["error"] = str(e)
            manifest["current_file"] = None
            _save_manifest(session_id, manifest)
        except Exception:
            pass
    finally:
        with _lock:
            _active_jobs.pop(session_id, None)


def _aggregate(manifest: dict) -> dict:
    """Cross-vehicle summary placeholder — extensible for future benchmark metrics."""
    total_events = 0
    verdict_counts: dict[str, int] = {}
    by_type: dict[str, int] = {}
    by_vehicle: list[dict] = []
    unresolved_channels: set[str] = set()

    for sv in manifest.get("vehicles", []):
        v_events = 0
        v_verdicts: dict[str, int] = {}
        for rec in sv.get("recordings", []):
            s = rec.get("summary") or {}
            if rec.get("status") != "completed":
                continue
            v_events += s.get("n_events", 0)
            total_events += s.get("n_events", 0)
            for k, v in (s.get("verdict_counts") or {}).items():
                verdict_counts[k] = verdict_counts.get(k, 0) + v
                v_verdicts[k] = v_verdicts.get(k, 0) + v
            for k, v in (s.get("by_type") or {}).items():
                by_type[k] = by_type.get(k, 0) + v
            for ch in s.get("channels_unresolved") or []:
                unresolved_channels.add(ch)
        by_vehicle.append({
            "vehicle_id": sv.get("vehicle_id"),
            "name": sv.get("name"),
            "recordings": len(sv.get("recordings", [])),
            "completed": sum(1 for r in sv.get("recordings", []) if r.get("status") == "completed"),
            "events": v_events,
            "verdict_counts": v_verdicts,
        })

    return {
        "total_recordings": sum(len(v.get("recordings", [])) for v in manifest.get("vehicles", [])),
        "completed_recordings": sum(
            1 for v in manifest.get("vehicles", [])
            for r in v.get("recordings", []) if r.get("status") == "completed"
        ),
        "total_events": total_events,
        "verdict_counts": verdict_counts,
        "by_type": by_type,
        "by_vehicle": by_vehicle,
        "channels_unresolved": sorted(unresolved_channels),
        "pedal_benchmark": _aggregate_pedal(manifest),
    }


def _aggregate_pedal(manifest: dict) -> dict:
    """Summarize pedal benchmark availability across session."""
    total_tip_ins = 0
    by_vehicle = []
    for sv in manifest.get("vehicles", []):
        v_tips = 0
        for rec in sv.get("recordings", []):
            pb = rec.get("pedal_benchmark") or {}
            v_tips += pb.get("n_tip_ins", 0)
            total_tip_ins += pb.get("n_tip_ins", 0)
        by_vehicle.append({"name": sv.get("name"), "tip_ins": v_tips})
    return {"total_tip_ins": total_tip_ins, "by_vehicle": by_vehicle}


def start_processing(session_id: str) -> dict:
    manifest = _load_manifest(session_id)
    if manifest.get("status") == "running":
        raise RuntimeError("Benchmark is already running")
    total_recs = sum(len(v.get("recordings", [])) for v in manifest.get("vehicles", []))
    if total_recs == 0:
        raise RuntimeError("No recordings to process — add vehicles and upload .dat/.mf4 files first")
    with _lock:
        if session_id in _active_jobs and _active_jobs[session_id].is_alive():
            raise RuntimeError("Benchmark is already running")
        t = threading.Thread(target=_run_session, args=(session_id,), daemon=True, name=f"bench-{session_id}")
        _active_jobs[session_id] = t
        t.start()
    return get_session(session_id)


def session_status(session_id: str) -> dict:
    m = get_session(session_id)
    full = _load_manifest(session_id)
    if full.get("aggregate"):
        m["aggregate"] = full["aggregate"]
    if full.get("error"):
        m["error"] = full["error"]
    return m
