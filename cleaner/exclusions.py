"""User exclusion list (v2.13.0 — proposal §3.1 #4).

Paths the user marks here are NEVER scanned, shown or cleaned by
CleanBoost, on top of the built-in protected-path safety layer. One
path per line; lines starting with # are comments. A directory entry
excludes the whole subtree; an entry ending with os.sep matches only
that directory, everything else is prefix-matched on the normalized
absolute path.
"""
import os

from ui import theme as _tokens  # reuse the per-user config dir

_FILE = "exclusions.txt"


def path() -> str:
    return os.path.join(_tokens.config_dir(), _FILE)


def list_exclusions() -> list:
    """All active exclusions (comments/blank lines stripped). Never raises."""
    try:
        with open(path(), encoding="utf-8") as f:
            return [ln.strip() for ln in f
                    if ln.strip() and not ln.strip().startswith("#")]
    except OSError:
        return []


def _norm(p: str) -> str:
    return os.path.normcase(os.path.abspath(os.path.expandvars(
        os.path.expanduser(p or ""))))


def add_exclusion(p: str) -> tuple:
    """Add a path. Returns (ok, message). Idempotent."""
    p = (p or "").strip()
    if not p:
        return False, "Empty path."
    if not os.path.exists(os.path.expandvars(os.path.expanduser(p))):
        return False, f"Path does not exist: {p}"
    items = list_exclusions()
    n = _norm(p)
    if any(_norm(x) == n for x in items):
        return True, "Already excluded."
    try:
        with open(path(), "a", encoding="utf-8") as f:
            f.write(n + "\n")
    except OSError as e:
        return False, f"Could not write exclusions: {e}"
    return True, f"Excluded: {n}"


def remove_exclusion(p: str) -> tuple:
    """Remove one exclusion entry. Returns (ok, message)."""
    items = list_exclusions()
    n = _norm(p)
    kept = [x for x in items if _norm(x) != n]
    if len(kept) == len(items):
        return False, "Not in the exclusion list."
    try:
        with open(path(), "w", encoding="utf-8") as f:
            f.write("\n".join(kept) + ("\n" if kept else ""))
    except OSError as e:
        return False, f"Could not write exclusions: {e}"
    return True, "Removed."


def is_excluded(p: str) -> bool:
    """True when p is inside (or is) an excluded path. Never raises."""
    if not p:
        return False
    try:
        n = _norm(p)
    except Exception:  # noqa: BLE001
        return False
    for x in list_exclusions():
        xn = _norm(x)
        if n == xn or n.startswith(xn + os.sep):
            return True
    return False


def clear_for_tests():
    try:
        os.remove(path())
    except OSError:
        pass
