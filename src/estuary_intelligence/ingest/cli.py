"""Command line for the ingestion pipelines.

    python -m estuary_intelligence.ingest sources
    python -m estuary_intelligence.ingest backfill --source usgs_waterdata --start 2024-01-01 --end 2024-12-31
    python -m estuary_intelligence.ingest update --source all
    python -m estuary_intelligence.ingest export --source ndbc --output outputs/ndbc.csv

Raw responses go to ``data/raw`` and the standardized store to
``data/processed/cei.sqlite`` (both git-ignored). Re-running any command is
safe: rows are keyed and replaced, never duplicated.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import asdict
from datetime import date
import json
from pathlib import Path
import sys

from .core import Fetcher, RawArchive, Store, run_source, update_window
from .sources import REGISTRY, get_source

DEFAULT_DATA = Path("data")


def _ids(choice: str) -> list[str]:
    return sorted(REGISTRY) if choice == "all" else [choice]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m estuary_intelligence.ingest", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data-dir", type=Path, default=DEFAULT_DATA)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("sources", help="list available pipelines")
    b = sub.add_parser("backfill", help="ingest an explicit inclusive date window")
    b.add_argument("--source", choices=[*sorted(REGISTRY), "all"], required=True)
    b.add_argument("--start", type=date.fromisoformat, required=True)
    b.add_argument("--end", type=date.fromisoformat, required=True)
    u = sub.add_parser("update", help="ingest from the newest stored day (minus overlap) to today")
    u.add_argument("--source", choices=[*sorted(REGISTRY), "all"], required=True)
    e = sub.add_parser("export", help="write stored observations to CSV")
    e.add_argument("--source", choices=sorted(REGISTRY), required=True)
    e.add_argument("--output", type=Path, required=True)
    args = p.parse_args(argv)

    if args.command == "sources":
        for sid, cls in sorted(REGISTRY.items()):
            print(f"{sid:16} {cls.title}")
        return 0

    store = Store(args.data_dir / "processed" / "cei.sqlite")
    try:
        if args.command == "export":
            return _export(store, args.source, args.output)
        failures = 0
        for sid in _ids(args.source):
            source = get_source(sid)
            if args.command == "backfill":
                start, end = args.start, args.end
            else:
                try:
                    start, end = update_window(store, source)
                except LookupError as exc:
                    print(f"[skip] {exc}", file=sys.stderr)
                    failures += 1
                    continue
            fetcher = Fetcher(RawArchive(args.data_dir / "raw", sid),
                              min_interval=getattr(source, "min_request_interval", 0.0))
            try:
                report = run_source(source, start, end, store, fetcher, mode=args.command)
            except Exception as exc:
                print(f"[fail] {sid} {start}..{end}: {type(exc).__name__}: {exc}", file=sys.stderr)
                failures += 1
                continue
            print(json.dumps(asdict(report)))
        return 1 if failures else 0
    finally:
        store.close()


def _export(store: Store, source_id: str, output: Path) -> int:
    cur = store.db.execute("SELECT * FROM observations WHERE source_id=? "
                           "ORDER BY station_id, variable, timestamp_utc", (source_id,))
    cols = [d[0] for d in cur.description]
    output.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with output.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for row in cur:
            w.writerow(row)
            n += 1
    print(f"wrote {n} rows to {output}")
    return 0
