"""Parse vehicle-specific .cdl channel-definition files and auto-assign signals.

CDL (Channel Definition List) files describe which INCA/MDF channel names map to
DriveScope's canonical drivability signals for a given vehicle program.

Supported formats (auto-detected):
  1. Key=value    ax_filt = Accel_Filt_X
  2. Arrow        ax_filt -> Accel_Filt_X
  3. CSV/TSV      signal,channel[,unit]  (header row optional)
  4. JSON         {"mappings": {"ax_filt": "Accel_Filt_X", ...}}
  5. INI sections [ax_filt] / channel = Accel_Filt_X
  6. Channel list one name per line — fuzzy-matched to canonical signals

When explicit mappings are present they take priority over regex patterns.
"""
from __future__ import annotations

import csv
import io
import json
import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

# Canonical signals DriveScope understands (must match channels.json keys).
CANONICAL_SIGNALS = (
    "ax_filt", "ax_raw", "az_raw", "engine_speed", "turbine_speed",
    "vehicle_speed", "pedal", "gear_act", "gear_tgt", "eng_trq",
    "shift_in_progress", "tcc", "brake", "standstill", "stopstart", "selector",
)

# Aliases used for fuzzy auto-assignment when CDL only lists channel names.
_SIGNAL_ALIASES: dict[str, list[str]] = {
    "ax_filt": ["accel_filt", "long_accel", "longitudinal_accel", "ax_filt", "accel_filt_x", "accelerationchassiscomp"],
    "ax_raw": ["accel_raw", "ax_raw", "accel_raw_x", "long_accel_raw"],
    "az_raw": ["accel_z", "vertical_accel", "az_raw", "accel_raw_z"],
    "engine_speed": ["engine_speed", "enginespeed", "n_eng", "eng_spd", "rpm_engine", "cmbengspd"],
    "turbine_speed": ["turbine_speed", "turbinespeed", "n_turbine", "conv_ntrbn"],
    "vehicle_speed": ["vehicle_speed", "veh_speed", "vss", "vehiclespeed", "ref_veh_speed", "speed_vehicle"],
    "pedal": ["pedal", "gas_pedal", "accel_pedal", "accelerator", "gas_pedal_position", "accelpdlposn"],
    "gear_act": ["gear_act", "actual_gear", "gear_engaged", "current_gear", "st_gearact"],
    "gear_tgt": ["gear_tgt", "target_gear", "gear_req", "st_geartar", "st_geardestargear"],
    "eng_trq": ["eng_trq", "engine_torque", "crank_torque", "trqcrs", "indicated_torque"],
    "shift_in_progress": ["shift_in_progress", "shift_active", "f_shiftinshift"],
    "tcc": ["tcc", "torque_converter", "converter_clutch", "st_tcc_ctrlact"],
    "brake": ["brake", "brake_pedal", "brk_trq", "brake_pressure"],
    "standstill": ["standstill", "stand_still", "vehicle_standstill"],
    "stopstart": ["stopstart", "stop_start", "ess", "idle_stop", "acc_stopstart"],
    "selector": ["selector", "prnd", "shift_lever", "gear_lever", "selectorlever", "gbxlvr"],
}


def _norm(name: str) -> str:
    """Lowercase identifier with separators removed for comparison."""
    return re.sub(r"[^a-z0-9]+", "", (name or "").lower())


def _tokens(name: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", (name or "").lower()))


def parse_cdl(text: str, filename: str = "") -> dict[str, Any]:
    """Parse CDL text and return structured mapping info."""
    text = text.strip("\ufeff").strip()
    if not text:
        raise ValueError("CDL file is empty")

    result: dict[str, Any] = {
        "vehicle": None,
        "mappings": {},       # canonical -> MDF channel name
        "units": {},          # canonical -> unit hint (e.g. 'g')
        "channels": [],       # raw channel names from list-style CDL
        "format": "unknown",
        "source": filename or "cdl",
    }

    # JSON
    if text.lstrip().startswith(("{", "[")):
        data = json.loads(text)
        result["format"] = "json"
        if isinstance(data, dict):
            result["vehicle"] = data.get("vehicle") or data.get("name")
            if "mappings" in data:
                result["mappings"] = {k: str(v) for k, v in data["mappings"].items()}
            elif "signals" in data:
                for canon, meta in data["signals"].items():
                    if isinstance(meta, dict):
                        ch = meta.get("channel") or meta.get("name")
                        if ch:
                            result["mappings"][canon] = str(ch)
                        if meta.get("unit_g"):
                            result["units"][canon] = "g"
                    elif isinstance(meta, str):
                        result["mappings"][canon] = meta
            else:
                for k, v in data.items():
                    if k.startswith("_") or k in ("vehicle", "name", "comment"):
                        continue
                    if isinstance(v, str):
                        result["mappings"][k] = v
        return result

    lines = text.splitlines()
    mappings: dict[str, str] = {}
    units: dict[str, str] = {}
    channels: list[str] = []
    vehicle = None
    fmt = "keyvalue"

    # Detect CSV/TSV header
    non_comment = [ln for ln in lines if ln.strip() and not ln.strip().startswith("#")]
    if non_comment:
        first = non_comment[0]
        sep = "\t" if "\t" in first else ("," if "," in first else None)
        if sep:
            header = [h.strip().lower() for h in first.split(sep)]
            sig_cols = {"signal", "canonical", "canon", "role", "name_signal"}
            ch_cols = {"channel", "inca", "mdf", "variable", "measurement", "signal_name", "channel_name"}
            if any(h in sig_cols for h in header) and any(h in ch_cols for h in header):
                fmt = "csv"
                sig_i = next((i for i, h in enumerate(header) if h in sig_cols), 0)
                ch_i = next((i for i, h in enumerate(header) if h in ch_cols), 1)
                unit_i = next((i for i, h in enumerate(header) if h in ("unit", "units")), None)
                reader = csv.reader(io.StringIO("\n".join(non_comment[1:])), delimiter=sep)
                for row in reader:
                    if len(row) <= max(sig_i, ch_i):
                        continue
                    canon, ch = row[sig_i].strip(), row[ch_i].strip()
                    if canon and ch:
                        mappings[canon] = ch
                        if unit_i is not None and len(row) > unit_i:
                            u = row[unit_i].strip().lower()
                            if u in ("g", "grav", "gravity"):
                                units[canon] = "g"
                result.update({"format": fmt, "mappings": mappings, "units": units, "vehicle": vehicle})
                return result

    # Line-by-line parsers
    section = None
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            m = re.match(r"#\s*(?:vehicle|program|project)\s*[:=]\s*(.+)", line, re.I)
            if m:
                vehicle = m.group(1).strip()
            continue

        # INI section header
        sec_m = re.match(r"\[([^\]]+)\]", line)
        if sec_m:
            section = sec_m.group(1).strip()
            continue

        # key = value  or  key -> value  or  key : value
        kv = re.match(r"^([A-Za-z_][\w.]*)\s*(?:=|->|:)\s*(.+)$", line)
        if kv:
            key, val = kv.group(1).strip(), kv.group(2).strip().strip('"').strip("'")
            key_l = key.lower()
            if section and section.lower() in CANONICAL_SIGNALS:
                if key_l in ("channel", "name", "inca", "mdf", "variable"):
                    mappings[section.lower()] = val
                    fmt = "ini"
                elif key_l == "unit" and val.lower() in ("g", "grav"):
                    units[section.lower()] = "g"
            elif key in CANONICAL_SIGNALS or key.lower() in CANONICAL_SIGNALS:
                canon = key if key in CANONICAL_SIGNALS else key.lower()
                mappings[canon] = val
                fmt = "keyvalue"
            elif key_l in ("vehicle", "program", "name"):
                vehicle = val
            continue

        # Tab-separated without header: canonical<TAB>channel
        if "\t" in line and "=" not in line and "->" not in line:
            parts = line.split("\t")
            if len(parts) >= 2 and (parts[0].strip() in CANONICAL_SIGNALS):
                mappings[parts[0].strip()] = parts[1].strip()
                fmt = "tsv"
                continue

        # Plain channel name (list format)
        if re.match(r"^[\w.\\/-]+$", line) and line not in CANONICAL_SIGNALS:
            channels.append(line)

    if mappings:
        result.update({"format": fmt, "mappings": mappings, "units": units, "vehicle": vehicle})
        return result

    if channels:
        result.update({"format": "channellist", "channels": channels, "vehicle": vehicle})
        return result

    raise ValueError(
        "Could not parse CDL file. Expected key=value mappings "
        "(ax_filt = Accel_Filt_X), CSV (signal,channel), JSON, or a channel name list."
    )


def _score_channel(canon: str, channel: str) -> float:
    """Score how well an MDF channel name matches a canonical signal."""
    ch_norm = _norm(channel)
    aliases = _SIGNAL_ALIASES.get(canon, [canon])
    best = 0.0
    ch_tok = _tokens(channel)
    for alias in aliases:
        al_norm = _norm(alias)
        if ch_norm == al_norm:
            return 1.0
        if al_norm in ch_norm or ch_norm in al_norm:
            best = max(best, 0.92)
        ratio = SequenceMatcher(None, ch_norm, al_norm).ratio()
        best = max(best, ratio)
        alias_tok = _tokens(alias)
        if alias_tok and ch_tok:
            overlap = len(alias_tok & ch_tok) / max(len(alias_tok), 1)
            best = max(best, 0.5 + 0.4 * overlap)
    return best


def auto_assign(channels: list[str], min_score: float = 0.55) -> dict[str, dict[str, Any]]:
    """Fuzzy-match a list of MDF/CDL channel names to canonical signals."""
    # prefer base channel names (no device suffix)
    def rank(name: str) -> tuple:
        s = 0
        if "\\" in name:
            s += 10
        if "CAN" in name.upper():
            s += 5
        return (s, name)

    sorted_ch = sorted(set(channels), key=rank)
    assigned: dict[str, dict[str, Any]] = {}
    used: set[str] = set()

    for canon in CANONICAL_SIGNALS:
        best_ch, best_score = None, 0.0
        for ch in sorted_ch:
            if ch in used:
                continue
            sc = _score_channel(canon, ch)
            if sc > best_score:
                best_score, best_ch = sc, ch
        if best_ch and best_score >= min_score:
            assigned[canon] = {"channel": best_ch, "confidence": round(best_score, 3), "method": "fuzzy"}
            used.add(best_ch)

    return assigned


def build_channel_config(
    cdl_data: dict[str, Any],
    base_config_path: Path | None = None,
    mdf_channels: list[str] | None = None,
) -> dict[str, Any]:
    """Merge CDL mappings into a channels.json-compatible config dict."""
    base_path = base_config_path or Path(__file__).parent / "config" / "channels.json"
    cfg = json.loads(base_path.read_text(encoding="utf-8"))
    signals = cfg.setdefault("signals", {})
    mapping_meta: dict[str, dict[str, Any]] = {}

    explicit = dict(cdl_data.get("mappings") or {})
    units = dict(cdl_data.get("units") or {})

    # Channel-list CDL: auto-assign first, then add as explicit mappings
    if cdl_data.get("format") == "channellist" and cdl_data.get("channels"):
        pool = list(cdl_data["channels"])
        if mdf_channels:
            pool = list(set(pool) | set(mdf_channels))
        auto = auto_assign(pool)
        for canon, info in auto.items():
            if canon not in explicit:
                explicit[canon] = info["channel"]
                mapping_meta[canon] = info

    for canon, ch_name in explicit.items():
        if canon not in signals:
            signals[canon] = {"patterns": [], "unit_g": False, "role": canon}
        # Exact-match pattern first so ChannelMap resolves the CDL channel
        pat = f"^{re.escape(ch_name)}$"
        patterns = signals[canon].setdefault("patterns", [])
        if pat not in patterns:
            patterns.insert(0, pat)
        if units.get(canon) == "g" or cdl_data.get("units", {}).get(canon) == "g":
            signals[canon]["unit_g"] = True
        mapping_meta.setdefault(canon, {"channel": ch_name, "confidence": 1.0, "method": "cdl"})

    # When MDF channels provided, verify CDL mappings exist in file
    if mdf_channels:
        mdf_set = set(mdf_channels)
        for canon, ch in list(explicit.items()):
            if ch not in mdf_set:
                # try case-insensitive or suffix match
                hit = next((c for c in mdf_channels if _norm(c) == _norm(ch)), None)
                if not hit:
                    hit = next((c for c in mdf_channels if ch in c or c.endswith("\\" + ch)), None)
                if hit:
                    explicit[canon] = hit
                    pat = f"^{re.escape(hit)}$"
                    patterns = signals.get(canon, {}).get("patterns", [])
                    if patterns:
                        patterns[0] = pat
                    mapping_meta[canon] = {**mapping_meta.get(canon, {}), "channel": hit, "verified": True}
                else:
                    mapping_meta[canon] = {**mapping_meta.get(canon, {}), "verified": False, "warning": "channel not in recording"}

    cfg["_cdl"] = {
        "source": cdl_data.get("source"),
        "vehicle": cdl_data.get("vehicle"),
        "format": cdl_data.get("format"),
        "mappings": mapping_meta,
    }
    return cfg


def parse_cdl_file(path: str | Path, mdf_channels: list[str] | None = None) -> dict[str, Any]:
    """Load a .cdl file and return a channels.json-compatible config."""
    p = Path(path)
    text = p.read_text(encoding="utf-8", errors="replace")
    cdl_data = parse_cdl(text, filename=p.name)
    return build_channel_config(cdl_data, mdf_channels=mdf_channels)


def preview_mapping(cdl_text: str, mdf_channels: list[str], filename: str = "upload.cdl") -> dict[str, Any]:
    """Parse CDL and preview how signals would resolve against MDF channel list."""
    cdl_data = parse_cdl(cdl_text, filename=filename)
    cfg = build_channel_config(cdl_data, mdf_channels=mdf_channels)

    from .channel_map import ChannelMap
    import tempfile, json as _json

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tmp:
        _json.dump(cfg, tmp)
        tmp_path = tmp.name

    try:
        cmap = ChannelMap(tmp_path)
        cmap.resolve(mdf_channels)
        return {
            "vehicle": cdl_data.get("vehicle"),
            "format": cdl_data.get("format"),
            "resolved": cmap.resolved,
            "unresolved": cmap.unresolved,
            "roles": {c: cmap.role(c) for c in cmap.resolved},
            "cdl_meta": cfg.get("_cdl", {}),
        }
    finally:
        Path(tmp_path).unlink(missing_ok=True)
