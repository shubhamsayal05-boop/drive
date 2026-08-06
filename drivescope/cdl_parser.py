"""Parse vehicle Channel Definition List (.cdl) files and map to canonical signals.

Supports multiple export formats commonly used with INCA / AVL-DRIVE workflows:
  - DriveScope JSON  (explicit assignments or channel inventory)
  - Key-value / INI  (canonical = channel_name)
  - CSV / TSV        (Signal, Channel, Unit columns — header names are flexible)
  - XML              (INCA-style variable lists)
  - Plain text       (one channel name per line → auto-assigned by heuristics)

When explicit role→channel mappings are absent, channels are matched against
the canonical signal vocabulary using name patterns, role aliases, and units.
"""
from __future__ import annotations

import csv
import io
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

# Canonical signals DriveScope expects (must match channels.json keys).
CANONICAL_SIGNALS = (
    "ax_filt", "ax_raw", "az_raw", "engine_speed", "turbine_speed",
    "vehicle_speed", "pedal", "gear_act", "gear_tgt", "eng_trq",
    "shift_in_progress", "tcc", "brake", "standstill", "stopstart", "selector",
)

# Keywords used for auto-assignment when CDL lists channels without explicit roles.
ROLE_HINTS: dict[str, list[str]] = {
    "ax_filt": [
        "accel_filt_x", "accel_filt", "ax_filt", "longitudinal_accel",
        "long_accel_filt", "accelerationchassiscomp", "longitudinal acceleration",
        "filt.*long", "long.*filt",
    ],
    "ax_raw": ["accel_raw_x", "accel_raw", "ax_raw", "long.*accel.*raw"],
    "az_raw": ["accel_raw_z", "accel_z", "vertical.*accel", "ride.*accel"],
    "engine_speed": [
        "enginespeed", "engine_speed", "n_eng", "cmbengspd", "eng.*speed", "rpm.*eng",
    ],
    "turbine_speed": ["turbinespeed", "turbine_speed", "conv_ntrbn", "turb.*speed"],
    "vehicle_speed": [
        "vehiclespeed", "vehicle_speed", "ref_veh_speed", "veh.*speed", "vss", "vsosig",
    ],
    "pedal": [
        "gaspedal", "gas_pedal", "accelpdl", "pedal", "accelerator", "accped",
    ],
    "gear_act": [
        "gearact", "gear_act", "gearengaged", "actualgear", "current.*gear", "st_gearact",
    ],
    "gear_tgt": [
        "targetgear", "gear_tgt", "geartar", "st_geartar", "st_gearreq", "target.*gear",
    ],
    "eng_trq": [
        "enginetorque", "engine_torque", "trqcrs", "crank.*torque", "indicated.*torque",
        "actmod_trq",
    ],
    "shift_in_progress": ["shiftinprogress", "shift_in_progress", "f_shiftinshift", "shift.*active"],
    "tcc": ["torqueconverter", "tcc", "st_tcc", "conv.*clutch", "gbx_stconvclth"],
    "brake": ["brake", "brakepedal", "brktrq", "brake.*pedal"],
    "standstill": ["standstill", "stand_still", "vehiclestandstill", "veh.*stop"],
    "stopstart": ["stop_start", "stopstart", "acc_stopstart", "idle.*stop", "ess"],
    "selector": ["selectorlever", "shiftlever", "prnd", "gbxlvr", "gear.*lever", "selector"],
}

# Unit hints for disambiguation during auto-assignment.
UNIT_HINTS: dict[str, set[str]] = {
    "ax_filt": {"g", "m/s2", "m/s²", "m/s^2"},
    "ax_raw": {"g", "m/s2", "m/s²", "m/s^2"},
    "az_raw": {"g", "m/s2", "m/s²", "m/s^2"},
    "engine_speed": {"rpm", "1/min", "1/s"},
    "turbine_speed": {"rpm", "1/min", "1/s"},
    "vehicle_speed": {"kph", "km/h", "mph", "m/s"},
    "pedal": {"%", "percent", "pct"},
    "brake": {"%", "percent", "pct", "bar", "nm"},
}

# CSV/TSV column header aliases (case-insensitive).
_COL_CHANNEL = {"channel", "channel_name", "signal_name", "name", "variable", "var", "mdf_channel"}
_COL_ROLE = {"role", "signal", "canonical", "canonical_signal", "drivescope_signal", "type", "category"}
_COL_UNIT = {"unit", "units", "eng_unit", "physical_unit"}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def _score_name(channel: str, hints: list[str]) -> float:
    """Score how well a channel name matches role hints (higher = better)."""
    cn = _norm(channel)
    best = 0.0
    for hint in hints:
        h = _norm(hint)
        if not h:
            continue
        if cn == h:
            return 100.0
        if h in cn:
            best = max(best, 60.0 + len(h) / max(len(cn), 1) * 30)
        # regex-style hint with .* 
        if ".*" in hint or "\\b" in hint:
            try:
                if re.search(hint, channel, re.IGNORECASE):
                    best = max(best, 50.0)
            except re.error:
                pass
        # token overlap
        tokens = re.split(r"[_\s./\\-]+", channel.lower())
        htokens = re.split(r"[_\s.*]+", hint.lower())
        overlap = sum(1 for t in htokens if t and any(t in tok or tok in t for tok in tokens))
        if overlap:
            best = max(best, 20.0 + overlap * 15)
    return best


def auto_assign(channels: list[str], units: dict[str, str] | None = None) -> dict[str, str]:
    """Map a list of MDF channel names to canonical signals by heuristics."""
    units = units or {}
    available = list(channels)
    assigned: dict[str, str] = {}
    used: set[str] = set()

    # Score every (canonical, channel) pair and greedily pick best non-conflicting matches.
    scores: list[tuple[float, str, str]] = []
    for canon, hints in ROLE_HINTS.items():
        for ch in available:
            s = _score_name(ch, hints)
            u = _norm(units.get(ch, ""))
            if u and canon in UNIT_HINTS and u in {_norm(x) for x in UNIT_HINTS[canon]}:
                s += 25.0
            if s > 15.0:
                scores.append((s, canon, ch))
    scores.sort(reverse=True)
    for s, canon, ch in scores:
        if canon in assigned or ch in used:
            continue
        assigned[canon] = ch
        used.add(ch)
    return assigned


def _parse_json(text: str) -> dict[str, str]:
    data = json.loads(text)
    out: dict[str, str] = {}

    # {"assignments": {"ax_filt": "Accel_Filt_X", ...}}
    if isinstance(data, dict) and "assignments" in data:
        for k, v in data["assignments"].items():
            if k in CANONICAL_SIGNALS and v:
                out[k] = str(v).strip()
        return out

    # {"signals": {"ax_filt": {"channel": "..."}, ...}}
    if isinstance(data, dict) and "signals" in data:
        for k, meta in data["signals"].items():
            if k not in CANONICAL_SIGNALS:
                continue
            if isinstance(meta, str) and meta.strip():
                out[k] = meta.strip()
            elif isinstance(meta, dict):
                ch = meta.get("channel") or meta.get("name") or meta.get("channel_name")
                if ch:
                    out[k] = str(ch).strip()
        return out

    # Flat {"ax_filt": "Accel_Filt_X", ...}
    if isinstance(data, dict):
        for k, v in data.items():
            if k.startswith("_"):
                continue
            if k in CANONICAL_SIGNALS and v:
                out[k] = str(v).strip() if not isinstance(v, dict) else str(v.get("channel", "")).strip()
        if out:
            return out

    # [{"role": "ax_filt", "channel": "..."}, ...]
    if isinstance(data, list):
        channels, units = [], {}
        for row in data:
            if not isinstance(row, dict):
                if isinstance(row, str) and row.strip():
                    channels.append(row.strip())
                continue
            role = row.get("role") or row.get("canonical") or row.get("signal")
            ch = row.get("channel") or row.get("channel_name") or row.get("name")
            unit = row.get("unit") or row.get("units") or ""
            if role in CANONICAL_SIGNALS and ch:
                out[str(role)] = str(ch).strip()
            elif ch:
                channels.append(str(ch).strip())
                if unit:
                    units[str(ch).strip()] = str(unit)
        if out:
            return out
        if channels:
            return auto_assign(channels, units)
    return out


def _parse_keyvalue(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    channels: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        # canonical = channel  OR  channel -> canonical
        m = re.match(r"^([a-z_][a-z0-9_]*)\s*[=:]\s*(.+)$", line, re.IGNORECASE)
        if m:
            left, right = m.group(1).lower(), m.group(2).strip().strip('"').strip("'")
            if left in CANONICAL_SIGNALS:
                out[left] = right
            elif _norm(right) in {_norm(c) for c in CANONICAL_SIGNALS}:
                # channel = ax_filt style
                for c in CANONICAL_SIGNALS:
                    if _norm(c) == _norm(right):
                        out[c] = left
                        break
            else:
                channels.append(left if left not in CANONICAL_SIGNALS else right)
            continue
        m = re.match(r"^(.+?)\s*->\s*([a-z_][a-z0-9_]*)$", line, re.IGNORECASE)
        if m:
            ch, role = m.group(1).strip(), m.group(2).lower()
            if role in CANONICAL_SIGNALS:
                out[role] = ch
            continue
        # INI [section] headers ignored; bare channel name
        if not line.startswith("[") and "=" not in line and ":" not in line:
            channels.append(line)
    if out:
        return out
    return auto_assign(channels) if channels else {}


def _parse_csv(text: str) -> dict[str, str]:
    # Detect delimiter
    sample = text[:2048]
    delim = "\t" if sample.count("\t") > sample.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delim)
    if not reader.fieldnames:
        return {}
    fields = {f.lower().strip(): f for f in reader.fieldnames}
    ch_col = next((fields[k] for k in fields if k in _COL_CHANNEL), None)
    role_col = next((fields[k] for k in fields if k in _COL_ROLE), None)
    unit_col = next((fields[k] for k in fields if k in _COL_UNIT), None)
    if not ch_col:
        # Maybe two-column without headers: role, channel
        rows = list(csv.reader(io.StringIO(text), delimiter=delim))
        if rows and len(rows[0]) >= 2 and rows[0][0].lower() in CANONICAL_SIGNALS:
            out = {}
            for row in rows:
                if len(row) >= 2 and row[0].lower() in CANONICAL_SIGNALS:
                    out[row[0].lower()] = row[1].strip()
            return out
        # Single column of channel names
        channels = [r[0].strip() for r in rows if r and r[0].strip()]
        return auto_assign(channels)
    out: dict[str, str] = {}
    channels, units = [], {}
    for row in reader:
        ch = (row.get(ch_col) or "").strip()
        if not ch:
            continue
        role = (row.get(role_col) or "").strip().lower() if role_col else ""
        unit = (row.get(unit_col) or "").strip() if unit_col else ""
        if unit:
            units[ch] = unit
        if role in CANONICAL_SIGNALS:
            out[role] = ch
        else:
            channels.append(ch)
    if out:
        return out
    return auto_assign(channels, units)


def _parse_xml(text: str) -> dict[str, str]:
    root = ET.fromstring(text)
    out: dict[str, str] = {}
    channels, units = [], {}

    # Walk all elements looking for channel/variable definitions.
    for el in root.iter():
        tag = (el.tag or "").split("}")[-1].lower()
        attrs = {k.lower(): v for k, v in el.attrib.items()}
        name = (
            attrs.get("name") or attrs.get("channel") or attrs.get("channelname")
            or attrs.get("variablename") or attrs.get("signalname") or ""
        ).strip()
        role = (attrs.get("role") or attrs.get("canonical") or attrs.get("signal") or "").strip().lower()
        unit = (attrs.get("unit") or attrs.get("units") or "").strip()
        text_val = (el.text or "").strip()

        if tag in ("assignment", "mapping", "signal") and role in CANONICAL_SIGNALS:
            ch = name or text_val
            if ch:
                out[role] = ch
            continue
        if tag in ("channel", "variable", "measurement", "signal", "item") and name:
            r = role or (attrs.get("type") or "").lower()
            if r in CANONICAL_SIGNALS:
                out[r] = name
            else:
                channels.append(name)
                if unit:
                    units[name] = unit
    if out:
        return out
    return auto_assign(channels, units)


def parse_cdl(text: str) -> dict[str, str]:
    """Parse CDL text and return {canonical_signal: mdf_channel_name}."""
    text = text.strip()
    if not text:
        return {}
    if text.startswith("{") or text.startswith("["):
        try:
            return _parse_json(text)
        except json.JSONDecodeError:
            pass
    if text.startswith("<?xml") or text.lstrip().startswith("<"):
        try:
            return _parse_xml(text)
        except ET.ParseError:
            pass
    # Key-value if any line looks like canonical = channel
    if re.search(r"^[a-z_][a-z0-9_]*\s*[=:]", text, re.MULTILINE | re.IGNORECASE):
        kv = _parse_keyvalue(text)
        if kv:
            return kv
    # CSV/TSV if multiple delimited lines
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if len(lines) >= 2 and ("," in lines[0] or "\t" in lines[0]):
        csv_result = _parse_csv(text)
        if csv_result:
            return csv_result
    # Plain channel list (one per line)
    channels = [ln.strip() for ln in lines if ln.strip() and not ln.startswith("[")]
    if channels:
        return auto_assign(channels)
    return _parse_keyvalue(text)


def parse_cdl_file(path) -> dict[str, str]:
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    return parse_cdl(text)


def summarize(assignments: dict[str, str]) -> dict:
    """Return a JSON-serializable summary for the UI."""
    return {
        "n_assigned": len(assignments),
        "assignments": assignments,
        "missing": [c for c in CANONICAL_SIGNALS if c not in assignments],
    }
