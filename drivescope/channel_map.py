"""Configurable channel-name resolver.

Channel names differ across OEMs/programs, so the engine never hard-codes them.
A canonical signal (e.g. 'ax_filt') maps to an ordered list of regex candidates;
the first channel in the file that matches wins. Unmatched signals are reported
so the UI/CLI can surface them and the user can extend the config.

When a vehicle ``.cdl`` has been uploaded, ``cdl_loader.active_config_path()``
points at a generated channels.json whose patterns prefer the CDL's exact names.
"""
import json, re
from pathlib import Path

DEFAULT_CONFIG = Path(__file__).parent / "config" / "channels.json"


def _default_path():
    try:
        from . import cdl_loader
        return cdl_loader.active_config_path()
    except Exception:
        return DEFAULT_CONFIG


class ChannelMap:
    def __init__(self, config_path=None):
        path = Path(config_path) if config_path else _default_path()
        self.config_path = path
        cfg = json.loads(path.read_text(encoding="utf-8"))
        self.spec = cfg["signals"]
        self.cdl_assignments = cfg.get("_cdl_assignments") or {}
        self.resolved = {}      # canonical -> actual channel name
        self.unit_g = {}        # canonical -> bool (convert g->m/s^2)
        self.unresolved = []    # canonical names with no match
        self.match_source = {}  # canonical -> "cdl" | "pattern"

    def resolve(self, available_channels):
        """Match canonical signals against the channel names present in the file."""
        from . import cdl_loader

        def score(name):
            s = 0
            if "\\" in name: s += 10
            if "CAN" in name.upper(): s += 5
            return s

        chans = sorted(set(available_channels), key=score)
        self.resolved.clear()
        self.unit_g.clear()
        self.unresolved.clear()
        self.match_source.clear()

        for canon, meta in self.spec.items():
            hit = None
            src = None
            # 1) CDL exact / fuzzy assignment against the recording
            cdl = self.cdl_assignments.get(canon) or {}
            wanted = (cdl.get("channel") or "").strip()
            if wanted:
                hit = cdl_loader.fuzzy_match_channel(wanted, chans)
                if hit:
                    src = "cdl"
            # 2) regex patterns (CDL exact patterns are already prepended)
            if not hit:
                for pat in meta.get("patterns") or []:
                    try:
                        rx = re.compile(pat, re.IGNORECASE)
                    except re.error:
                        continue
                    for ch in chans:
                        if rx.search(ch):
                            hit = ch
                            src = "pattern"
                            break
                    if hit:
                        break
            if hit:
                self.resolved[canon] = hit
                ug = meta.get("unit_g")
                if cdl.get("unit_g") is not None:
                    ug = cdl["unit_g"]
                self.unit_g[canon] = bool(ug)
                self.match_source[canon] = src or "pattern"
            else:
                self.unresolved.append(canon)
        return self.resolved

    def role(self, canon):
        return self.spec.get(canon, {}).get("role", canon)

    def has(self, canon):
        return canon in self.resolved
