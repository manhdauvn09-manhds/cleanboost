"""Create a System Restore Point (Windows) before cleaning levels 2/3.

Security note (2026-11 audit): `description` is interpolated into a
PowerShell -Command string. Inside a single-quoted PS string the ONLY
special character is the single quote itself, so we double it (PS
escaping) and strip backticks/`$(...)`/control characters — otherwise a
crafted description could break out of the string and execute arbitrary
PowerShell. Everything else travels as an argv element (no shell).
"""
import re
import subprocess
import sys

from core import privilege


def sanitize_ps_string(text: str) -> str:
    """Make `text` safe inside a single-quoted PowerShell string.

    Doubles single quotes (PS escape), removes backticks and `$(`/
    backtick sub-expressions, drops control characters and newlines.
    Empty result falls back to a fixed label.
    """
    if not isinstance(text, str):
        text = str(text)
    out = text.replace("'", "''")
    out = out.replace("`", "")
    out = re.sub(r"\$\(", "(" , out)   # neutralize $( sub-expressions
    out = re.sub(r"[\x00-\x1f\x7f\r\n]+", " ", out)
    out = out.strip()
    return out or "CleanBoost"


def create(description: str = "CleanBoost - truoc khi don rac"):
    """Returns (ok, message). Never raises."""
    if sys.platform != "win32":
        return False, ("Linux: the app does not create restore points — "
                       "use Timeshift manually if needed.")
    if not privilege.is_admin():
        return False, "Admin rights are required to create a System Restore Point."
    safe = sanitize_ps_string(description)
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             f"Checkpoint-Computer -Description '{safe}' "
             "-RestorePointType 'MODIFY_SETTINGS'"],
            capture_output=True, text=True, timeout=180)
        if r.returncode == 0:
            return True, "System Restore Point created."
        err = (r.stderr or "").strip().splitlines()
        return False, f"Could not create restore point: {err[0][:180] if err else 'unknown'}"
    except Exception as e:  # noqa: BLE001
        return False, f"Error creating restore point: {e}"
