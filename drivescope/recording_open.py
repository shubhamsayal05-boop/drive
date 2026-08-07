"""Open MDF recordings once — shared by analyze and pedal benchmark."""
from __future__ import annotations

from pathlib import Path

from asammdf import MDF

from .channel_map import ChannelMap
from .loader import Recording

RECORDING_EXTS = (".mf4", ".mdf", ".mf3", ".dat")


def recording_suffix(filename: str) -> str:
    """Return MDF suffix for names like foo.dat.cdl -> .dat, bar.mf4 -> .mf4."""
    low = (filename or "").lower()
    for ext in RECORDING_EXTS:
        if low.endswith(ext):
            return ext
    return Path(filename).suffix or ".dat"


def is_recording_file(filename: str) -> bool:
    low = (filename or "").lower()
    return any(low.endswith(ext) for ext in RECORDING_EXTS)


def open_recording(path, channel_config=None, cdl_path=None) -> Recording:
    """Open MDF once and resolve channels (CDL or default patterns)."""
    path = str(path)
    if cdl_path:
        mdf = MDF(path)
        try:
            chans = list(mdf.channels_db.keys())
        finally:
            try:
                mdf.close()
            except Exception:
                pass
        cmap = ChannelMap.from_cdl(cdl_path, mdf_channels=chans)
        cmap.resolve(chans)
        return Recording(path, cmap, skip_resolve=True)
    cmap = ChannelMap(channel_config)
    return Recording(path, cmap)


def close_recording(rec: Recording) -> None:
    try:
        rec.mdf.close()
    except Exception:
        pass
