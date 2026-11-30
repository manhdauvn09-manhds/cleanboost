"""Weekly HTML report (v2.13.0 — proposal §3.1 #10).

Summarizes the last N days from action_log.jsonl: cleanups run, real
disk space recovered, quarantined vs deleted counts, top rules — and
renders one self-contained HTML page (same visual language as the
improvement proposal). Never raises on log problems: missing/rotten
lines are skipped.
"""
import html
import json
import os
import time
from collections import Counter

GB = 1024 ** 3


def _entry_ts(e: dict) -> "float | None":
    """action_log stores ISO-8601 ts strings; accept raw floats too."""
    ts = e.get("ts")
    if isinstance(ts, (int, float)):
        return float(ts)
    if isinstance(ts, str):
        try:
            from datetime import datetime
            return datetime.fromisoformat(ts).timestamp()
        except ValueError:
            return None
    return None


def _read_log(days: int) -> list:
    """Entries newer than `days`, oldest last. Skips rotten lines."""
    from cleaner import action_log
    cutoff = time.time() - max(1, int(days)) * 86400
    out = []
    try:
        with open(action_log.path(), encoding="utf-8",
                  errors="replace") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                ts = _entry_ts(e)
                if ts is None or ts < cutoff:
                    continue
                e["_ts"] = ts
                out.append(e)
    except OSError:
        pass
    return out


def summarize(days: int = 7) -> dict:
    """Aggregate one report payload (also used by tests / CLI --json)."""
    entries = _read_log(days)
    cleans = [e for e in entries
              if e.get("action") in ("clean", "auto_clean_scan",
                                     "clean_special")]
    freed = sum(e.get("detail", {}).get("freed_real", 0) or 0
                for e in entries if e.get("action") == "clean")
    quarantined = sum(e.get("detail", {}).get("quarantined", 0) or 0
                      for e in entries if e.get("action") == "clean")
    deleted = sum(e.get("detail", {}).get("deleted", 0) or 0
                  for e in entries if e.get("action") == "clean")
    rules = Counter()
    for e in entries:
        if e.get("action") in ("clean", "clean_special"):
            rules[str(e.get("detail", {}).get("rule", "?"))] += 1
    restores = sum(1 for e in entries
                   if e.get("action") == "quarantine_restore")
    return {
        "days": int(days),
        "generated_at": time.time(),
        "events": len(entries),
        "cleanups": len(cleans),
        "freed_bytes": freed,
        "quarantined_files": quarantined,
        "deleted_files": deleted,
        "restores": restores,
        "top_rules": rules.most_common(8),
    }


def build_html(days: int = 7) -> str:
    s = summarize(days)
    e = html.escape
    rows = "\n".join(
        f"<tr><td>{e(str(name))}</td><td>{count}</td></tr>"
        for name, count in s["top_rules"]) or \
        "<tr><td colspan=\"2\">No rule activity this period.</td></tr>"
    freed_gb = s["freed_bytes"] / GB
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(s["generated_at"]))
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>CleanBoost weekly report</title>
<style>
 body{{font-family:'Segoe UI',system-ui,sans-serif;background:#f6f8fc;
      color:#16203a;margin:0;padding:32px}}
 .card{{background:#fff;border:1px solid #e3e9f3;border-radius:12px;
      padding:20px 24px;max-width:760px;margin:0 auto 16px;
      box-shadow:0 8px 24px rgba(22,32,58,.07)}}
 h1{{font-size:22px;margin:0 0 4px}} .mut{{color:#5a6b87;font-size:13px}}
 .grid{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}}
 .k{{background:#edf1f8;border-radius:10px;padding:12px 14px}}
 .k b{{display:block;font-size:22px;color:#2b63e8}}
 .k span{{font-size:12px;color:#5a6b87}}
 table{{width:100%;border-collapse:collapse;font-size:14px}}
 th,td{{text-align:left;padding:8px 10px;border-bottom:1px solid #e3e9f3}}
 th{{color:#5a6b87;font-size:12px;text-transform:uppercase}}
</style></head><body>
<div class="card">
 <h1>CleanBoost — last {s['days']} days</h1>
 <div class="mut">Generated {when}</div>
</div>
<div class="card"><div class="grid">
 <div class="k"><b>{s['cleanups']}</b><span>cleanups run</span></div>
 <div class="k"><b>{freed_gb:.2f} GB</b><span>disk space recovered</span></div>
 <div class="k"><b>{s['quarantined_files']}</b><span>files quarantined</span></div>
 <div class="k"><b>{s['deleted_files']}</b><span>files deleted permanently</span></div>
</div></div>
<div class="card">
 <div class="mut" style="margin-bottom:8px">Most active rules</div>
 <table><tr><th>Rule</th><th>Runs</th></tr>{rows}</table>
</div>
<div class="card mut" style="font-size:12px">
 {s['events']} events · {s['restores']} quarantine restore(s) ·
 quarantined files still occupy disk until deleted permanently.
</div>
</body></html>"""


def write_report(days: int = 7) -> tuple:
    """Write the report next to nothing important: into the config dir.
    Returns (ok, path or message)."""
    try:
        from ui.theme import config_dir
        out = os.path.join(config_dir(), f"cleanboost-report-{int(days)}d.html")
        with open(out, "w", encoding="utf-8") as f:
            f.write(build_html(days))
        return True, out
    except Exception as ex:  # noqa: BLE001
        return False, str(ex)
