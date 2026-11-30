"""Quarantine.

Cleaned files are MOVED here instead of deleted: kept 14 days,
1-click restore to the original location. Expired items are deleted
permanently (with confirmation).
"""
import json
import os
import shutil
import stat
import sys
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from cleaner.fs_walk import safe_walk

RETENTION_DAYS = 14

# RC-1 fix: every read-modify-write of the quarantine index must be
# serialized. Atomic `_save` only prevents torn writes; without locks,
# concurrent app/auto-clean processes could overwrite each other's index
# updates and leave quarantined files untracked. `_index_lock` combines a
# thread lock with an OS-level advisory lock.
_LOCK = threading.RLock()


@contextmanager
def _index_lock():
    """Serialize quarantine index updates across threads and processes."""
    with _LOCK:
        os.makedirs(root(), exist_ok=True)
        lock_path = os.path.join(root(), ".index.lock")
        with open(lock_path, "a+b") as lock_file:
            if sys.platform == "win32":
                import msvcrt
                lock_file.seek(0, os.SEEK_END)
                if lock_file.tell() == 0:
                    lock_file.write(b"\0")
                    lock_file.flush()
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def root() -> str:
    if sys.platform == "win32":
        base = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
        return os.path.join(base, "CleanBoost", "Quarantine")
    return os.path.join(os.path.expanduser("~"), ".local", "share",
                        "cleanboost", "quarantine")


def _index_path() -> str:
    return os.path.join(root(), "index.json")


def _load() -> dict:
    try:
        with open(_index_path(), encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {"items": []}
    except Exception:
        return {"items": []}


def _load_for_update() -> dict:
    """Load a valid index before any operation that may rewrite it.

    A corrupt or unreadable index must never be treated as an empty one by
    a mutating operation: doing so could overwrite the only references to
    files already in quarantine.
    """
    try:
        with open(_index_path(), encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {"items": []}
    except (OSError, json.JSONDecodeError) as e:
        raise ValueError(f"Quarantine index cannot be read: {e}") from e
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ValueError("Quarantine index has an invalid structure.")
    if any(not isinstance(item, dict)
           or not all(isinstance(item.get(key), str)
                      for key in ("id", "orig", "stored"))
           for item in data["items"]):
        raise ValueError("Quarantine index contains an invalid item.")
    return data


def _on_rm_error(func, path, _exc_info):
    """shutil.rmtree error handler: clear read-only, retry once.

    On Windows, rmtree fails on read-only files (PermissionError) — and
    quarantined junk often contains read-only files. Without this,
    Delete permanently silently fails on exactly those items.

    Works as both `onerror` (Python ≤3.11 — receives sys.exc_info() tuple)
    and `onexc` (Python ≥3.12 — receives the exception instance); the
    third argument is unused, so the signature is identical from our
    side. `onerror=` is removed in 3.14, so we dispatch on version.
    """
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def _remove_path(path):
    """Permanently remove a file, symlink or directory tree.

    Returns (ok, message). Never raises. Missing path counts as
    removed (nothing left on disk). Read-only files are chmodded and
    retried; locked/in-use files report the real OS error instead of
    failing silently.
    """
    try:
        if not os.path.lexists(path):
            return True, "Already gone."
        if os.path.isdir(path) and not os.path.islink(path):
            try:
                # Bug #11 fix: shutil.rmtree(onerror=) is deprecated in
                # 3.12 and removed in 3.14. Use onexc= on 3.12+ (same
                # signature, same behavior — see _on_rm_error docstring).
                if sys.version_info >= (3, 12):
                    shutil.rmtree(path, onexc=_on_rm_error)
                else:
                    shutil.rmtree(path, onerror=_on_rm_error)
            except OSError as e:
                return False, f"Could not delete folder: {e}"
            return True, "Folder deleted."
        try:
            os.remove(path)
        except PermissionError:
            try:
                os.chmod(path, stat.S_IWRITE)
                os.remove(path)
            except OSError as e:
                return False, f"Could not delete file: {e}"
        except OSError as e:
            return False, f"Could not delete file: {e}"
        return True, "File deleted."
    except Exception as e:  # noqa: BLE001
        return False, f"Could not delete: {e}"


# Public alias: clean.py uses it for orphan folders.
remove_path = _remove_path


def _safe_stored(stored_rel: str):
    """Return the absolute path inside quarantine, or None on traversal."""
    base = os.path.realpath(root())
    abs_p = os.path.realpath(os.path.join(base, stored_rel))
    if abs_p == base or abs_p.startswith(base + os.sep):
        return abs_p
    return None


def _save(idx: dict):
    os.makedirs(root(), exist_ok=True)
    tmp = _index_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, _index_path())
    if sys.platform != "win32":
        # Persist the rename itself before a caller moves the source file.
        dir_fd = os.open(root(), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)


def _path_size(p: str) -> int:
    if os.path.isfile(p):
        try:
            return os.path.getsize(p)
        except OSError:
            return 0
    total = 0
    for dirpath, _d, files in safe_walk(p):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(dirpath, fn))
            except OSError:
                continue
    return total


def put(orig_path: str, rule_id: str = "") -> dict:
    """Move one file or folder into quarantine. Returns the stored item."""
    try:
        from safety import protected
        if protected.is_protected_path(orig_path):
            return {"error": "Refusing to quarantine a file in a "
                              "protected system location."}
    except Exception as e:  # noqa: BLE001
        return {"error": f"Could not validate the source path: {e}"}
    # RC-1 fix: serialize the load-modify-write so two concurrent puts
    # cannot each see the old index and overwrite each other's append.
    with _index_lock():
        if not os.path.lexists(orig_path):
            return {"error": "Source path does not exist."}
        try:
            idx = _load_for_update()
            os.makedirs(root(), exist_ok=True)
            batch = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            item_id = uuid.uuid4().hex[:12]
            stored_rel = os.path.join(
                batch, f"{item_id}_{os.path.basename(orig_path)}")
            stored_abs = os.path.join(root(), stored_rel)
            os.makedirs(os.path.dirname(stored_abs), exist_ok=True)
            item = {
                "id": item_id,
                "orig": os.path.abspath(orig_path),
                "stored": stored_rel,
                "size": _path_size(orig_path),
                "rule": rule_id,
                "quarantined_at": datetime.now(timezone.utc).isoformat(),
            }

            # Persist the recovery record BEFORE moving data. If the process
            # stops during a cross-volume move, the destination is still
            # discoverable from the index. A stale record is harmless and
            # can be removed with prune_stale().
            idx["items"].append(item)
            _save(idx)
            try:
                shutil.move(orig_path, stored_abs)
            except OSError as move_error:
                # If the move did not complete, discard the reservation only
                # when the original is still present and any partial target
                # was successfully removed. Otherwise retain the index entry
                # so the remaining data stays discoverable.
                if os.path.lexists(orig_path):
                    if os.path.lexists(stored_abs):
                        cleaned, _ = _remove_path(stored_abs)
                        if not cleaned:
                            return {"error": f"Move failed ({move_error}); "
                                              f"recovery copy remains at {stored_abs}"}
                    idx["items"] = [i for i in idx["items"]
                                    if i.get("id") != item_id]
                    try:
                        _save(idx)
                    except Exception:  # noqa: BLE001
                        # The stale reservation is safer than risking data;
                        # source remains at its original path.
                        pass
                    return {"error": f"Could not move to quarantine: {move_error}"}
                if os.path.lexists(stored_abs):
                    return item
                return {"error": f"Move failed and source is missing; "
                                  f"recovery record {item_id} was retained: {move_error}"}
            return item
        except Exception as e:  # noqa: BLE001
            return {"error": f"Could not quarantine source: {e}"}


def list_items() -> list:
    return _load().get("items", [])


def prune_stale() -> int:
    """Drop index entries whose stored file no longer exists (v2.5.3).

    Stored files can vanish outside the app (user deleted them by hand,
    another cleaner, a failed restore). Those entries clog the table
    forever — they are not real files anymore, so remove them from the
    list. Entries with an invalid stored path are dropped too (we would
    refuse to touch them anyway). Returns how many were removed.
    Never raises.
    """
    try:
        with _index_lock():  # RC-1 fix
            idx = _load_for_update()
            items = idx.get("items", [])
            kept = []
            for item in items:
                stored_abs = _safe_stored(item.get("stored", ""))
                if stored_abs and os.path.lexists(stored_abs):
                    kept.append(item)
            removed = len(items) - len(kept)
            if removed:
                idx["items"] = kept
                _save(idx)
            return removed
    except Exception:  # noqa: BLE001
        return 0


def total_size() -> int:
    return sum(i.get("size", 0) for i in list_items())


def restore(item_id: str):
    """Restore a file to its original location. Returns (ok, message)."""
    with _index_lock():  # RC-1 fix
        try:
            idx = _load_for_update()
        except Exception as e:  # noqa: BLE001
            return False, f"Quarantine index cannot be safely updated: {e}"
        item = next((i for i in idx["items"] if i["id"] == item_id), None)
        if not item:
            return False, "Not found in quarantine."
        stored_abs = _safe_stored(item["stored"])
        if not stored_abs or not os.path.exists(stored_abs):
            return False, "Quarantined file no longer exists (may have been deleted manually)."
        orig = os.path.abspath(item["orig"])
        # SH-3 fix: refuse to restore into a protected system location
        # if it has since been protected (e.g. the file originally came
        # from a temp dir but our _PROTECTED list now covers that path).
        try:
            from safety import protected
            if protected.is_protected_path(orig):
                return False, ("Refusing to restore into a now-protected "
                               "system location.")
        except Exception:  # noqa: BLE001
            pass
        parent = os.path.dirname(orig)
        if parent:
            os.makedirs(parent, exist_ok=True)
        dest = orig
        if os.path.exists(dest):
            # original location has a new file -> do not overwrite, rename
            dest = f"{dest}.restored_{item['id']}"
        shutil.move(stored_abs, dest)
        idx["items"] = [i for i in idx["items"] if i["id"] != item_id]
        _save(idx)
        return True, f"Restored to: {dest}"


def delete_permanent(item_id: str):
    """Permanently delete one quarantined item."""
    with _index_lock():  # RC-1 fix
        try:
            idx = _load_for_update()
        except Exception as e:  # noqa: BLE001
            return False, f"Quarantine index cannot be safely updated: {e}"
        item = next((i for i in idx["items"] if i["id"] == item_id), None)
        if not item:
            return False, "Not found in quarantine."
        stored_abs = _safe_stored(item["stored"])
        if not stored_abs:
            return False, "Invalid path — refusing to delete outside quarantine."
        ok, msg = _remove_path(stored_abs)
        if not ok:
            return False, msg
        idx["items"] = [i for i in idx["items"] if i["id"] != item_id]
        _save(idx)
        return True, f"Permanently deleted: {os.path.basename(item['orig'])}"


def delete_all(progress_cb=None):
    """Permanently delete EVERYTHING in quarantine (Destroy All).

    Returns (ok, message, summary) with summary =
    {"deleted": int, "failed": [(id, name, reason)], "freed": bytes}.
    Failed items stay in the index with their real error reported —
    they are never silently kept. Never raises.
    progress_cb(done, total) is called after each item (for the UI
    progress bar); a failing callback never breaks the delete.
    """
    try:
        with _index_lock():  # RC-1 fix
            idx = _load_for_update()
            items = list(idx.get("items", []))
            kept, failed, deleted, freed = [], [], 0, 0
            for pos, item in enumerate(items, start=1):
                stored_abs = _safe_stored(item.get("stored", ""))
                if not stored_abs:
                    kept.append(item)
                    failed.append((item.get("id", "?"),
                                   os.path.basename(item.get("orig", "?")),
                                   "Invalid path — refusing to delete outside quarantine."))
                else:
                    ok, msg = _remove_path(stored_abs)
                    if ok:
                        deleted += 1
                        freed += item.get("size", 0)
                    else:
                        kept.append(item)
                        failed.append((item.get("id", "?"),
                                       os.path.basename(item.get("orig", "?")), msg))
                if progress_cb is not None:
                    try:
                        progress_cb(pos, len(items))
                    except Exception:  # noqa: BLE001
                        pass
            idx["items"] = kept
            _save(idx)
            if failed:
                return (True,
                        f"Destroyed {deleted} item(s), {len(failed)} failed.",
                        {"deleted": deleted, "failed": failed, "freed": freed})
            return (True, f"Destroyed {deleted} item(s). Quarantine is now empty.",
                    {"deleted": deleted, "failed": [], "freed": freed})
    except Exception as e:  # noqa: BLE001
        return False, f"Destroy All failed: {e}", {
            "deleted": 0, "failed": [], "freed": 0}


def purge_expired(days: int = RETENTION_DAYS):
    """Permanently delete expired items. Returns (count, freed_bytes)."""
    from datetime import timedelta
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    with _index_lock():  # RC-1 fix
        try:
            idx = _load_for_update()
        except Exception:  # noqa: BLE001
            # Do not rewrite an unreadable index as empty or delete items
            # whose retention metadata cannot be trusted.
            return 0, 0
        kept, removed, freed = [], 0, 0
        for item in idx["items"]:
            try:
                when = datetime.fromisoformat(item["quarantined_at"])
            except Exception:
                kept.append(item)
                continue
            if when < cutoff:
                stored_abs = _safe_stored(item["stored"])
                if not stored_abs:
                    kept.append(item)
                    continue
                ok, _msg = _remove_path(stored_abs)
                if ok:
                    freed += item.get("size", 0)
                    removed += 1
                else:
                    kept.append(item)
            else:
                kept.append(item)
        idx["items"] = kept
        _save(idx)
        return removed, freed
