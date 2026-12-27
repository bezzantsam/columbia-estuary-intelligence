"""Command line for the ingestion pipelines.

    python -m estuary_intelligence.ingest sources
    python -m estuary_intelligence.ingest check --source all
    python -m estuary_intelligence.ingest backfill --source usgs_waterdata --start 2024-01-01 --end 2024-12-31
    python -m estuary_intelligence.ingest update --source all
    python -m estuary_intelligence.ingest export --source ndbc --output outputs/ndbc.csv
    python -m estuary_intelligence.ingest bathymetry-catalog
    python -m estuary_intelligence.ingest dashboard
    python -m estuary_intelligence.ingest fetch-asset usace_ehydro:CL_07_PIL_20240917_CS
    python -m estuary_intelligence.ingest bathymetry-datum --limit 25

Raw responses go to ``data/raw`` and the standardized store to
``data/processed/cei.sqlite`` (both git-ignored). Re-running any command is
safe: rows are keyed and replaced, never duplicated.

``backfill`` and ``update`` print one JSON line per source on stdout. On stderr a
``[fail]`` line means the source failed (exit code 1). A ``[note]`` line means it
succeeded but stored no observations, or did not use a document it found.
``update`` prints a second JSON line for a source whose weekly re-read was due.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import asdict
from datetime import date
import json
from pathlib import Path
import sqlite3
import sys
from urllib.parse import quote

from .core import Fetcher, RawArchive, RunReport, Store, redact_text, reread_window, run_source, update_window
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
    k = sub.add_parser("check", help="test that each source answers from this machine (writes nothing)")
    k.add_argument("--source", choices=[*sorted(REGISTRY), "all"], default="all")
    b = sub.add_parser("backfill", help="ingest an explicit inclusive date window")
    b.add_argument("--source", choices=[*sorted(REGISTRY), "all"], required=True)
    b.add_argument("--start", type=date.fromisoformat, required=True)
    b.add_argument("--end", type=date.fromisoformat, required=True)
    u = sub.add_parser("update", help="ingest from the newest stored day (minus overlap) to today; "
                                      "sensor sources read their last 60 days again once a week")
    u.add_argument("--source", choices=[*sorted(REGISTRY), "all"], required=True)
    e = sub.add_parser("export", help="write stored observations to CSV")
    e.add_argument("--source", choices=sorted(REGISTRY), required=True)
    e.add_argument("--output", type=Path, required=True)
    c = sub.add_parser("bathymetry-catalog", help="refresh the eHydro survey and CUDEM tile catalog")
    c.add_argument("--bbox", type=lambda t: tuple(float(v) for v in t.split(",")),
                   default=None, help="minlon,minlat,maxlon,maxlat for eHydro (default: estuary box)")
    f = sub.add_parser("fetch-asset", help="download one catalogued bathymetry file (streamed, sha256)")
    f.add_argument("asset_id")
    f.add_argument("--dest", type=Path, default=None, help="default: <data-dir>/raw/bathymetry")
    d = sub.add_parser("bathymetry-datum",
                       help="read the stated vertical datum of catalogued eHydro surveys (metadata XML only, "
                            "by HTTP Range; no ZIP download) and print counts")
    d.add_argument("--limit", type=int, default=25, help="surveys to read this run, newest first (0 = no bound)")
    d.add_argument("--since", default=None, help="only surveys dated on or after YYYY-MM-DD")
    d.add_argument("--asset-id", action="append", default=None, help="read this survey (repeatable)")
    d.add_argument("--redo", action="store_true", help="re-read surveys already read")
    d.add_argument("--pause", type=float, default=1.0, help="seconds between surveys")
    d.add_argument("--summary-only", action="store_true", help="print stored counts without fetching")
    dash = sub.add_parser("dashboard", help="write the self-contained HTML dashboard")
    dash.add_argument("--output", type=Path, default=Path("outputs/dashboard/index.html"))
    args = p.parse_args(argv)

    if args.command == "dashboard":
        from .dashboard import build_dashboard
        payload = build_dashboard(args.data_dir / "processed" / "cei.sqlite", args.output)
        print(f"wrote {args.output} ({payload['total_rows']} observations, {len(payload['health'])} sources)")
        return 0

    if args.command == "sources":
        for sid, cls in sorted(REGISTRY.items()):
            print(f"{sid:16} {cls.title}")
        return 0

    if args.command == "check":
        return _check(_ids(args.source))

    path = args.data_dir / "processed" / "cei.sqlite"
    if args.command == "export":
        return _export(path, args.source, args.output)

    store = Store(path)
    try:
        if args.command in ("bathymetry-catalog", "fetch-asset", "bathymetry-datum"):
            return _bathymetry(store, args)
        failures = 0
        updated = []
        for sid in _ids(args.source):
            source = get_source(sid)
            if args.command == "backfill":
                window = args.start, args.end
            else:
                try:
                    window = update_window(store, source)
                except LookupError as exc:
                    print(f"[skip] {exc}", file=sys.stderr)
                    failures += 1
                    continue
            fetcher = Fetcher(RawArchive(args.data_dir / "raw", sid),
                              min_interval=getattr(source, "min_request_interval", 0.0))
            if not _run(store, source, window, fetcher, args.command):
                failures += 1
            elif args.command == "update":
                updated.append((source, fetcher))
        # The weekly re-reads come last and are runs of their own: by now every source has stored its
        # new days, whatever happens here. A source whose usual run just failed waits for the next day;
        # it would only be asked for the same recent days again.
        for source, fetcher in updated:
            window = reread_window(store, source)
            if window and not _run(store, source, window, fetcher, "update", " (weekly re-read)"):
                failures += 1
        return 1 if failures else 0
    finally:
        store.close()


def _run(store: Store, source, window: tuple[date, date], fetcher: Fetcher, mode: str, label: str = "") -> bool:
    """Run one source over one window and print the outcome; False if it failed."""
    start, end = window
    what = f"{source.source_id} {start}..{end}{label}"
    try:
        report = run_source(source, start, end, store, fetcher, mode=mode)
    except Exception as exc:
        print(f"[fail] {what}: {type(exc).__name__}: {redact_text(str(exc))}", file=sys.stderr)
        return False
    print_report(report, what)
    return True


def print_report(report: RunReport, what: str) -> None:
    """The report as one JSON line on stdout, and what somebody should look at as notes on stderr."""
    print(json.dumps(asdict(report)))
    loud = [note for note in report.notes if "SKIPPED" in note]
    if not report.observations:
        loud.append(report.notes[-1])
    for note in loud:
        print(f"[note] {what}: {note}", file=sys.stderr)


def _check(source_ids: list[str]) -> int:
    from .check import check_source
    bad = 0
    for sid in source_ids:
        source = get_source(sid)
        fetcher = Fetcher(None, retries=0, timeout=30,
                          min_interval=getattr(source, "min_request_interval", 0.0))
        result = check_source(source, fetcher)
        bad += result.status in ("unreachable", "format_changed")
        print(json.dumps(result.as_dict()))
    return 1 if bad else 0


def _export(path: Path, source_id: str, output: Path) -> int:
    """Write one source's rows to CSV. The store is opened read-only: nothing in it can change."""
    if not path.is_file():
        raise FileNotFoundError(f"no store at {path}; run a backfill first")
    db = sqlite3.connect(f"file:{quote(str(path.resolve()))}?mode=ro", uri=True, timeout=300)
    try:
        cur = db.execute("SELECT * FROM observations WHERE source_id=? "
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
    except sqlite3.OperationalError as exc:
        if "readonly" not in str(exc):
            raise
        # A killed run left a half-written change; undoing it takes a program that may write.
        raise SystemExit(f"[fail] {path} was left in the middle of a change by a run that was stopped. "
                         "Run `python -m estuary_intelligence.ingest update --source all` once, then export again.") from None
    finally:
        db.close()
    print(f"wrote {n} rows to {output}")
    return 0


def _bathymetry(store: Store, args) -> int:
    from . import bathymetry_catalog as bc
    if args.command == "fetch-asset":
        path, sha, n = bc.fetch_asset(store, args.asset_id,
                                      args.dest or args.data_dir / "raw" / "bathymetry")
        vdatum, vunits = store.db.execute(
            "SELECT vertical_datum, vertical_units FROM bathymetry_assets WHERE asset_id=?",
            (args.asset_id,)).fetchone()
        print(json.dumps({"path": str(path), "sha256": sha, "bytes": n,
                          "vertical_datum": vdatum, "vertical_units": vunits}))
        return 0
    if args.command == "bathymetry-datum":
        if not args.summary_only:
            run = bc.refresh_ehydro_datums(
                store, limit=args.limit or None, since=args.since, asset_ids=args.asset_id, redo=args.redo,
                pause=args.pause, xml_dir=args.data_dir / "raw" / bc.SOURCE_ID / "usace_ehydro_metadata")
            print(json.dumps({"run": run}))
        print(json.dumps({"summary": bc.datum_summary(store)}))
        return 0
    failures = 0
    for provider, refresh in (("usace_ehydro", lambda f: bc.refresh_ehydro(store, f, args.bbox or bc.ESTUARY_BBOX)),
                              ("ncei_cudem", lambda f: bc.refresh_cudem(store, f))):
        fetcher = Fetcher(RawArchive(args.data_dir / "raw", f"{bc.SOURCE_ID}/{provider}"), min_interval=1.0)
        try:
            report = refresh(fetcher)
        except Exception as exc:
            print(f"[fail] {provider}: {type(exc).__name__}: {redact_text(str(exc))}", file=sys.stderr)
            failures += 1
            continue
        print(json.dumps({k: v for k, v in asdict(report).items()}))
    return 1 if failures else 0
