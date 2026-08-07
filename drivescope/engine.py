"""Orchestrator: .dat file -> structured multi-event diagnostic result."""
import numpy as np
from .channel_map import ChannelMap
from .loader import Recording
from .recording_open import open_recording
from . import events as ev_mod
from . import metrics as met
from . import diagnostics as diag
from . import sdv_map
from . import markers as mk_mod

LANE_SIGNALS = ["ax_filt", "ax_raw", "pedal", "gear_act", "gear_tgt",
                "engine_speed", "turbine_speed", "eng_trq", "vehicle_speed"]


def _ds(sigs, step=2):
    return {k: np.round(np.asarray(v, float)[::step], 3).tolist() for k, v in sigs.items()}


def summarize(result: dict) -> dict:
    """Lightweight per-file summary for benchmark tables (no signal traces)."""
    verdict_counts: dict[str, int] = {}
    kpis: list[dict] = []
    for ev in result.get("events") or []:
        v = ev.get("verdict", "unknown")
        verdict_counts[v] = verdict_counts.get(v, 0) + 1
        m = ev.get("metrics") or {}
        kpis.append({
            "type": ev.get("type"),
            "label": ev.get("label"),
            "verdict": v,
            "tot_ms": m.get("tot_ms"),
            "exec_ms": m.get("exec_ms"),
            "posg": m.get("posg"),
            "fs": m.get("fs"),
        })
    return {
        "file": result.get("file"),
        "duration": result.get("duration"),
        "n_events": result.get("n_events", 0),
        "by_type": result.get("by_type", {}),
        "verdict_counts": verdict_counts,
        "channels_resolved": len(result.get("channels_resolved") or {}),
        "channels_unresolved": result.get("channels_unresolved") or [],
        "cdl_vehicle": result.get("cdl_vehicle"),
        "events": kpis,
    }


def analyze(path=None, recording=None, channel_config=None, cdl_path=None,
            max_events=24, vehicle_cfg=None, include_signals=True):
    from . import vehicle as veh_cfg_mod
    vcfg = vehicle_cfg if vehicle_cfg is not None else veh_cfg_mod.load()
    if recording is not None:
        rec = recording
        cmap = rec.cmap
    elif path:
        rec = open_recording(path, channel_config=channel_config, cdl_path=cdl_path)
        cmap = rec.cmap
    else:
        raise ValueError("analyze() requires path or recording")
    t0, t1 = rec.duration()

    detected = ev_mod.detect(rec, max_events=max_events, cfg=vcfg)
    # focus to the tested maneuver family (collector-name aware), keep all as fallback
    hint = ev_mod.maneuver_hint(path)
    if hint:
        focused = [e for e in detected if e["type"] in hint]
        if focused:
            detected = focused
    results = []
    for i, ev in enumerate(detected):
        sigs, m = met.compute(rec, ev)
        issues, actions, verdict, kpis = diag.diagnose(ev, m)
        sdv_name, sdv_group, criteria = sdv_map.scorecard(ev, m, issues)
        evt_markers = mk_mod.build(ev, sigs, m, issues)
        keep = ["t"] + [s for s in LANE_SIGNALS if s in sigs]
        sub = {k: sigs[k] for k in keep}
        if "az_raw" in sigs:
            sub["az_raw"] = sigs["az_raw"]
        results.append({
            "id": i, "type": ev["type"], "label": ev["label"],
            "sdv": sdv_name, "group": sdv_group, "criteria": criteria,
            "window": {"t0": round(ev["t0"], 2), "t1": round(ev["t1"], 2)},
            "trigger": round(ev["t_trigger"], 2), "shift": round(ev["t_shift"], 2),
            "verdict": verdict, "kpis": kpis, "metrics": m,
            "issues": issues, "actions": actions, "markers": evt_markers,
            **({"signals": _ds(sub)} if include_signals else {}),
        })

    # group counts by type for a quick overview
    by_type = {}
    for e in results:
        by_type[e["type"]] = by_type.get(e["type"], 0) + 1

    debug = ev_mod.summarize(rec) if not results else None

    return {
        "file": str(path or rec.path), "duration": [round(t0, 2), round(t1, 2)],
        "channels_resolved": cmap.resolved, "channels_unresolved": cmap.unresolved,
        "channel_methods": getattr(cmap, "mapping_method", {}),
        "cdl_vehicle": (cmap.cdl_meta or {}).get("vehicle") if cmap.cdl_meta else None,
        "roles": {c: cmap.role(c) for c in cmap.resolved},
        "n_events": len(results), "by_type": by_type, "events": results,
        "debug": debug,
        "vehicle_config": vcfg,
    }
