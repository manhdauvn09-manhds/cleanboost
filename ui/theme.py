"""CleanBoost design tokens (single source of truth for the GUI palette).

Every color the GUI uses comes from here: THEMES (per-mode surfaces),
ACCENTS (semantic action colors), SOFT (pale backgrounds for banners)
and the v2.10 _THEME_ROLES repaint map. ui/app.py keeps its module-level
C_* names (tests and 4k lines of existing widgets depend on them) but
assigns them FROM this module, so the palette is defined exactly once.

Also hosts small component helpers for NEW widgets (btn_colors,
contrast_ratio) and the font/spacing tokens introduced by the
light-UI proposal (de-xuat-cai-tien-toan-dien.html, section 4.2).
"""
import os
import sys

# ------------------------- per-mode surfaces -------------------------
# Light values follow the proposal's token table: warm-white window bg,
# soft cool card2, hairline separators, WCAG-AA text (TXT 13.9:1 and
# MUT 5.1:1 on CARD).
THEMES = {
    "dark": dict(BG="#0b1220", SIDEBAR="#0e1626", CARD="#111b2e",
                 CARD2="#1a2740", LINE="#24344f", TXT="#e8eef9",
                 MUT="#8ea2c4",
                 BTN2="#1c2942", BTN2_TXT="#dde6f5", BTN2_HOV="#2b3c5e"),
    "light": dict(BG="#f6f8fc", SIDEBAR="#ffffff", CARD="#ffffff",
                  CARD2="#edf1f8", LINE="#e3e9f3", TXT="#16203a",
                  MUT="#5a6b87",
                  BTN2="#edf1f8", BTN2_TXT="#16203a", BTN2_HOV="#dce5f3"),
}

# ------------------------- semantic accents -------------------------
# Identical across modes: color carries meaning, not decoration.
ACCENTS = {
    "ACC": "#3d7eff",        # graphics / text highlights
    "ACC_HOV": "#2f6ae8",
    "ACC_BTN": "#2b63e8",    # primary button bg (white text) - 5.4:1 on white
    "ACC_BTN_HOV": "#1f4fc4",
    "ONCOLOR": "#ffffff",    # text on any colored button
    "GRN": "#16a37a",        # safe / success
    "Ylw": "#d98a1f",        # caution (legacy spelling kept for C_YLW)
    "YLW": "#d98a1f",
    "RED": "#e5484d",        # danger
    "DANGER": "#c53030",     # destructive button bg
    "DANGER_HOV": "#a52626",
    "OK": "#0e9f6e",         # safe button bg
    "OK_HOV": "#0b7f57",
}

# Pale backgrounds behind semantic text (banners, advice chips).
SOFT = {
    "light": {"ACC2": "#eaf1ff", "GRN2": "#e3f7ef",
              "YLW2": "#fdf3e0", "RED2": "#fdecec"},
    "dark": {"ACC2": "#16294d", "GRN2": "#0d2b22",
             "YLW2": "#33240e", "RED2": "#3a1416"},
}

# ------------------------- layout tokens -------------------------
FONT_STACK = ["Segoe UI", "Arial", "Tahoma", "Verdana", "DejaVu Sans"]
MONO_STACK = ["Consolas", "Courier New", "DejaVu Sans Mono"]
ROW_HEIGHT = 34          # ttk.Treeview body rows
HEADING_HEIGHT = 30
RADIUS = {"sm": 7, "md": 9, "lg": 12}
SPACE = {"xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24}

# ------------------------- v2.10 repaint map -------------------------
# Bidirectional value map used by App._repaint_theme(). Every historic
# palette value maps to the LATEST value of the OTHER mode ([-1] of the
# tuple), so upgrading the light palette above cannot strand old colors.
_THEME_ROLES = {
    "bg":        (("#0e1117", "#0b1220"), ("#edf0f5", "#f2f5fa", "#f6f8fc")),
    "sidebar":   (("#141926", "#0e1626"), ("#ffffff", "#ffffff")),
    "card":      (("#1a2030", "#111b2e"), ("#ffffff", "#ffffff")),
    "card2":     (("#232c42", "#1a2740"), ("#dfe5ef", "#e7edf6", "#edf1f8")),
    "line":      (("#2a3348", "#24344f"), ("#c3ccdd", "#d3dceb", "#e3e9f3")),
    "txt":       (("#e8edf7", "#e8eef9"), ("#17202f", "#182234", "#16203a")),
    "mut":       (("#9aa7c2", "#8ea2c4"), ("#4b5b76", "#5a6b87")),
    "btn2":      (("#232c42", "#1c2942"), ("#dbe3f0", "#e3eaf5", "#edf1f8")),
    "btn2_txt":  (("#e8edf7", "#dde6f5"), ("#17202f", "#182234", "#16203a")),
    "btn2_hov":  (("#33405f", "#2b3c5e"),
                  ("#c2cfe4", "#ccd8ea", "#dce5f3")),
    "acc":       (("#4f8cff", "#3d7eff"), ("#4f8cff", "#3d7eff")),
    "acc_hov":   (("#3b78f0", "#2f6ae8"), ("#3b78f0", "#2f6ae8")),
    "acc_btn":   (("#2563eb", "#2b63e8"), ("#2563eb", "#2b63e8")),
    "acc_btn_hov": (("#1d4ed8", "#1f4fc4"), ("#1d4ed8", "#1f4fc4")),
    "grn":       (("#1a9e6b", "#16a37a"), ("#1a9e6b", "#16a37a")),
    "ylw":       (("#b8860b", "#d98a1f"), ("#b8860b", "#d98a1f")),
    "red":       (("#e05252", "#e5484d"), ("#e05252", "#e5484d")),
    "danger":    (("#b91c1c", "#c53030"), ("#b91c1c", "#c53030")),
    "danger_hov": (("#991b1b", "#a52626"), ("#991b1b", "#a52626")),
    "ok":        (("#047857", "#0e9f6e"), ("#047857", "#0e9f6e")),
    "ok_hov":    (("#065f46", "#0b7f57"), ("#065f46", "#0b7f57")),
}


def build_theme_remap():
    remap = {}
    for _role, (darks, lights) in _THEME_ROLES.items():
        for c in darks:
            remap[c.lower()] = lights[-1]
        for c in lights:
            remap[c.lower()] = darks[-1]
    return remap


THEME_REMAP = build_theme_remap()

# Backwards-compatible alias (ui/app.py imported this private name).
_build_theme_remap = build_theme_remap

# Live copy of the active mode's surfaces, synced by app.set_theme().
CURRENT = dict(THEMES["dark"])


def sync(mode):
    """Record the active mode so component helpers can read it."""
    CURRENT.clear()
    CURRENT.update(THEMES.get(mode, THEMES["dark"]))


def soft(key, mode=None):
    """Pale semantic background for the active (or given) mode."""
    m = mode or ("light" if CURRENT.get("BG") == THEMES["light"]["BG"]
                 else "dark")
    return SOFT.get(m, SOFT["dark"]).get(key)


def btn_colors(level):
    """(fg, text, hover) triple for a semantic button level.

    level: "primary" | "safe" | "danger" | "ghost".
    New widgets must use this instead of hard-coding hex values.
    """
    a = ACCENTS
    return {
        "primary": (a["ACC_BTN"], a["ONCOLOR"], a["ACC_BTN_HOV"]),
        "safe": (a["OK"], a["ONCOLOR"], a["OK_HOV"]),
        "danger": (a["DANGER"], a["ONCOLOR"], a["DANGER_HOV"]),
        "ghost": (CURRENT.get("BTN2", "#edf1f8"),
                  CURRENT.get("BTN2_TXT", "#16203a"),
                  CURRENT.get("BTN2_HOV", "#dce5f3")),
    }[level]


def normalize_table(mode):
    """Map EVERY known palette value (both modes, all generations) to
    its canonical value in `mode`.

    Used by App._repaint_theme() so a widget painted with the OTHER
    theme's color — or a stale one from an older release — snaps to the
    active theme instead of staying mixed (the "white boxes on dark"
    bug). Soft banner colors and accents are included.
    """
    surfaces = THEMES.get(mode, THEMES["dark"])
    table = {}
    for role, (darks, lights) in _THEME_ROLES.items():
        if role in ("grn", "ylw", "red", "acc", "acc_hov", "acc_btn",
                    "acc_btn_hov", "danger", "danger_hov", "ok", "ok_hov"):
            target = ACCENTS.get(role.upper())
        else:
            target = surfaces.get(role.upper())
        if not target:
            continue
        for c in (*darks, *lights):
            # First-wins: the light palette collapses CARD2/BTN2 (and
            # TXT/BTN2_TXT) to the same hex, and the primary surface/text
            # roles come first — a secondary role must not steal them.
            table.setdefault(c.lower(), target)
    for mode_values in SOFT.values():
        for key, value in mode_values.items():
            table[value.lower()] = SOFT[mode][key]
    return table


# ------------------------- contrast helpers -------------------------
def _hex_rgb(value):
    v = value.strip().lstrip("#")
    if len(v) == 3:
        v = "".join(ch * 2 for ch in v)
    return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4))


def _rel_luminance(rgb):
    def chan(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (chan(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(fg, bg):
    """WCAG 2.1 contrast ratio between two hex colors (1.0 .. 21.0)."""
    l1 = _rel_luminance(_hex_rgb(fg))
    l2 = _rel_luminance(_hex_rgb(bg))
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


# ------------------------- user config path -------------------------
def config_dir():
    """Per-user writable settings dir (theme.txt, exclusions.txt, ...).

    Tries the platform-standard location first, then a legacy-style
    fallback, then a temp dir — so a read-only home directory can never
    crash the app; it only loses persisted settings.
    """
    import tempfile
    candidates = []
    env = os.environ.get("CLEANBOOST_CONFIG_DIR")
    if env:
        candidates.append(env)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        candidates.append(os.path.join(base, "CleanBoost"))
    else:
        candidates.append(os.path.join(os.path.expanduser("~"),
                                       ".config", "cleanboost"))
    candidates.append(os.path.join(os.path.expanduser("~"), ".cleanboost"))
    candidates.append(os.path.join(tempfile.gettempdir(),
                                   "cleanboost-config"))
    for d in candidates:
        try:
            os.makedirs(d, exist_ok=True)
            probe = os.path.join(d, ".writable")
            with open(probe, "w", encoding="utf-8") as f:
                f.write("ok")
            os.remove(probe)
            return d
        except OSError:
            continue
    return tempfile.gettempdir()
