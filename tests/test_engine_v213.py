"""v2.13.0 engine upgrades: parallel scan, cache, exclusions, large files."""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cleaner import scanner, exclusions, large_files  # noqa: E402
from cleaner.engine import load_rules  # noqa: E402


class _Tree:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self._make()

    def _make(self):
        for rel, size in (("cache/a.tmp", 100), ("cache/sub/b.tmp", 200),
                          ("keep/c.txt", 4096)):
            p = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(b"x" * size)

    def close(self):
        self.tmp.cleanup()


class TestParallelScan(unittest.TestCase):
    def setUp(self):
        self.tree = _Tree()
        # Synthetic rule scoped to the test tree — no dependency on
        # rules.yaml contents.
        self.rule = {"id": "synthetic_tmp", "name": "Synthetic tmp",
                     "level": 1, "os": ["windows", "linux"],
                     "paths": [self.tree.root], "patterns": ["*.tmp"],
                     "exclude": [], "min_age_days": 0,
                     "action": "quarantine", "risk": "low"}

    def tearDown(self):
        scanner.clear_cache()
        self.tree.close()

    def test_parallel_matches_sequential(self):
        seq = scanner.scan_rules_parallel([self.rule])
        par = scanner.scan_rules_parallel([self.rule], max_workers=4)
        self.assertEqual(seq[0]["size"], par[0]["size"])
        self.assertEqual(seq[0]["count"], par[0]["count"])

    def test_progress_callback_reports_each_rule(self):
        marks = []
        rules = [self.rule, dict(self.rule, id="x2", name="Second")]
        scanner.scan_rules_parallel(rules,
                                    progress_cb=lambda d, t, label:
                                    marks.append((d, t)))
        self.assertEqual([d for d, _t in marks], [1, 2])
        self.assertEqual({t for _d, t in marks}, {2})

    def test_rule_exception_becomes_error_result(self):
        broken = dict(self.rule)
        broken["paths"] = ["\\0 impossible path \x00"]
        broken["patterns"] = ["*.tmp"]
        results = scanner.scan_rules_parallel([broken, self.rule],
                                              max_workers=2)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[1]["count"], 2)
        # The broken rule either errors or just finds nothing — never raises.
        self.assertTrue("error" in results[0] or results[0]["size"] == 0)

    def test_cache_hit_and_invalidation(self):
        # Simulate two rules scoped to the tree.
        r1 = dict(self.rule, id="cache_r1", name="R1")
        engine_rules = [r1]
        orig = scanner.engine.rules_for
        scanner.engine.rules_for = lambda lvl, plat=None: engine_rules
        try:
            first = scanner.cached_scan_all(1, progress_cb=None)
            t0 = time.time()
            second = scanner.cached_scan_all(1)
            self.assertLess(time.time() - t0, 0.05)  # instant cache hit
            self.assertEqual(first[0]["size"], second[0]["size"])
            # A real cleanup must invalidate.
            scanner.clear_cache()
            with open(os.path.join(self.tree.root, "cache/new.tmp"),
                      "wb") as f:
                f.write(b"z" * 500)
            third = scanner.cached_scan_all(1, force=True)
            self.assertEqual(third[0]["size"], first[0]["size"] + 500)
        finally:
            scanner.engine.rules_for = orig

    def test_collect_paths_never_cached(self):
        orig = scanner.engine.rules_for
        scanner.engine.rules_for = lambda lvl, plat=None: [self.rule]
        try:
            r1 = scanner.cached_scan_all(1, collect_paths=True)
            self.assertIn("paths", r1[0])
            with open(os.path.join(self.tree.root, "cache/new2.tmp"),
                      "wb") as f:
                f.write(b"z" * 700)
            r2 = scanner.cached_scan_all(1, collect_paths=True)
            self.assertEqual(r2[0]["size"], r1[0]["size"] + 700)
        finally:
            scanner.engine.rules_for = orig


class TestExclusions(unittest.TestCase):
    def setUp(self):
        self.tree = _Tree()
        exclusions.clear_for_tests()
        self.rule = {"id": "t", "name": "T", "level": 1,
                     "os": ["windows", "linux"],
                     "paths": [self.tree.root], "patterns": ["*.tmp"],
                     "exclude": [], "min_age_days": 0}

    def tearDown(self):
        exclusions.clear_for_tests()
        self.tree.close()

    def test_add_list_remove_roundtrip(self):
        ok, _ = exclusions.add_exclusion(
            os.path.join(self.tree.root, "cache", "sub"))
        self.assertTrue(ok)
        self.assertEqual(len(exclusions.list_exclusions()), 1)
        ok, _ = exclusions.remove_exclusion(
            os.path.join(self.tree.root, "cache", "sub"))
        self.assertTrue(ok)
        self.assertEqual(exclusions.list_exclusions(), [])

    def test_add_rejects_missing_path(self):
        ok, msg = exclusions.add_exclusion(os.path.join(self.tree.root, "nope"))
        self.assertFalse(ok)
        self.assertIn("does not exist", msg)

    def test_is_excluded_subtree(self):
        d = os.path.join(self.tree.root, "cache", "sub")
        os.makedirs(d, exist_ok=True)
        exclusions.add_exclusion(d)
        self.assertTrue(exclusions.is_excluded(os.path.join(d, "b.tmp")))
        self.assertFalse(exclusions.is_excluded(
            os.path.join(self.tree.root, "cache", "a.tmp")))

    def test_scan_honors_exclusion(self):
        sub = os.path.join(self.tree.root, "cache", "sub")
        exclusions.add_exclusion(sub)
        res = scanner.scan_rule(self.rule)
        # Only cache/a.tmp (100) counts; sub/b.tmp (200) is excluded.
        self.assertEqual(res["size"], 100)


class TestLargeFiles(unittest.TestCase):
    def setUp(self):
        self.tree = _Tree()
        exclusions.clear_for_tests()
        # 1 MB file so it clears the default-ish threshold under test.
        p = os.path.join(self.tree.root, "big.bin")
        with open(p, "wb") as f:
            f.write(b"x" * (1024 * 1024))
        self.big = p
        small = os.path.join(self.tree.root, "cache", "a.tmp")
        self.small = small

    def tearDown(self):
        exclusions.clear_for_tests()
        self.tree.close()

    def test_finds_big_and_skips_small(self):
        out = large_files.find_large_files(top_n=10, min_size_mb=1,
                                           roots=[self.tree.root])
        paths = [f["path"] for f in out["files"]]
        self.assertIn(self.big, paths)
        self.assertNotIn(self.small, paths)
        self.assertEqual(out["files"][0]["size"], 1024 * 1024)

    def test_respects_exclusions(self):
        exclusions.add_exclusion(self.tree.root)
        out = large_files.find_large_files(top_n=10, min_size_mb=1,
                                           roots=[self.tree.root])
        self.assertEqual(out["files"], [])

    def test_top_n_heap(self):
        out = large_files.find_large_files(top_n=1, min_size_mb=0,
                                           roots=[self.tree.root])
        self.assertEqual(len(out["files"]), 1)
        # The single slot must hold the BIGGEST file.
        self.assertEqual(out["files"][0]["path"], self.big)

    def test_progress_cb(self):
        marks = []
        large_files.find_large_files(top_n=5, min_size_mb=0,
                                     roots=[self.tree.root],
                                     progress_cb=marks.append)
        self.assertTrue(marks)

    def test_protected_root_skipped(self):
        out = large_files.find_large_files(top_n=5, min_size_mb=0,
                                           roots=["/proc"])
        self.assertEqual(out["files"], [])


class TestDeepPatternScoped(unittest.TestCase):
    def test_win_deep_pattern_no_longer_walks_whole_drive(self):
        rule = next((r for r in load_rules()
                     if r["id"] == "win_deep_pattern"), None)
        self.assertIsNotNone(rule)
        self.assertEqual(rule["paths"], ["%USERPROFILE%"])


if __name__ == "__main__":
    unittest.main()
