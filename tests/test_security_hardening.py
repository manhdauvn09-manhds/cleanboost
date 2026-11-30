"""Security hardening tests (audit 2026-11).

Covers the fixes from the full security re-audit:
- restore_point.py: PowerShell single-quote injection via description
- network/dns.py: strict IP validation before netsh (set + restore path)
- cleaner/scheduler.py: quoted cron line (spaces / crafted paths)
- requirements.txt: dependency security floors (CVE posture)
"""
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cleaner import restore_point  # noqa: E402
from network import dns  # noqa: E402
from cleaner import scheduler  # noqa: E402


class TestPowerShellInjection(unittest.TestCase):
    PAYLOAD = "x'; Remove-Item C:\\Users -Recurse; '`n$(calc)"

    def test_sanitize_neutralizes_breakout(self):
        safe = restore_point.sanitize_ps_string(self.PAYLOAD)
        # Invariant: after removing DOUBLED (escaped) quote pairs, no raw
        # single quote remains — the PS string literal can never terminate
        # early, so the payload stays literal TEXT inside the description.
        self.assertNotIn("'", safe.replace("''", ""))
        # No newline / backtick / $( sub-expression survives.
        self.assertNotIn("\n", safe)
        self.assertNotIn("`", safe)
        self.assertNotIn("$(", safe)

    def test_sanitize_keeps_normal_text(self):
        safe = restore_point.sanitize_ps_string("CleanBoost - truoc khi don rac")
        self.assertEqual(safe, "CleanBoost - truoc khi don rac")

    def test_sanitize_empty_falls_back(self):
        self.assertEqual(restore_point.sanitize_ps_string(""),
                         "CleanBoost")
        # A quote-only payload becomes escape pairs only — a valid,
        # harmless PS string (no breakout possible).
        safe = restore_point.sanitize_ps_string("'''")
        self.assertEqual(safe.replace("''", ""), "")

    def test_create_builds_escaped_command(self):
        """End-to-end: a hostile description never breaks out of the PS
        string literal — it is preserved as literal text, inert."""
        captured = {}

        def fake_run(argv, **kwargs):
            captured["argv"] = argv
            class R:
                returncode = 0
                stdout = ""
                stderr = ""
            return R()

        with mock.patch.object(restore_point.sys, "platform", "win32"), \
                mock.patch.object(restore_point.privilege, "is_admin",
                                  return_value=True), \
                mock.patch.object(restore_point.subprocess, "run",
                                  side_effect=fake_run):
            ok, _msg = restore_point.create(self.PAYLOAD)
        self.assertTrue(ok)
        ps = captured["argv"][captured["argv"].index("-Command") + 1]
        m = re.search(r"-Description '(.*)' -RestorePointType", ps)
        self.assertIsNotNone(m, ps)
        embedded = m.group(1) if m else ""
        # Safety invariant: no raw (unescaped) quote survives inside the
        # description → the string literal cannot terminate early and no
        # attacker statement can execute. Remove-Item remains inert text.
        self.assertNotIn("'", embedded.replace("''", ""))
        self.assertIn("Remove-Item", embedded.replace("''", "'"))
        self.assertTrue(ps.endswith("-RestorePointType 'MODIFY_SETTINGS'"))


class TestDnsIpValidation(unittest.TestCase):
    def setUp(self):
        # same per-user dir fallback as production
        os.environ.setdefault("CLEANBOOST_CONFIG_DIR",
                              "/tmp/vibeflow/agent/cb-sec-test")
        os.makedirs(os.environ["CLEANBOOST_CONFIG_DIR"], exist_ok=True)

    def test_valid_ips(self):
        for ip in ("1.1.1.1", "8.8.8.8", "2606:4700:4700::1111"):
            self.assertTrue(dns._valid_ip(ip), ip)
        for bad in ("static", "dhcp", "1.1.1.1 index=5", "", "999.1.1.1",
                    "1.1.1.1; calc", None, "1.1.1.1\n"):
            self.assertFalse(dns._valid_ip(bad), repr(bad))

    def test_set_dns_rejects_junk_before_netsh(self):
        """A non-IP value must NEVER reach netsh."""
        with mock.patch.object(dns.privilege, "is_admin",
                               return_value=True), \
                mock.patch.object(dns.sys, "platform", "win32"), \
                mock.patch.object(dns, "_run") as run:
            ok, msg = dns.set_dns("1.1.1.1; evil", adapter="Ethernet")
        self.assertFalse(ok)
        self.assertIn("valid DNS", msg)
        run.assert_not_called()

    def test_restore_dns_rejects_tampered_backup(self):
        """dns_backup.json is user-writable — bad IPs must not be applied."""
        import json
        backup = os.path.join(dns._config_dir(), "dns_backup.json")
        with open(backup, "w", encoding="utf-8") as f:
            json.dump({"adapter": "Ethernet",
                       "dns": ["8.8.8.8", "8.8.8.8 index=2"],
                       "saved_at": "2026-11-29T00:00:00"}, f)
        with mock.patch.object(dns.privilege, "is_admin",
                               return_value=True), \
                mock.patch.object(dns.sys, "platform", "win32"), \
                mock.patch.object(dns, "_run") as run:
            ok, msg = dns.restore_dns()
        self.assertFalse(ok)
        self.assertIn("invalid", msg.lower())
        run.assert_not_called()
        os.remove(backup)

    def test_restore_dns_accepts_valid_backup(self):
        import json
        backup = os.path.join(dns._config_dir(), "dns_backup.json")
        with open(backup, "w", encoding="utf-8") as f:
            json.dump({"adapter": "Ethernet", "dns": ["1.0.0.1", "1.1.1.1"],
                       "saved_at": "2026-11-29T00:00:00"}, f)
        with mock.patch.object(dns.privilege, "is_admin",
                               return_value=True), \
                mock.patch.object(dns.sys, "platform", "win32"), \
                mock.patch.object(dns, "_run",
                                  return_value=(0, "ok")) as run:
            ok, msg = dns.restore_dns()
        self.assertTrue(ok, msg)
        applied = [c[0][0] for c in run.call_args_list]
        self.assertTrue(all(cmd[0] == "netsh" for cmd in applied))
        os.remove(backup)


class TestCronLineQuoting(unittest.TestCase):
    def test_install_quotes_paths(self):
        root = "/opt/my cleanboost dir"  # space on purpose
        py = os.path.join(root, ".venv", "bin", "python")
        script = os.path.join(root, "auto_clean.py")

        with mock.patch.object(scheduler, "_root", return_value=root), \
                mock.patch.object(os.path, "exists",
                                  side_effect=lambda p: p in (py, script)), \
                mock.patch.object(scheduler.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            ok, msg = scheduler._install_linux()
        self.assertTrue(ok, msg)
        crontab_input = run.call_args_list[-1].kwargs["input"]
        self.assertIn(f'"{py}"', crontab_input)
        self.assertIn(f'"{script}"', crontab_input)


class TestDependencyFloors(unittest.TestCase):
    """The pinned security floors from requirements.txt must hold."""

    FLOORS = {"psutil": (5, 9, 8), "pyyaml": (6, 0, 1),
              "pillow": (10, 3, 0), "customtkinter": (5, 2, 2)}

    def test_requirements_declares_floors(self):
        req = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "requirements.txt")
        with open(req, encoding="utf-8") as f:
            text = f.read().lower()
        for pkg, floor in self.FLOORS.items():
            m = re.search(rf"{pkg}[><=]+\s*([\d.]+)", text)
            self.assertIsNotNone(m, f"{pkg} unpinned in requirements.txt")
            got = tuple(int(x) for x in
                        (m.group(1) if m else "0").split("."))
            self.assertGreaterEqual(got, floor,
                                    f"{pkg} floor below security minimum")

    def test_installed_versions_meet_floors(self):
        from importlib.metadata import version
        for pkg, floor in self.FLOORS.items():
            got = tuple(int(x) for x in
                        version(pkg).split(".")[:3])
            self.assertGreaterEqual(got, floor,
                                    f"installed {pkg} {got} is below "
                                    f"security floor {floor}")


if __name__ == "__main__":
    unittest.main()
