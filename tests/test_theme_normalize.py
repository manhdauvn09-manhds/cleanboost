"""Theme normalize regression tests (v2.13.1).

User-reported bug on Windows: after a theme toggle the app showed MIXED
themes — white ghost boxes on dark cards, dark text on dark backgrounds.
Root cause: _repaint_theme flipped colors to "the other mode" instead of
normalizing to the ACTIVE mode, and the soft banner colors were not in
the repaint map at all.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

HAS_DISPLAY = bool(os.environ.get("DISPLAY"))

if HAS_DISPLAY:
    import customtkinter as ctk  # noqa: E402
    from ui import app as uiapp  # noqa: E402
    from ui import theme as _tokens  # noqa: E402


@unittest.skipUnless(HAS_DISPLAY, "needs a display (use xvfb-run)")
class TestThemeNormalize(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = None
        os.environ.setdefault("CLEANBOOST_CONFIG_DIR",
                              "/tmp/vibeflow/agent/cb-theme-test")
        os.makedirs(os.environ["CLEANBOOST_CONFIG_DIR"], exist_ok=True)

    def test_normalize_fixes_mixed_widgets(self):
        uiapp.set_theme("dark")
        app = uiapp.App()
        try:
            # A widget accidentally painted with a LIGHT value on the
            # dark app (the reported "white ghost box").
            ghost = ctk.CTkFrame(app, fg_color="#edf1f8")
            old_light_txt = ctk.CTkLabel(ghost, text="x",
                                         text_color="#16203a")
            # Soft banner color from the OTHER mode (advice chips).
            soft_ghost = ctk.CTkLabel(ghost, text="y",
                                      fg_color="#eaf1ff")

            app._repaint_theme()

            self.assertEqual(ghost.cget("fg_color"),
                             _tokens.THEMES["dark"]["CARD2"])
            self.assertEqual(old_light_txt.cget("text_color"),
                             _tokens.THEMES["dark"]["TXT"])
            self.assertEqual(soft_ghost.cget("fg_color"),
                             _tokens.SOFT["dark"]["ACC2"])
        finally:
            app._closing = True
            app.destroy()

    def test_normalize_is_idempotent_and_follows_toggle(self):
        uiapp.set_theme("dark")
        app = uiapp.App()
        try:
            frame = ctk.CTkFrame(app, fg_color="#edf1f8")
            app._repaint_theme()
            once = frame.cget("fg_color")
            app._repaint_theme()
            self.assertEqual(frame.cget("fg_color"), once)  # stable

            # Toggle to light: the same frame must follow the new theme.
            uiapp.set_theme("light")
            app._repaint_theme()
            self.assertEqual(frame.cget("fg_color"),
                             _tokens.THEMES["light"]["CARD2"])
        finally:
            app._closing = True
            app.destroy()

    def test_normalize_table_covers_soft_colors(self):
        table = _tokens.normalize_table("light")
        self.assertEqual(table["#eaf1ff"], _tokens.SOFT["light"]["ACC2"])
        self.assertEqual(table["#16294d"], _tokens.SOFT["light"]["ACC2"])
        table_d = _tokens.normalize_table("dark")
        self.assertEqual(table_d["#eaf1ff"], _tokens.SOFT["dark"]["ACC2"])


if __name__ == "__main__":
    unittest.main()
