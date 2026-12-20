"""Live ingestion run for a hosted CI runner (no local machine needed).

1. ``check`` every source (writes nothing).
2. Backfill a short real window for each source that answered.
3. Summarize what the store now holds per source: rows, stations, variables, first and
   last timestamps. Writes ``summary.json`` and ``summary.md`` to --out.

Windows are chosen so each source can return data in December: the last full week for
continuous feeds, a week two weeks back for OISST (about two weeks of lag), and a week
of the most recent season for the seasonal fishery and survey sources.

No secrets are read or needed. Nothing here writes to the repository.
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

CLI = [sys.executable, "-m", "estuary_intelligence.ingest"]


def windows(today: date) -> dict[str, tuple[str, str]]:
    end = today - timedelta(days=today.isoweekday() % 7 + 1)   # last Saturday
    week = ((end - timedelta(days=6)).isoformat(), end.isoformat())
    lagged = ((today - timedelta(days=26)).isoformat(), (today - timedelta(days=20)).isoformat())
    return {
        "noaa_coops": week, "noaa_currents": week, "usgs_waterdata": week, "ndbc": week,
        "ncei_ghcnd": lagged,           # daily summaries can lag a few days
        "cmop_saturn": week,
        "erddap_oisst": lagged,
        "wdfw_creel": ("2025-08-01", "2025-08-07"),
        "odfw_buoy10": ("2025-08-01", "2025-08-07"),
        "odfw_lcr_summary": ("2022-01-01", "2022-12-31"),   # newest linked summary year
        "odfw_halibut": ("2025-01-01", "2025-12-31"),   # last complete season page (281 values on 2026-12-20)
        "wdfw_ocean_creel": ("2025-07-01", "2025-07-14"),
        "wdfw_crc": ("2020-08-01", "2020-08-31"),      # 2020 Sport Catch Report PDF (9 MB)
        "nwfsc_trawl": ("2023-05-01", "2023-10-31"),   # one survey season, ~40 tows in the box
    }


def run(cmd: list[str], data_dir: Path) -> tuple[int, str]:
    proc = subprocess.run([*CLI, "--data-dir", str(data_dir), *cmd], capture_output=True, text=True)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--data-dir", type=Path, default=Path("data"))
    p.add_argument("--out", type=Path, default=Path("outputs/live_run"))
    p.add_argument("--today", type=date.fromisoformat, default=date.today())
    args = p.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)

    code, text = run(["check", "--source", "all"], args.data_dir)
    checks = {}
    for line in text.splitlines():
        if line.startswith("{"):
            rec = json.loads(line)
            checks[rec["source_id"]] = rec
    (args.out / "check.jsonl").write_text("\n".join(json.dumps(c) for c in checks.values()) + "\n")

    results = {}
    for sid, (start, end) in windows(args.today).items():
        status = checks.get(sid, {}).get("status", "not_checked")
        # Backfill even when the quick check failed: the check uses one 30 s try, while a
        # backfill retries with backoff (NCEI timed out on the check on 2026-12-20).
        code, text = run(["backfill", "--source", sid, "--start", start, "--end", end], args.data_dir)
        results[sid] = {"check": status, "window": [start, end],
                        "backfill": "ok" if code == 0 else "failed", "log": text[-2000:],
                        "check_error": checks.get(sid, {}).get("error")}
    code, text = run(["bathymetry-catalog"], args.data_dir)
    results["bathymetry_catalog"] = {"backfill": "ok" if code == 0 else "failed", "log": text[-2000:]}

    stats = store_stats(args.data_dir / "processed" / "cei.sqlite")
    for sid, s in stats.items():
        results.setdefault(sid, {})["store"] = s
    (args.out / "summary.json").write_text(json.dumps(results, indent=2))
    (args.out / "summary.md").write_text(markdown(results, args.today))
    annotate(results)
    return 1 if any(r.get("backfill") == "failed" for r in results.values()) else 0


def annotate(results: dict) -> None:
    """Print the per-source result as one GitHub Actions notice (readable through the
    check-run annotations API without downloading artifacts)."""
    lines = []
    for sid in sorted(results):
        r, s = results[sid], results[sid].get("store", {})
        w = "..".join(r.get("window", []))
        extra = ", ".join(f"{k}={v}" for k, v in s.items() if k.startswith("assets_"))
        lines.append(f"{sid} check={r.get('check', '-')} backfill={r.get('backfill', '-')} window={w} "
                     f"rows={s.get('rows', 0)} stations={s.get('stations', 0)} "
                     f"first={s.get('first_utc', '')} last={s.get('last_utc', '')} {extra}".rstrip())
        if r.get("backfill") in ("failed", "skipped"):
            detail = (r.get("error") or r.get("log") or "").strip().splitlines()
            lines.append(f"  error: {detail[-1][:300] if detail else ''}")
    body = "\n".join(lines).replace("%", "%25").replace("\r", "").replace("\n", "%0A")
    print(f"::notice title=Live ingestion summary::{body}")


def store_stats(path: Path) -> dict:
    if not path.exists():
        return {}
    db = sqlite3.connect(path)
    out = {}
    for sid, n, st, var, lo, hi in db.execute(
            "SELECT source_id, COUNT(*), COUNT(DISTINCT station_id), COUNT(DISTINCT variable), "
            "MIN(timestamp_utc), MAX(timestamp_utc) FROM observations GROUP BY source_id"):
        out[sid] = {"rows": n, "stations": st, "variables": var, "first_utc": lo, "last_utc": hi}
    try:
        for kind, n in db.execute("SELECT kind, COUNT(*) FROM bathymetry_assets GROUP BY kind"):
            out.setdefault("bathymetry_catalog", {})[f"assets_{kind}"] = n
    except sqlite3.Error:
        pass
    db.close()
    return out


def markdown(results: dict, today: date) -> str:
    lines = [f"# Live ingestion run {today.isoformat()}", "",
             "| source | check | window | backfill | rows | stations | first UTC | last UTC |",
             "|---|---|---|---|---:|---:|---|---|"]
    for sid in sorted(results):
        r = results[sid]
        s = r.get("store", {})
        w = " to ".join(r.get("window", [])) or ""
        rows = s.get("rows", ", ".join(f"{k}={v}" for k, v in s.items() if k.startswith("assets_")))
        lines.append(f"| {sid} | {r.get('check', '')} | {w} | {r.get('backfill', '')} | {rows} | "
                     f"{s.get('stations', '')} | {s.get('first_utc', '')} | {s.get('last_utc', '')} |")
    fails = [(sid, r) for sid, r in results.items() if r.get("backfill") in ("failed", "skipped")]
    if fails:
        lines += ["", "## Failures and skips", ""]
        for sid, r in fails:
            detail = r.get("error") or r.get("log", "")
            lines.append(f"- **{sid}**: {detail.strip().splitlines()[-1][:400] if detail else ''}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
