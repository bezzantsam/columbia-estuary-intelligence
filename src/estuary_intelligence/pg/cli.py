"""Command line for the PostgreSQL layer.

    python -m estuary_intelligence.pg migrate [--status] [--seed]
    python -m estuary_intelligence.pg load-scenes [PATH ...]
    python -m estuary_intelligence.pg review <provider> <provider_scene_id> --status accepted --note "..."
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
from datetime import date, timedelta
import importlib
import json
import os
from pathlib import Path
import re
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
    "review": ("estuary_intelligence.pg.cli:review_main",
               "record a person's review of one scene (--status accepted|rejected|pending, --note)"),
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
        sys.stdout.flush()              # in a log the reason comes last, where scripts/cei looks for it
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


def add_reviews_file_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--reviews-file", type=Path, metavar="FILE",
                        help="the file that keeps the reviews (default results/scene_reviews.jsonl of this checkout, "
                             "for every database); give another one when you only try a command")


# --- load-scenes -----------------------------------------------------------

def load_scenes_main(argv: list[str] | None = None) -> int:
    from . import scenes
    from .scenes import DEFAULT_SCENE_DIR, load_scene_records, stored_path
    from .store import PgStore, describe

    parser = argparse.ArgumentParser(
        prog=f"{PROG} load-scenes",
        description="Load first_scene_record.json files (Sentinel-2 and PlanetScope records) into "
                    "cei.scene and its child tables. Safe to repeat. Exits 1 if any record was rejected.")
    parser.add_argument("paths", nargs="*", type=Path, metavar="PATH",
                        help="directories (searched recursively) or record files; default results/first_scenes")
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")
    add_reviews_file_argument(parser)
    add_database_argument(parser)
    args = parser.parse_args(argv)
    reviews = stored_path(args.reviews_file or scenes.REVIEWS_FILE)
    with PgStore(args.database_url) as store:
        print(f"database: {describe(store.db)}")
        report = load_scene_records(args.paths or [DEFAULT_SCENE_DIR], store, reviews_file=args.reviews_file)
    if args.json:
        print(json.dumps(report.as_dict(), indent=2))
    synthetic = sum(s.data_origin == "synthetic" for s in report.loaded)
    print(f"run {report.run_id}: {report.files_read} record file(s) read, {len(report.loaded)} scene(s) loaded "
          f"({synthetic} synthetic), {len(report.rejected)} rejected; run status {report.status}")
    sys.stdout.flush()                  # in a log the reason comes last, where scripts/cei looks for it
    # One line each, which scripts/cei shows as a warning.
    if report.reviews_from_file:
        print(f"NOTE: {len(report.reviews_from_file)} review(s) taken from {reviews}, which this database did not have: "
              f"{', '.join(report.reviews_from_file)}.", file=sys.stderr)
    if report.reviews_outdated:
        print(f"NOTE: {len(report.reviews_outdated)} scene(s) need a new review, because the record changed after a "
              f"person reviewed it: {', '.join(report.reviews_outdated)}.", file=sys.stderr)
    if report.reviews_not_in_file:
        print(f"NOTE: {len(report.reviews_not_in_file)} review(s) are only in this database and are lost with it; "
              f"run review again to write them to {reviews}: {', '.join(report.reviews_not_in_file)}.", file=sys.stderr)
    if report.reviews_without_scene:
        print(f"NOTE: {len(report.reviews_without_scene)} scene(s) in {reviews} are not in this database; load their "
              f"records or correct the id: {', '.join(report.reviews_without_scene)}.", file=sys.stderr)
    for rejected in report.rejected:
        print(f"REJECTED {rejected.path}: {rejected.reason}", file=sys.stderr)
    return 0 if report.ok else 1


# --- review ----------------------------------------------------------------

def _take_what_waits() -> bytes:
    """Read what was typed or pasted and not asked for, until the terminal is quiet. Left there, the shell would run it."""
    import termios

    terminal, waiting = sys.stdin.fileno(), b""
    before = termios.tcgetattr(terminal)
    quiet = termios.tcgetattr(terminal)
    quiet[3] &= ~(termios.ICANON | termios.ECHO)             # also half a line, and not shown
    quiet[6][termios.VMIN], quiet[6][termios.VTIME] = 0, 2   # a read gives up after 0.2 seconds
    try:
        termios.tcsetattr(terminal, termios.TCSANOW, quiet)
        while part := os.read(terminal, 4096):
            waiting += part
    finally:
        termios.tcsetattr(terminal, termios.TCSANOW, before)
    return waiting.strip()


def _ask_for_note() -> str:
    """One typed line, as it is. In the command itself the shell would change characters like ! $ ` and quotation marks."""
    from .store import PgStoreError

    more = b""
    try:
        import readline  # noqa: F401 - gives input() the arrow keys, and lines longer than the terminal's 1,024 characters
    except ImportError:
        pass
    try:
        if _take_what_waits():
            print("What was typed or pasted before this question is not used.")
        note = input("What did you see? ").rstrip("\r\n")
        more = _take_what_waits()
    except (EOFError, KeyboardInterrupt):
        print()
        note = ""
    if more or "\n" in note or "\r" in note:                 # some terminals hand over a pasted text as one answer
        raise PgStoreError("the note has more than one line, so nothing is recorded; run the command again and type it in one line")
    if not note.strip():
        raise PgStoreError("no note was typed, so nothing is recorded")
    return note


def review_main(argv: list[str] | None = None) -> int:
    from . import scenes
    from .store import PgStore, describe, iso_z

    parser = argparse.ArgumentParser(
        prog=f"{PROG} review",
        description="Record a person's review of one stored scene, after looking at its preview image. Loading the "
                    "same record again keeps the review; a changed record makes the scene pending again and keeps "
                    "the earlier review in the note. The review is also written to results/scene_reviews.jsonl, "
                    "from which load-scenes brings it into a new database.")
    parser.add_argument("provider", help="planetscope or sentinel-2-l2a")
    parser.add_argument("provider_scene_id")
    parser.add_argument("--status", help="accepted, rejected or pending (pending takes a review back)")
    parser.add_argument("--note", help="what was seen; needed for accepted and rejected, and asked for in a terminal when "
                                       "it is not given. The API returns it and it is public once the reviews file is "
                                       "committed: no names or email addresses")
    add_reviews_file_argument(parser)
    add_database_argument(parser)
    args = parser.parse_args(argv)
    with PgStore(args.database_url) as store:            # first, so that nobody types a note for a database that is not there
        if args.note is None and args.status in ("accepted", "rejected") and sys.stdin.isatty():
            args.note = _ask_for_note()
        before, after = scenes.review_scene(store, args.provider, args.provider_scene_id, args.status, args.note,
                                            reviews_file=args.reviews_file)
        print(f"database: {describe(store.db)}")
    of_record = f", record {after['record_sha256'][:8]} loaded {iso_z(after['loaded_at_utc'])}"
    for word, review, record in (("was", before, ""), ("now", after, of_record)):
        when = review["manual_reviewed_at_utc"]
        print(f"{args.provider}/{args.provider_scene_id} {word} {review['manual_review_status']}"
              + (f", reviewed {iso_z(when)}" if when else "") + record
              + (f": {review['manual_review_note']}" if review["manual_review_note"] else ""))
    if args.reviews_file:
        print(f"written to {scenes.stored_path(args.reviews_file)}")
    else:
        print(f"written to {scenes.stored_path(scenes.REVIEWS_FILE)}; commit that file to keep the review "
              "(its note is then public)")
    return 0


# --- ingest ----------------------------------------------------------------

def ingest(source_id: str, start: date | None, end: date | None, *, mode: str = "backfill",
           database_url: str | None = None, data_dir: str | Path = "data", fetcher=None, source=None,
           store=None):
    """Run one registered source into PostgreSQL and return its ``RunReport``.

    ``fetcher`` and ``source`` exist for offline tests; by default the registry source and a
    real ``Fetcher`` with the raw archive under ``<data_dir>/raw`` are used. In ``update``
    mode a missing window is taken from ``update_window``.
    """
    from ..ingest.core import run_source, update_window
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
        return run_source(source, start, end, store, fetcher or _fetcher(source, data_dir), mode=mode)
    finally:
        if own_store:
            store.close()


def _fetcher(source, data_dir: str | Path):
    from ..ingest.core import Fetcher, RawArchive
    return Fetcher(RawArchive(Path(data_dir) / "raw", source.source_id),
                   min_interval=getattr(source, "min_request_interval", 0.0))


def ingest_main(argv: list[str] | None = None) -> int:
    from ..ingest.cli import print_report
    from ..ingest.core import reread_window, update_window
    from ..ingest.sources import REGISTRY, get_source
    from .store import PgStore, PgStoreError, redact_text

    parser = argparse.ArgumentParser(
        prog=f"{PROG} ingest",
        description="Fetch one source over an inclusive date window, archive the raw responses and "
                    "upsert the observations into PostgreSQL. This contacts the provider. An update without "
                    "a window also reads the last 60 days of a sensor source again once a week, as a second run.")
    parser.add_argument("source_id", choices=sorted(REGISTRY))
    parser.add_argument("--start", type=date.fromisoformat, help="first day, YYYY-MM-DD (UTC)")
    parser.add_argument("--end", type=date.fromisoformat, help="last day, YYYY-MM-DD (UTC), inclusive")
    parser.add_argument("--mode", choices=("backfill", "update"), default="backfill")
    parser.add_argument("--data-dir", type=Path, default=Path("data"), help="raw archive goes to <data-dir>/raw")
    add_database_argument(parser)
    args = parser.parse_args(argv)
    given = args.start is not None and args.end is not None
    if args.mode == "backfill" and not given:
        parser.error("--start and --end are required for --mode backfill")

    source = get_source(args.source_id)
    fetcher = _fetcher(source, args.data_dir)       # one for both runs, so the pause between requests holds
    with PgStore(args.database_url) as store:
        def run(start: date, end: date, label: str = "") -> bool:
            what = f"{args.source_id} {start}..{end}{label}"
            try:
                report = ingest(args.source_id, start, end, mode=args.mode, store=store, source=source, fetcher=fetcher)
            except PgStoreError:
                raise
            except Exception as exc:
                print(f"[fail] {what}: {redact_text(f'{type(exc).__name__}: {exc}')}", file=sys.stderr)
                return False
            print_report(report, what)
            return True

        if given:
            return 0 if run(args.start, args.end) else 1
        try:
            usual = update_window(store, source)
        except LookupError as exc:                  # nothing stored yet
            print(f"[skip] {exc}", file=sys.stderr)
            return 1
        done = run(*usual)
        window = reread_window(store, source) if done else None
        if window:
            done = run(*window, " (weekly re-read)")
    return 0 if done else 1


# --- copy-sqlite -----------------------------------------------------------

KNOWN_TIME_BASES = ("instant_utc", "utc_day", "local_standard_day", "local_day", "local_stat_week",
                    "local_period", "local_season", "local_stat_month", "local_month")


# ``cei.ingest_run.mode`` of a copy from the SQLite store (allowed by migration 0006). Distinct
# from "backfill", which is a fetch from a provider.
SQLITE_COPY_MODE = "sqlite_copy"


@dataclass
class SourceCopyReport:
    source_id: str
    run_id: str | None = None
    status: str = "skipped"
    window_start: str | None = None
    window_end: str | None = None
    stations_copied: int = 0
    stations_skipped: int = 0
    rows_read: int = 0                          # rows of SQLite runs that no earlier copy covered
    rows_written: int = 0                       # inserted, or replaced because the SQLite row is newer
    rows_new: int = 0
    rows_kept: int = 0                          # PostgreSQL already held the same or a newer version of the row
    rows_skipped_unknown_vocabulary: int = 0
    rows_skipped_invalid: int = 0
    unknown_vocabulary: dict[str, int] = field(default_factory=dict)   # "variable [unit]" -> rows
    invalid: dict[str, int] = field(default_factory=dict)              # reason -> rows
    # Raw-file lineage (cei.raw_file) for the copied observations.
    raw_files_copied: int = 0
    raw_files_already_present: int = 0          # identical row already in cei.raw_file (or repeated in SQLite)
    raw_files_skipped_invalid: int = 0          # SQLite row a CHECK of cei.raw_file would refuse
    raw_archive_paths_not_stored: int = 0       # absolute archive_path replaced by NULL
    raw_sha256_distinct: int = 0                # distinct raw_sha256 among the copied observations
    raw_sha256_unresolved: int = 0              # of those, with no raw_files row in SQLite for this source
    rows_with_unresolved_raw_sha256: int = 0    # copied observations whose raw_sha256 has no raw_files row
    rows_without_raw_sha256: int = 0            # copied observations with a NULL raw_sha256
    note: str | None = None


def open_sqlite_readonly(path: str | Path) -> sqlite3.Connection:
    """Open a SQLite file strictly read-only (``file:...?mode=ro``); a missing file is an error."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"SQLite store not found: {path}")
    return sqlite3.connect(f"file:{quote(str(path.resolve()))}?mode=ro", uri=True, timeout=300)  # an update may hold the store


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and value == value and value not in (float("inf"), float("-inf"))


_TEXT_COLUMNS = ("dataset", "original_value", "original_unit", "vertical_datum", "quality_flag", "qualifier",
                 "station_id", "aggregation")


def _invalid_reason(row: dict) -> str | None:
    """Why PostgreSQL would refuse this SQLite row, or None.

    Mirrors every CHECK of cei.observation, and what SQLite can hold in a column but PostgreSQL
    cannot: rows are written in bulk, so one refused by the server would stop all of them.
    """
    if row["time_basis"] not in KNOWN_TIME_BASES:
        return f"unknown time_basis {row['time_basis']!r}"
    if not row["aggregation"]:
        return "empty aggregation"
    if not row["station_id"]:
        return "empty station_id"
    if row["value"] is not None and not _is_number(row["value"]):
        return "non-finite or non-numeric value"
    for name, bound in (("latitude", 90), ("longitude", 180)):
        if row[name] is not None:
            if not isinstance(row[name], (int, float)):
                return f"non-numeric {name}"
            if not -bound <= row[name] <= bound:
                return f"{name} out of range"
    if (row["latitude"] is None) != (row["longitude"] is None):
        return "longitude without latitude" if row["latitude"] is None else "latitude without longitude"
    if row["depth_m"] is not None and not _is_number(row["depth_m"]):
        return "non-finite or non-numeric depth_m"
    sha = row["raw_sha256"]
    if sha is not None and not (len(sha) == 64 and set(sha) <= set("0123456789abcdef")):
        return "raw_sha256 is not 64 hexadecimal characters"
    for name in _TEXT_COLUMNS:
        text = row[name]
        if text is not None and (not isinstance(text, str) or "\0" in text):
            return f"text PostgreSQL cannot store in {name}"
    return None


_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _redacted_params(text: str | None):
    """SQLite ``request_params_json`` as a dict with credential values replaced; None if absent."""
    if not text:
        return None
    from .store import redact_request_params
    params = json.loads(text)
    if not isinstance(params, dict):
        raise ValueError("request_params_json is not an object")
    return redact_request_params(params)


def _relative_archive_path(text: str | None) -> tuple[str | None, bool]:
    """``(path to store, dropped)``: a relative path is kept as written, anything absolute is not stored."""
    if not text:
        return None, False
    absolute = (text.startswith(("/", "\\", "~")) or re.match(r"^[A-Za-z]:[\\/]", text) is not None
                or "://" in text)
    return (None, True) if absolute else (text, False)


def _copy_raw_files(lite: sqlite3.Connection, store, source_id: str, run_id: str,
                    sha_rows: dict[str, int], report: SourceCopyReport) -> None:
    """Copy the SQLite ``raw_files`` rows the copied observations point at into ``cei.raw_file``.

    ``sha_rows`` maps each ``raw_sha256`` of the observations read now to how many of them carry it.
    Bodies that earlier copies brought are looked up again, because a later fetch that returned the
    same body is one more ``raw_files`` row. ``cei.raw_file`` has no unique key, so a row is skipped
    when a row with the same ``(sha256, source_id, dataset, request_url, retrieved_at_utc, observations)``
    is already there. ``observations`` tells apart two fetches of one second: a file that is read once per
    season is fetched for each, and only the number of rows stored from it differs.
    """
    from psycopg.types.json import Jsonb

    from ..ingest.core import redact_url
    from .store import aware_utc, redact_text

    report.raw_sha256_distinct = len(sha_rows)
    existing = set(store.db.execute(
        "SELECT sha256, source_id, dataset, request_url, retrieved_at_utc, observations FROM cei.raw_file "
        "WHERE source_id = %s", (source_id,)).fetchall())
    shas = sorted(sha_rows.keys() | {row[0] for row in existing})
    found: set[str] = set()
    candidates: dict[tuple, tuple] = {}
    for i in range(0, len(shas), 500):
        part = shas[i:i + 500]
        for r in lite.execute(
                "SELECT sha256, source_id, dataset, station_id, request_url, request_params_json, http_status,"
                " retrieved_at_utc, archive_path, bytes, observations, note FROM raw_files "
                f"WHERE source_id = ? AND sha256 IN ({', '.join('?' * len(part))}) ORDER BY rowid",
                [source_id, *part]):
            found.add(r["sha256"])
            try:
                retrieved = aware_utc(r["retrieved_at_utc"], "retrieved_at_utc")
                params = _redacted_params(r["request_params_json"])
                url = redact_text(redact_url(r["request_url"]))
                ok = (_HEX64.match(r["sha256"]) and r["dataset"] is not None and url
                      and 100 <= int(r["http_status"]) <= 599 and int(r["bytes"]) >= 0
                      and int(r["observations"]) >= 0)
            except (TypeError, ValueError):
                ok = False
            if not ok:
                report.raw_files_skipped_invalid += 1
                continue
            archive_path, dropped = _relative_archive_path(r["archive_path"])
            key = (r["sha256"], source_id, r["dataset"], url, retrieved, int(r["observations"]))
            if key in candidates:               # the same fetch recorded twice in SQLite: one row is enough
                report.raw_files_already_present += 1
                continue
            candidates[key] = (r["sha256"], source_id, r["dataset"], r["station_id"], url,
                               Jsonb(params) if params is not None else None, int(r["http_status"]), retrieved,
                               archive_path, int(r["bytes"]), run_id, int(r["observations"]),
                               redact_text(r["note"]), dropped)
    missing = [sha for sha in sha_rows if sha not in found]
    report.raw_sha256_unresolved = len(missing)
    report.rows_with_unresolved_raw_sha256 = sum(sha_rows[sha] for sha in missing)

    new = [row for key, row in candidates.items() if key not in existing]
    report.raw_files_already_present += len(candidates) - len(new)
    report.raw_archive_paths_not_stored = sum(row[-1] for row in new)
    with store.db.cursor() as cur:
        cur.executemany(
            "INSERT INTO cei.raw_file (sha256, source_id, dataset, station_id, request_url, request_params,"
            " http_status, retrieved_at_utc, archive_path, bytes, run_id, observations, note) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", [row[:-1] for row in new])
    store.commit()
    report.raw_files_copied = len(new)


_SQLITE_SOURCES = (                              # each step is one index lookup; DISTINCT reads every row
    "WITH RECURSIVE found(id) AS (SELECT MIN(source_id) FROM observations UNION ALL"
    " SELECT (SELECT MIN(source_id) FROM observations WHERE source_id > found.id) FROM found WHERE found.id IS NOT NULL)"
    " SELECT id FROM found WHERE id IS NOT NULL")
_NOT_COPIED = " AND run_id NOT IN (SELECT value FROM json_each(?))"
_AFTER_ALL_TEXT = b""                            # SQLite sorts every blob after every text


def _matches_any(lite: sqlite3.Connection, source_id: str, variables: list[str] | None, start: str, end) -> bool:
    """Whether the store has an observation in this selection, found by jumping from series to series.

    Each step is one lookup in the key's index. A plain query reads the whole source when nothing matches.
    """
    series = ("", "", "", "")
    while series := lite.execute(
            "SELECT dataset, station_id, variable, aggregation FROM observations WHERE source_id = ?"
            " AND (dataset, station_id, variable, aggregation, timestamp_utc) > (?, ?, ?, ?, ?)"
            " ORDER BY dataset, station_id, variable, aggregation, timestamp_utc LIMIT 1",
            (source_id, *series, _AFTER_ALL_TEXT)).fetchone():
        if (not variables or series["variable"] in variables) and lite.execute(
                "SELECT 1 FROM observations WHERE source_id = ? AND dataset = ? AND station_id = ? AND variable = ?"
                " AND aggregation = ? AND timestamp_utc >= ? AND timestamp_utc < ? LIMIT 1",
                (source_id, *series, start, end)).fetchone():
            return True
    return False


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _read_batches(lite: sqlite3.Connection, source_id: str, series: list, copied: str, batch_size: int):
    """The rows of each series that no earlier copy covered, in lists of at most ``batch_size``.

    Every list is read to its end before it is used, so no read stays open on the store: a
    scheduled ingest can commit between two of them.
    """
    from .store import COPIED_COLUMNS

    batch: list[sqlite3.Row] = []
    for dataset, station_id, variable, aggregation, _, low, high in series:
        comparison, position = ">=", low
        while True:
            wanted = batch_size - len(batch)
            page = lite.execute(
                f"SELECT {', '.join(COPIED_COLUMNS)}, run_id FROM observations WHERE source_id = ? AND dataset = ?"
                f" AND station_id = ? AND variable = ? AND aggregation = ? AND timestamp_utc {comparison} ?"
                f" AND timestamp_utc <= ?{_NOT_COPIED} ORDER BY timestamp_utc LIMIT ?",
                (source_id, dataset, station_id, variable, aggregation, position, high, copied, wanted)).fetchall()
            batch += page
            if len(page) < wanted:
                break
            yield batch
            batch, comparison, position = [], ">", page[-1]["timestamp_utc"]
    if batch:
        yield batch


def _checked_row(row: dict, vocabulary: set, report: SourceCopyReport) -> bool:
    """Whether PostgreSQL can store the row, whose two times are parsed in place; if not, the reason is counted."""
    from .store import aware_utc

    if (row["variable"], row["unit"]) not in vocabulary:
        label = f"{row['variable']} [{row['unit']}]"
        report.unknown_vocabulary[label] = report.unknown_vocabulary.get(label, 0) + 1
        report.rows_skipped_unknown_vocabulary += 1
        return False
    reason = _invalid_reason(row)
    if reason is None:
        try:
            row["timestamp_utc"] = aware_utc(row["timestamp_utc"], "timestamp_utc")
        except (ValueError, OverflowError) as exc:
            reason = f"unreadable row ({type(exc).__name__})"
    if reason is None:
        try:
            row["ingested_at_utc"] = aware_utc(row["ingested_at_utc"], "ingested_at_utc")
        except (ValueError, OverflowError):
            reason = "unreadable ingested_at_utc"
    if reason is not None:
        report.invalid[reason] = report.invalid.get(reason, 0) + 1
        report.rows_skipped_invalid += 1
    return reason is None


def _copy_stations(lite: sqlite3.Connection, store, source_id: str, report: SourceCopyReport) -> None:
    from ..ingest.core import Station
    from .store import aware_utc

    stations = []
    for s in lite.execute("SELECT source_id, station_id, name, latitude, longitude, horizontal_datum, extra_json,"
                          " updated_at_utc FROM stations WHERE source_id = ?", (source_id,)).fetchall():
        lat, lon = s["latitude"], s["longitude"]
        try:
            extra = json.loads(s["extra_json"]) if s["extra_json"] else {}
            updated = aware_utc(s["updated_at_utc"], "updated_at_utc")
        except ValueError:
            extra = None
        placed = _is_number(lat) and _is_number(lon) and -90 <= lat <= 90 and -180 <= lon <= 180
        if not s["station_id"] or not isinstance(extra, dict) or not (placed or lat is lon is None):
            report.stations_skipped += 1
            continue
        stations.append((Station(s["source_id"], s["station_id"], s["name"], lat, lon, s["horizontal_datum"],
                                 extra), updated))
    report.stations_copied = store.copy_stations(stations)
    store.commit()


def copy_sqlite(sqlite_path: str | Path, store, *, sources: list[str] | None = None,
                variables: list[str] | None = None, start: date | None = None, end: date | None = None,
                batch_size: int = 5000, out=None) -> list[SourceCopyReport]:
    """Copy stations and observations from a CEI SQLite store into PostgreSQL.

    One ``ingest_run`` with mode ``sqlite_copy`` per source (``SQLITE_COPY_MODE``; migration 0006),
    so a copy is told apart from a provider backfill by its mode. ``start``/``end`` are inclusive UTC
    dates on ``timestamp_utc``; without them the whole source is copied. Rows are written in
    batches of ``batch_size`` with one commit each, through ``PgStore.copy_observations``.

    It never goes backwards. A row keeps the ``ingested_at_utc`` it has in SQLite, and a stored row
    that was ingested later (by a provider fetch into PostgreSQL, or from a newer store) stays.
    Station metadata follows the same rule on ``updated_at_utc``.

    The one exception is a row that a copy from before migration 0008 wrote. It has the time of that
    copy, which says nothing about its age, so the SQLite row replaces it.

    A repeat reads only what is new. Every SQLite row names the SQLite run that wrote it, and a
    finished run writes nothing more, so a copy that ends well records the finished runs it covered
    (``cei.sqlite_copy``) and later copies of the same or a narrower selection leave their rows out.
    A copy that fails records nothing: the next one reads those rows again and writes the missing
    ones. Not recorded either: a run that is still ``running`` and a run with a refused row. A copy
    that reads a row of a run the store does not list records no run at all; but when every listed
    run was already copied, no row is read and such a row is not noticed.

    A row whose ``(variable, unit)`` is not in ``cei.variable``, or that a CHECK constraint
    would refuse, is counted and reported per reason; it never stops the copy and is never
    silently dropped. The SQLite file is opened read-only and is not changed.

    Raw-file lineage is copied too: every SQLite ``raw_files`` row of the source whose
    ``sha256`` is the ``raw_sha256`` of a copied observation is inserted into ``cei.raw_file``,
    so the hash resolves there. ``cei.raw_file`` is append-only with no unique key; a row is
    skipped when one with the same ``(sha256, source_id, dataset, request_url,
    retrieved_at_utc, observations)`` already exists, so a second run appends nothing. Credential parameters
    in ``request_url`` and ``request_params`` are replaced before writing. ``archive_path`` is
    kept only when it is a relative path; an absolute path is stored as NULL and counted in
    ``raw_archive_paths_not_stored``. Observations whose hash has no ``raw_files`` row in SQLite
    are counted in ``rows_with_unresolved_raw_sha256``.

    Attribution: copied observations and raw-file rows carry the run id of THIS copy. SQLite
    ``ingest_runs`` rows are not copied and a row does not say which SQLite run wrote it;
    ``raw_file.retrieved_at_utc`` and ``raw_file.observations`` keep the values recorded when the
    response was first fetched.
    """
    from .store import COPIED_COLUMNS

    say = out or (lambda text: None)
    lite = open_sqlite_readonly(sqlite_path)
    lite.row_factory = sqlite3.Row
    reports: list[SourceCopyReport] = []
    try:
        store.require_copy_record()
        vocabulary = {(v, u) for v, u in store.db.execute("SELECT variable, canonical_unit FROM cei.variable")}
        store.db.rollback()
        if not sources:
            sources = [r[0] for r in lite.execute(_SQLITE_SOURCES)]
        low = f"{start.isoformat()}T00:00:00Z" if start else ""
        high = f"{(end + timedelta(days=1)).isoformat()}T00:00:00Z" if end else _AFTER_ALL_TEXT
        where, args = ["source_id = ?"], []
        if variables:
            where.append(f"variable IN ({', '.join('?' * len(variables))})")
            args += list(variables)
        if start is not None:
            where.append("timestamp_utc >= ?")
            args.append(low)
        if end is not None:
            where.append("timestamp_utc < ?")
            args.append(high)
        condition = " AND ".join(where)

        for source_id in sources:
            report = SourceCopyReport(source_id)
            reports.append(report)
            # The runs are listed before any row is read: a run that ends later is left for the next copy.
            runs = {r["run_id"]: r["finished_at_utc"] is not None for r in lite.execute(
                "SELECT run_id, finished_at_utc FROM ingest_runs WHERE source_id = ?", (source_id,))}
            copied = store.copied_sqlite_runs(source_id, variables, start, end)
            store.db.rollback()
            covered = json.dumps(sorted(copied))
            repeat = bool(copied and runs)
            series = [] if repeat and copied >= runs.keys() else lite.execute(
                "SELECT dataset, station_id, variable, aggregation, COUNT(*), MIN(timestamp_utc), MAX(timestamp_utc)"
                f" FROM observations WHERE {condition}{_NOT_COPIED if copied else ''}"
                " GROUP BY dataset, station_id, variable, aggregation",
                [source_id, *args, *([covered] if copied else [])]).fetchall()
            if series:
                total, limits = sum(s[4] for s in series), [text for s in series for text in s[5:7]]
            elif repeat and _matches_any(lite, source_id, variables, low, high):
                total, limits = 0, lite.execute("SELECT MIN(window_start), MAX(window_end) FROM ingest_runs "
                                                "WHERE source_id = ?", (source_id,)).fetchone()
                report.note = ("nothing new: no SQLite run since earlier copies wrote to this selection; "
                               "observations were not read or compared")
                say(f"{source_id}: {report.note}")
            else:
                report.note = "no observations match this selection in the SQLite store; nothing written"
                say(f"{source_id}: {report.note}")
                continue
            unclear = store.unclear_runs(source_id)
            store.db.rollback()
            if unclear:
                text = (f"rows of run {', '.join(unclear)} are kept as fetched from the provider; if it was a copy made "
                        "before migration 0006 and then killed, wrong values in it are not corrected")
                report.note = f"{report.note}; {text}" if report.note else text
                say(f"{source_id}: {text}")
            days = [day for day in map(_day, limits) if day] or [date.today()]     # an unreadable time is refused below
            w_start = start or min(days)
            w_end = max(end or max(days), w_start)
            report.window_start, report.window_end = w_start.isoformat(), w_end.isoformat()
            run_id = report.run_id = store.start_run(source_id, SQLITE_COPY_MODE, w_start, w_end)
            report.status = "running"
            try:
                _copy_stations(lite, store, source_id, report)
                sha_rows: dict[str, int] = {}
                not_covered: set[str] = set()                # runs with a row that is not in PostgreSQL now
                before = store.count_observations(source_id) if series else 0
                for chunk in _read_batches(lite, source_id, series, covered, batch_size):
                    batch = []
                    for row in map(dict, chunk):
                        report.rows_read += 1
                        if not _checked_row(row, vocabulary, report):
                            not_covered.add(row["run_id"])
                            continue
                        if row["run_id"] not in runs:
                            not_covered.update(runs)         # rows of a run the store does not list: assume nothing
                        batch.append(tuple(row[c] for c in COPIED_COLUMNS))
                        if row["raw_sha256"] is None:
                            report.rows_without_raw_sha256 += 1
                        else:
                            sha_rows[row["raw_sha256"]] = sha_rows.get(row["raw_sha256"], 0) + 1
                    written = store.copy_observations(batch, run_id)
                    store.commit()
                    report.rows_written += written
                    report.rows_kept += len(batch) - written
                    say(f"{source_id}: {report.rows_read}/{total} rows read, {report.rows_written} written")
                report.rows_new = store.count_observations(source_id) - before if series else 0
                store.db.rollback()
                _copy_raw_files(lite, store, source_id, run_id, sha_rows, report)
                store.record_copied_runs(run_id, variables, start, end, sorted(
                    r for r, ended in runs.items() if ended and r not in copied and r not in not_covered))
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
        epilog="A repeat compares the lists of runs, not the observations. It does not notice a row that was added, "
               "changed or deleted by hand on either side, nor the rows that a trimmed extract lacked. After "
               "such a change, delete the rows of cei.sqlite_copy: the next copy then reads everything and "
               "writes what is missing or different. A row whose ingested_at_utc in PostgreSQL is later than "
               "in SQLite stays as it is.",
        description="Copy stations and a bounded window of observations from an existing CEI SQLite "
                    "store (opened read-only) into PostgreSQL, under one run of mode sqlite_copy per source. "
                    "Safe to repeat: a repeat reads only the runs earlier copies did not cover, and a row that "
                    "was ingested later than the SQLite one stays. Rows PostgreSQL cannot hold are counted and "
                    "reported.")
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
    skipped = sum(r.rows_skipped_unknown_vocabulary + r.rows_skipped_invalid + r.stations_skipped
                  + r.raw_files_skipped_invalid for r in reports)
    if skipped:
        print(f"NOTE: {skipped} row(s) were not copied; see unknown_vocabulary / invalid in the report.",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
