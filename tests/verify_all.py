#!/usr/bin/env python3
"""CleanBoost all-in-one verification script (v2.13.0).

Runs, in order:
  1. env      — python version + every module imports cleanly
  2. lint     — compileall + pyflakes (when available)
  3. unit     — the FULL unittest suite (auto-wraps in xvfb-run when
                no X display is present)
  4. cli      — real CLI smoke: status/scan/large-files/report --json,
                quarantine list, schedule status
  5. engine   — in-process roundtrips: parallel scan vs sequential,
                scan cache, exclusions, large-file finder, quarantine
                put→list→restore→purge, advice, trend, weekly report
  6. gui      — real App under Xvfb: all 7 pages, health auto-computes,
                live gauges move, level-1 scan runs, screenshots saved
                to preview/

Exit code 0 only when every stage passes. Usage:
    python3 tests/verify_all.py            # auto-detects Xvfb
    xvfb-run -a python3 tests/verify_all.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback

try:
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
except NameError:  # exec() harnesses have no __file__
    ROOT = os.getcwd()
if not os.path.isdir(os.path.join(ROOT, "cleaner")):
    ROOT = os.getcwd()
sys.path.insert(0, ROOT)
os.environ.setdefault("CLEANBOOST_CONFIG_DIR",
                      "/tmp/vibeflow/agent/cb-verify")
os.makedirs(os.environ["CLEANBOOST_CONFIG_DIR"], exist_ok=True)

RESULTS = []  # (stage, name, ok, detail)


def record(stage, name, ok, detail=""):
    RESULTS.append((stage, name, ok, detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}"
          + (f" — {detail}" if detail else ""))


def stage_env():
    print("\n=== STAGE 1/6 · environment ===")
    v = sys.version_info
    record("env", f"python {v.major}.{v.minor}.{v.micro}", v >= (3, 9))
    try:
        import psutil  # noqa: F401
        import yaml  # noqa: F401
        import PIL  # noqa: F401
        record("env", "psutil + pyyaml + pillow import", True)
    except ImportError as e:
        record("env", "dependencies import", False, str(e))
        return
    for mod in ("cleaner.engine", "cleaner.scanner", "cleaner.clean",
                "cleaner.quarantine", "cleaner.exclusions",
                "cleaner.large_files", "cleaner.trend", "cleaner.report",
                "cleaner.scheduler", "cleaner.action_log",
                "core.advice", "core.health", "core.optimize",
                "core.process_manager", "core.system_info",
                "safety.protected", "ui.theme"):
        try:
            __import__(mod)
            record("env", f"import {mod}", True)
        except Exception as e:
            record("env", f"import {mod}", False, str(e))


def stage_lint():
    print("\n=== STAGE 2/6 · lint ===")
    r = subprocess.run(
        [sys.executable, "-m", "compileall", "-q", "cleaner", "core",
         "ui", "safety", "main.py"],
        cwd=ROOT, capture_output=True, text=True)
    record("lint", "compileall (syntax)", r.returncode == 0,
           r.stderr.strip()[:200])
    try:
        import pyflakes  # noqa: F401
    except ImportError:
        record("lint", "pyflakes", True, "(not installed — skipped)")
        return
    files = ["cleaner", "core", "ui", "safety", "main.py",
             "tests/test_engine_v213.py", "tests/test_v213_features.py"]
    r = subprocess.run(
        [sys.executable, "-m", "pyflakes", *files],
        cwd=ROOT, capture_output=True, text=True)
    noise = [ln for ln in (r.stdout or "").splitlines()
             if "WinDLL" not in ln]  # known cross-platform false positive
    record("lint", "pyflakes", not noise, "; ".join(noise[:3]))


def stage_unit():
    print("\n=== STAGE 3/6 · full unittest suite ===")
    cmd = [sys.executable, "-m", "unittest", "discover", "-s", "tests"]
    if not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
        cmd = ["xvfb-run", "-a", *cmd]
    t0 = time.time()
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                       timeout=600)
    tail = (r.stderr or "").strip().splitlines()
    summary = next((ln for ln in reversed(tail) if ln.startswith("OK")
                    or "FAILED" in ln), "?")
    record("unit", f"suite ({time.time()-t0:.0f}s)", r.returncode == 0,
           summary)
    # count tests
    for ln in tail:
        if ln.startswith("Ran "):
            record("unit", ln.strip(), True)
            break


def _cli(args, expect_json=False, timeout=180):
    r = subprocess.run([sys.executable, os.path.join(ROOT, "main.py"),
                        *args],
                       cwd=ROOT, capture_output=True, text=True,
                       timeout=timeout)
    ok = r.returncode == 0
    data = None
    if ok and expect_json:
        try:
            data = json.loads(r.stdout)
        except json.JSONDecodeError:
            ok = False
    return ok, data, (r.stdout or r.stderr).strip()[:160]


def stage_cli():
    print("\n=== STAGE 4/6 · CLI smoke ===")
    ok, data, out = _cli(["status", "--json"], expect_json=True)
    ram_pct = data["ram"]["percent"] if ok and data else 0.0
    record("cli", "status --json", ok and data and "ram" in data,
           out if not ok else f"RAM {ram_pct:.0f}%")
    ok, data, out = _cli(["scan", "--level", "1", "--json"],
                         expect_json=True, timeout=300)
    n = len((data or {}).get("results", []))
    record("cli", "scan --level 1 --json", ok and n > 0,
           f"{n} rule result(s)")
    ok, data, out = _cli(["large-files", "-n", "5", "--min-mb", "1",
                          "--json"], expect_json=True)
    record("cli", "large-files --json", ok,
           f"{len((data or {}).get('files', []))} file(s)")
    ok, data, out = _cli(["report", "--json"], expect_json=True)
    record("cli", "report --json", ok and "cleanups" in (data or {}))
    ok, _data, out = _cli(["quarantine", "list"])
    record("cli", "quarantine list", ok, out.splitlines()[0][:80]
           if out else "")
    ok, _data, out = _cli(["schedule", "status"])
    record("cli", "schedule status", ok, out.splitlines()[0][:80]
           if out else "")
    # human-readable scan still works (regression guard on the JSON split)
    ok, _data, out = _cli(["scan", "--level", "1"], timeout=300)
    record("cli", "scan (human readable)", ok,
           out.splitlines()[0][:70] if out else "")


def stage_engine():
    print("\n=== STAGE 5/6 · engine roundtrips ===")
    from cleaner import (scanner, exclusions, large_files, engine,
                         quarantine as Q)
    from core import advice
    from cleaner import trend, report

    tmp = tempfile.mkdtemp(prefix="cb-verify-")
    try:
        # --- tree: tmp files + one big file
        sub = os.path.join(tmp, "cache", "sub")
        os.makedirs(sub, exist_ok=True)
        paths = {
            os.path.join(sub, "b.tmp"): 200,
            os.path.join(tmp, "cache", "a.tmp"): 100,
            os.path.join(tmp, "big.bin"): 1024 * 1024,
        }
        for p, size in paths.items():
            with open(p, "wb") as f:
                f.write(b"x" * size)
        rule = {"id": "verify_tmp", "name": "Verify", "level": 1,
                "os": ["windows", "linux"], "paths": [tmp],
                "patterns": ["*.tmp"], "exclude": [], "min_age_days": 0,
                "action": "quarantine", "risk": "low"}

        # parallel == sequential, order preserved
        orig = scanner.engine.rules_for
        scanner.engine.rules_for = lambda lvl, plat=None: [rule]
        try:
            seq = scanner.scan_rules_parallel([rule])[0]
            par = scanner.scan_rules_parallel([rule], max_workers=4)[0]
            record("engine", "parallel == sequential",
                   seq["size"] == par["size"] == 300)
            # cache hit is instant + invalidation works
            scanner.cached_scan_all(1)
            t0 = time.time()
            scanner.cached_scan_all(1)
            record("engine", "scan cache hit < 50ms",
                   time.time() - t0 < 0.05)
            with open(os.path.join(sub, "new.tmp"), "wb") as f:
                f.write(b"z" * 500)
            fresh = scanner.cached_scan_all(1, force=True)[0]
            record("engine", "cache invalidation (force rescan)",
                   fresh["size"] == 800)
        finally:
            scanner.engine.rules_for = orig

        # exclusions roundtrip + scan honors it
        ok, _ = exclusions.add_exclusion(sub)
        record("engine", "exclusion add", ok)
        res = scanner.scan_rule(rule)
        record("engine", "scan honors exclusion (only a.tmp=100)",
               res["size"] == 100)
        ok, _ = exclusions.remove_exclusion(sub)
        record("engine", "exclusion remove", ok)

        # large files: finds the 1MB file, honors exclusion
        out = large_files.find_large_files(top_n=5, min_size_mb=1,
                                           roots=[tmp])
        record("engine", "large-file finder",
               len(out["files"]) == 1
               and out["files"][0]["path"].endswith("big.bin"))
        exclusions.add_exclusion(tmp)
        out = large_files.find_large_files(top_n=5, min_size_mb=0,
                                           roots=[tmp])
        record("engine", "large-file finder honors exclusion",
               out["files"] == [])
        exclusions.remove_exclusion(tmp)

        # quarantine roundtrip: put → list → restore
        victim = os.path.join(tmp, "cache", "a.tmp")
        item = Q.put(victim, rule_id="verify")
        stored = os.path.join(Q.root(), item["stored"])
        record("engine", "quarantine put (source gone)",
               not item.get("error") and not os.path.exists(victim))
        record("engine", "quarantine file physically stored",
               os.path.isfile(stored))
        ok, msg = Q.restore(item["id"])
        record("engine", "quarantine restore (source back)",
               ok and os.path.isfile(victim) and not os.path.exists(stored))
        # put again, then purge_expired with 0 days removes it
        item2 = Q.put(victim, rule_id="verify")
        n, _bytes = Q.purge_expired(days=0)
        record("engine", "quarantine purge expired", n >= 1)
        # index stays loadable + valid
        try:
            idx = Q._load_for_update()
            record("engine", "quarantine index valid after ops",
                   isinstance(idx.get("items"), list))
        except Exception as e:
            record("engine", "quarantine index valid after ops",
                   False, str(e))

        # advice + trend + report
        out = advice.get_advice(ram_pct=92, disk_free_pct=8)
        record("engine", "advice reacts to high RAM + low disk",
               any(a["id"] == "emergency_ram" for a in out)
               and any(a["id"] == "disk_low" for a in out))
        trend.clear()
        trend.add_sample(time.time(), 44, 12, 55)
        record("engine", "trend sample + reload", len(trend.points()) == 1)
        s = report.summarize(days=7)
        html = report.build_html(days=7)
        record("engine", "weekly report builds",
               isinstance(s["cleanups"], int) and "<!DOCTYPE html>" in html)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def stage_gui():
    print("\n=== STAGE 6/6 · GUI smoke (real Tk under Xvfb) ===")
    if not os.environ.get("DISPLAY"):
        if not shutil.which("xvfb-run"):
            record("gui", "App launch", False, "no display and no xvfb")
            return
        r = subprocess.run(
            ["xvfb-run", "-a", "-s", "-screen 0 1240x780x24",
             sys.executable, os.path.abspath(__file__), "--gui-only"],
            cwd=ROOT, capture_output=True, text=True, timeout=300)
        for ln in r.stdout.splitlines():
            if ln.startswith("  ["):
                print("   " + ln)
        gui_fail = "GUI-SMOKE-FAIL" in r.stdout or r.returncode != 0
        record("gui", "App full session", not gui_fail,
               (r.stdout or "").strip().splitlines()[-1][:120]
               if (r.stdout or "").strip() else (r.stderr or "")[-160:])
        return
    _gui_session()


def _gui_session():
    """Runs inside the Xvfb display (via --gui-only or direct call)."""
    try:
        import threading
        import time as _t
        from ui import app as uiapp
        from cleaner import trend

        uiapp.set_theme("light")
        app = uiapp.App()
        report = {"steps": []}

        def probe():
            try:
                _t.sleep(3)
                # 1. all 7 pages exist and switch without error
                for key, _w in app._pages.items():
                    app._show_page(key)
                report["steps"].append(("all 7 pages switch", True, ""))
                app._show_page("dash")
                _t.sleep(6)
                # 2. dashboard alive
                ticks = getattr(app, "_dash_ticks", None)
                report["steps"].append(("dashboard sampler running",
                                        isinstance(ticks, int) and ticks >= 2,
                                        f"ticks={ticks}"))
                # 3. gauges show real numbers
                texts = []
                for item in app.g_ram.find_all():
                    try:
                        tx = app.g_ram.itemcget(item, "text")
                        if tx:
                            texts.append(tx)
                    except Exception:  # noqa: BLE001
                        pass
                alive = any(t.endswith("%") and t != "0%"
                            for t in texts)
                report["steps"].append(("RAM gauge shows real value",
                                        alive, " ".join(texts[:2])))
                # 4. health auto-computed
                score = app.health_score_lbl.cget("text")
                report["steps"].append(("health auto-computed",
                                        score not in ("--", "", "/100"),
                                        score))
                # 5. advice chips rendered
                n_advice = len(app.advice_box.winfo_children())
                report["steps"].append(("advice strip rendered",
                                        n_advice >= 1, f"{n_advice} row(s)"))
                # 6. trend has samples
                report["steps"].append(("trend recorded",
                                        len(trend.points()) >= 1,
                                        f"{len(trend.points())} pt(s)"))
                # 7. real level-1 scan through the GUI worker path
                res = app._scan_work(1, force=True)
                n = len(res) if isinstance(res, list) else 0
                report["steps"].append(("level-1 scan via GUI path",
                                        n > 0, f"{n} rule(s)"))
                # 8. search filter drives the processes table
                app._show_page("proc")
                app.search_var.set("zzz_no_such_process")
                app._on_search_changed()
                visible = len(app.p_tree.get_children())
                report["steps"].append(("global search filters table",
                                        visible == 0, f"{visible} row(s)"))
                app.search_var.set("")
                app._on_search_changed()
                # screenshots for the record
                _t.sleep(1)
                from PIL import ImageGrab
                ImageGrab.grab(xdisplay=os.environ.get("DISPLAY")).save(
                    os.path.join(ROOT, "preview",
                                 "v213-light-processes.png"))
                app._show_page("dash")
                _t.sleep(2)
                ImageGrab.grab(xdisplay=os.environ.get("DISPLAY")).save(
                    os.path.join(ROOT, "preview",
                                 "v213-light-overview.png"))
                report["steps"].append(("screenshots saved", True,
                                        "preview/v213-light-*.png"))
            except Exception as e:  # noqa: BLE001
                report["steps"].append(("gui session", False,
                                        f"{e}\n{traceback.format_exc()[-400:]}"))
            finally:
                # v2.13.0: report BEFORE teardown — CTk destroy() can
                # raise TclError (redraw callbacks racing the destroy),
                # which used to swallow the whole result print.
                ok_all = all(ok for _n, ok, _d in report["steps"])
                print("GUI-SMOKE-DONE", flush=True)
                for name, ok, detail in report["steps"]:
                    print(f"  [{'PASS' if ok else 'FAIL'}] {name}"
                          + (f" — {detail}" if detail else ""), flush=True)
                print("GUI-SMOKE-FAIL" if not ok_all else "GUI-SMOKE-OK",
                      flush=True)
                try:
                    app._closing = True
                    app.withdraw()
                    app.destroy()
                except Exception:  # noqa: BLE001
                    pass
                os._exit(0 if ok_all else 1)

        threading.Thread(target=probe, daemon=True).start()
        app.mainloop()
    except Exception as e:  # noqa: BLE001
        print(f"  [FAIL] gui bootstrap — {e}")
        print("GUI-SMOKE-FAIL", flush=True)
        os._exit(1)


def main():
    only_gui = "--gui-only" in sys.argv
    if only_gui:
        stage_gui()
        return
    print(f"CleanBoost verify_all — root {ROOT}")
    stage_env()
    stage_lint()
    stage_unit()
    stage_cli()
    stage_engine()
    stage_gui()

    print("\n" + "=" * 62)
    fails = [r for r in RESULTS if not r[2]]
    total = len(RESULTS)
    for stage, name, ok, detail in fails:
        print(f"  ✗ [{stage}] {name} — {detail}")
    print(f"{'=' * 62}")
    print(f"RESULT: {'ALL PASS' if not fails else 'FAILURES'} "
          f"— {total - len(fails)}/{total} checks passed")
    sys.exit(0 if not fails else 1)


if __name__ == "__main__":
    main()
