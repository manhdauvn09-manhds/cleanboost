"""Dry-run scan: only COUNTS size, deletes NOTHING.

Level 1 dry-run scan. Real cleanup + quarantine are handled by clean.py.

v2.13.0 (proposal §2.1): scan_rules() runs rules in a thread pool
(IO-bound, so threads beat sequential wall-clock several-fold), reports
progress via a callback, honors the user exclusion list and offers a
short-TTL in-memory cache for repeat scans in one session (display
only — clean_rules always re-checks every path on disk).
"""
import ctypes
import fnmatch
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from cleaner import engine
from cleaner.fs_walk import safe_walk
from safety import protected


MAX_PATHS = 200_000  # cap to avoid RAM blowup on whole-drive scans
CACHE_TTL = 300  # seconds a cached scan_all result stays valid

# ------------------------- v2.13.0 scan cache -------------------------
# Keyed by (level, sorted rule ids). Invalidated by clear_cache() after
# any real cleanup, and never used for collect_paths results (cleanup
# needs fresh paths anyway) unless explicitly asked.
class _ScanCache:
    key: object = None
    at: float = 0.0
    results: "list | None" = None


_cache = _ScanCache()


def clear_cache():
    _cache.key, _cache.at, _cache.results = None, 0.0, None


def _match(name: str, patterns: list, exclude: list) -> bool:
    if exclude and any(fnmatch.fnmatch(name, e) for e in exclude):
        return False
    return any(fnmatch.fnmatch(name, p) for p in patterns)


def _old_enough(path: str, min_age_days: int) -> bool:
    if not min_age_days:
        return True
    try:
        return (time.time() - os.path.getmtime(path)) >= min_age_days * 86400
    except OSError:
        return False


def scan_rule(rule: dict, collect_paths: bool = False) -> dict:
    """Returns {rule, size, count, samples[], paths?[], error?}.

    collect_paths=True: also returns the full file list (used for real cleanup).
    """
    if rule.get("special"):
        return _scan_special(rule)
    size, count, samples = 0, 0, []
    paths = [] if collect_paths else None
    patterns = rule.get("patterns", ["*"])
    exclude = rule.get("exclude", [])
    min_age = rule.get("min_age_days", 0)
    truncated = False
    scan_error_count = 0
    scan_error_samples = []
    from cleaner import exclusions  # cheap local import (avoids cycles)

    def consider(fp: str) -> bool:
        """Process one file. Returns False when the path cap is hit."""
        nonlocal size, count, truncated
        try:
            # v2.13.0: user exclusions beat everything except protected paths.
            if exclusions.is_excluded(fp):
                return True
            if not _match(os.path.basename(fp), patterns, exclude):
                return True
            if not _old_enough(fp, min_age):
                return True
            size += os.path.getsize(fp)
            count += 1
            if len(samples) < 5:
                samples.append(fp)
            if paths is not None:
                if len(paths) >= MAX_PATHS:
                    truncated = True
                    return False
                paths.append(fp)
            return True
        except OSError:
            return True  # locked / vanished mid-scan -> skip

    def on_walk_error(exc):
        nonlocal scan_error_count
        filename = getattr(exc, "filename", None) or "<unknown path>"
        scan_error_count += 1
        if len(scan_error_samples) < 20:
            scan_error_samples.append(str(filename))

    for base in engine.resolve_paths(rule):
        if truncated:
            break
        if protected.is_protected_path(base):
            continue
        if exclusions.is_excluded(base):
            continue
        if os.path.isfile(base):
            consider(base)
        else:
            # v2.6.1: safe_walk never descends into junctions (Windows
            # "Application Data" loops) and caps depth.
            for root, _dirs, filenames in safe_walk(base, onerror=on_walk_error):
                if protected.is_protected_path(root):
                    continue
                for fn in filenames:
                    if not consider(os.path.join(root, fn)):
                        break
                else:
                    continue
                break
    out = {"rule": rule, "size": size, "count": count, "samples": samples}
    if paths is not None:
        out["paths"] = paths
    if truncated:
        out["truncated"] = True
    if scan_error_count:
        out["scan_errors"] = {"count": scan_error_count,
                              "samples": scan_error_samples}
    return out


def _dir_size(path: str):
    total, count = 0, 0
    for root, _d, files in safe_walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(root, fn))
                count += 1
            except OSError:
                continue
    return total, count


def _shell32():
    """shell32 with declared SHQueryRecycleBinW (v2.8.0 hardening)."""
    lib = ctypes.WinDLL("shell32", use_last_error=True)
    lib.SHQueryRecycleBinW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
    lib.SHQueryRecycleBinW.restype = ctypes.c_long  # HRESULT
    return lib


def _scan_special(rule: dict) -> dict:
    kind = rule["special"]
    if kind in ("update_cache", "dism_cleanup", "dism_resetbase",
                "orphan_apps", "hibernate_off", "old_restore_points",
                "docker_prune", "apt_clean", "snap_old", "old_kernels",
                "delivery_opt_cache"):
        return _scan_special2(rule)
    if kind == "recycle_bin" and sys.platform == "win32":
        try:
            class _INFO(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_ulong),
                            ("i64Size", ctypes.c_longlong),
                            ("i64NumItems", ctypes.c_longlong)]
            info = _INFO()
            info.cbSize = ctypes.sizeof(_INFO)
            ok = _shell32().SHQueryRecycleBinW(None,
                                               ctypes.byref(info))
            if ok == 0:
                return {"rule": rule, "size": info.i64Size,
                        "count": info.i64NumItems, "samples": []}
        except Exception:  # noqa: BLE001
            pass
        return {"rule": rule, "size": 0, "count": 0, "samples": [],
                "error": "Could not read Recycle Bin"}
    if kind == "trash":
        p = os.path.expanduser("~/.local/share/Trash/files")
        if os.path.isdir(p):
            s, c = _dir_size(p)
            return {"rule": rule, "size": s, "count": c, "samples": []}
        return {"rule": rule, "size": 0, "count": 0, "samples": []}
    if kind == "journal":
        try:
            r = subprocess.run(["journalctl", "--disk-usage"],
                               capture_output=True, text=True, timeout=10)
            m = re.search(r"take up ([\d.]+)([KMG])", r.stdout)
            if m:
                mult = {"K": 1024, "M": 1024 ** 2, "G": 1024 ** 3}[m.group(2)]
                return {"rule": rule,
                        "size": int(float(m.group(1)) * mult),
                        "count": 0, "samples": [],
                        "note": "On real clean: journalctl --vacuum-time=7d"}
        except Exception:  # noqa: BLE001
            pass
        return {"rule": rule, "size": 0, "count": 0, "samples": []}
    return {"rule": rule, "size": 0, "count": 0, "samples": [],
            "error": f"special '{kind}' not supported"}


def _scan_special2(rule: dict) -> dict:
    """Special rules (levels 2/3)."""
    from cleaner import sysclean, orphan_detector
    kind = rule["special"]
    if kind == "update_cache":
        dl = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                          "SoftwareDistribution", "Download")
        s, c = _dir_size(dl) if os.path.isdir(dl) else (0, 0)
        return {"rule": rule, "size": s, "count": c, "samples": []}
    if kind == "dism_cleanup":
        return {"rule": rule, "size": 0, "count": 0, "samples": [],
                "note": "Runs DISM StartComponentCleanup (takes a few minutes)"}
    if kind == "dism_resetbase":
        return {"rule": rule, "size": 0, "count": 0, "samples": [],
                "note": "DISM /ResetBase — CANNOT be undone"}
    if kind == "orphan_apps":
        orphans = orphan_detector.detect_orphans()
        total = sum(o["size"] for o in orphans)
        hi = sum(1 for o in orphans if o["confidence"] == "high")
        samples = [f"[{o['confidence']}] {o['path']}" for o in orphans[:5]]
        return {"rule": rule, "size": total, "count": len(orphans),
                "samples": samples, "orphans": orphans,
                "note": f"{len(orphans)} suspected orphan folders ({hi} high confidence)"}
    if kind == "hibernate_off":
        s = sysclean.hiberfil_size()
        return {"rule": rule, "size": s, "count": 1 if s else 0,
                "samples": [],
                "note": "hiberfil.sys not found (Hibernate is off)" if not s else ""}
    if kind == "old_restore_points":
        n = sysclean.count_restore_points()
        return {"rule": rule, "size": 0, "count": n, "samples": [],
                "note": f"{n} restore point(s) found (newest will be kept)"}
    if kind == "docker_prune":
        return {"rule": rule, "size": 0, "count": 0, "samples": [],
                "note": "docker system prune (volumes kept)"}
    if kind == "apt_clean":
        return {"rule": rule, "size": sysclean.apt_cache_size(),
                "count": 0, "samples": []}
    if kind == "snap_old":
        return {"rule": rule, "size": 0, "count": 0, "samples": [],
                "note": "Removes disabled snap revisions"}
    if kind == "old_kernels":
        ks = sysclean.old_kernels_info()
        return {"rule": rule, "size": 0, "count": len(ks), "samples": ks,
                "note": "Keeps the running kernel + 2 newest"}
    if kind == "delivery_opt_cache":
        return {"rule": rule, "size": 0, "count": 0, "samples": [],
                "note": "Uses Windows' Delivery Optimization cache cleanup API"}
    return {"rule": rule, "size": 0, "count": 0, "samples": [],
            "error": f"special '{kind}' not supported"}


def scan_all(level: int) -> list:
    return [scan_rule(r) for r in engine.rules_for(level)]


# ------------------------- v2.13.0: parallel engine -------------------------

def scan_rules_parallel(rules: list, collect_paths: bool = False,
                        progress_cb=None, max_workers: int = 4) -> list:
    """Scan many rules concurrently (thread pool), preserving input order.

    IO-bound work, so threads beat the old sequential loop's wall-clock
    several-fold on multi-core machines. progress_cb(done, total, label)
    fires after each rule finishes. Exceptions inside a rule become
    {"error": ...} results — one bad rule never kills the batch.
    """
    from concurrent.futures import as_completed
    rules = list(rules)
    total = len(rules)
    if not rules:
        return []
    workers = max(1, min(int(max_workers), total))
    results: list = [None] * total
    done_count = 0

    def one(rule):
        return scan_rule(rule, collect_paths=collect_paths)

    if workers == 1 or total == 1:
        for i, rule in enumerate(rules, 1):
            results[i - 1] = one(rule)
            if progress_cb:
                try:
                    progress_cb(i, total, rule.get("name", rule.get("id", "?")))
                except Exception:  # noqa: BLE001
                    pass
        return results

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(one, rule): idx
                   for idx, rule in enumerate(rules)}
        for fut in as_completed(futures):
            idx = futures[fut]
            rule = rules[idx]
            try:
                results[idx] = fut.result()
            except Exception as e:  # noqa: BLE001
                results[idx] = {"rule": rule, "size": 0, "count": 0,
                                "samples": [], "error": str(e)}
            done_count += 1
            if progress_cb:
                try:
                    progress_cb(done_count, total,
                                rule.get("name", rule.get("id", "?")))
                except Exception:  # noqa: BLE001
                    pass
    return results


def cached_scan_all(level: int, collect_paths: bool = False,
                    progress_cb=None, max_workers: int = 4,
                    force: bool = False) -> list:
    """scan_all with a short-TTL in-process cache (display only).

    - collect_paths results are NEVER cached: cleanup must re-walk.
    - force=True bypasses (and refreshes) the cache.
    - clear_cache() is called by clean_rules paths via the GUI/CLI after
      any real cleanup.
    """
    if collect_paths:
        return scan_rules_parallel(engine.rules_for(level),
                                   collect_paths=True,
                                   progress_cb=progress_cb,
                                   max_workers=max_workers)
    key = (level, tuple(sorted(r.get("id", "?")
                               for r in engine.rules_for(level))))
    now = time.time()
    if (not force and _cache.key == key and _cache.results is not None
            and now - _cache.at < CACHE_TTL):
        if progress_cb:  # one immediate callback so UIs can react
            try:
                progress_cb(1, 1, "(cached)")
            except Exception:  # noqa: BLE001
                pass
        return _cache.results
    results = scan_rules_parallel(engine.rules_for(level),
                                  collect_paths=False,
                                  progress_cb=progress_cb,
                                  max_workers=max_workers)
    _cache.key, _cache.at, _cache.results = key, time.time(), results
    return results
