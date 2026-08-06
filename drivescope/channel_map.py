"""Configurable channel-name resolver.

Channel names differ across OEMs/programs, so the engine never hard-codes them.
A canonical signal (e.g. 'ax_filt') maps to an ordered list of regex candidates;
the first channel in the file that matches wins. Unmatched signals are reported
so the UI/CLI can surface them and the user can extend the config.

CDL (.cdl) files provide per-vehicle explicit assignments that take priority
over regex pattern matching.
"""
import json, re
from pathlib import Path

DEFAULT_CONFIG = Path(__file__).parent / "config" / "channels.json"


class ChannelMap:
    def __init__(self, config_path=None, cdl_assignments=None):
        cfg = json.loads(Path(config_path or DEFAULT_CONFIG).read_text(encoding="utf-8"))
        self.spec = cfg["signals"]
        self.cdl_assignments = dict(cdl_assignments or {})
        self.resolved = {}      # canonical -> actual channel name
        self.unit_g = {}        # canonical -> bool (convert g->m/s^2)
        self.unresolved = []    # canonical names with no match
        self.cdl_used = []      # canonical names resolved via CDL

    @classmethod
    def from_cdl(cls, cdl_path=None, cdl_text=None, base_config=None):
        from .cdl_parser import parse_cdl, parse_cdl_file
        if cdl_text is not None:
            assignments = parse_cdl(cdl_text)
        elif cdl_path:
            assignments = parse_cdl_file(cdl_path)
        else:
            assignments = {}
        return cls(config_path=base_config, cdl_assignments=assignments)

    def resolve(self, available_channels):
        """Match canonical signals against the channel names present in the file."""
        avail = set(available_channels)
        # prefer 'base' channel names (no backslash device suffix, no CAN-monitor dupes)
        def score(name):
            s = 0
            if "\\" in name: s += 10
            if "CAN" in name.upper(): s += 5
            return s
        chans = sorted(avail, key=score)

        # 1) CDL explicit assignments (highest priority)
        for canon, ch_name in self.cdl_assignments.items():
            if canon not in self.spec:
                continue
            hit = None
            if ch_name in avail:
                hit = ch_name
            else:
                # fuzzy: case-insensitive exact or suffix match
                cn = ch_name.lower()
                for ch in chans:
                    if ch.lower() == cn or ch.lower().endswith(cn) or cn.endswith(ch.lower()):
                        hit = ch
                        break
            if hit:
                self.resolved[canon] = hit
                self.unit_g[canon] = bool(self.spec[canon].get("unit_g"))
                self.cdl_used.append(canon)

        # 2) Regex patterns from channels.json for anything not yet resolved
        for canon, meta in self.spec.items():
            if canon in self.resolved:
                continue
            hit = None
            for pat in meta["patterns"]:
                rx = re.compile(pat, re.IGNORECASE)
                for ch in chans:
                    if rx.search(ch):
                        hit = ch
                        break
                if hit:
                    break
            if hit:
                self.resolved[canon] = hit
                self.unit_g[canon] = bool(meta.get("unit_g"))
            else:
                self.unresolved.append(canon)
        return self.resolved

    def role(self, canon):
        return self.spec.get(canon, {}).get("role", canon)

    def has(self, canon):
        return canon in self.resolved
