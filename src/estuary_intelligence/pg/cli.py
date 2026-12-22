"""Command line for the PostgreSQL layer.

    python -m estuary_intelligence.pg migrate [--status] [--seed]
    python -m estuary_intelligence.pg load-scenes [PATH ...]
    python -m estuary_intelligence.pg ingest noaa_coops --start 2026-10-18 --end 2026-10-24
    python -m estuary_intelligence.pg copy-sqlite --sqlite data/processed/cei.sqlite \\
        --source noaa_coops --source usgs_waterdata --start 2026-10-18 --end 2026-10-24

Every command reads the connection string from ``--database-url`` or the
``CEI_DATABASE_URL`` environment variable and never prints it.

Adding a command takes one function and one line:

1. write ``def main(argv: list[str] | None = None) -> int`` in any module; it parses its own
   arguments (``argparse`` with ``prog=f"{PROG} <name>"``) and returns the exit code;
2. add ``"<name>": ("module.path:function", "one-line help")`` to ``COMMANDS`` below.

The module is imported only when its command runs, so a command whose dependencies are
missing does not break the others.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
import importlib
import json
from pathlib import Path
import sqlite3
import sys
from urllib.parse import quote

from . import DATABASE_URL_ENV

PROG = "python -m estuary_intelligence.pg"

# name -> ("module:function", help). The function takes argv (list of strings) and returns an int.
COMMANDS: dict[str, tuple[str, str]] = {
    "migrate": ("estuary_intelligence.pg.migrate:main", "apply pending SQL migrations (--status, --seed)"),
    "load-scenes": ("estuary_intelligence.pg.cli:load_scenes_main",
                    "load first_scene_record.json files into the scene tables"),
    "ingest": ("estuary_intelligence.pg.cli:ingest_main",
               "fetch one source over a date window into PostgreSQL (live network)"),
    "copy-sqlite": ("estuary_intelligence.pg.cli:copy_sqlite_main",
                    "copy stations and a window of observations from a CEI SQLite store"),
    "serve": ("estuary_intelligence.pg.api:main", "serve the read-only JSON API on localhost (GET/HEAD only)"),
    "validate": ("estuary_intelligence.pg.validate:main",
                 "run the data-validation checks; non-zero exit on any failure"),
}


def add_database_argument(parser: argparse.ArgumentParser) -> None:
    """The shared ``--database-url`` option; resolve it with ``store.resolve_database_url``."""
    parser.add_argument("--database-url", default=None,
                        help=f"PostgreSQL connection string (default: ${DATABASE_URL_ENV}); never printed")


def _usage() -> str:
    width = max(len(name) for name in COMMANDS)
    lines = [f"usage: {PROG} <command> [options]", "", "commands:"]
    lines += [f"  {name:{width}}  {text}" for name, (_, text) in COMMANDS.items()]
    lines += ["", f"'{PROG} <command> --help' shows a command's options.",
              f"The connection string comes from --database-url or ${DATABASE_URL_ENV}."]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(_usage())
        return 0 if argv else 2
    name, rest = argv[0], argv[1:]
    if name not in COMMANDS:
        print(f"unknown command {name!r}\n\n{_usage()}", file=sys.stderr)
        return 2
    target = COMMANDS[name][0]
    module_name, _, function_name = target.partition(":")
    try:
        function = getattr(importlib.import_module(module_name), function_name)
    except (ImportError, AttributeError) as exc:
        print(f"command {name!r} is not available: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    from .store import PgStoreError
    try:
        return int(function(rest) or 0)
    except PgStoreError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


# --- load-scenes -----------------------------------------------------------

def load_scenes_main(argv: list[str] | None = None) -> int:
    from .scenes import DEFAULT_SCENE_DIR, load_scene_records
    from .store import PgStore, describe

    parser = argparse.ArgumentParser(
        prog=f"{PROG} load-scenes",
        description="Load first_scene_record.json files (Sentinel-2 and PlanetScope records) into "
                    "cei.scene and its child tables. Safe to repeat. Exits 1 if any record was rejected.")
    parser.add_argument("paths", nargs="*", type=Path, metavar="PATH",
                        help="directories (searched recursively) or record files; default results/first_scenes")
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")
    add_database_argument(parser)
    args = parser.parse_args(argv)
    with PgStore(args.database_url) as store:
        print(f"database: {describe(store.db)}")
        report = load_scene_records(args.paths or [DEFAULT_SCENE_DIR], store)
    if args.json:
        print(json.dumps(report.as_dict(), indent=2))
    synthetic = sum(s.data_origin == "synthetic" for s in report.loaded)
    print(f"run {report.run_id}: {report.files_read} record file(s) read, {len(report.loaded)} scene(s) loaded "
          f"({synthetic} synthetic), {len(report.rejected)} rejected; run status {report.status}")
    for rejected in report.rejected:
        print(f"REJECTED {rejected.path}: {rejected.reason}", file=sys.stderr)
    return 0 if report.ok else 1


# --- ingest ----------------------------------------------------------------

def ingest(source_id: str, start: date | None, end: date | None, *, mode: str = "backfill",
           database_url: str | None = None, data_dir: str | Path = "data", fetcher=None, source=None,
           store=None):
    """Run one registered source into PostgreSQL and return its ``RunReport``.

    ``fetcher`` and ``source`` exist for offline tests; by default the registry source and a
    real ``Fetcher`` with the raw archive under ``<data_dir>/raw`` are used. In ``update``
    mode a missing window is taken from ``update_window``.
    """
    from ..ingest.core import Fetcher, RawArchive, run_source, update_window
    from ..ingest.sources import get_source
    from .store import PgStore

    source = source or get_source(source_id)
    own_store = store is None
    store = store or PgStore(database_url)
    try:
        if start is None or end is None:
            if mode != "update":
                raise ValueError("--start and --end are required unless --mode update")
            start, end = update_window(store, source)
        if fetcher is None:
            fetcher = Fetcher(RawArchive(Path(data_dir) / "raw", source.source_id),
                              min_interval=getattr(source, "min_request_interval", 0.0))
        return run_source(source, start, end, store, fetcher, mode=mode)
    finally:
        if own_store:
            store.close()


def ingest_main(argv: list[str] | None = None) -> int:
    from ..ingest.sources import REGISTRY
    from .store import redact_text

    parser = argparse.ArgumentParser(
        prog=f"{PROG} ingest",
        description="Fetch one source over an inclusive date window, archive the raw responses and "
                    "upsert the observations into PostgreSQL. This contacts the provider.")
    parser.add_argument("source_id", choices=sorted(REGISTRY))
    parser.add_argument("--start", type=date.fromisoformat, help="first day, YYYY-MM-DD (UTC)")
    parser.add_argument("--end", type=date.fromisoformat, help="last day, YYYY-MM-DD (UTC), inclusive")
    parser.add_argument("--mode", choices=("backfill", "update"), default="backfill")
    parser.add_argument("--data-dir", type=Path, default=Path("data"), help="raw archive goes to <data-dir>/raw")
    add_database_argument(parser)
    args = parser.parse_args(argv)
    if args.mode == "backfill" and (args.start is None or args.end is None):
        parser.error("--start and --end are required for --mode backfill")
    try:
        report = ingest(args.source_id, args.start, args.end, mode=args.mode,
                        database_url=args.database_url, data_dir=args.data_dir)
    except LookupError as exc:           # update with nothing stored yet
        print(f"[skip] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        from .store import PgStoreError
        if isinstance(exc, PgStoreError):
            raise
        print(f"[fail] {args.source_id}: {redact_text(f'{type(exc).__name__}: {exc}')}", file=sys.stderr)
        return 1
    print(json.dumps(asdict(report)))
    return 0


# --- copy-sqlite -----------------------------------------------------------

KNOWN_TIME_BASES = ("instant_utc", "utc_day", "local_standard_day", "local_day", "local_stat_week",
                    "local_period", "local_season", "local_stat_month", "local_month")


@dataclass
class SourceCopyReport:
    source_id: str
    run_id: str | None = None
    status: str = "skipped"
    window_start: str | None = None
    window_end: str | None = None
    stations_copied: int = 0
    stations_skipped: int = 0
    rows_read: int = 0
    rows_written: int = 0
    rows_new: int = 0
    rows_skipped_unknown_vocabulary: int = 0
    rows_skipped_invalid: int = 0
    unknown_vocabulary: dict[str, int] = field(default_factory=dict)   # "variable [unit]" -> rows
    invalid: dict[str, int] = field(default_factory=dict)              # reason -> rows
    note: str | None = None


def open_sqlite_readonly(path: str | Path) -> sqlite3.Connection:
    """Open a SQLite file strictly read-only (``file:...?mode=ro``); a missing file is an error."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"SQLite store not found: {path}")
    return sqlite3.connect(f"file:{quote(str(path.resolve()))}?mode=ro", uri=True, timeout=60)


def _invalid_reason(row: dict) -> str | None:
    """Why PostgreSQL would refuse this SQLite row, or None. Mirrors the CHECKs of cei.observation."""
    if row["time_basis"] not in KNOWN_TIME_BASES:
        return f"unknown time_basis {row['time_basis']!r}"
    if not row["aggregation"]:
        return "empty aggregation"
    if not row["station_id"]:
        return "empty station_id"
    value = row["value"]
    if value is not None and (not isinstance(value, (int, float)) or value != value
                              or value in (float("inf"), float("-inf"))):
        return "non-finite or non-numeric value"
    for name, bound in (("latitude", 90), ("longitude", 180)):
        if row[name] is not None and not -bound <= row[name] <= bound:
            return f"{name} out of range"
    sha = row["raw_sha256"]
    if sha is not None and not (len(sha) == 64 and set(sha) <= set("0123456789abcdef")):
        return "raw_sha256 is not 64 hexadecimal characters"
    return None


def copy_sqlite(sqlite_path: str | Path, store, *, sources: list[str] | None = None,
                variables: list[str] | None = None, start: date | None = None, end: date | None = None,
                batch_size: int = 5000, out=None) -> list[SourceCopyReport]:
    """Copy stations and observations from a CEI SQLite store into PostgreSQL.

    One ``ingest_run`` with mode ``backfill`` per source. ``start``/``end`` are inclusive UTC
    dates on ``timestamp_utc``; without them the whole source is copied. Rows are written in
    batches of ``batch_size`` with one commit each, through ``PgStore.upsert_observations``,
    so running it again replaces the same keys and adds nothing.

    A row whose ``(variable, unit)`` is not in ``cei.variable``, or that a CHECK constraint
    would refuse, is counted and reported per reason; it never stops the copy and is never
    silently dropped. The SQLite file is opened read-only and is not changed.

    The copied rows carry the run id of this copy and a new ``ingested_at_utc``: the SQLite
    run ids and raw-file rows are not copied, so ``raw_sha256`` is kept as a value only.
    """
    from ..ingest.core import OBSERVATION_COLUMNS, Observation, Station
    from .store import aware_utc

    say = out or (lambda text: None)
    lite = open_sqlite_readonly(sqlite_path)
    lite.row_factory = sqlite3.Row
    reports: list[SourceCopyReport] = []
    try:
        vocabulary = {(v, u) for v, u in store.db.execute("SELECT variable, canonical_unit FROM cei.variable")}
        store.db.rollback()
        if not sources:
            sources = [r[0] for r in lite.execute("SELECT DISTINCT source_id FROM observations ORDER BY 1")]
        where, args = ["source_id = ?"], []
        if variables:
            where.append(f"variable IN ({', '.join('?' * len(variables))})")
            args += list(variables)
        if start is not None:
            where.append("timestamp_utc >= ?")
            args.append(f"{start.isoformat()}T00:00:00Z")
        if end is not None:
            where.append("timestamp_utc < ?")
            args.append(f"{(end + timedelta(days=1)).isoformat()}T00:00:00Z")
        condition = " AND ".join(where)

        for source_id in sources:
            report = SourceCopyReport(source_id)
            reports.append(report)
            low, high, total = lite.execute(
                f"SELECT MIN(timestamp_utc), MAX(timestamp_utc), COUNT(*) FROM observations WHERE {condition}",
                [source_id, *args]).fetchone()
            if not total:
                report.note = "no observations in the SQLite store for this selection; nothing written"
                say(f"{source_id}: {report.note}")
                continue
            w_start = start or date.fromisoformat(low[:10])
            w_end = max(end or date.fromisoformat(high[:10]), w_start)
            report.window_start, report.window_end = w_start.isoformat(), w_end.isoformat()
            before = store.db.execute("SELECT count(*) FROM cei.observation WHERE source_id = %s",
                                      (source_id,)).fetchone()[0]
            store.db.rollback()
            run_id = report.run_id = store.start_run(source_id, "backfill", w_start, w_end)
            report.status = "running"
            try:
                stations = []
                for s in lite.execute("SELECT source_id, station_id, name, latitude, longitude, "
                                      "horizontal_datum, extra_json FROM stations WHERE source_id = ?",
                                      (source_id,)):
                    lat, lon = s["latitude"], s["longitude"]
                    try:
                        extra = json.loads(s["extra_json"]) if s["extra_json"] else {}
                    except ValueError:
                        extra = None
                    if (not s["station_id"] or (lat is None) != (lon is None) or not isinstance(extra, dict)
                            or (lat is not None and not (-90 <= lat <= 90 and -180 <= lon <= 180))):
                        report.stations_skipped += 1
                        continue
                    stations.append(Station(s["source_id"], s["station_id"], s["name"], lat, lon,
                                            s["horizontal_datum"], extra))
                store.upsert_stations(stations)
                store.commit()
                report.stations_copied = len(stations)

                cursor = lite.execute(
                    f"SELECT {', '.join(OBSERVATION_COLUMNS)} FROM observations WHERE {condition} "
                    "ORDER BY dataset, station_id, variable, aggregation, timestamp_utc", [source_id, *args])
                while True:
                    chunk = cursor.fetchmany(batch_size)
                    if not chunk:
                        break
                    batch = []
                    for raw in chunk:
                        row = dict(raw)
                        report.rows_read += 1
                        if (row["variable"], row["unit"]) not in vocabulary:
                            label = f"{row['variable']} [{row['unit']}]"
                            report.unknown_vocabulary[label] = report.unknown_vocabulary.get(label, 0) + 1
                            report.rows_skipped_unknown_vocabulary += 1
                            continue
                        reason = _invalid_reason(row)
                        if reason is None:
                            try:
                                observation = Observation(**row)
                                aware_utc(observation.timestamp_utc, "timestamp_utc")
                            except (TypeError, ValueError) as exc:
                                reason = f"unreadable row ({type(exc).__name__})"
                        if reason is not None:
                            report.invalid[reason] = report.invalid.get(reason, 0) + 1
                            report.rows_skipped_invalid += 1
                            continue
                        batch.append(observation)
                    report.rows_written += store.upsert_observations(batch, run_id)
                    store.commit()
                    say(f"{source_id}: {report.rows_read}/{total} rows read, {report.rows_written} written")
                after = store.db.execute("SELECT count(*) FROM cei.observation WHERE source_id = %s",
                                         (source_id,)).fetchone()[0]
                store.db.rollback()
                report.rows_new = after - before
            except BaseException as exc:
                store.db.rollback()
                report.status = "failed"
                store.finish_run(run_id, "failed", 0, report.rows_written, f"{type(exc).__name__}: {exc}")
                raise
            report.status = "succeeded"
            store.finish_run(run_id, "succeeded", 0, report.rows_written)
    finally:
        lite.close()
    return reports


def copy_sqlite_main(argv: list[str] | None = None) -> int:
    from .store import PgStore, describe

    parser = argparse.ArgumentParser(
        prog=f"{PROG} copy-sqlite",
        description="Copy stations and a bounded window of observations from an existing CEI SQLite "
                    "store (opened read-only) into PostgreSQL, under one backfill run per source. "
                    "Safe to repeat. Rows PostgreSQL cannot hold are counted and reported.")
    parser.add_argument("--sqlite", type=Path, required=True, help="path of the SQLite store (not modified)")
    parser.add_argument("--source", action="append", default=None, metavar="ID",
                        help="source to copy (repeatable; default: every source in the store)")
    parser.add_argument("--variable", action="append", default=None, metavar="V",
                        help="variable to copy (repeatable; default: all)")
    parser.add_argument("--start", type=date.fromisoformat, help="first UTC day, YYYY-MM-DD")
    parser.add_argument("--end", type=date.fromisoformat, help="last UTC day, YYYY-MM-DD, inclusive")
    parser.add_argument("--batch-size", type=int, default=5000)
    parser.add_argument("--quiet", action="store_true", help="print only the final JSON report")
    add_database_argument(parser)
    args = parser.parse_args(argv)
    if args.batch_size < 1:
        parser.error("--batch-size must be positive")
    if args.start and args.end and args.end < args.start:
        parser.error("--end precedes --start")
    try:
        with PgStore(args.database_url) as store:
            if not args.quiet:
                print(f"database: {describe(store.db)}", file=sys.stderr)
            reports = copy_sqlite(args.sqlite, store, sources=args.source, variables=args.variable,
                                  start=args.start, end=args.end, batch_size=args.batch_size,
                                  out=None if args.quiet else (lambda text: print(text, file=sys.stderr)))
    except (FileNotFoundError, sqlite3.Error) as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps([asdict(r) for r in reports], indent=2))
    skipped = sum(r.rows_skipped_unknown_vocabulary + r.rows_skipped_invalid + r.stations_skipped for r in reports)
    if skipped:
        print(f"NOTE: {skipped} row(s) were not copied; see unknown_vocabulary / invalid in the report.",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
