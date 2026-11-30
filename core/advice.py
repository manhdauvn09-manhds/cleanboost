"""Recommended actions engine (v2.13.0 — proposal §2.2).

Turns live system numbers into a short, prioritized list of safe
one-click actions for the Overview page. Every advice item is
navigational or runs the existing safe pipelines — this module never
deletes anything itself.

Never raises: returns a list (possibly empty) of
    {"id", "title", "detail", "priority"}   # priority 0 = first shown
"""
import sys
import time

GB = 1024 ** 3


def _days_since_last_clean() -> "int | None":
    try:
        from datetime import datetime
        import json
        from cleaner import action_log
        last = None
        with open(action_log.path(), encoding="utf-8",
                  errors="replace") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                if e.get("action") not in ("clean", "auto_clean_scan",
                                           "clean_special"):
                    continue
                ts = e.get("ts")
                try:
                    ts = (float(ts) if isinstance(ts, (int, float))
                          else datetime.fromisoformat(ts).timestamp())
                except (TypeError, ValueError):
                    continue
                last = max(last or 0.0, ts)
        if last is None:
            return None
        return int((time.time() - last) / 86400)
    except Exception:  # noqa: BLE001
        return None


def get_advice(ram_pct=None, disk_free_pct=None,
               quar_count=0, quar_bytes=0,
               days_since_clean=None, startup_count=0,
               junk_bytes=None) -> list:
    """Build the advice list from caller-supplied live numbers.

    All parameters optional — missing data simply skips that rule, so
    the dashboard can call this with whatever the last sample had.
    """
    out = []
    try:
        if ram_pct is not None and ram_pct >= 85:
            out.append({
                "id": "emergency_ram",
                "title": "RAM is running high",
                "detail": (f"RAM is at {ram_pct:.0f}%. Review the heaviest "
                           "apps and close what you don't need."),
                "priority": 0,
            })
        if disk_free_pct is not None and disk_free_pct <= 10:
            out.append({
                "id": "disk_low",
                "title": "Disk almost full",
                "detail": (f"Only {disk_free_pct:.0f}% free. Run a cleanup "
                           "or check the largest files."),
                "priority": 1,
            })
        if junk_bytes:
            gb = junk_bytes / GB
            if gb >= 1:
                out.append({
                    "id": "junk_ready",
                    "title": f"{gb:.1f} GB of junk is ready to clean",
                    "detail": ("A previous scan found recoverable space. "
                               "Open Disk Cleaner to review."),
                    "priority": 2,
                })
        if quar_bytes >= 1 * GB or (quar_count and quar_bytes >= 500 * 1024 ** 2):
            gb = quar_bytes / GB
            out.append({
                "id": "quarantine_big",
                "title": f"Quarantine holds {gb:.1f} GB",
                "detail": ("Quarantined files are still on disk. Delete "
                           "permanently to reclaim the space."),
                "priority": 3,
            })
        if days_since_clean is None:
            out.append({
                "id": "never_cleaned",
                "title": "First cleanup not run yet",
                "detail": ("Run Optimize 1-Click for a safe first pass "
                           "(quarantine only, nothing is deleted)."),
                "priority": 4,
            })
        elif days_since_clean >= 14:
            out.append({
                "id": "clean_stale",
                "title": (f"No cleanup for {days_since_clean} days"),
                "detail": ("A quick level-1 pass keeps caches from piling "
                           "up again."),
                "priority": 4,
            })
        if startup_count >= 15:
            out.append({
                "id": "startup_heavy",
                "title": f"{startup_count} apps launch at startup",
                "detail": ("Review the Startup page — disabling heavy "
                           "entries speeds up boot."),
                "priority": 5,
            })
    except Exception:  # noqa: BLE001
        pass
    out.sort(key=lambda a: a.get("priority", 99))
    return out[:4]


def collect_live_advice() -> list:
    """Convenience: gather live numbers then get_advice(). Never raises."""
    try:
        from core import system_info
        mem = system_info.memory()
        disk = system_info.disk("C:\\" if sys.platform == "win32" else "/")
        ram = mem.get("percent")
        disk_free = 100 - disk.get("percent", 0)
    except Exception:  # noqa: BLE001
        ram = disk_free = None
    try:
        from cleaner import quarantine as Q
        quar_count = len(Q.list_items())
        quar_bytes = Q.total_size()
    except Exception:  # noqa: BLE001
        quar_count, quar_bytes = 0, 0
    try:
        from core import startup as startup_mod
        startup_count = len(startup_mod.list_startup())
    except Exception:  # noqa: BLE001
        startup_count = 0
    return get_advice(ram_pct=ram, disk_free_pct=disk_free,
                      quar_count=quar_count, quar_bytes=quar_bytes,
                      days_since_clean=_days_since_last_clean(),
                      startup_count=startup_count)
