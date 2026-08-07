"""Multi-vehicle registry — persist named vehicle profiles with config + CDL.

Each vehicle lives under ~/.drivescope/vehicles/<id>/:
  config.json   — detection thresholds & plant parameters (same schema as vehicle.py)
  channels.cdl  — optional channel-definition file for signal mapping
  meta.json     — id, name, created_at, notes
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import vehicle as veh_cfg

REGISTRY_DIR = veh_cfg.CONFIG_DIR / "vehicles"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slug(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", (name or "vehicle").strip().lower()).strip("-")
    return s[:48] or "vehicle"


def _vehicle_dir(vehicle_id: str) -> Path:
    return REGISTRY_DIR / vehicle_id


def list_vehicles() -> list[dict]:
    if not REGISTRY_DIR.exists():
        return []
    out = []
    for d in sorted(REGISTRY_DIR.iterdir()):
        if not d.is_dir():
            continue
        meta_path = d / "meta.json"
        if not meta_path.exists():
            continue
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["has_cdl"] = (d / "channels.cdl").exists()
        meta["recording_count"] = 0  # filled by benchmark module when relevant
        out.append(meta)
    return out


def get_vehicle(vehicle_id: str) -> dict | None:
    d = _vehicle_dir(vehicle_id)
    meta_path = d / "meta.json"
    if not meta_path.exists():
        return None
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    cfg_path = d / "config.json"
    meta["config"] = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else veh_cfg.load()
    meta["has_cdl"] = (d / "channels.cdl").exists()
    if meta["has_cdl"]:
        meta["cdl_filename"] = "channels.cdl"
    return meta


def create_vehicle(name: str, config: dict | None = None, notes: str = "") -> dict:
    REGISTRY_DIR.mkdir(parents=True, exist_ok=True)
    vid = _slug(name) + "-" + uuid.uuid4().hex[:6]
    d = _vehicle_dir(vid)
    d.mkdir(parents=True)
    merged_cfg = veh_cfg._merge(veh_cfg.DEFAULT, config or {})
    if name:
        merged_cfg.setdefault("vehicle", {})["name"] = name
    meta = {
        "id": vid,
        "name": name or merged_cfg.get("vehicle", {}).get("name", vid),
        "notes": notes,
        "created_at": _now(),
        "updated_at": _now(),
    }
    (d / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    (d / "config.json").write_text(json.dumps(merged_cfg, indent=2), encoding="utf-8")
    meta["has_cdl"] = False
    meta["config"] = merged_cfg
    return meta


def update_vehicle(vehicle_id: str, name: str | None = None, config: dict | None = None, notes: str | None = None) -> dict:
    meta = get_vehicle(vehicle_id)
    if not meta:
        raise KeyError(f"Vehicle not found: {vehicle_id}")
    d = _vehicle_dir(vehicle_id)
    if name is not None:
        meta["name"] = name
    if notes is not None:
        meta["notes"] = notes
    if config is not None:
        merged = veh_cfg._merge(veh_cfg.DEFAULT, config)
        if name:
            merged.setdefault("vehicle", {})["name"] = name
        (d / "config.json").write_text(json.dumps(merged, indent=2), encoding="utf-8")
        meta["config"] = merged
    meta["updated_at"] = _now()
    (d / "meta.json").write_text(json.dumps({k: v for k, v in meta.items() if k not in ("config", "has_cdl", "cdl_filename")}, indent=2), encoding="utf-8")
    meta["has_cdl"] = (d / "channels.cdl").exists()
    return meta


def delete_vehicle(vehicle_id: str) -> bool:
    d = _vehicle_dir(vehicle_id)
    if not d.exists():
        return False
    import shutil
    shutil.rmtree(d)
    return True


def save_cdl(vehicle_id: str, content: bytes, filename: str = "channels.cdl") -> dict:
    meta = get_vehicle(vehicle_id)
    if not meta:
        raise KeyError(f"Vehicle not found: {vehicle_id}")
    d = _vehicle_dir(vehicle_id)
    ext = Path(filename).suffix or ".cdl"
    cdl_path = d / f"channels{ext}"
    cdl_path.write_bytes(content)
    # normalize to channels.cdl
    target = d / "channels.cdl"
    if cdl_path != target:
        cdl_path.rename(target)
    meta["has_cdl"] = True
    meta["cdl_filename"] = "channels.cdl"
    meta["updated_at"] = _now()
    return meta


def cdl_path(vehicle_id: str) -> Path | None:
    p = _vehicle_dir(vehicle_id) / "channels.cdl"
    return p if p.exists() else None


def config_for(vehicle_id: str) -> dict:
    meta = get_vehicle(vehicle_id)
    if not meta:
        return veh_cfg.load()
    return meta.get("config") or veh_cfg.load()
