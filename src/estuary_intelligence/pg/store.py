"""PostgreSQL store: a drop-in for :class:`estuary_intelligence.ingest.core.Store`.

``run_source(source, start, end, PgStore(...), fetcher)`` and ``update_window`` work with
the existing parsers unchanged. The contract is ``docs/iee505/DATA_MODEL.md`` (sections 3
and 5):

* the session runs in ``TIME ZONE 'UTC'``;
* the ``cei.source`` row is created if it is missing;
* a placeholder ``cei.station`` row is inserted before observations that reference it;
* observations are written with ``ON CONFLICT ... DO UPDATE`` on the six-column key, so the
  latest write wins and a key never has two rows; duplicates inside one batch are reduced
  to the last one first;
* a copy from another store (``copy_observations``, ``copy_stations``) keeps the time each row
  was first ingested, and a stored row that is as new or newer stays as it is;
* stations are upserted, never deleted;
* ``finish_run`` sets status and finish time in one statement;
* ``data_origin`` (``real`` or ``synthetic``) is fixed when the store is made and stamped
  on runs, stations and observations.

The connection string comes from an explicit argument or the ``CEI_DATABASE_URL``
environment variable. It is never printed, logged or put in an error message.

``psycopg`` is imported only when a connection is opened, so importing this module (and
the rest of the package) works without the ``pg`` extra installed.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import os
import re
from typing import Any, Iterable
import uuid

from . import DATABASE_URL_ENV
from ..ingest.core import (KEY_COLUMNS, OBSERVATION_COLUMNS, SCHEMA_VERSION, Observation,
                           RawPayload, Station, redact_params, redact_url)

DATA_ORIGINS = ("real", "synthetic")
MAX_ERROR_CHARS = 4000


class PgStoreError(RuntimeError):
    """A sanitized, user-facing failure; never contains the connection string."""


# --- secrets ---------------------------------------------------------------

_URL_IN_TEXT = re.compile(r"[a-z][a-z0-9+.\-]*://[^\s'\"<>]+", re.IGNORECASE)
_USERINFO = re.compile(r"^([a-z][a-z0-9+.\-]*://)([^/@\s]*)@", re.IGNORECASE)
# Any name=value pair whose name looks like a credential, wherever it appears in the text.
_SECRET_PAIR = re.compile(
    r"(?i)\b([a-z0-9_\-]*(?:api[_\-]?key|apikey|token|secret|password|passwd|signature|key))"
    r"(=)(?!REDACTED\b)([^&\s'\",;)]+)")
_SECRET_NAME = re.compile(r"(?i)(key|token|secret|password|passwd|signature)$")


def _redact_one_url(match: re.Match) -> str:
    url = match.group(0)
    tail = ""
    while url and url[-1] in ".,;:)]}":
        url, tail = url[:-1], url[-1] + tail
    url = _USERINFO.sub(lambda m: f"{m.group(1)}REDACTED@", url)   # user:password@host
    try:
        url = redact_url(url)             # api_key, apikey, token, key query parameters
    except ValueError:
        pass
    return url + tail


def redact_request_params(params: dict | None) -> dict | None:
    """Parameters of a request with the value of every one whose name ends like a credential replaced."""
    if not params:
        return params
    return {k: ("REDACTED" if _SECRET_NAME.search(str(k)) else v) for k, v in redact_params(params).items()}


def redact_text(text: Any) -> str | None:
    """Error text with credentials removed, for anything stored or printed.

    Every URL in the text has its user-info and credential query parameters replaced
    (``ingest.core.redact_url``), and any remaining ``api_key=...``-style pair is replaced
    too. ``Fetcher.get`` builds its message from the request URL, and a ``requests``
    exception message can carry the full URL with its query string.
    """
    if text is None:
        return None
    out = _URL_IN_TEXT.sub(_redact_one_url, str(text))
    out = _SECRET_PAIR.sub(lambda m: f"{m.group(1)}{m.group(2)}REDACTED", out)
    if len(out) > MAX_ERROR_CHARS:
        out = out[:MAX_ERROR_CHARS] + " ...[truncated]"
    return out


# --- connection ------------------------------------------------------------

def resolve_database_url(database_url: str | None = None, environ: dict | None = None) -> str:
    """The explicit URL, else ``$CEI_DATABASE_URL``; a missing one is an error naming the variable."""
    env = os.environ if environ is None else environ
    url = (database_url or env.get(DATABASE_URL_ENV) or "").strip()
    if not url:
        raise PgStoreError(
            f"No database URL: set the {DATABASE_URL_ENV} environment variable or pass one "
            f"explicitly (local: export {DATABASE_URL_ENV}=\"$(scripts/pg_local.sh url)\").")
    return url


def connect(database_url: str | None = None, *, application_name: str = "cei-ingest",
            environ: dict | None = None):
    """Open a psycopg connection in ``TIME ZONE 'UTC'`` (not autocommit).

    Any driver error is replaced by a :class:`PgStoreError` that names ``CEI_DATABASE_URL``
    and the error class only: driver messages can echo parts of the connection string.
    """
    url = resolve_database_url(database_url, environ)
    try:
        import psycopg
    except ImportError:
        raise PgStoreError("psycopg is not installed; install the optional extra: "
                           "pip install 'columbia-estuary-intelligence[pg]'") from None
    try:
        conn = psycopg.connect(url, autocommit=True, application_name=application_name)
        # Session-level, outside any transaction, so a later ROLLBACK cannot undo it.
        conn.execute("SET TIME ZONE 'UTC'")
        conn.autocommit = False
    except (psycopg.Error, ValueError, UnicodeError) as exc:
        raise PgStoreError(
            f"could not connect to the database ({type(exc).__name__}). Check {DATABASE_URL_ENV} "
            "and that the server is running (scripts/pg_local.sh status).") from None
    return conn


def describe(conn) -> str:
    """Where a connection points, without credentials: ``host:port/dbname``."""
    info = conn.info
    return f"{info.host}:{info.port}/{info.dbname}"


# --- value helpers ---------------------------------------------------------

def aware_utc(value: Any, what: str = "timestamp") -> datetime:
    """A timezone-aware UTC ``datetime`` from ISO-8601 text or a datetime; naive is refused."""
    if isinstance(value, datetime):
        stamp = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text[-1] in "Zz":
            text = text[:-1] + "+00:00"
        try:
            stamp = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError(f"{what} {value!r} is not an ISO-8601 timestamp") from None
    else:
        raise ValueError(f"{what} is missing")
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError(f"{what} {value!r} has no time zone; refusing to guess one")
    return stamp.astimezone(timezone.utc)


def iso_z(stamp: datetime) -> str:
    """``YYYY-MM-DDTHH:MM:SSZ`` (fraction kept only when non-zero), as the SQLite store writes it."""
    stamp = stamp.astimezone(timezone.utc)
    text = stamp.strftime("%Y-%m-%dT%H:%M:%S")
    if stamp.microsecond:
        text += f".{stamp.microsecond:06d}".rstrip("0")
    return text + "Z"


_CONTENT = [c for c in OBSERVATION_COLUMNS if c not in KEY_COLUMNS]
_NON_KEY = _CONTENT + ["ingested_at_utc", "run_id", "data_origin"]
_OBS_COLUMNS = OBSERVATION_COLUMNS + ["ingested_at_utc", "run_id", "data_origin"]
_UPSERT_OBSERVATION = (
    f"INSERT INTO cei.observation ({', '.join(_OBS_COLUMNS)}) "
    f"VALUES ({', '.join(['%s'] * len(OBSERVATION_COLUMNS))}, clock_timestamp(), %s, %s) "
    f"ON CONFLICT ({', '.join(KEY_COLUMNS)}) DO UPDATE SET "
    + ", ".join(f"{c} = EXCLUDED.{c}" for c in _NON_KEY))
# A copy brings rows that were ingested earlier, elsewhere. They are bulk-loaded into a temporary
# table and merged in one statement, which keeps the later ingest time of the two versions.
COPIED_COLUMNS = OBSERVATION_COLUMNS + ["ingested_at_utc"]
_BATCH = "pg_temp.observation_batch"
_CREATE_BATCH = (f"CREATE TEMP TABLE IF NOT EXISTS observation_batch AS "
                 f"SELECT {', '.join(COPIED_COLUMNS)} FROM cei.observation WITH NO DATA")
_LOAD_BATCH = f"COPY {_BATCH} ({', '.join(COPIED_COLUMNS)}) FROM STDIN"
_BATCH_STATIONS = (
    "INSERT INTO cei.station (source_id, station_id, metadata_status, data_origin) "
    "SELECT DISTINCT source_id, station_id, 'placeholder', "
    f"CASE WHEN starts_with(station_id, 'SYNTHETIC_') THEN 'synthetic' ELSE %s END FROM {_BATCH} "
    "ON CONFLICT (source_id, station_id) DO NOTHING")
# Before migration 0008 a copy stamped its rows with the time of the copy, so their stamp does not
# say which version is newer. Until 0006 such a run had mode backfill. A finished one is known by its
# 0 requests, because run_source counts a request before it stores the rows of the response; a killed
# one by having no raw-file row, because run_source stores that in the transaction of the rows.
_RUNS_BEFORE_0008 = (
    "SELECT r.run_id FROM cei.ingest_run r JOIN cei.schema_migrations m"
    " ON m.filename = '0008_crab_per_tow_and_copy_record.sql' AND r.started_at_utc < m.applied_at WHERE ")
_HAS_RAW_FILE = "EXISTS (SELECT 1 FROM cei.raw_file f WHERE f.run_id = r.run_id)"
_OLD_COPIES = (_RUNS_BEFORE_0008 + "r.mode = 'sqlite_copy' OR (r.mode = 'backfill' AND r.requests = 0"
               f" AND (r.finished_at_utc IS NOT NULL OR NOT {_HAS_RAW_FILE}))")
_UNCLEAR_RUNS = (_RUNS_BEFORE_0008 + f"r.mode = 'backfill' AND r.finished_at_utc IS NULL AND {_HAS_RAW_FILE}"
                 " AND r.source_id = %s AND EXISTS (SELECT 1 FROM cei.observation o WHERE o.run_id = r.run_id)"
                 " ORDER BY r.started_at_utc")
_MERGE_BATCH = (
    f"INSERT INTO cei.observation AS stored ({', '.join(_OBS_COLUMNS)}) "
    # One key twice in a batch (one instant written in two ways): the later ingest, then the last read.
    f"SELECT DISTINCT ON ({', '.join(KEY_COLUMNS)}) {', '.join(COPIED_COLUMNS)}, %s, %s FROM {_BATCH} "
    f"ORDER BY {', '.join(KEY_COLUMNS)}, ingested_at_utc DESC, ctid DESC "
    f"ON CONFLICT ({', '.join(KEY_COLUMNS)}) DO UPDATE SET "
    + ", ".join(f"{c} = EXCLUDED.{c}" for c in _NON_KEY)
    # SQLite ingest times are whole seconds, so one run can write a key twice with the same time.
    + " WHERE stored.ingested_at_utc < EXCLUDED.ingested_at_utc OR (stored.ingested_at_utc = EXCLUDED.ingested_at_utc"
    + f" AND ({', '.join('stored.' + c for c in _CONTENT)}) IS DISTINCT FROM "
    + f"({', '.join('EXCLUDED.' + c for c in _CONTENT)}))"
    + f" OR stored.run_id IN ({_OLD_COPIES})")
_PLACEHOLDER_STATION = (
    "INSERT INTO cei.station (source_id, station_id, metadata_status, data_origin) "
    "VALUES (%s, %s, 'placeholder', %s) ON CONFLICT (source_id, station_id) DO NOTHING")
_STATION = (
    "INSERT INTO cei.station AS stored (source_id, station_id, name, latitude, longitude, horizontal_datum,"
    " extra, metadata_status, data_origin, updated_at_utc) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, 'provider', %s, {updated}) "
    "ON CONFLICT (source_id, station_id) DO UPDATE SET name = EXCLUDED.name,"
    " latitude = EXCLUDED.latitude, longitude = EXCLUDED.longitude,"
    " horizontal_datum = EXCLUDED.horizontal_datum, extra = EXCLUDED.extra,"
    " metadata_status = 'provider', data_origin = EXCLUDED.data_origin,"
    " updated_at_utc = EXCLUDED.updated_at_utc")
_UPSERT_STATION = _STATION.format(updated="clock_timestamp()")
_COPY_STATION = (_STATION.format(updated="%s") + " WHERE stored.metadata_status = 'placeholder'"
                 " OR stored.updated_at_utc < EXCLUDED.updated_at_utc")


def require_review_time(conn) -> None:
    """Refuse a database whose scenes cannot hold a review yet, with the command that changes that."""
    if conn.execute("SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass('cei.scene')"
                    " AND attname = 'manual_reviewed_at_utc'").fetchone() is None:
        raise PgStoreError("this database lacks migration 0010, which load-scenes, review and validate need; "
                           "run `python -m estuary_intelligence.pg migrate` first")


class PgStore:
    """PostgreSQL store of standardized observations, stations and run lineage.

    ``PgStore(database_url=None, *, data_origin="real", conn=None)``. With ``conn`` the
    store uses (and does not close) that psycopg connection; it must not be autocommit.
    ``.db`` is the connection, so ``store.db.rollback()`` works as ``run_source`` expects.
    """

    def __init__(self, database_url: str | None = None, *, data_origin: str = "real", conn=None,
                 environ: dict | None = None):
        if data_origin not in DATA_ORIGINS:
            raise ValueError(f"data_origin must be one of {DATA_ORIGINS}, not {data_origin!r}")
        self.data_origin = data_origin
        self._owns_connection = conn is None
        if conn is None:
            conn = connect(database_url, environ=environ)
        else:
            if conn.autocommit:
                raise PgStoreError("PgStore needs a connection that is not in autocommit mode")
            conn.rollback()
            conn.autocommit = True
            conn.execute("SET TIME ZONE 'UTC'")
            conn.autocommit = False
        self.db = conn

    # -- lifecycle ----------------------------------------------------------
    def close(self) -> None:
        if self._owns_connection and not self.db.closed:
            self.db.close()

    def __enter__(self) -> "PgStore":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def commit(self) -> None:
        self.db.commit()

    @property
    def schema_version(self) -> str:
        return SCHEMA_VERSION

    # -- lineage ------------------------------------------------------------
    def ensure_source(self, source_id: str, title: str | None = None) -> None:
        """Insert the ``cei.source`` row if it is missing (existing rows are left alone)."""
        if title is None:
            try:
                from ..ingest.sources import REGISTRY
                title = getattr(REGISTRY.get(source_id), "title", None)
            except Exception:           # the registry is a convenience, never a requirement
                title = None
        origin = "synthetic" if source_id.startswith("SYNTHETIC_") else self.data_origin
        self.db.execute(
            "INSERT INTO cei.source (source_id, title, data_origin) VALUES (%s, %s, %s) "
            "ON CONFLICT (source_id) DO NOTHING", (source_id, title, origin))

    def start_run(self, source_id: str, mode: str, start: date, end: date) -> str:
        """Record a run as ``running`` and commit, so the row survives a later rollback."""
        run_id = uuid.uuid4().hex
        self.ensure_source(source_id)
        self.db.execute(
            "INSERT INTO cei.ingest_run (run_id, source_id, mode, window_start, window_end,"
            " started_at_utc, status, schema_version, data_origin) "
            "VALUES (%s, %s, %s, %s, %s, clock_timestamp(), 'running', %s, %s)",
            (run_id, source_id, mode, start, end, SCHEMA_VERSION, self.data_origin))
        self.db.commit()
        return run_id

    def finish_run(self, run_id: str, status: str, requests_made: int, observations: int,
                   error: str | None = None) -> None:
        """Set status and finish time together, store the redacted error, and commit."""
        self.db.execute(
            "UPDATE cei.ingest_run SET status = %s,"
            " finished_at_utc = GREATEST(clock_timestamp(), started_at_utc),"
            " requests = %s, observations = %s, error = %s WHERE run_id = %s",
            (status, requests_made, observations, redact_text(error), run_id))
        self.db.commit()

    def record_raw(self, payload: RawPayload, source_id: str, run_id: str, n_obs: int,
                   note: str | None) -> None:
        from psycopg.types.json import Jsonb

        r = payload.request
        params = redact_request_params(r.params) or None
        self.db.execute(
            "INSERT INTO cei.raw_file (sha256, source_id, dataset, station_id, request_url,"
            " request_params, http_status, retrieved_at_utc, archive_path, bytes, run_id,"
            " observations, note) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (payload.sha256, source_id, r.dataset, r.station_id, redact_text(redact_url(r.url)),
             Jsonb(params) if params is not None else None, payload.status,
             aware_utc(payload.retrieved_at_utc, "retrieved_at_utc"), payload.archive_path,
             len(payload.content), run_id, n_obs, redact_text(note)))

    # -- data ---------------------------------------------------------------
    def upsert_observations(self, rows: Iterable[Observation], run_id: str) -> int:
        """Write observations; the latest write wins on the six-column key.

        Returns the number of rows given (as the SQLite store does), which can exceed the
        number of rows stored when one batch repeats a key: only the last one is kept.
        A timestamp without a time zone is refused.
        """
        rows = list(rows)
        if not rows:
            return 0
        latest: dict[tuple, tuple] = {}
        stations: dict[tuple[str, str], None] = {}
        for row in rows:
            stamp = aware_utc(row.timestamp_utc, "observation timestamp_utc")
            values = [getattr(row, c) for c in OBSERVATION_COLUMNS]
            values[OBSERVATION_COLUMNS.index("timestamp_utc")] = stamp
            key = (row.source_id, row.dataset, row.station_id, row.variable, row.aggregation, stamp)
            latest.pop(key, None)        # keep the position of the last occurrence
            latest[key] = (*values, run_id, self.data_origin)
            stations[(row.source_id, row.station_id)] = None
        with self.db.cursor() as cur:
            cur.executemany(_PLACEHOLDER_STATION,
                            [(sid, stid, self._station_origin(stid)) for sid, stid in stations])
            cur.executemany(_UPSERT_OBSERVATION, list(latest.values()))
        return len(rows)

    def copy_observations(self, rows: list[tuple], run_id: str) -> int:
        """Bulk-write rows that already have an ingest time; returns how many were inserted or updated.

        Each row is a tuple in the order of ``COPIED_COLUMNS``, with aware datetimes. A key that is
        stored with a later ``ingested_at_utc``, or with the same one and the same content, is left
        alone, unless a copy from before migration 0008 wrote it. The caller has checked the rows: one that a constraint refuses fails the whole call.
        """
        if not rows:
            return 0
        with self.db.cursor() as cur:
            cur.execute(_CREATE_BATCH)
            cur.execute(f"TRUNCATE {_BATCH}")
            with cur.copy(_LOAD_BATCH) as copy:
                for row in rows:
                    copy.write_row(row)
            cur.execute(_BATCH_STATIONS, (self.data_origin,))
            return cur.execute(_MERGE_BATCH, (run_id, self.data_origin)).rowcount

    def _station_origin(self, station_id: str) -> str:
        return "synthetic" if station_id.startswith("SYNTHETIC_") else self.data_origin

    def ensure_stations(self, pairs: Iterable[tuple[str, str]], data_origin: str | None = None) -> None:
        """Placeholder rows for ``(source_id, station_id)`` pairs that have no station yet.

        A placeholder that was first created by a synthetic load is relabeled ``real`` when
        a real load needs the same station; provider rows are never touched.
        """
        origin = data_origin or self.data_origin
        with self.db.cursor() as cur:
            cur.executemany(
                "INSERT INTO cei.station AS s (source_id, station_id, metadata_status, data_origin) "
                "VALUES (%s, %s, 'placeholder', %s) ON CONFLICT (source_id, station_id) DO UPDATE "
                "SET data_origin = 'real', updated_at_utc = clock_timestamp() "
                "WHERE s.metadata_status = 'placeholder' AND s.data_origin = 'synthetic' "
                "AND EXCLUDED.data_origin = 'real'",
                [(sid, stid, "synthetic" if stid.startswith("SYNTHETIC_") else origin)
                 for sid, stid in dict.fromkeys(pairs)])

    def upsert_stations(self, stations: Iterable[Station]) -> None:
        """Insert or overwrite station metadata (``metadata_status = 'provider'``); never deletes."""
        from psycopg.types.json import Jsonb

        latest = {(s.source_id, s.station_id): s for s in stations}
        if not latest:
            return
        with self.db.cursor() as cur:
            cur.executemany(_UPSERT_STATION, [
                (s.source_id, s.station_id, s.name, s.latitude, s.longitude, s.horizontal_datum,
                 Jsonb(s.extra or {}), self._station_origin(s.station_id)) for s in latest.values()])

    def copy_stations(self, stations: Iterable[tuple[Station, datetime]]) -> int:
        """Write station metadata with the time it was last updated elsewhere; returns the number written.

        A placeholder is always filled in; metadata that is stored with the same or a later
        ``updated_at_utc`` is left alone.
        """
        from psycopg.types.json import Jsonb

        with self.db.cursor() as cur:
            cur.executemany(_COPY_STATION, [
                (s.source_id, s.station_id, s.name, s.latitude, s.longitude, s.horizontal_datum,
                 Jsonb(s.extra or {}), self._station_origin(s.station_id), updated) for s, updated in stations])
            return cur.rowcount

    def count_observations(self, source_id: str) -> int:
        return self.db.execute("SELECT count(*) FROM cei.observation WHERE source_id = %s", (source_id,)).fetchone()[0]

    # -- what earlier copies from a SQLite store covered (cei.sqlite_copy) ---
    def require_copy_record(self) -> None:
        """Refuse a database that has no ``cei.sqlite_copy`` yet, with the command that adds it."""
        if self.db.execute("SELECT to_regclass('cei.sqlite_copy')").fetchone()[0] is None:
            raise PgStoreError("this database lacks migration 0008, which copy-sqlite needs; "
                               "run `python -m estuary_intelligence.pg migrate` first")

    def unclear_runs(self, source_id: str) -> list[str]:
        """Runs whose rows may come from a copy before migration 0006 or from a provider fetch.

        Killed runs of mode backfill with a raw-file row: ``run_source`` stops like that at any point,
        the old copy only between its raw-file rows and its end. Their rows count as fetched.
        """
        return [r[0] for r in self.db.execute(_UNCLEAR_RUNS, (source_id,))]

    def copied_sqlite_runs(self, source_id: str, variables: list[str] | None, first_day: date | None,
                           last_day: date | None) -> set[str]:
        """SQLite run ids whose rows inside this selection are all stored here already.

        Only a copy of the same or a wider selection counts: no limit on this side needs no limit
        on that side, which is what a comparison with NULL gives.
        """
        rows = self.db.execute(
            "SELECT DISTINCT unnest(c.sqlite_run_ids) FROM cei.sqlite_copy c JOIN cei.ingest_run r USING (run_id) "
            "WHERE r.source_id = %s AND (c.variables IS NULL OR c.variables @> %s::text[]) "
            "AND (c.first_day IS NULL OR c.first_day <= %s::date) AND (c.last_day IS NULL OR c.last_day >= %s::date)",
            (source_id, variables or None, first_day, last_day)).fetchall()
        return {r[0] for r in rows}

    def record_copied_runs(self, run_id: str, variables: list[str] | None, first_day: date | None,
                           last_day: date | None, sqlite_run_ids: list[str]) -> None:
        """Note what the copy ``run_id`` covered. Not committed: ``finish_run`` commits both together."""
        if sqlite_run_ids:
            self.db.execute(
                "INSERT INTO cei.sqlite_copy (run_id, variables, first_day, last_day, sqlite_run_ids) "
                "VALUES (%s, %s, %s, %s, %s)", (run_id, variables or None, first_day, last_day, sqlite_run_ids))

    def latest_timestamp(self, source_id: str, dataset: str | None = None) -> str | None:
        """Newest stored ``timestamp_utc`` as ``YYYY-MM-DDTHH:MM:SSZ`` text, or None."""
        sql, args = "SELECT max(timestamp_utc) FROM cei.observation WHERE source_id = %s", [source_id]
        if dataset is not None:
            sql, args = sql + " AND dataset = %s", args + [dataset]
        row = self.db.execute(sql, args).fetchone()
        return iso_z(row[0]) if row and row[0] is not None else None

    def last_reread(self, source_id: str, days: int) -> date | None:
        """Day (UTC) of the newest succeeded fetch that read the last ``days`` days, or None.

        The rule of ``ingest.core.Store.last_reread``. A copy from a SQLite store, which makes no
        request, is not a fetch.
        """
        return self.db.execute(
            "SELECT max(day) FROM (SELECT *, (started_at_utc AT TIME ZONE 'UTC')::date AS day FROM cei.ingest_run) AS run"
            " WHERE source_id = %s AND status = 'succeeded' AND requests > 0"
            " AND window_start <= day - %s::int AND window_end >= day - 1", (source_id, days)).fetchone()[0]
