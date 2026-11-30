"""Lightweight 24h resource trend (v2.13.0 — proposal §2.2).

The dashboard sampler already collects RAM/CPU/disk every ~2s; this
module keeps a bounded ring of downsampled points (one per ~30s) and
persists them to a small JSON file so the sparkline survives restarts.

Storage: <config_dir>/trend.json — atomic replace, capped at
MAX_POINTS entries, never raises on read/write errors.
"""
import json
import os

from ui.theme import config_dir

MAX_POINTS = 288  # 24h at 5-minute resolution
FILE = "trend.json"

# Downsample: only keep one point every SAMPLE_EVERY seconds.
SAMPLE_EVERY = 300

_points = []          # [[ts, ram_pct, cpu_pct, disk_pct], ...] ascending
_last_ts = 0.0
_loaded = False


def path() -> str:
    return os.path.join(config_dir(), FILE)


def _load():
    global _points, _loaded
    _loaded = True
    try:
        with open(path(), encoding="utf-8") as f:
            data = json.load(f)
        pts = data.get("points", [])
        if isinstance(pts, list):
            _points = [p for p in pts
                       if isinstance(p, list) and len(p) == 4][-MAX_POINTS:]
    except Exception:  # noqa: BLE001
        _points = []


def add_sample(ts: float, ram_pct: float, cpu_pct: float,
               disk_pct: float, persist: bool = True) -> bool:
    """Record one downsampled point. Returns True when it was stored."""
    global _points, _last_ts
    if not _loaded:
        _load()
    ts = float(ts)
    if _points and ts - _points[-1][0] < SAMPLE_EVERY * 0.9:
        return False
    if ts <= _last_ts:
        return False
    _last_ts = ts
    _points.append([round(ts, 1),
                    round(float(ram_pct or 0), 1),
                    round(float(cpu_pct or 0), 1),
                    round(float(disk_pct or 0), 1)])
    if len(_points) > MAX_POINTS:
        _points = _points[-MAX_POINTS:]
    if persist:
        save()
    return True


def points() -> list:
    if not _loaded:
        _load()
    return list(_points)


def save():
    try:
        tmp = path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"points": _points}, f)
        os.replace(tmp, path())
    except Exception:  # noqa: BLE001
        pass


def clear():
    global _points, _last_ts
    _points, _last_ts = [], 0.0
    save()
