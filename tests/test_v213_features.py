"""v2.13.0 feature tests: advice, trend, report, theme tokens, kill tree."""
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import advice  # noqa: E402
from core import process_manager  # noqa: E402
from cleaner import trend, report  # noqa: E402
from ui import theme  # noqa: E402


class TestAdvice(unittest.TestCase):
    def test_high_ram_first(self):
        out = advice.get_advice(ram_pct=92, disk_free_pct=50)
        self.assertTrue(any(a["id"] == "emergency_ram" for a in out))
        self.assertEqual(out[0]["id"], "emergency_ram")

    def test_low_disk(self):
        out = advice.get_advice(ram_pct=30, disk_free_pct=7)
        self.assertTrue(any(a["id"] == "disk_low" for a in out))

    def test_quarantine_size_triggers(self):
        out = advice.get_advice(quar_bytes=2 * 1024 ** 3)
        self.assertTrue(any(a["id"] == "quarantine_big" for a in out))

    def test_healthy_system_is_quiet(self):
        out = advice.get_advice(ram_pct=40, disk_free_pct=60,
                                quar_bytes=0, days_since_clean=1)
        self.assertEqual(out, [])

    def test_never_cleaned(self):
        out = advice.get_advice(ram_pct=40, disk_free_pct=60,
                                days_since_clean=None)
        self.assertTrue(any(a["id"] == "never_cleaned" for a in out))

    def test_collect_live_advice_never_raises(self):
        with mock.patch("core.system_info.memory",
                        side_effect=RuntimeError("boom")):
            out = advice.collect_live_advice()
        self.assertIsInstance(out, list)


class TestTrend(unittest.TestCase):
    def setUp(self):
        trend.clear()
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["CLEANBOOST_CONFIG_DIR"] = self.tmp.name

    def tearDown(self):
        trend.clear()
        os.environ.pop("CLEANBOOST_CONFIG_DIR", None)
        self.tmp.cleanup()

    def test_add_and_points(self):
        self.assertTrue(trend.add_sample(1000.0, 40, 10, 50))
        self.assertFalse(trend.add_sample(1100.0, 41, 11, 51))  # too soon
        self.assertTrue(trend.add_sample(2000.0, 45, 12, 52))
        pts = trend.points()
        self.assertEqual(len(pts), 2)
        self.assertEqual(pts[0], [1000.0, 40.0, 10.0, 50.0])

    def test_persist_and_reload(self):
        trend.add_sample(time.time(), 33, 5, 44)
        pts = trend.points()
        trend._loaded = False  # force reload from disk
        self.assertEqual(trend.points(), pts)

    def test_ring_is_capped(self):
        base = time.time() - 400 * trend.SAMPLE_EVERY
        for i in range(trend.MAX_POINTS + 20):
            trend.add_sample(base + i * trend.SAMPLE_EVERY,
                             10 + i % 50, 5, 20, persist=False)
        self.assertLessEqual(len(trend.points()), trend.MAX_POINTS)


class TestReport(unittest.TestCase):
    def test_summarize_shape(self):
        s = report.summarize(days=7)
        for key in ("days", "events", "cleanups", "freed_bytes",
                    "top_rules", "restores"):
            self.assertIn(key, s)
        self.assertEqual(s["days"], 7)

    def test_build_html_self_contained(self):
        html = report.build_html(days=7)
        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn("last 7 days", html)
        self.assertNotIn("{{", html)

    def test_write_report(self):
        ok, out = report.write_report(days=7)
        self.assertTrue(ok)
        self.assertTrue(os.path.isfile(out))
        with open(out, encoding="utf-8") as f:
            self.assertIn("CleanBoost", f.read())
        os.remove(out)


class TestThemeTokens(unittest.TestCase):
    def test_light_contrast_is_wcag_aa(self):
        t = theme.THEMES["light"]
        self.assertGreaterEqual(
            theme.contrast_ratio(t["TXT"], t["CARD"]), 4.5)
        self.assertGreaterEqual(
            theme.contrast_ratio(t["MUT"], t["CARD"]), 4.5)
        self.assertGreaterEqual(
            theme.contrast_ratio("#ffffff", theme.ACCENTS["ACC_BTN"]), 4.5)

    def test_remap_covers_historic_palette(self):
        remap = theme.THEME_REMAP
        # Every current surface value must map to SOME real value of the
        # opposite mode. (White is both light-sidebar and light-card; the
        # last role wins, so only membership — not identity — is asserted.)
        for mode in ("dark", "light"):
            other = theme.THEMES["light" if mode == "dark" else "dark"]
            targets = {v.lower() for v in other.values()}
            for key, value in theme.THEMES[mode].items():
                low = value.lower()
                self.assertIn(low, remap, f"{mode}.{key}={value} unmapped")
                self.assertIn(remap[low], targets,
                              f"{mode}.{key}={value} -> {remap[low]} "
                              "is not an other-mode color")

    def test_sync_and_btn_colors(self):
        theme.sync("light")
        fg, txt, hov = theme.btn_colors("ghost")
        self.assertEqual(fg, theme.THEMES["light"]["BTN2"])
        fg, txt, hov = theme.btn_colors("primary")
        self.assertEqual(fg, theme.ACCENTS["ACC_BTN"])
        self.assertTrue(theme.soft("GRN2"))
        theme.sync("dark")


def _gone(pid) -> bool:
    """Dead for real. A zombie is dead too (awaiting parent's wait())."""
    import psutil
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True
    except psutil.AccessDenied:
        return not psutil.pid_exists(pid)


class TestKillTree(unittest.TestCase):
    def test_kill_tree_ends_children(self):
        import subprocess
        import psutil
        # Parent spawns a long-lived child; killing the tree must end both.
        parent = subprocess.Popen(
            [sys.executable, "-c",
             "import subprocess, time, sys\n"
             "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)'])\n"
             "print(c.pid, flush=True)\n"
             "time.sleep(300)"],
            stdout=subprocess.PIPE, text=True)
        try:
            child_pid = int(parent.stdout.readline().strip())
            self.assertTrue(psutil.pid_exists(parent.pid))
            self.assertTrue(psutil.pid_exists(child_pid))
            ok, msg = process_manager.kill_tree(parent.pid)
            self.assertTrue(ok, msg)
            deadline = time.time() + 8
            while time.time() < deadline and not (
                    _gone(parent.pid) and _gone(child_pid)):
                time.sleep(0.2)
            self.assertTrue(_gone(parent.pid), "parent survived kill_tree")
            self.assertTrue(_gone(child_pid), "child survived kill_tree")
        finally:
            parent.kill()
            parent.wait()

    def test_kill_tree_refuses_protected(self):
        ok, msg = process_manager.kill_tree(1)  # PID 1 is protected
        self.assertFalse(ok)


class TestCLIJson(unittest.TestCase):
    """v2.13.0: main.py --json outputs must parse as JSON."""

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def _run(self, *args):
        import subprocess
        return subprocess.run(
            [sys.executable, os.path.join(self.ROOT, "main.py"), *args],
            capture_output=True, text=True, timeout=120)

    def test_status_json(self):
        r = self._run("status", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        for key in ("rights", "ram", "cpu", "disk"):
            self.assertIn(key, data)

    def test_scan_json(self):
        r = self._run("scan", "--level", "1", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["level"], 1)
        self.assertTrue(isinstance(data["results"], list))
        for item in data["results"]:
            self.assertIn("id", item)
            self.assertIn("size", item)

    def test_report_json(self):
        r = self._run("report", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertIn("cleanups", data)


if __name__ == "__main__":
    unittest.main()
