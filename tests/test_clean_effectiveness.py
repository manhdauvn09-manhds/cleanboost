"""Regression tests for cleanup effectiveness and truthful space reporting."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cleaner import quarantine as Q  # noqa: E402
from cleaner.clean import clean_rules  # noqa: E402
from cleaner.engine import load_rules  # noqa: E402
from cleaner.scanner import scan_rule  # noqa: E402
from cleaner import sysclean  # noqa: E402


class TestCleanEffectiveness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        qroot = os.path.join(self.tmp.name, "quarantine")
        self.root_patch = mock.patch("cleaner.quarantine.root",
                                     return_value=qroot)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)
        self.log_patch = mock.patch("cleaner.clean.action_log.log")
        self.log_patch.start()
        self.addCleanup(self.log_patch.stop)

    def _file(self, name="cache.bin", payload=b"x" * 4096):
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as f:
            f.write(payload)
        return path

    def _result(self, path):
        rule = {"id": "test_cache", "name": "Test cache", "level": 1,
                "risk": "low", "os": ["linux"], "paths": [],
                "patterns": ["*"], "default_on": True}
        return [{"rule": rule, "size": os.path.getsize(path), "count": 1,
                 "samples": [path], "paths": [path]}]

    def test_permanent_delete_uses_readonly_retry_and_counts_only_success(self):
        path = self._file()
        os.chmod(path, 0o444)

        summary = clean_rules(self._result(path), {"test_cache"},
                              permanent=True, level=1)

        self.assertFalse(os.path.exists(path))
        self.assertEqual(summary["deleted"], 1)
        self.assertEqual(summary["freed"], 4096)
        self.assertEqual(summary["failed"], [])

    def test_quarantine_move_does_not_claim_disk_space_was_freed(self):
        path = self._file()

        summary = clean_rules(self._result(path), {"test_cache"},
                              permanent=False, level=1)

        self.assertFalse(os.path.exists(path))
        self.assertEqual(summary["quarantined"], 1)
        self.assertEqual(summary["quarantined_bytes"], 4096)
        self.assertEqual(summary["freed"], 0)
        self.assertEqual(summary["freed_real"], 0)
        self.assertEqual(len(Q.list_items()), 1)

    def test_permanent_delete_failure_is_reported_and_not_counted_as_freed(self):
        path = self._file()
        with mock.patch.object(Q, "remove_path",
                               return_value=(False, "sharing violation")):
            summary = clean_rules(self._result(path), {"test_cache"},
                                  permanent=True, level=1)

        self.assertTrue(os.path.exists(path))
        self.assertEqual(summary["deleted"], 0)
        self.assertEqual(summary["freed"], 0)
        self.assertEqual(summary["failed"], [(path, "sharing violation")])

    def test_quarantine_error_result_is_not_reported_as_success(self):
        path = self._file()
        with mock.patch.object(Q, "put", return_value={"error": "protected"}):
            summary = clean_rules(self._result(path), {"test_cache"},
                                  permanent=False, level=1)

        self.assertTrue(os.path.exists(path))
        self.assertEqual(summary["quarantined"], 0)
        self.assertEqual(summary["freed"], 0)
        self.assertEqual(summary["failed"], [(path, "protected")])

    def test_browser_cache_rules_cover_non_default_profiles(self):
        rules = {rule["id"]: rule for rule in load_rules()}
        cache_paths = rules["win_browser_cache"]["paths"]

        self.assertTrue(any("Chrome\\User Data\\*\\Cache" in p
                            for p in cache_paths))
        self.assertTrue(any("Edge\\User Data\\*\\Cache" in p
                            for p in cache_paths))
        self.assertFalse(any("\\Cache\\Cache_Data" in p
                             for p in cache_paths))

    def test_windows_rollback_and_office_sync_data_are_opt_in(self):
        rules = {rule["id"]: rule for rule in load_rules()}

        windows_old = rules["win_windows_old"]
        self.assertFalse(windows_old["default_on"])
        self.assertTrue(windows_old["permanent_only"])

        office_cache = rules["win_office_filecache"]
        self.assertFalse(office_cache["default_on"])
        self.assertGreaterEqual(office_cache["min_age_days"], 7)

    def test_large_gpu_shader_caches_are_available_as_safe_rules(self):
        rules = {rule["id"]: rule for rule in load_rules()}
        rule = rules["win_gpu_shader_cache"]

        self.assertEqual(rule["risk"], "low")
        self.assertTrue(rule["default_on"])
        self.assertTrue(any("NVIDIA" in p for p in rule["paths"]))
        self.assertTrue(any("AMD" in p for p in rule["paths"]))

    def test_crash_dumps_are_opt_in_and_age_gated(self):
        rules = {rule["id"]: rule for rule in load_rules()}
        rule = rules["win_user_crash_dumps"]

        self.assertEqual(rule["risk"], "medium")
        self.assertFalse(rule["default_on"])
        self.assertGreaterEqual(rule["min_age_days"], 7)

    def test_quarantine_move_reports_zero_immediate_disk_recovery(self):
        from cleaner.clean import fmt_summary
        summary = {"restore_point": None, "freed_real": 0,
                   "quarantined": 1, "quarantined_bytes": 4096,
                   "deleted": 0, "specials": [], "failed": []}

        from core import system_info
        with mock.patch.object(system_info, "fmt_gb",
                               side_effect=lambda n: f"{n} B"):
            text = fmt_summary(summary)

        self.assertIn("still occupy disk space", text)
        self.assertNotIn("disk space freed: 4096", text.lower())

    def test_scan_errors_do_not_discard_accessible_files(self):
        path = self._file()
        rule = {"id": "test_cache", "name": "Test cache", "level": 1,
                "risk": "low", "paths": [os.path.dirname(path)],
                "patterns": ["*"], "exclude": [], "min_age_days": 0}
        error_path = os.path.join(os.path.dirname(path), "locked")

        def broken_walk(_p, onerror=None, **_kwargs):
            if onerror:
                onerror(PermissionError(13, "denied", error_path))
            return iter([(os.path.dirname(path), [], [os.path.basename(path)])])

        with mock.patch("cleaner.scanner.engine.resolve_paths",
                        return_value=[os.path.dirname(path)]), \
                mock.patch("cleaner.scanner.protected.is_protected_path",
                           return_value=False), \
                mock.patch("cleaner.scanner.safe_walk", side_effect=broken_walk):
            result = scan_rule(rule, collect_paths=True)

        self.assertEqual(result["size"], 4096)
        self.assertEqual(result["scan_errors"]["count"], 1)
        self.assertIn(error_path, result["scan_errors"]["samples"])

    def test_permanent_only_rule_is_never_moved_to_quarantine(self):
        path = self._file("old.msp")
        rule = {"id": "patch", "name": "Old installer patches",
                "level": 2, "risk": "medium", "os": ["windows"],
                "paths": [], "patterns": ["*.msp"], "default_on": False,
                "permanent_only": True}
        results = [{"rule": rule, "size": 4096, "count": 1,
                    "samples": [path], "paths": [path]}]

        summary = clean_rules(results, {"patch"}, permanent=False, level=2)

        self.assertTrue(os.path.exists(path))
        self.assertEqual(summary["quarantined"], 0)
        self.assertIn("permanent deletion", summary["failed"][0][1].lower())

    def test_update_cache_clears_payload_and_restarts_stopped_services(self):
        with tempfile.TemporaryDirectory() as td:
            download = os.path.join(td, "SoftwareDistribution", "Download")
            os.makedirs(download)
            payload = os.path.join(download, "payload.bin")
            with open(payload, "wb") as f:
                f.write(b"x" * 8192)
            calls = []

            def fake_run(cmd, timeout=300):
                calls.append(tuple(cmd))
                if cmd[:2] == ["sc", "query"]:
                    return 0, "STATE: RUNNING"
                return 0, "OK"

            with mock.patch.object(sysclean.sys, "platform", "win32"), \
                    mock.patch.object(sysclean.privilege, "is_admin",
                                      return_value=True), \
                    mock.patch.dict(os.environ, {"SystemRoot": td}), \
                    mock.patch.object(sysclean, "_run", side_effect=fake_run):
                ok, msg, freed = sysclean.empty_update_cache()

            self.assertTrue(ok)
            self.assertFalse(os.path.exists(payload))
            self.assertEqual(freed, 8192)
            self.assertIn("wuauserv", calls[0])
            self.assertIn("start", [c[1] for c in calls if len(c) > 1])

    def test_update_cache_starts_only_services_that_were_running(self):
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, "SoftwareDistribution", "Download"))
            calls = []

            def fake_run(cmd, timeout=300):
                calls.append(tuple(cmd))
                if cmd[:2] == ["sc", "query"]:
                    state = "RUNNING" if cmd[-1] == "wuauserv" else "STOPPED"
                    return 0, f"STATE: {state}"
                if cmd[:2] == ["net", "stop"]:
                    return (0, "stopped") if cmd[-1] == "wuauserv" else (1, "already stopped")
                return 0, "started"

            with mock.patch.object(sysclean.sys, "platform", "win32"), \
                    mock.patch.object(sysclean.privilege, "is_admin",
                                      return_value=True), \
                    mock.patch.dict(os.environ, {"SystemRoot": td}), \
                    mock.patch.object(sysclean, "_run", side_effect=fake_run):
                ok, _msg, _freed = sysclean.empty_update_cache()

            self.assertTrue(ok)
            started = [cmd[-1] for cmd in calls if cmd[:2] == ("net", "start")]
            self.assertEqual(started, ["wuauserv"])

    def test_update_cache_reports_failed_service_restart(self):
        with tempfile.TemporaryDirectory() as td:
            download = os.path.join(td, "SoftwareDistribution", "Download")
            os.makedirs(download)
            payload = os.path.join(download, "payload.bin")
            with open(payload, "wb") as f:
                f.write(b"keep")

            def fake_run(cmd, timeout=300):
                if cmd[:2] == ["sc", "query"]:
                    state = "RUNNING" if cmd[-1] in ("wuauserv", "bits") else "STOPPED"
                    return 0, f"STATE: {state}"
                if cmd[:2] == ["net", "stop"] and cmd[-1] == "bits":
                    return 1, "stop failed"
                if cmd[:2] == ["net", "start"]:
                    return 1, "start failed"
                return 0, "OK"

            with mock.patch.object(sysclean.sys, "platform", "win32"), \
                    mock.patch.object(sysclean.privilege, "is_admin",
                                      return_value=True), \
                    mock.patch.dict(os.environ, {"SystemRoot": td}), \
                    mock.patch.object(sysclean, "_run", side_effect=fake_run):
                ok, msg, freed = sysclean.empty_update_cache()
            self.assertFalse(ok)
            self.assertIn("could not stop update services", msg.lower())
            self.assertIn("restart failed", msg.lower())
            self.assertEqual(freed, 0)
            self.assertTrue(os.path.isfile(payload))

    def test_delivery_optimization_uses_managed_cache_cmdlet(self):
        seen = []

        def fake_run(cmd, timeout=300):
            seen.append((cmd, timeout))
            return 0, "done"

        with mock.patch.object(sysclean.sys, "platform", "win32"), \
                mock.patch.object(sysclean.privilege, "is_admin",
                                  return_value=True), \
                mock.patch.object(sysclean, "_run", side_effect=fake_run):
            ok, _msg, _freed = sysclean.clear_delivery_optimization_cache()

        self.assertTrue(ok)
        self.assertEqual(seen[0][0][0], "powershell.exe")
        self.assertIn("Delete-DeliveryOptimizationCache -Force",
                      seen[0][0][-1])

    def test_delete_effectiveness_does_not_regress_to_os_remove(self):
        import inspect
        import cleaner.clean as clean_module
        self.assertNotIn("os.remove(fp)", inspect.getsource(clean_module.clean_rules))

    def test_scan_reports_access_denied_instead_of_silent_empty_scan(self):
        import inspect
        import cleaner.scanner as scanner_module
        source = inspect.getsource(scanner_module.scan_rule)
        self.assertIn("scan_errors", source)


if __name__ == "__main__":
    unittest.main()
