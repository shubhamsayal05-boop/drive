"""PedalBenchmark metric computation — Cadet-style pedal vs response curves.

Extracts tip-in events from MDF recordings, computes metrics per event,
and bins by CAN pedal [%] to produce comparison curves.
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from ..channel_map import ChannelMap
from ..loader import Recording
from ..recording_open import open_recording, close_recording

G = 9.80665
YARD_M = 0.9144
MPH_KPH = 1.60934

CATALOG_PATH = Path(__file__).parent / "catalog.json"
PEDAL_BIN = 5  # % resolution for x-axis bins


def load_catalog() -> dict:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def list_metrics() -> list[dict]:
    out = []
    for cat in load_catalog()["categories"]:
        for m in cat["metrics"]:
            out.append({**m, "category": cat["id"], "category_name": cat["name"]})
    return out


def _grid_signals(rec, dt=0.02):
    t0, t1 = rec.duration()
    grid = np.arange(t0, t1, dt)
    sig = {"t": grid}
    for c in ["pedal", "vehicle_speed", "engine_speed", "gear_act", "ax_filt", "ax_raw", "brake"]:
        r = rec.resample(c, grid)
        if r is not None:
            sig[c] = r
    return sig


def _ax_g(ax_mps2):
    return np.asarray(ax_mps2, float) / G


def _find_tip_ins(ped, grid, min_ped=8.0, min_rise=4.0, cooldown=0.8):
    """Detect accelerator tip-in events (pedal rising edges)."""
    events = []
    last_t = -999.0
    for i in range(2, len(ped)):
        if ped[i] < min_ped:
            continue
        rise = ped[i] - ped[i - 2]
        if rise < min_rise:
            continue
        if ped[i - 1] > ped[i]:  # still falling
            continue
        t = float(grid[i])
        if t - last_t < cooldown:
            continue
        pedal_level = float(np.nanmean(ped[max(0, i - 2):i + 3]))
        events.append({"idx": i, "t": t, "pedal": pedal_level})
        last_t = t
    return events


def _find_brake_release(brk, grid, threshold=70.0):
    """Find moments where brake drops from >=threshold to near zero."""
    events = []
    if brk is None:
        return events
    for i in range(2, len(brk)):
        if brk[i - 2] >= threshold and brk[i] < threshold * 0.3:
            events.append({"idx": i, "t": float(grid[i]), "pedal": None})
    return events


def _integrate_distance(veh_kph, grid, i0, max_t=30.0):
    """Cumulative distance [m] from index i0 forward."""
    t0 = grid[i0]
    dist = np.zeros(len(grid) - i0)
    for j in range(1, len(dist)):
        i = i0 + j
        if grid[i] - t0 > max_t:
            dist[j:] = np.nan
            break
        v0 = veh_kph[i - 1] / 3.6
        v1 = veh_kph[i] / 3.6
        dt = grid[i] - grid[i - 1]
        dist[j] = dist[j - 1] + (v0 + v1) * 0.5 * dt
    return dist


def _time_to_distance(veh, grid, i0, yards):
    if veh is None:
        return None
    target = yards * YARD_M
    dist = _integrate_distance(veh, grid, i0)
    hit = np.where(dist >= target)[0]
    if not len(hit):
        return None
    return float(grid[i0 + hit[0]] - grid[i0])


def _avg_accel_speed_bin(ax_g, veh, grid, i0, lo_mph, hi_mph, window=8.0):
    if ax_g is None or veh is None:
        return None
    lo, hi = lo_mph * MPH_KPH, hi_mph * MPH_KPH
    w = (grid >= grid[i0]) & (grid <= grid[i0] + window)
    mask = w & (veh >= lo) & (veh <= hi)
    if mask.sum() < 3:
        return None
    return float(np.nanmean(ax_g[mask]))


def _avg_accel_in_gear(ax_g, gear, grid, i0, target_gear, window=6.0):
    if ax_g is None or gear is None:
        return None
    w = (grid >= grid[i0]) & (grid <= grid[i0] + window)
    g_round = np.round(gear)
    mask = w & (g_round == target_gear)
    if mask.sum() < 3:
        return None
    return float(np.nanmean(ax_g[mask]))


def _peak_in_window(sig, grid, i0, window=5.0):
    if sig is None:
        return None
    w = (grid >= grid[i0]) & (grid <= grid[i0] + window)
    if w.sum() < 2:
        return None
    return float(np.nanmax(sig[w]))


def _time_to_threshold(ax_g, grid, i0, thr_g, window=5.0):
    if ax_g is None:
        return None
    w = (grid >= grid[i0]) & (grid <= grid[i0] + window)
    idx = np.where(w & (ax_g >= thr_g))[0]
    if not len(idx):
        return None
    return float(grid[idx[0]] - grid[i0])


def _time_to_speed(veh, grid, i0, mph, window=10.0):
    if veh is None:
        return None
    target = mph * MPH_KPH
    w = (grid >= grid[i0]) & (grid <= grid[i0] + window)
    idx = np.where(w & (veh >= target))[0]
    if not len(idx):
        return None
    return float(grid[idx[0]] - grid[i0])


def _initial_accel_rate(ax_g, grid, i0, window=0.8):
    if ax_g is None:
        return None
    w = (grid >= grid[i0]) & (grid <= grid[i0] + window)
    if w.sum() < 4:
        return None
    dt = grid[1] - grid[0]
    dax = np.gradient(ax_g[w], dt)
    return float(np.nanmax(dax))


def _accel_at_time(ax_g, grid, t):
    if ax_g is None:
        return None
    i = int(np.argmin(np.abs(grid - t)))
    return float(ax_g[i])


def _accel_ratio_2s_0_8s(ax_g, grid, i0):
    if ax_g is None:
        return None
    a08 = _avg_in_window(ax_g, grid, i0, 0.0, 0.8)
    a20 = _avg_in_window(ax_g, grid, i0, 1.2, 2.0)
    if a08 is None or a08 < 0.01:
        return None
    return float(a20 / a08) if a20 is not None else None


def _avg_in_window(sig, grid, i0, t_lo, t_hi):
    t0 = grid[i0]
    w = (grid >= t0 + t_lo) & (grid <= t0 + t_hi)
    if w.sum() < 2:
        return None
    return float(np.nanmean(sig[w]))


def _stumble_metric(ax_g, grid, i0, window=2.0):
    if ax_g is None:
        return None
    w = (grid >= grid[i0]) & (grid <= grid[i0] + window)
    if w.sum() < 5:
        return None
    dt = grid[1] - grid[0]
    dax = np.gradient(ax_g[w], dt)
    return float(np.nanstd(dax))


def _movement_time(veh, grid, i0, threshold_kph=1.6):
    if veh is None:
        return None
    w = grid >= grid[i0]
    idx = np.where(w & (veh >= threshold_kph))[0]
    if not len(idx):
        return None
    return float(grid[idx[0]] - grid[i0])


def _response_window(ax_g, grid, i0, window=5.0):
    """Slice accel [g] and local time after tip-in."""
    if ax_g is None:
        return None, None, None
    w = (grid >= grid[i0]) & (grid <= grid[i0] + window)
    if w.sum() < 12:
        return None, None, None
    a = np.asarray(ax_g[w], float)
    t = np.asarray(grid[w], float) - grid[i0]
    dt = float(grid[1] - grid[0])
    return a, t, dt


def _turbo_slope_analysis(ax_g, grid, i0, window=5.0):
    """NA gradient (Slope-1), Boost gradient (Slope-2), Boost delay per PowerPoint methodology.

    Slope-1: max d(ax)/dt on the first rising segment before peak.
    Slope-2: max d(ax)/dt on the second rising segment (post-dip turbo contribution).
    Boost delay: time from extended Slope-1 line intersecting True Peak G to actual peak time.
    """
    a, t, dt = _response_window(ax_g, grid, i0, window)
    if a is None:
        return None, None, None
    grad = np.gradient(a, dt)
    ipk = int(np.nanargmax(a))
    peak_g = float(a[ipk])
    peak_t = float(t[ipk])
    if peak_g < 0.06 or ipk < 4:
        return None, None, None

    # split rise into Slope-1 (first half) and Slope-2 (second half to peak)
    mid = max(3, ipk // 2)
    na_grad = float(np.nanmax(grad[:mid]))
    boost_grad = float(np.nanmax(grad[mid:ipk + 1])) if ipk - mid >= 2 else None

    # Boost delay: extend initial slope from (t[0], a[0]) at na_grad until peak_g
    boost_delay = None
    if na_grad and na_grad > 0.02:
        a0 = float(a[0])
        t_int = (peak_g - a0) / na_grad
        if 0 < t_int < peak_t:
            boost_delay = float(peak_t - t_int)

    return na_grad, boost_grad, boost_delay


def _accel_dip_metrics(ax_g, grid, i0, window=4.0):
    """Acceleration Dip Area and G-dip after initial peak."""
    a, t, dt = _response_window(ax_g, grid, i0, window)
    if a is None:
        return None, None
    ipk = int(np.nanargmax(a))
    if ipk < 2 or ipk >= len(a) - 3:
        return None, None
    peak = float(a[ipk])
    post = a[ipk:]
    itrough_rel = int(np.nanargmin(post[1:])) + 1 if len(post) > 2 else 0
    itrough = ipk + itrough_rel
    g_dip = float(max(0.0, peak - a[itrough]))
    dip_seg = np.maximum(peak - a[ipk:itrough + 1], 0.0)
    trapz = np.trapezoid if hasattr(np, "trapezoid") else np.trapz
    dip_area = float(trapz(dip_seg, dx=dt)) if len(dip_seg) > 1 else 0.0
    return dip_area, g_dip


def _stabilization_point(ax_g, grid, i0, window=5.0):
    """Value and sample index where accel derivative stabilizes after peak."""
    a, t, dt = _response_window(ax_g, grid, i0, window)
    if a is None:
        return None, None
    grad = np.gradient(a, dt)
    ipk = int(np.nanargmax(a))
    if ipk >= len(a) - 5:
        return float(a[-1]), float(len(a) - 1)
    post = np.abs(grad[ipk:])
    ref = float(np.nanmax(np.abs(grad[:ipk + 1]))) if ipk > 0 else 0.5
    thr = max(0.05, 0.15 * ref)
    stab_rel = None
    for j in range(2, len(post) - 4):
        if float(np.nanmean(post[j:j + 5])) < thr:
            stab_rel = j
            break
    if stab_rel is None:
        stab_rel = len(post) - 1
    idx = ipk + stab_rel
    return float(a[idx]), float(idx)


def _compute_event_metrics(ev, sig, metric_defs):
    """Compute all applicable metrics for one tip-in event."""
    grid = sig["t"]
    i0 = ev["idx"]
    ped = sig.get("pedal")
    veh = sig.get("vehicle_speed")
    rpm = sig.get("engine_speed")
    gear = sig.get("gear_act")
    ax = sig.get("ax_filt")
    brk = sig.get("brake")
    ax_g = _ax_g(ax) if ax is not None else None

    # pre-compute turbo / response-shape metrics shared across types
    na_g, boost_g, boost_dly = _turbo_slope_analysis(ax_g, grid, i0) if ax_g is not None else (None, None, None)
    dip_area, g_dip = _accel_dip_metrics(ax_g, grid, i0) if ax_g is not None else (None, None)
    stab_val, stab_idx = _stabilization_point(ax_g, grid, i0) if ax_g is not None else (None, None)

    out = {}
    for m in metric_defs:
        mid = m["id"]
        if "yards" in m:
            out[mid] = _time_to_distance(veh, grid, i0, m["yards"])
        elif "speed_lo_mph" in m:
            out[mid] = _avg_accel_speed_bin(ax_g, veh, grid, i0, m["speed_lo_mph"], m["speed_hi_mph"])
        elif "gear" in m:
            out[mid] = _avg_accel_in_gear(ax_g, gear, grid, i0, m["gear"])
        else:
            t = m.get("type", mid)
            if t == "peak_accel_g":
                out[mid] = _peak_in_window(ax_g, grid, i0)
            elif t == "peak_accel_mps2":
                out[mid] = _peak_in_window(ax, grid, i0)
            elif t == "peak_rpm":
                out[mid] = _peak_in_window(rpm, grid, i0)
            elif t == "time_90pct_peak_accel":
                pk = _peak_in_window(ax_g, grid, i0, 6.0)
                if pk and ax_g is not None:
                    thr = 0.9 * pk
                    out[mid] = _time_to_threshold(ax_g, grid, i0, thr, 6.0)
                else:
                    out[mid] = None
            elif t == "initial_accel_rate":
                out[mid] = _initial_accel_rate(ax_g, grid, i0)
            elif t == "time_to_0_1g":
                out[mid] = _time_to_threshold(ax_g, grid, i0, 0.1, 5.0)
            elif t == "accel_ratio_2s_0_8s":
                out[mid] = _accel_ratio_2s_0_8s(ax_g, grid, i0)
            elif t == "pedal_tipin_to_1mph":
                out[mid] = _time_to_speed(veh, grid, i0, 1.0)
            elif t == "brake_70_to_1mph":
                out[mid] = None  # needs brake-release context
            elif t == "brake_70_to_tipin":
                out[mid] = None
            elif t == "brake_70_to_0_1g":
                out[mid] = None
            elif t == "peak_accel_brake_to_tipin":
                out[mid] = None
            elif t == "instant_accel_at_tipin":
                out[mid] = _accel_at_time(ax_g, grid, ev["t"])
            elif t == "stumble":
                out[mid] = _stumble_metric(ax_g, grid, i0)
            elif t == "brake_0_to_peak_g":
                out[mid] = _time_to_threshold(ax_g, grid, i0, _peak_in_window(ax_g, grid, i0, 8.0) or 0.5, 8.0)
            elif t == "brake_0_to_peak_rpm":
                pk = _peak_in_window(rpm, grid, i0, 8.0) if rpm is not None else None
                if pk and rpm is not None:
                    w = (grid >= grid[i0]) & (grid <= grid[i0] + 8.0)
                    idx = np.where(w & (rpm >= 0.95 * pk))[0]
                    out[mid] = float(grid[idx[0]] - grid[i0]) if len(idx) else None
                else:
                    out[mid] = None
            elif t == "brake_0_to_movement":
                out[mid] = _movement_time(veh, grid, i0)
            elif t == "pedal_0_to_movement":
                out[mid] = _movement_time(veh, grid, i0)
            elif t == "brake_release_to_0_1g":
                out[mid] = _time_to_threshold(ax_g, grid, i0, 0.1, 5.0)
            elif t == "pedal_apply_to_0_1g":
                out[mid] = _time_to_threshold(ax_g, grid, i0, 0.1, 5.0)
            elif t == "brake_0_to_switch":
                out[mid] = None
            elif t == "na_gradient":
                out[mid] = na_g
            elif t == "boost_gradient":
                out[mid] = boost_g
            elif t in ("turbo_recovery_delay", "boost_delay"):
                out[mid] = boost_dly
            elif t == "accel_dip_area":
                out[mid] = dip_area
            elif t == "accel_g_dip":
                out[mid] = g_dip
            elif t == "stabilization_point_value":
                out[mid] = stab_val
            elif t == "stabilization_point_index":
                out[mid] = stab_idx
            elif t == "char_accel_ratio":
                out[mid] = _accel_ratio_2s_0_8s(ax_g, grid, i0)
            elif t == "pos_accel_pct":
                if ax_g is not None:
                    w = (grid >= grid[i0]) & (grid <= grid[i0] + 4.0)
                    seg = ax_g[w]
                    out[mid] = float(100 * np.mean(seg > 0.01)) if len(seg) else None
                else:
                    out[mid] = None
            elif t == "neg_accel_pct":
                if ax_g is not None:
                    w = (grid >= grid[i0]) & (grid <= grid[i0] + 4.0)
                    seg = ax_g[w]
                    out[mid] = float(100 * np.mean(seg < -0.01)) if len(seg) else None
                else:
                    out[mid] = None
            else:
                out[mid] = None
    return out


def _bin_curve(events_with_metrics, pedal_key="pedal"):
    """Aggregate per-event metrics into pedal-binned curves."""
    bins: dict[int, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    for ev in events_with_metrics:
        ped = ev.get(pedal_key)
        if ped is None:
            continue
        b = int(round(ped / PEDAL_BIN) * PEDAL_BIN)
        b = max(0, min(100, b))
        for mid, val in ev.get("metrics", {}).items():
            if val is not None and np.isfinite(val):
                bins[b][mid].append(float(val))

    pedal_bins = sorted(bins.keys())
    curves = {}
    all_mids = set()
    for b in pedal_bins:
        all_mids.update(bins[b].keys())
    for mid in all_mids:
        curves[mid] = {
            "pedal": pedal_bins,
            "values": [float(np.mean(bins[b][mid])) if bins[b][mid] else None for b in pedal_bins],
            "n": [len(bins[b][mid]) for b in pedal_bins],
        }
    return curves


def compute(path=None, recording=None, channel_config=None, cdl_path=None, dt=0.04) -> dict:
    """Run full PedalBenchmark analysis on a recording file or open Recording."""
    metric_defs = list_metrics()
    own_rec = False
    if recording is not None:
        rec = recording
        cmap = rec.cmap
    elif path:
        rec = open_recording(path, channel_config=channel_config, cdl_path=cdl_path)
        own_rec = True
        cmap = rec.cmap
    else:
        raise ValueError("compute() requires path or recording")

    try:
        return _compute_on_recording(rec, cmap, metric_defs, dt=dt)
    finally:
        if own_rec:
            close_recording(rec)


def _compute_on_recording(rec, cmap, metric_defs, dt=0.04) -> dict:
    sig = _grid_signals(rec, dt=dt)

    missing = [c for c in ("pedal", "ax_filt", "vehicle_speed") if c not in sig]
    tip_ins = _find_tip_ins(sig["pedal"], sig["t"]) if "pedal" in sig else []

    # brake-coupled events for brake metrics
    brake_events = _find_brake_release(sig.get("brake"), sig["t"]) if "brake" in sig else []

    events_out = []
    for ev in tip_ins:
        metrics = _compute_event_metrics(ev, sig, metric_defs)
        events_out.append({"t": ev["t"], "pedal": round(ev["pedal"], 1), "metrics": metrics})

    curves = _bin_curve(events_out)

    # brake-context metrics: pair brake release with following tip-in
    for be in brake_events:
        following = [t for t in tip_ins if t["t"] > be["t"] and t["t"] - be["t"] < 5.0]
        if not following:
            continue
        tip = following[0]
        ped = tip["pedal"]
        b = int(round(ped / PEDAL_BIN) * PEDAL_BIN)
        grid, i0 = sig["t"], tip["idx"]
        veh, ax = sig.get("vehicle_speed"), sig.get("ax_filt")
        ax_g = _ax_g(ax) if ax is not None else None
        brk_metrics = {
            "time_70pct_brake_to_1mph": _time_to_speed(veh, grid, be["idx"], 1.0, 15.0),
            "time_70pct_brake_to_tipin": float(tip["t"] - be["t"]),
            "time_70pct_brake_to_0_1g": _time_to_threshold(ax_g, grid, be["idx"], 0.1, 8.0) if ax_g is not None else None,
        }
        if ax_g is not None:
            seg = ax_g[(grid >= be["t"]) & (grid <= tip["t"])]
            brk_metrics["peak_accel_brake_to_tipin"] = float(np.nanmax(seg)) if len(seg) else None
        else:
            brk_metrics["peak_accel_brake_to_tipin"] = None
        for mid, val in brk_metrics.items():
            if val is not None and np.isfinite(val):
                if mid not in curves:
                    curves[mid] = {"pedal": [], "values": [], "n": []}
                if b not in curves[mid]["pedal"]:
                    curves[mid]["pedal"].append(b)
                    curves[mid]["values"].append(val)
                    curves[mid]["n"].append(1)
                else:
                    idx = curves[mid]["pedal"].index(b)
                    curves[mid]["values"][idx] = (curves[mid]["values"][idx] + val) / 2
                    curves[mid]["n"][idx] += 1

    return {
        "file": str(rec.path),
        "n_tip_ins": len(tip_ins),
        "n_brake_events": len(brake_events),
        "channels_resolved": cmap.resolved,
        "channels_unresolved": cmap.unresolved,
        "missing_required": missing,
        "curves": curves,
        "events": events_out[:50],  # cap raw events in payload
        "catalog_version": 2,
    }


def merge_curves_for_comparison(recordings: list[dict]) -> dict:
    """Merge per-recording pedal benchmark curves for multi-vehicle overlay charts."""
    catalog = load_catalog()
    merged = {"categories": catalog["categories"], "series": []}
    for rec in recordings:
        pb = rec.get("pedal_benchmark") or {}
        curves = pb.get("curves") or {}
        merged["series"].append({
            "id": rec.get("id"),
            "label": rec.get("label") or rec.get("filename"),
            "vehicle": rec.get("vehicle_name"),
            "curves": curves,
        })
    return merged
