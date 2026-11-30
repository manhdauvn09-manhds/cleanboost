"""Large-file finder (v2.13.0 — proposal §3.1 #1).

Answers the #1 user complaint "the cleaner frees so little": scan the
places big recoverable files actually live, rank the heaviest files,
and hand them to the standard quarantine pipeline for deletion.

Safety contract, same as every other engine module:
- walks ONLY through safe_walk (junction-proof, depth-capped)
- skips protected system paths and the user exclusion list
- never deletes anything itself — callers delete via quarantine.Q.put
- never raises: errors are collected and returned
"""
import heapq
import os
import sys
import time

from cleaner import exclusions
from cleaner.fs_walk import safe_walk
from safety import protected

DEFAULT_TOP_N = 50
DEFAULT_MIN_MB = 100
WARN_PROTECTED_ROOTS = ("c:\\windows", "/proc", "/sys", "/boot", "/usr",
                        "/bin", "/sbin", "/etc", "/var/lib")


def default_roots() -> list:
    """Where big junk realistically lives, per OS."""
    home = os.path.expanduser("~")
    if sys.platform == "win32":
        roots = [home,
                 os.environ.get("TEMP") or "",
                 os.environ.get("LOCALAPPDATA") or "",
                 os.environ.get("ProgramData") or ""]
    else:
        roots = [home,
                 os.environ.get("TMPDIR") or "/tmp",  # nosec B108 — read-only scan root
                 "/var/tmp"]  # nosec B108 — read-only scan root
    out, seen = [], set()
    for r in roots:
        r = os.path.abspath(os.path.expandvars(os.path.expanduser(r or "")))
        if r and os.path.isdir(r) and r.lower() not in seen:
            seen.add(r.lower())
            out.append(r)
    return out


def find_large_files(top_n: int = DEFAULT_TOP_N,
                     min_size_mb: int = DEFAULT_MIN_MB,
                     roots: "list | None" = None,
                     progress_cb=None) -> dict:
    """Return {"files": [{path, size, mtime, dir}], "errors": [...], "roots": [...]}.

    Keeps a bounded heap of the top_n heaviest files above min_size_mb,
    so RAM stays flat even on huge trees. progress_cb(files_seen) fires
    periodically (roughly every 2,000 entries).
    """
    top_n = max(1, int(top_n))
    min_bytes = max(0, int(min_size_mb)) * 1024 * 1024
    roots = roots if roots is not None else default_roots()
    errors = []
    heap = []  # (size, path, mtime)
    seen = 0
    last_prog = 0

    for base in roots:
        if protected.is_protected_path(base):
            continue
        if exclusions.is_excluded(base):
            continue
        low = base.lower()
        if any(low.startswith(w) or low.rstrip("\\/").startswith(w)
               for w in WARN_PROTECTED_ROOTS if not low.startswith(
                   os.path.expanduser("~").lower())):
            # Windows/System32-style roots were filtered by protected
            # already; this guards /usr-styleLinux system trees.
            continue

        def on_error(exc):
            errors.append(str(getattr(exc, "filename", None) or exc))

        try:
            for root, _dirs, files in safe_walk(base, onerror=on_error):
                if protected.is_protected_path(root):
                    continue
                if exclusions.is_excluded(root):
                    continue
                for fn in files:
                    fp = os.path.join(root, fn)
                    seen += 1
                    if seen - last_prog >= 2000:
                        last_prog = seen
                        if progress_cb:
                            try:
                                progress_cb(seen)
                            except Exception:  # noqa: BLE001
                                pass
                    try:
                        st = os.stat(fp)
                    except OSError:
                        continue
                    if st.st_size < min_bytes:
                        continue
                    entry = (st.st_size, fp, st.st_mtime)
                    if len(heap) < top_n:
                        heapq.heappush(heap, entry)
                    elif entry > heap[0]:
                        heapq.heapreplace(heap, entry)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{base}: {e}")

    # Small trees never reach the 2,000-file checkpoint — emit once so
    # callers can always count on a final callback.
    if progress_cb and seen != last_prog:
        try:
            progress_cb(seen)
        except Exception:  # noqa: BLE001
            pass

    files = [{"path": p, "size": s, "mtime": m,
              "dir": os.path.dirname(p)}
             for s, p, m in sorted(heap, reverse=True)]
    return {"files": files, "errors": errors[:20], "roots": roots,
            "scanned": seen, "finished_at": time.time()}
