"""Configurable channel-name resolver.

Channel names differ across OEMs/programs, so the engine never hard-codes them.
A canonical signal (e.g. 'ax_filt') maps to an ordered list of regex candidates;
the first channel in the file that matches wins. Unmatched signals are reported
so the UI/CLI can surface them and the user can extend the config.

CDL files can supply direct mappings that take priority over regex patterns.
"""
import json, re, tempfile
from pathlib import Path

DEFAULT_CONFIG = Path(__file__).parent / "config" / "channels.json"


class ChannelMap:
    def __init__(self, config_path=None, config_dict=None):
        if config_dict is not None:
            cfg = config_dict
        elif config_path:
            cfg = json.loads(Path(config_path).read_text(encoding="utf-8"))
        else:
            cfg = json.loads(DEFAULT_CONFIG.read_text(encoding="utf-8"))
        self.spec = cfg["signals"]
        self.cdl_meta = cfg.get("_cdl")
        self.resolved = {}      # canonical -> actual channel name
        self.unit_g = {}        # canonical -> bool (convert g->m/s^2)
        self.unresolved = []    # canonical names with no match
        self.mapping_method = {}  # canonical -> 'cdl' | 'pattern' | 'fuzzy'

    @classmethod
    def from_cdl(cls, cdl_path, mdf_channels=None):
        """Build a ChannelMap from a vehicle .cdl file."""
        from .cdl_parser import parse_cdl_file
        cfg = parse_cdl_file(cdl_path, mdf_channels=mdf_channels)
        return cls(config_dict=cfg)

    def resolve(self, available_channels):
        """Match canonical signals against the channel names present in the file."""
        # prefer 'base' channel names (no backslash device suffix, no CAN-monitor dupes)
        def score(name):
            s = 0
            if "\\" in name: s += 10
            if "CAN" in name.upper(): s += 5
            return s
        chans = sorted(set(available_channels), key=score)
        chan_set = set(available_channels)

        for canon, meta in self.spec.items():
            hit = None
            method = None

            # CDL direct mapping: try exact name first
            if self.cdl_meta and canon in self.cdl_meta.get("mappings", {}):
                cdl_ch = self.cdl_meta["mappings"][canon].get("channel")
                if cdl_ch:
                    if cdl_ch in chan_set:
                        hit, method = cdl_ch, "cdl"
                    else:
                        for ch in chans:
                            if ch.lower() == cdl_ch.lower() or ch.endswith("\\" + cdl_ch):
                                hit, method = ch, "cdl"
                                break

            # Regex patterns (CDL may have inserted exact-match patterns at front)
            if not hit:
                for pat in meta.get("patterns", []):
                    rx = re.compile(pat, re.IGNORECASE)
                    for ch in chans:
                        if rx.search(ch):
                            hit = ch
                            method = "cdl" if self.cdl_meta and canon in self.cdl_meta.get("mappings", {}) else "pattern"
                            break
                    if hit:
                        break

            if hit:
                self.resolved[canon] = hit
                self.unit_g[canon] = bool(meta.get("unit_g"))
                self.mapping_method[canon] = method or "pattern"
            else:
                self.unresolved.append(canon)
        return self.resolved

    def role(self, canon):
        return self.spec.get(canon, {}).get("role", canon)

    def has(self, canon):
        return canon in self.resolved

    def save_temp_config(self) -> str:
        """Write current spec to a temp JSON file (for CLI / API handoff)."""
        cfg = {"signals": self.spec}
        if self.cdl_meta:
            cfg["_cdl"] = self.cdl_meta
        tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        json.dump(cfg, tmp)
        tmp.close()
        return tmp.name
