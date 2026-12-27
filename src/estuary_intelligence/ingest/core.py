"""Shared ingestion machinery: requests, raw archive, standard records, store.

Every pipeline follows the same path:

1. A source plans HTTP requests for a date window (``Source.plan``).
2. Each response body is written unchanged to the raw archive, content-addressed
   by SHA-256, with a JSON sidecar recording URL, parameters and retrieval time.
3. The source parses the raw bytes into standard :class:`Observation` rows.
4. Rows are upserted into a SQLite store keyed so that re-running a window
   replaces earlier values (provisional -> approved revisions) and never
   duplicates them.

No step interpolates, fills gaps or invents values. Null source values stay
null. Nothing here deploys anything or needs credentials.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from operator import attrgetter
from pathlib import Path
import sqlite3
import time
from typing import Any, Callable, Iterable, Mapping, Protocol
import uuid

import requests

SCHEMA_VERSION = "1.3"   # bump with a MIGRATIONS entry; see Store._migrate
REREAD_DAYS = 60         # how far back a sensor source reads again ...
REREAD_EVERY_DAYS = 7    # ... and how often; see reread_window
USER_AGENT = "ColumbiaEstuaryIntelligence-ingest/0.1 (research data pipeline)"

# Time basis vocabulary (see docs/DATA_DICTIONARY.md).
INSTANT = "instant_utc"          # a measurement at timestamp_utc
UTC_DAY = "utc_day"              # a statistic over the UTC day starting at timestamp_utc
LOCAL_STANDARD_DAY = "local_standard_day"  # agency daily value over a local standard-time day
LOCAL_DAY = "local_day"          # agency daily value over a local civil (daylight-time-observing) calendar day
LOCAL_STAT_WEEK = "local_stat_week"  # agency total over a statistical week (or its open days) of local calendar days starting at timestamp_utc's date; period in qualifier
LOCAL_PERIOD = "local_period"  # agency total over a printed multi-day period (month, part-month or a non-standard week; may include closed days) of local calendar days starting at timestamp_utc's date; period in qualifier
LOCAL_SEASON = "local_season"  # agency season total; timestamp_utc is Jan 1 of the season year, a year label only; printed season dates (if any) in qualifier
LOCAL_STAT_MONTH = "local_stat_month"  # agency total over the WDFW statistical month (whole Mon-Sun stat weeks) named by timestamp_utc's year-month; exact boundaries not printed
LOCAL_MONTH = "local_month"      # agency total over the local calendar month starting at timestamp_utc's date


@dataclass(frozen=True)
class Request:
    """One HTTP GET the source wants made, plus context the parser needs."""
    url: str
    params: dict | None
    dataset: str
    station_id: str | None = None
    context: dict = field(default_factory=dict)
    allow_status: tuple[int, ...] = ()   # non-200 statuses that mean "not published", not failure


@dataclass(frozen=True)
class RawPayload:
    request: Request
    status: int
    content: bytes
    content_type: str | None
    retrieved_at_utc: str
    final_url: str
    sha256: str
    archive_path: str | None = None


@dataclass
class Observation:
    """One standardized value. Field meanings are in docs/DATA_DICTIONARY.md."""
    source_id: str
    dataset: str
    station_id: str
    timestamp_utc: str
    time_basis: str
    variable: str
    aggregation: str
    value: float | None
    unit: str
    original_value: str | None
    original_unit: str | None
    latitude: float | None = None
    longitude: float | None = None
    vertical_datum: str | None = None
    depth_m: float | None = None
    quality_flag: str | None = None
    qualifier: str | None = None
    raw_sha256: str | None = None


@dataclass
class Station:
    source_id: str
    station_id: str
    name: str | None
    latitude: float | None
    longitude: float | None
    horizontal_datum: str | None = "WGS84"
    extra: dict = field(default_factory=dict)


@dataclass
class ParseResult:
    observations: list[Observation] = field(default_factory=list)
    stations: list[Station] = field(default_factory=list)
    next_request: Request | None = None
    # e.g. "provider reported no data for this window". A linked document that was not used is a note
    # that starts with SKIPPED; the command line prints those on a line of their own.
    note: str | None = None


class Source(Protocol):
    source_id: str
    title: str
    max_chunk_days: int
    update_overlap_days: int

    def plan(self, start: date, end: date, fetch: "Fetcher") -> list[Request]: ...

    def parse(self, payload: RawPayload) -> ParseResult: ...


class SourceUnavailable(RuntimeError):
    """The provider could not be reached or returned an unusable response."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime) -> str:
    """Canonical timestamp text: ISO-8601, UTC, seconds precision, 'Z' suffix."""
    if dt.tzinfo is None:
        raise ValueError("naive datetime; attach a timezone before converting")
    return dt.astimezone(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_number(text: Any, missing: Iterable[str] = ()) -> float | None:
    """Float or None. Blank, provider missing sentinels and non-finite values become None."""
    if text is None:
        return None
    s = str(text).strip()
    if s in ("", "-", "MM", "null", "None", "NaN", "nan") or s in set(missing):
        return None
    value = float(s)
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return value


def require_fields(record: Mapping, fields: Iterable[str], source_id: str, dataset: str) -> None:
    """Raise if ``record`` lacks any of ``fields``.

    A field that is present but null or empty is a gap in the provider's data and is stored as
    null. A field that is absent means the provider changed its format. Read with ``.get`` it would
    turn every value into null, and since a re-run replaces rows, null would overwrite good numbers.
    """
    missing = [name for name in fields if name not in record]
    if missing:
        raise ValueError(f"{source_id} {dataset}: the provider's format changed, a record lacks "
                         f"{', '.join(map(repr, missing))} (it has {sorted(record)})")


def chunk_windows(start: date, end: date, max_days: int) -> list[tuple[date, date]]:
    """Split inclusive [start, end] into inclusive windows of at most max_days days."""
    if end < start:
        raise ValueError("end precedes start")
    if max_days < 1:
        raise ValueError("max_days must be positive")
    windows, cursor = [], start
    while cursor <= end:
        stop = min(end, cursor + timedelta(days=max_days - 1))
        windows.append((cursor, stop))
        cursor = stop + timedelta(days=1)
    return windows


SECRET_PARAMS = ("api_key", "apikey", "token", "key")


def redact_params(params: dict | None) -> dict | None:
    """Copy of request parameters with credentials replaced, for anything written to disk."""
    if not params:
        return params
    return {k: ("REDACTED" if k.lower() in SECRET_PARAMS else v) for k, v in params.items()}


def redact_url(url: str) -> str:
    """URL with credential query parameters replaced (e.g. a provider echoing api_key)."""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
    parts = urlsplit(url)
    if not parts.query:
        return url
    query = urlencode([(k, "REDACTED" if k.lower() in SECRET_PARAMS else v)
                       for k, v in parse_qsl(parts.query, keep_blank_values=True)])
    return urlunsplit(parts._replace(query=query))


def secret_values(url: str, params: dict | None) -> list[str]:
    """The credentials a request carries, in its address or its parameters."""
    from urllib.parse import parse_qsl, urlsplit
    pairs = [*parse_qsl(urlsplit(url).query), *(params or {}).items()]
    return [str(v) for k, v in pairs if k.lower() in SECRET_PARAMS and v]


def redact_text(text: str, secrets: Iterable[str] = ()) -> str:
    """Free text (an error message) with the value of any credential parameter replaced, and each
    of ``secrets`` wherever it stands: a provider can repeat a key in a form no pattern knows."""
    import re
    for secret in secrets:
        text = text.replace(secret, "REDACTED")
    names = "|".join(re.escape(name) for name in sorted(SECRET_PARAMS))
    return re.sub(rf"(?i)\b({names})=[^&\s'\")]+", r"\1=REDACTED", text)


class Fetcher:
    """HTTP GET with timeouts, bounded retries and raw archiving.

    ``session`` only needs a ``get(url, params=..., timeout=..., headers=...)``
    method returning an object with ``status_code``, ``content``, ``headers``
    and ``url``; tests pass an offline fake.
    """

    RETRY_STATUSES = (429, 500, 502, 503, 504)
    # ERDDAP answers 404 "Currently unknown datasetID" while it reloads a
    # dataset (seen on CoastWatch for ncdcOisst21Agg_LonPM180, 2026-12-20; the
    # same ID worked again shortly after). Treat that one body as transient.
    TRANSIENT_404_MARKERS = (b"Currently unknown datasetID",)

    def _is_transient(self, status: int, response: Any) -> bool:
        if status in self.RETRY_STATUSES:
            return True
        if status == 404:
            body = response.content or b""
            return any(marker in body for marker in self.TRANSIENT_404_MARKERS)
        return False

    def __init__(self, archive: "RawArchive | None", session: Any = None,
                 timeout: float = 60, retries: int = 5, backoff: float = 2.0,
                 sleep: Callable[[float], None] = time.sleep, min_interval: float = 0.0,
                 max_wait: float = 900.0, clock: Callable[[], float] = time.monotonic):
        self.archive = archive
        self.session = session if session is not None else requests.Session()
        self.timeout, self.retries, self.backoff, self.sleep = timeout, retries, backoff, sleep
        self.min_interval, self.max_wait, self.clock = min_interval, max_wait, clock
        self._last_request: float | None = None

    def _pace(self) -> None:
        """Keep at least ``min_interval`` seconds between requests (polite crawling)."""
        if self.min_interval and self._last_request is not None:
            wait = self.min_interval - (self.clock() - self._last_request)
            if wait > 0:
                self.sleep(wait)
        self._last_request = self.clock()

    def _retry_delay(self, attempt: int, response: Any = None) -> float:
        """Server's Retry-After (seconds) if given, else exponential backoff; 429 waits longer."""
        delay = self.backoff * (2 ** attempt)
        if response is not None:
            header = (response.headers or {}).get("Retry-After")
            try:
                if header is not None:
                    delay = max(delay, float(header))
            except ValueError:
                pass
            if int(response.status_code) in (429, 404):
                # Rate limits and ERDDAP dataset reloads both take minutes.
                delay = max(delay, 60.0 * (attempt + 1))
        return min(delay, self.max_wait)

    def get(self, request: Request) -> RawPayload:
        last_error: Exception | None = None
        secrets = secret_values(request.url, request.params)
        for attempt in range(self.retries + 1):
            response = None
            self._pace()
            try:
                response = self.session.get(request.url, params=request.params,
                                            timeout=self.timeout,
                                            headers={"User-Agent": USER_AGENT})
            except requests.RequestException as exc:
                last_error = exc
            else:
                status = int(response.status_code)
                if status == 200 or status in request.allow_status:
                    return self._payload(request, response, status)
                # Redacted before it is cut, so that no part of a key is left at the end.
                body = redact_text(repr(bytes(response.content)), secrets)[:300]
                last_error = SourceUnavailable(f"HTTP {status} from {redact_url(request.url)}: {body}")
                if not self._is_transient(status, response):
                    break
            if attempt < self.retries:
                self.sleep(self._retry_delay(attempt, response))
        # No chained cause: a traceback would print its text, with the key in the address.
        raise SourceUnavailable(redact_text(str(last_error), secrets)) from None

    def _payload(self, request: Request, response: Any, status: int) -> RawPayload:
        content = bytes(response.content)
        digest = hashlib.sha256(content).hexdigest()
        payload = RawPayload(
            request=request, status=status, content=content,
            content_type=(response.headers or {}).get("Content-Type"),
            retrieved_at_utc=iso_utc(utc_now()),
            final_url=redact_url(str(getattr(response, "url", request.url))), sha256=digest,
        )
        if self.archive is not None:
            path = self.archive.write(payload)
            payload = RawPayload(**{**payload.__dict__, "archive_path": str(path)})
        return payload


class RawArchive:
    """Write-once store of original response bodies.

    Layout: ``<root>/<source_id>/<dataset>/<YYYY-MM-DD retrieved>/<sha256>.<ext>``
    with ``<sha256>.meta.json`` (request URL, parameters, status, retrieval time) beside it. Identical bodies are stored once per day.
    """

    def __init__(self, root: str | Path, source_id: str):
        self.root = Path(root)
        self.source_id = source_id

    def write(self, payload: RawPayload) -> Path:
        req = payload.request
        folder = self.root / self.source_id / _safe(req.dataset) / payload.retrieved_at_utc[:10]
        folder.mkdir(parents=True, exist_ok=True)
        body = folder / f"{payload.sha256}{_extension(payload)}"
        if not body.exists():
            tmp = body.with_suffix(body.suffix + ".part")
            tmp.write_bytes(payload.content)
            tmp.replace(body)
        meta = {
            "schema_version": SCHEMA_VERSION, "source_id": self.source_id,
            "dataset": req.dataset, "station_id": req.station_id,
            "request_url": redact_url(req.url), "request_params": redact_params(req.params),
            "final_url": payload.final_url, "http_status": payload.status,
            "content_type": payload.content_type, "bytes": len(payload.content),
            "sha256": payload.sha256, "retrieved_at_utc": payload.retrieved_at_utc,
        }
        sidecar = folder / f"{payload.sha256}.meta.json"
        if not sidecar.exists():
            sidecar.write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return body


def _safe(text: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in text)


def _extension(payload: RawPayload) -> str:
    ctype = (payload.content_type or "").lower()
    url = payload.request.url.lower()
    if url.endswith(".gz") or "gzip" in ctype:
        return ".gz"
    if "pdf" in ctype or url.endswith(".pdf"):
        return ".pdf"
    if "json" in ctype:
        return ".json"
    if "csv" in ctype:
        return ".csv"
    if "html" in ctype:
        return ".html"
    if "xml" in ctype:
        return ".xml"
    return ".txt"


OBSERVATION_COLUMNS = [f for f in Observation.__dataclass_fields__]
_observation_values = attrgetter(*OBSERVATION_COLUMNS)   # one row's values, in column order
KEY_COLUMNS = ("source_id", "dataset", "station_id", "variable", "aggregation", "timestamp_utc")

_DDL = f"""
CREATE TABLE IF NOT EXISTS observations (
    source_id TEXT NOT NULL, dataset TEXT NOT NULL, station_id TEXT NOT NULL,
    timestamp_utc TEXT NOT NULL, time_basis TEXT NOT NULL,
    variable TEXT NOT NULL, aggregation TEXT NOT NULL,
    value REAL, unit TEXT NOT NULL, original_value TEXT, original_unit TEXT,
    latitude REAL, longitude REAL, vertical_datum TEXT, depth_m REAL,
    quality_flag TEXT, qualifier TEXT, raw_sha256 TEXT,
    ingested_at_utc TEXT NOT NULL, run_id TEXT NOT NULL,
    PRIMARY KEY ({", ".join(KEY_COLUMNS)})
);
CREATE INDEX IF NOT EXISTS obs_var_time ON observations (variable, timestamp_utc);
CREATE TABLE IF NOT EXISTS stations (
    source_id TEXT NOT NULL, station_id TEXT NOT NULL, name TEXT,
    latitude REAL, longitude REAL, horizontal_datum TEXT, extra_json TEXT,
    updated_at_utc TEXT NOT NULL, PRIMARY KEY (source_id, station_id)
);
CREATE TABLE IF NOT EXISTS raw_files (
    sha256 TEXT NOT NULL, source_id TEXT NOT NULL, dataset TEXT NOT NULL,
    station_id TEXT, request_url TEXT NOT NULL, request_params_json TEXT,
    http_status INTEGER NOT NULL, retrieved_at_utc TEXT NOT NULL,
    archive_path TEXT, bytes INTEGER NOT NULL, run_id TEXT NOT NULL,
    observations INTEGER NOT NULL, note TEXT
);
CREATE TABLE IF NOT EXISTS schema_info (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ingest_runs (
    run_id TEXT PRIMARY KEY, source_id TEXT NOT NULL, mode TEXT NOT NULL,
    window_start TEXT NOT NULL, window_end TEXT NOT NULL,
    started_at_utc TEXT NOT NULL, finished_at_utc TEXT,
    status TEXT NOT NULL, requests INTEGER DEFAULT 0, observations INTEGER DEFAULT 0,
    error TEXT, schema_version TEXT NOT NULL
);
"""


def add_missing_columns(db: sqlite3.Connection, table: str, columns: dict[str, str]) -> list[str]:
    """``ALTER TABLE ... ADD COLUMN`` for each column the table lacks; no-op if the table is absent.

    Used by migrations and by modules that create their own tables lazily, so an existing
    store gains new columns without losing rows. Returns the names added.
    """
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is None:
        return []
    have = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
    added = []
    for name, decl in columns.items():
        if name not in have:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
            added.append(name)
    return added


# Columns added to ``bathymetry_assets`` in schema 1.2 (datum read from each eHydro survey ZIP).
# The table itself is created lazily by ``bathymetry_catalog.ensure_table``.
BATHYMETRY_COLUMNS_1_2 = {"vertical_units": "TEXT", "datum_metadata_json": "TEXT"}


def _migrate_1_1_to_1_2(db: sqlite3.Connection) -> None:
    add_missing_columns(db, "bathymetry_assets", BATHYMETRY_COLUMNS_1_2)


# Columns added to ``bathymetry_assets`` in schema 1.3: the survey's "Vertical Datum:" passage as
# structured fields (see ``vertical_datum.parse_vertical_datum_note``).
BATHYMETRY_COLUMNS_1_3 = {"datum_name": "TEXT", "datum_parse_status": "TEXT", "datum_parsed_json": "TEXT"}


def _migrate_1_2_to_1_3(db: sqlite3.Connection) -> None:
    """Add the three columns and fill them for surveys whose metadata XML was already read.

    The fill re-reads only the text stored in ``datum_metadata_json``; nothing is fetched and no
    existing column is changed.
    """
    from .vertical_datum import datum_columns
    if not add_missing_columns(db, "bathymetry_assets", BATHYMETRY_COLUMNS_1_3):
        return                           # no table yet, or the columns were already there
    rows = db.execute("SELECT asset_id, datum_metadata_json FROM bathymetry_assets "
                      "WHERE datum_metadata_json IS NOT NULL AND datum_parse_status IS NULL").fetchall()
    for asset_id, record in rows:
        db.execute("UPDATE bathymetry_assets SET datum_name=?, datum_parse_status=?, datum_parsed_json=? "
                   "WHERE asset_id=?", (*datum_columns(record), asset_id))


# from_version -> (to_version, SQL script or callable(db)). Every open replaces a view whose
# text changed, so a change that only adds or edits a view needs an entry with empty SQL.
MIGRATIONS: dict[str, tuple[str, str | Callable[[sqlite3.Connection], None]]] = {
    "1.0": ("1.1", ""),   # 1.1 adds schema_info and the nwfsc_dungeness_per_tow view
    "1.1": ("1.2", _migrate_1_1_to_1_2),   # 1.2 adds bathymetry_assets.vertical_units, .datum_metadata_json
    "1.2": ("1.3", _migrate_1_2_to_1_3),   # 1.3 adds .datum_name, .datum_parse_status, .datum_parsed_json
}


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


class Store:
    """SQLite store of standardized observations, stations and run lineage."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, timeout=300)  # tolerate a concurrent run committing
        legacy = self._has_table("observations") and not self._has_table("schema_info")
        self.db.executescript(_DDL)
        self._migrate(legacy)
        self._create_screen_view()
        self._create_trawl_per_tow_view()

    def ensure_view(self, name: str, sql: str) -> None:
        """Create the view, or replace it if its text changed. Writes nothing if it is up to date.

        ``sql`` is the CREATE VIEW statement; SQLite stores it as written, without the last
        semicolon. The old view goes and the new one comes in one transaction, so a program that
        reads the store meanwhile never finds the view missing.
        """
        sql = sql.strip().removesuffix(";")
        have = self.db.execute("SELECT sql FROM sqlite_master WHERE type='view' AND name=?", (name,)).fetchone()
        if have is None or have[0] != sql:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                self.db.execute(f"DROP VIEW IF EXISTS {name}")
                self.db.execute(sql)

    def _has_table(self, name: str) -> bool:
        return self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                               (name,)).fetchone() is not None

    @property
    def schema_version(self) -> str:
        row = self.db.execute("SELECT value FROM schema_info WHERE key='schema_version'").fetchone()
        return row[0]

    def _migrate(self, legacy: bool) -> None:
        """Bring the store to SCHEMA_VERSION, one MIGRATIONS step at a time.

        A store made before versioning existed (tables present, no ``schema_info``) is 1.0.
        A store written by newer code than this is refused, so old code never writes to it.
        """
        row = self.db.execute("SELECT value FROM schema_info WHERE key='schema_version'").fetchone()
        current = row[0] if row else ("1.0" if legacy else SCHEMA_VERSION)
        if _version_key(current) > _version_key(SCHEMA_VERSION):
            raise RuntimeError(f"store {self.path} is schema {current}, newer than this code "
                               f"({SCHEMA_VERSION}); update the code before writing to it")
        while current != SCHEMA_VERSION:
            if current not in MIGRATIONS:
                raise RuntimeError(f"no migration from schema {current} to {SCHEMA_VERSION}")
            target, sql = MIGRATIONS[current]
            if callable(sql):
                sql(self.db)
            elif sql:
                self.db.executescript(sql)
            current = target
        if row is None or row[0] != current:      # opening an up-to-date store writes nothing
            self.db.execute("INSERT OR REPLACE INTO schema_info VALUES ('schema_version', ?)", (current,))
            self.db.commit()

    def _create_trawl_per_tow_view(self) -> None:
        """Keep ``nwfsc_dungeness_per_tow`` up to date: one row per in-box survey tow, with zeros.

        The NWFSC catch table lists only tows that caught Dungeness crab. For CPUE work a tow
        with no catch row is a zero, but only if the catch data for that tow's year were
        actually fetched. So ``catch_status`` is ``caught`` (a catch row exists),
        ``zero_inferred`` (no row, but other catch rows exist for that year) or ``unknown``
        (no catch rows at all for that year), and the ``*_filled`` columns are 0 only for
        ``zero_inferred``. Nothing is written to ``observations``; this is a view.
        """
        self.ensure_view("nwfsc_dungeness_per_tow", """
CREATE VIEW nwfsc_dungeness_per_tow AS
WITH tows AS (
    SELECT station_id AS trawl_id, MIN(timestamp_utc) AS tow_date, MIN(latitude) AS latitude,
           MIN(longitude) AS longitude, MIN(depth_m) AS depth_m, MIN(quality_flag) AS performance
    FROM observations WHERE source_id = 'nwfsc_trawl' AND dataset = 'haul' GROUP BY station_id),
catch AS (
    SELECT station_id AS trawl_id,
           MAX(CASE WHEN variable = 'dungeness_crab_count' THEN value END) AS crab_count,
           MAX(CASE WHEN variable = 'dungeness_crab_weight' THEN value END) AS crab_weight_kg,
           MAX(CASE WHEN variable = 'dungeness_crab_cpue' THEN value END) AS crab_cpue_kg_per_ha
    FROM observations WHERE source_id = 'nwfsc_trawl' AND dataset = 'catch' GROUP BY station_id),
catch_years AS (
    SELECT DISTINCT substr(timestamp_utc, 1, 4) AS yr
    FROM observations WHERE source_id = 'nwfsc_trawl' AND dataset = 'catch')
SELECT t.trawl_id, t.tow_date, t.latitude, t.longitude, t.depth_m, t.performance,
       CASE WHEN c.trawl_id IS NOT NULL THEN 'caught'
            WHEN y.yr IS NOT NULL THEN 'zero_inferred' ELSE 'unknown' END AS catch_status,
       c.crab_count, c.crab_weight_kg, c.crab_cpue_kg_per_ha,
       CASE WHEN c.trawl_id IS NOT NULL THEN c.crab_count WHEN y.yr IS NOT NULL THEN 0 END AS crab_count_filled,
       CASE WHEN c.trawl_id IS NOT NULL THEN c.crab_weight_kg WHEN y.yr IS NOT NULL THEN 0 END AS crab_weight_kg_filled,
       CASE WHEN c.trawl_id IS NOT NULL THEN c.crab_cpue_kg_per_ha WHEN y.yr IS NOT NULL THEN 0 END AS crab_cpue_kg_per_ha_filled
FROM tows t
LEFT JOIN catch c ON c.trawl_id = t.trawl_id
LEFT JOIN catch_years y ON y.yr = substr(t.tow_date, 1, 4);
""")

    def _create_screen_view(self) -> None:
        """Keep ``observations_screened`` up to date: every observation plus ``screen_flag``.

        screen_flag = 'null_value' | 'out_of_plausible_range' | 'no_range_defined' | 'pass'.
        The view only adds a flag; stored values are never altered or removed.
        """
        from .units import PLAUSIBLE_RANGES, SITE_RANGES
        site = " ".join(
            f"WHEN source_id = '{src}' AND dataset = '{ds}' AND variable = '{v}' THEN CASE WHEN value BETWEEN "
            f"{lo!r} AND {hi!r} THEN 'pass' ELSE 'out_of_plausible_range' END"
            for (src, ds, v), (lo, hi) in sorted(SITE_RANGES.items()))
        cases = site + " " + " ".join(
            f"WHEN variable = '{v}' THEN CASE WHEN value BETWEEN {lo!r} AND {hi!r} "
            f"THEN 'pass' ELSE 'out_of_plausible_range' END"
            for v, (lo, hi) in sorted(PLAUSIBLE_RANGES.items()))
        self.ensure_view(
            "observations_screened",
            "CREATE VIEW observations_screened AS SELECT *, CASE WHEN value IS NULL THEN 'null_value' "
            f"{cases} ELSE 'no_range_defined' END AS screen_flag FROM observations;")

    def close(self) -> None:
        self.db.close()

    def start_run(self, source_id: str, mode: str, start: date, end: date) -> str:
        run_id = uuid.uuid4().hex
        self.db.execute(
            "INSERT INTO ingest_runs (run_id, source_id, mode, window_start, window_end,"
            " started_at_utc, status, schema_version) VALUES (?,?,?,?,?,?,?,?)",
            (run_id, source_id, mode, start.isoformat(), end.isoformat(),
             iso_utc(utc_now()), "running", SCHEMA_VERSION))
        self.db.commit()
        return run_id

    def finish_run(self, run_id: str, status: str, requests_made: int,
                   observations: int, error: str | None = None) -> None:
        self.db.execute(
            "UPDATE ingest_runs SET finished_at_utc=?, status=?, requests=?, observations=?, error=?"
            " WHERE run_id=?",
            (iso_utc(utc_now()), status, requests_made, observations,
             redact_text(error) if error else error, run_id))
        self.db.commit()

    def record_raw(self, payload: RawPayload, source_id: str, run_id: str, n_obs: int,
                   note: str | None) -> None:
        r = payload.request
        self.db.execute(
            "INSERT INTO raw_files VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (payload.sha256, source_id, r.dataset, r.station_id, redact_url(r.url),
             json.dumps(redact_params(r.params), sort_keys=True) if r.params else None, payload.status,
             payload.retrieved_at_utc, payload.archive_path, len(payload.content), run_id,
             n_obs, note))

    def upsert_observations(self, rows: list[Observation], run_id: str) -> int:
        if not rows:
            return 0
        now = iso_utc(utc_now())
        cols = OBSERVATION_COLUMNS + ["ingested_at_utc", "run_id"]
        sql = (f"INSERT OR REPLACE INTO observations ({', '.join(cols)}) "
               f"VALUES ({', '.join('?' * len(cols))})")
        self.db.executemany(sql, [_observation_values(r) + (now, run_id) for r in rows])
        return len(rows)

    def upsert_stations(self, stations: list[Station]) -> None:
        now = iso_utc(utc_now())
        self.db.executemany(
            "INSERT OR REPLACE INTO stations VALUES (?,?,?,?,?,?,?,?)",
            [(s.source_id, s.station_id, s.name, s.latitude, s.longitude, s.horizontal_datum,
              json.dumps(s.extra, sort_keys=True), now) for s in stations])

    def latest_timestamp(self, source_id: str, dataset: str | None = None) -> str | None:
        sql, args = "SELECT MAX(timestamp_utc) FROM observations WHERE source_id=?", [source_id]
        if dataset is not None:
            sql, args = sql + " AND dataset=?", args + [dataset]
        row = self.db.execute(sql, args).fetchone()
        return row[0] if row else None

    def last_reread(self, source_id: str, days: int) -> date | None:
        """Day (UTC) of the newest succeeded run that read the last ``days`` days, or None.

        The window may end the day before the run, as backfills usually do. A backfill of an
        older period does not count, however far back it reaches.
        """
        row = self.db.execute(
            "SELECT MAX(date(started_at_utc)) FROM ingest_runs WHERE source_id=? AND status='succeeded'"
            " AND window_start <= date(started_at_utc, ?) AND window_end >= date(started_at_utc, '-1 day')",
            (source_id, f"-{int(days)} days")).fetchone()
        return date.fromisoformat(row[0]) if row[0] else None

    def commit(self) -> None:
        self.db.commit()


@dataclass
class RunReport:
    source_id: str
    mode: str
    start: str
    end: str
    status: str
    requests: int = 0
    observations: int = 0
    notes: list[str] = field(default_factory=list)
    error: str | None = None


def run_source(source: Source, start: date, end: date, store: Store, fetcher: Fetcher,
               mode: str = "backfill", max_pages: int = 200) -> RunReport:
    """Fetch, archive, parse and store one source over inclusive [start, end].

    Each chunk commits on success, so an interrupted backfill can be resumed by
    re-running the same command: completed windows are simply replaced.
    """
    run_id = store.start_run(source.source_id, mode, start, end)
    report = RunReport(source.source_id, mode, start.isoformat(), end.isoformat(), "running")
    try:
        for w_start, w_end in chunk_windows(start, end, source.max_chunk_days):
            planned = source.plan(w_start, w_end, fetcher)
            if not planned:
                report.notes.append(f"{w_start}..{w_end}: nothing to request, none of the files or datasets "
                                    "this source knows falls in this window")
            stored = 0
            for request in planned:
                pages = 0
                current: Request | None = request
                while current is not None:
                    pages += 1
                    if pages > max_pages:
                        raise SourceUnavailable(f"pagination exceeded {max_pages} pages: {redact_url(request.url)}")
                    payload = fetcher.get(current)
                    report.requests += 1
                    result = source.parse(payload)
                    n = store.upsert_observations(result.observations, run_id)
                    store.upsert_stations(result.stations)
                    store.record_raw(payload, source.source_id, run_id, n, result.note)
                    stored += n
                    if result.note:
                        report.notes.append(f"{current.dataset} {current.station_id or ''} "
                                            f"{w_start}..{w_end}: {result.note}".strip())
                    current = result.next_request
            store.commit()
            report.observations += stored    # counted once kept: a failure undoes its whole chunk
        if not report.observations:      # off season, or a source that stopped delivering: say it either way
            report.notes.append(f"0 observations stored; data requests made: {report.requests}")
        report.status = "succeeded"
    except Exception as exc:  # recorded, then re-raised for the CLI exit code
        store.db.rollback()
        report.status, report.error = "failed", f"{type(exc).__name__}: {exc}"
        store.finish_run(run_id, report.status, report.requests, report.observations, report.error)
        raise
    store.finish_run(run_id, report.status, report.requests, report.observations)
    return report


def update_window(store: Store, source: Source, today: date | None = None) -> tuple[date, date]:
    """Window for an incremental run: from the newest stored day minus the overlap, to today (UTC)."""
    today = today or utc_now().date()
    # A source that also stores a faster preliminary dataset names the authoritative
    # one in ``update_dataset``, so the preliminary tail cannot hide days the final
    # product has not delivered yet.
    latest = store.latest_timestamp(source.source_id, getattr(source, "update_dataset", None))
    if latest is None:
        raise LookupError(f"{source.source_id} has no stored data; run a backfill with --start first")
    # Predictions can be stored for days still to come; resume from today at the
    # latest, so observed products of the same source never skip a day.
    newest = min(date.fromisoformat(latest[:10]), today)
    return newest - timedelta(days=source.update_overlap_days), today


def reread_window(store: Store, source: Source, today: date | None = None) -> tuple[date, date] | None:
    """The last ``reread_days`` days, if it is time to read them again; otherwise None.

    ``update_window`` starts from the newest stored day of the whole source, so a station that was
    silent for longer than the overlap and then delivers what it missed would keep its gap. A source
    with ``reread_days`` therefore reads that many days again once a week. The run list decides when:
    only a succeeded run that reached back that far counts, so the usual short run does not, and a
    re-read that failed is due again the next day.

    Run it after the usual window, as a run of its own. In place of the usual window, one old day that
    fails every time would keep all new data out until that day is more than ``reread_days`` old.
    """
    days = getattr(source, "reread_days", 0)
    if not days:
        return None
    today = today or utc_now().date()
    last = store.last_reread(source.source_id, days)
    if last is not None and today - last < timedelta(days=REREAD_EVERY_DAYS):
        return None
    return today - timedelta(days=days), today
