"""Vehicle Channel Definition List (.cdl) loader.

Each vehicle / program typically ships a CDL that maps drivability quantities
(pedal, ax, gear, …) to the recording's actual measurement channel names.
DriveScope turns that into an active channel map so analysis auto-assigns
signals without hand-editing ``channels.json``.

Supported uploads:
  - ``.cdl`` text  — key=value, INI sections, CSV/TSV, or semicolon lists
  - ``.json``      — either DriveScope ``channels.json`` schema or a flat
                     ``{canonical_or_role: channel_name}`` object
  - ``.csv``/``.txt`` — two+ columns (signal, channel [, unit])
  - ``.xml``       — ``<Channel …>`` / ``<Signal …>`` attribute bags

Persisted under ``~/.drivescope/active_channels.json`` (plus a copy of the
original upload as ``active.cdl``).
"""
from __future__ import annotations

import csv
import io
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

CFG = Path(__file__).parent / "config"
DEFAULT_CHANNELS = CFG / "channels.json"
USER_DIR = Path.home() / ".drivescope"
ACTIVE_CHANNELS = USER_DIR / "active_channels.json"
ACTIVE_CDL = USER_DIR / "active.cdl"
ACTIVE_META = USER_DIR / "active_cdl_meta.json"

# Role / quantity aliases → DriveScope canonical signal keys
ALIASES: dict[str, str] = {
    # canonical keys (identity)
    "ax_filt": "ax_filt", "ax_raw": "ax_raw", "az_raw": "az_raw",
    "engine_speed": "engine_speed", "turbine_speed": "turbine_speed",
    "vehicle_speed": "vehicle_speed", "pedal": "pedal",
    "gear_act": "gear_act", "gear_tgt": "gear_tgt", "eng_trq": "eng_trq",
    "shift_in_progress": "shift_in_progress", "tcc": "tcc", "brake": "brake",
    "standstill": "standstill", "stopstart": "stopstart", "selector": "selector",
    # short / UI names
    "ax": "ax_filt", "axfilt": "ax_filt", "axraw": "ax_raw", "az": "az_raw",
    "ne": "engine_speed", "neng": "engine_speed", "engspeed": "engine_speed",
    "enginespeed": "engine_speed", "rpm": "engine_speed",
    "nt": "turbine_speed", "nturb": "turbine_speed", "turbinespeed": "turbine_speed",
    "v": "vehicle_speed", "vx": "vehicle_speed", "vehiclespeed": "vehicle_speed",
    "vsosig": "vehicle_speed", "speed": "vehicle_speed",
    "aps": "pedal", "accelpedal": "pedal", "accelerator": "pedal",
    "acceleratorpedal": "pedal", "gaspedal": "pedal", "pedalposition": "pedal",
    "gear": "gear_act", "gearactual": "gear_act", "actualgear": "gear_act",
    "gearedengaged": "gear_act", "engagedgear": "gear_act",
    "geartarget": "gear_tgt", "targetgear": "gear_tgt", "requestedgear": "gear_tgt",
    "torque": "eng_trq", "engtorque": "eng_trq", "cranktorque": "eng_trq",
    "shiftinprogress": "shift_in_progress", "shiftactive": "shift_in_progress",
    "torqueconverter": "tcc", "tccstate": "tcc", "converterclutch": "tcc",
    "brakepedal": "brake", "brakeposition": "brake",
    "vehiclestandstill": "standstill", "standstillflag": "standstill",
    "ess": "stopstart", "stopstartstate": "stopstart", "enginestopstart": "stopstart",
    "lever": "selector", "prnd": "selector", "selectorlever": "selector",
    "shiftlever": "selector",
    # AVL-DRIVE / ODRIV quantity phrasing
    "longitudinalacceleration": "ax_filt",
    "longitudinalaccelerationfiltered": "ax_filt",
    "longitudinalaccelerationraw": "ax_raw",
    "filteredlongitudinalacceleration": "ax_filt",
    "rawlongitudinalacceleration": "ax_raw",
    "verticalacceleration": "az_raw",
    "enginespeed": "engine_speed",
    "turbinespeed": "turbine_speed",
    "vehiclespeed": "vehicle_speed",
    "acceleratorpedalposition": "pedal",
    "gaspedalposition": "pedal",
    "actualgear": "gear_act",
    "targetgear": "gear_tgt",
    "enginetorque": "eng_trq",
    "crankshafttorque": "eng_trq",
    "shiftinprogressflag": "shift_in_progress",
    "torqueconverterclutch": "tcc",
    "brake": "brake",
    "vehiclestandstillstatus": "standstill",
    "stopstartstatus": "stopstart",
    "selectorleverposition": "selector",
}


class CdlParseError(ValueError):
    pass


_loaded_path: Path | None = None
_loaded_meta: dict | None = None


def _norm_key(s: str) -> str:
    s = s.strip().lower()
    s = s.replace("→", " ").replace("->", " ")
    s = re.sub(r"[^a-z0-9]+", "", s)
    return s


def resolve_canonical(label: str) -> str | None:
    """Map a CDL quantity / role / canonical name to a DriveScope signal key."""
    if not label:
        return None
    raw = label.strip()
    if raw in ALIASES:
        return ALIASES[raw]
    n = _norm_key(raw)
    if n in ALIASES:
        return ALIASES[n]
    # fuzzy contains against alias keys (prefer longer keys)
    for alias, canon in sorted(ALIASES.items(), key=lambda kv: -len(kv[0])):
        if len(alias) >= 4 and alias in n:
            return canon
    return None


def _unit_g(unit: str | None) -> bool | None:
    if not unit:
        return None
    u = unit.strip().lower()
    if u in ("g", "g's", "g_n", "gn"):
        return True
    if "m/s" in u or u in ("m/s2", "m/s^2", "mps2"):
        return False
    return None


def _base_spec() -> dict:
    return json.loads(DEFAULT_CHANNELS.read_text(encoding="utf-8"))


def _escape_exact(name: str) -> str:
    return "^" + re.escape(name) + "$"


def assignments_to_channels_json(assignments: dict[str, dict], source: str = "cdl") -> dict:
    """Merge CDL assignments into a DriveScope channels.json document.

    ``assignments``: canonical -> {channel, unit_g?, role?}
    Exact CDL channel names are prepended so they win over bundled regexes.
    """
    base = _base_spec()
    signals = base.setdefault("signals", {})
    for canon, meta in assignments.items():
        ch = (meta.get("channel") or "").strip()
        if not ch:
            continue
        slot = signals.setdefault(canon, {"patterns": [], "unit_g": False, "role": canon})
        patterns = list(slot.get("patterns") or [])
        exact = _escape_exact(ch)
        # also allow unanchored exact token as soft fallback
        soft = re.escape(ch)
        patterns = [p for p in patterns if p not in (exact, soft)]
        patterns.insert(0, exact)
        if soft != exact:
            patterns.insert(1, soft)
        slot["patterns"] = patterns
        ug = meta.get("unit_g")
        if ug is not None:
            slot["unit_g"] = bool(ug)
        if meta.get("role"):
            slot["role"] = meta["role"]
        elif "role" not in slot:
            slot["role"] = canon
    base["_comment"] = (
        f"Auto-built from vehicle CDL ({source}). Exact channel names from the "
        "CDL are preferred; bundled regex patterns remain as fallback."
    )
    base["_cdl_assignments"] = {
        c: {"channel": m["channel"], "unit_g": m.get("unit_g"), "role": m.get("role")}
        for c, m in assignments.items()
    }
    return base


def _add(assignments: dict, label: str, channel: str, unit: str | None = None, role: str | None = None):
    canon = resolve_canonical(label)
    if not canon:
        return
    ch = (channel or "").strip()
    if not ch or ch.lower() in ("none", "n/a", "-", "null"):
        return
    # strip common device prefixes: "Device\\Channel" → keep full + bare
    entry = assignments.get(canon, {})
    # prefer first non-empty; don't overwrite a richer earlier hit unless new is exact-looking
    if entry.get("channel") and "\\" not in entry["channel"] and "\\" in ch:
        pass  # keep cleaner name
    else:
        entry["channel"] = ch
    ug = _unit_g(unit)
    if ug is not None:
        entry["unit_g"] = ug
    entry["role"] = role or label.strip()
    assignments[canon] = entry


def _parse_json(text: str) -> dict[str, dict]:
    obj = json.loads(text)
    assignments: dict[str, dict] = {}
    if isinstance(obj, dict) and isinstance(obj.get("signals"), dict):
        # DriveScope channels.json — extract first exact-ish pattern as assignment
        for canon, meta in obj["signals"].items():
            if not isinstance(meta, dict):
                continue
            pats = meta.get("patterns") or []
            channel = meta.get("channel") or meta.get("name")
            if not channel and pats:
                # unwrap ^name$ patterns into a concrete name when possible
                m = re.match(r"^\^(.+)\$$", pats[0])
                channel = re.sub(r"\\(.)", r"\1", m.group(1)) if m else None
            if channel:
                _add(assignments, canon, str(channel),
                     "g" if meta.get("unit_g") else None,
                     meta.get("role"))
        return assignments
    if isinstance(obj, dict) and isinstance(obj.get("channels"), dict):
        obj = obj["channels"]
    if isinstance(obj, dict) and isinstance(obj.get("assignments"), dict):
        obj = obj["assignments"]
    if isinstance(obj, list):
        for row in obj:
            if not isinstance(row, dict):
                continue
            label = row.get("signal") or row.get("canonical") or row.get("quantity") or row.get("role") or row.get("name")
            channel = row.get("channel") or row.get("measurement") or row.get("mdf") or row.get("value")
            if label and channel:
                _add(assignments, str(label), str(channel), row.get("unit"), row.get("role"))
        return assignments
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).startswith("_"):
                continue
            if isinstance(v, str):
                _add(assignments, str(k), v)
            elif isinstance(v, dict):
                ch = v.get("channel") or v.get("name") or v.get("measurement")
                if ch:
                    _add(assignments, str(k), str(ch), v.get("unit"), v.get("role"))
        return assignments
    raise CdlParseError("unsupported JSON shape for channel definition list")


def _parse_xml(text: str) -> dict[str, dict]:
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise CdlParseError(f"invalid XML CDL: {e}") from e
    assignments: dict[str, dict] = {}
    for el in root.iter():
        tag = el.tag.split("}")[-1].lower()
        if tag not in ("channel", "signal", "quantity", "measurement", "item", "entry"):
            # also accept any element that carries both quantity + name attrs
            attrs = {k.lower(): v for k, v in el.attrib.items()}
            if not (("channel" in attrs or "name" in attrs or "measurement" in attrs)
                    and ("quantity" in attrs or "signal" in attrs or "role" in attrs or "canonical" in attrs)):
                continue
        attrs = {k.lower(): v for k, v in el.attrib.items()}
        label = (attrs.get("quantity") or attrs.get("signal") or attrs.get("role")
                 or attrs.get("canonical") or attrs.get("id") or (el.text or "").strip())
        channel = (attrs.get("channel") or attrs.get("measurement") or attrs.get("name")
                   or attrs.get("mdf") or attrs.get("value"))
        if label and channel:
            _add(assignments, label, channel, attrs.get("unit"), attrs.get("role"))
    return assignments


def _looks_like_header(cells: list[str]) -> bool:
    joined = " ".join(_norm_key(c) for c in cells)
    keys = ("signal", "channel", "quantity", "measurement", "canonical", "role", "name", "unit")
    return sum(1 for k in keys if k in joined) >= 2


def _map_header(cells: list[str]) -> dict[str, int]:
    idx = {}
    for i, c in enumerate(cells):
        n = _norm_key(c)
        if n in ("signal", "canonical", "quantity", "role", "physicalquantity", "drivescope", "parameter"):
            idx.setdefault("label", i)
        elif n in ("channel", "measurement", "mdfname", "mdfchannel", "name", "varname", "signalname"):
            # prefer concrete channel over generic name when both exist
            if n in ("channel", "measurement", "mdfname", "mdfchannel", "varname"):
                idx["channel"] = i
            else:
                idx.setdefault("channel", i)
        elif n in ("unit", "units"):
            idx["unit"] = i
    return idx


def _parse_delimited(text: str) -> dict[str, dict]:
    assignments: dict[str, dict] = {}
    # sniff delimiter
    sample = text[:2048]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delim = dialect.delimiter
    except csv.Error:
        if sample.count(";") >= sample.count(",") and sample.count(";") >= sample.count("\t"):
            delim = ";"
        elif sample.count("\t") >= sample.count(","):
            delim = "\t"
        else:
            delim = ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    rows = [[c.strip() for c in r] for r in rows if any(c.strip() for c in r)]
    if not rows:
        return assignments
    start = 0
    colmap = {"label": 0, "channel": 1}
    if _looks_like_header(rows[0]):
        colmap = _map_header(rows[0]) or colmap
        start = 1
    li, ci = colmap.get("label", 0), colmap.get("channel", 1)
    ui = colmap.get("unit")
    for r in rows[start:]:
        if max(li, ci) >= len(r):
            continue
        label, channel = r[li], r[ci]
        # if first col looks like a channel and second like a role, swap when needed
        if resolve_canonical(label) is None and resolve_canonical(channel) is not None:
            label, channel = channel, label
        unit = r[ui] if ui is not None and ui < len(r) else None
        _add(assignments, label, channel, unit)
    return assignments


def _parse_key_value(text: str) -> dict[str, dict]:
    assignments: dict[str, dict] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";", "//", "--")):
            continue
        if line.startswith("[") and line.endswith("]"):
            continue  # INI section headers
        # key = value   OR   key: value   OR   key<TAB>value
        m = re.match(r"^([^=:\t]+)\s*[=:]\s*(.+)$", line)
        if not m:
            m = re.match(r"^([^\t]+)\t+(.+)$", line)
        if not m:
            # whitespace split (last token = channel if >2 tokens take last)
            parts = re.split(r"\s{2,}|\s+", line)
            if len(parts) >= 2:
                label, channel = " ".join(parts[:-1]), parts[-1]
                _add(assignments, label, channel)
            continue
        label, channel = m.group(1).strip(), m.group(2).strip()
        # strip trailing inline comments
        channel = re.split(r"\s+#|\s+//|\s+;", channel)[0].strip().strip('"').strip("'")
        # optional "channel | unit"
        unit = None
        if "|" in channel:
            channel, unit = [x.strip() for x in channel.split("|", 1)]
        _add(assignments, label, channel, unit)
    return assignments


def parse_cdl_text(text: str) -> dict[str, dict]:
    text = text.lstrip("\ufeff").strip()
    if not text:
        raise CdlParseError("empty CDL file")
    if text[:1] in "{[":
        return _parse_json(text)
    if text[:1] == "<" or text.lower().startswith("<?xml"):
        return _parse_xml(text)

    # Prefer delimited when a header row is present; else try key=value first.
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.strip().startswith(("#", ";", "//"))]
    head = lines[0] if lines else ""
    if any(d in head for d in (",", ";", "\t")) and _looks_like_header(re.split(r"[,;\t|]", head)):
        got = _parse_delimited(text)
        if got:
            return got
    kv = _parse_key_value(text)
    if kv:
        return kv
    got = _parse_delimited(text)
    if got:
        return got
    raise CdlParseError(
        "could not parse CDL — expected key=value, CSV (signal,channel), "
        "JSON channels map, or XML channel list"
    )


def parse_cdl_bytes(data: bytes, filename: str = "upload.cdl") -> dict[str, dict]:
    if not data:
        raise CdlParseError("empty CDL file")
    # UTF-8 / UTF-16 / Latin-1 fallbacks (INCA/Windows exports vary)
    text = None
    for enc in ("utf-8-sig", "utf-16", "utf-16-le", "cp1252", "latin-1"):
        try:
            text = data.decode(enc)
            if "\x00" in text[:200] and enc.startswith("utf-8"):
                continue
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise CdlParseError("could not decode CDL text")
    # JSON channels.json uploaded with .cdl extension
    name = (filename or "").lower()
    if name.endswith(".json") or text.lstrip().startswith("{"):
        try:
            return _parse_json(text)
        except json.JSONDecodeError:
            if name.endswith(".json"):
                raise CdlParseError("invalid JSON channel map")
    return parse_cdl_text(text)


def fuzzy_match_channel(wanted: str, available: list[str]) -> str | None:
    """Resolve a CDL channel name against names present in an MDF recording."""
    if not wanted:
        return None
    avail = list(dict.fromkeys(available))  # stable unique
    # exact
    for ch in avail:
        if ch == wanted:
            return ch
    # case-insensitive
    low = {ch.lower(): ch for ch in avail}
    if wanted.lower() in low:
        return low[wanted.lower()]
    # strip device prefix Device\Name
    bare_wanted = wanted.split("\\")[-1]
    bare_map = {}
    for ch in avail:
        bare_map.setdefault(ch.split("\\")[-1].lower(), ch)
    if bare_wanted.lower() in bare_map:
        return bare_map[bare_wanted.lower()]
    # normalized alphanumeric compare
    def norm(s: str) -> str:
        return re.sub(r"[^a-z0-9]", "", s.lower())
    nw = norm(bare_wanted)
    for ch in avail:
        if norm(ch.split("\\")[-1]) == nw:
            return ch
    # containment (prefer shortest channel name)
    hits = [ch for ch in avail if nw and (nw in norm(ch) or norm(ch.split("\\")[-1]) in nw)]
    if hits:
        hits.sort(key=lambda c: (c.count("\\"), "CAN" in c.upper(), len(c)))
        return hits[0]
    return None


def refine_assignments_against_mdf(assignments: dict[str, dict], available: list[str]) -> dict[str, dict]:
    """Rewrite CDL channel names to the best matching MDF channel when needed."""
    out = {}
    for canon, meta in assignments.items():
        hit = fuzzy_match_channel(meta.get("channel", ""), available)
        m = dict(meta)
        if hit:
            m["channel"] = hit
            m["matched"] = True
        else:
            m["matched"] = False
        out[canon] = m
    return out


def load_from_bytes(data: bytes, filename: str = "upload.cdl") -> tuple[dict, dict]:
    """Parse upload → (channels.json dict, meta)."""
    assignments = parse_cdl_bytes(data, filename=filename)
    if not assignments:
        raise CdlParseError(
            "CDL contained no recognizable drivability signals. "
            "Use canonical names (pedal, vehicle_speed, …) or AVL quantity labels."
        )
    channels_json = assignments_to_channels_json(assignments, source=filename)
    meta = {
        "filename": filename,
        "n_assigned": len(assignments),
        "assignments": {
            c: {"channel": m["channel"], "role": m.get("role"), "unit_g": m.get("unit_g")}
            for c, m in assignments.items()
        },
    }
    return channels_json, meta


def save_active(channels_json: dict, raw: bytes | None = None, meta: dict | None = None) -> Path:
    USER_DIR.mkdir(parents=True, exist_ok=True)
    ACTIVE_CHANNELS.write_text(json.dumps(channels_json, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if raw is not None:
        ACTIVE_CDL.write_bytes(raw)
    if meta is not None:
        ACTIVE_META.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    global _loaded_path, _loaded_meta
    _loaded_path = ACTIVE_CHANNELS
    _loaded_meta = meta
    return ACTIVE_CHANNELS


def clear_active() -> None:
    global _loaded_path, _loaded_meta
    for p in (ACTIVE_CHANNELS, ACTIVE_CDL, ACTIVE_META):
        try:
            p.unlink()
        except OSError:
            pass
    _loaded_path = None
    _loaded_meta = None


def active_config_path() -> Path:
    """Path ChannelMap should load — user CDL override if present, else bundled."""
    if ACTIVE_CHANNELS.exists():
        return ACTIVE_CHANNELS
    return DEFAULT_CHANNELS


def active_meta() -> dict:
    global _loaded_meta
    if _loaded_meta is not None:
        return _loaded_meta
    if ACTIVE_META.exists():
        try:
            _loaded_meta = json.loads(ACTIVE_META.read_text(encoding="utf-8"))
            return _loaded_meta
        except (OSError, json.JSONDecodeError):
            pass
    if ACTIVE_CHANNELS.exists():
        return {"filename": ACTIVE_CHANNELS.name, "n_assigned": None, "source": str(ACTIVE_CHANNELS)}
    return {"filename": DEFAULT_CHANNELS.name, "n_assigned": None, "source": str(DEFAULT_CHANNELS), "bundled": True}


def status() -> dict:
    path = active_config_path()
    meta = active_meta()
    assignments = {}
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
        assignments = cfg.get("_cdl_assignments") or {}
    except (OSError, json.JSONDecodeError):
        pass
    return {
        "source": str(path),
        "bundled": path == DEFAULT_CHANNELS,
        "filename": meta.get("filename"),
        "n_assigned": meta.get("n_assigned") if meta.get("n_assigned") is not None else len(assignments),
        "assignments": meta.get("assignments") or assignments,
    }
