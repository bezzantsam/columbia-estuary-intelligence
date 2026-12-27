"""Apply the SQL migrations in ``db/migrations`` to a PostgreSQL database.

    python -m estuary_intelligence.pg.migrate                 # apply pending migrations
    python -m estuary_intelligence.pg.migrate --status        # list applied / pending, change nothing
    python -m estuary_intelligence.pg.migrate --seed          # also load db/seeds/synthetic_seed.sql

Rules:

* Files are plain SQL named ``NNNN_name.sql`` and are applied in filename order.
* Each file runs in its own transaction together with its bookkeeping row in
  ``cei.schema_migrations`` (filename + SHA-256 of the file bytes), so a failed
  file leaves nothing behind.
* Forward-only. An applied file whose bytes changed is refused: write a new
  migration instead. A recorded file that is missing from disk is refused too.
* Running it again applies nothing.

The connection string comes from ``--database-url`` or the ``CEI_DATABASE_URL``
environment variable. It is never printed; messages show host, port and
database name only.
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import re
import sys

from . import DATABASE_URL_ENV

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_MIGRATIONS_DIR = REPO_ROOT / "db" / "migrations"
DEFAULT_SEED = REPO_ROOT / "db" / "seeds" / "synthetic_seed.sql"
MIGRATION_NAME = re.compile(r"^\d{4}_[a-z0-9_]+\.sql$")
# Arbitrary constant; serializes concurrent runners for the length of one transaction.
ADVISORY_LOCK_KEY = 505_2026_1222

_BOOKKEEPING = """
CREATE SCHEMA IF NOT EXISTS cei;
CREATE TABLE IF NOT EXISTS cei.schema_migrations (
    filename    text PRIMARY KEY,
    sha256      text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    applied_at  timestamptz NOT NULL DEFAULT now()
);
"""


class MigrationError(RuntimeError):
    """A sanitized, user-facing failure; never contains the connection string."""


def discover(migrations_dir: Path) -> list[tuple[str, str, str]]:
    """Return ``(filename, sha256, sql)`` for every migration file, in filename order."""
    if not migrations_dir.is_dir():
        raise MigrationError(f"migrations directory not found: {migrations_dir}")
    found = []
    for path in sorted(migrations_dir.glob("*.sql")):
        if not MIGRATION_NAME.match(path.name):
            raise MigrationError(f"unexpected migration file name {path.name!r}; expected NNNN_name.sql")
        data = path.read_bytes()
        found.append((path.name, hashlib.sha256(data).hexdigest(), data.decode("utf-8")))
    numbers = [name[:4] for name, _, _ in found]
    if len(set(numbers)) != len(numbers):
        raise MigrationError("two migration files share a number; numbers must be unique")
    return found


def describe(conn) -> str:
    """Where we are connected, without credentials."""
    info = conn.info
    return f"{info.host}:{info.port}/{info.dbname}"


def connect(database_url: str):
    import psycopg

    try:
        return psycopg.connect(database_url, autocommit=False, application_name="cei-migrate")
    except psycopg.Error as exc:
        # Report the error class only: driver messages can echo parts of the connection string.
        raise MigrationError(f"could not connect to the database ({type(exc).__name__}). "
                             f"Check {DATABASE_URL_ENV} and that the server is running "
                             "(scripts/pg_local.sh status).") from None


def applied(conn, *, read_only: bool = False) -> dict[str, str]:
    """What ``cei.schema_migrations`` records. The table is made first, except with ``read_only``."""
    with conn.cursor() as cur:
        if not read_only:
            cur.execute(_BOOKKEEPING)
        elif cur.execute("SELECT to_regclass('cei.schema_migrations')").fetchone()[0] is None:
            return {}
        cur.execute("SELECT filename, sha256 FROM cei.schema_migrations ORDER BY filename")
        rows = dict(cur.fetchall())
    conn.commit()
    return rows


def check(found: list[tuple[str, str, str]], done: dict[str, str]) -> list[tuple[str, str, str]]:
    """Validate history and return the pending migrations."""
    on_disk = {name: digest for name, digest, _ in found}
    for name, digest in done.items():
        if name not in on_disk:
            raise MigrationError(f"{name} is recorded as applied but the file is missing; refusing to continue")
        if on_disk[name] != digest:
            raise MigrationError(
                f"{name} changed after it was applied (recorded sha256 {digest[:12]}..., file is "
                f"{on_disk[name][:12]}...). Migrations are forward-only: restore the file and add a new one.")
    pending = [item for item in found if item[0] not in done]
    if done and pending and pending[0][0] < max(done):
        raise MigrationError(f"{pending[0][0]} sorts before the already-applied {max(done)}; "
                             "new migrations must use a higher number")
    return pending


def apply_one(conn, name: str, digest: str, sql: str) -> None:
    import psycopg

    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(%s)", (ADVISORY_LOCK_KEY,))
            cur.execute("SELECT 1 FROM cei.schema_migrations WHERE filename = %s", (name,))
            if cur.fetchone():           # another runner applied it while we waited for the lock
                conn.rollback()
                return
            cur.execute(sql)             # no parameters: sent as-is, may hold many statements
            cur.execute("INSERT INTO cei.schema_migrations (filename, sha256) VALUES (%s, %s)", (name, digest))
        conn.commit()
    except psycopg.Error as exc:
        conn.rollback()
        detail = (exc.diag.message_primary if exc.diag and exc.diag.message_primary else type(exc).__name__)
        raise MigrationError(f"{name} failed and was rolled back: {detail}") from None


def run_sql_file(conn, path: Path) -> None:
    """Run one SQL file (for example the synthetic seed) in a single transaction."""
    import psycopg

    if not path.is_file():
        raise MigrationError(f"SQL file not found: {path}")
    try:
        with conn.cursor() as cur:
            cur.execute(path.read_text(encoding="utf-8"))
        conn.commit()
    except psycopg.Error as exc:
        conn.rollback()
        detail = (exc.diag.message_primary if exc.diag and exc.diag.message_primary else type(exc).__name__)
        raise MigrationError(f"{path.name} failed and was rolled back: {detail}") from None


def migrate(database_url: str, migrations_dir: Path = DEFAULT_MIGRATIONS_DIR, *,
            status_only: bool = False, out=print) -> list[str]:
    """Apply pending migrations. Returns the filenames applied (empty when up to date)."""
    found = discover(migrations_dir)
    conn = connect(database_url)
    try:
        out(f"database: {describe(conn)}")
        conn.read_only = status_only                 # with True the server itself refuses a write
        pending = check(found, applied(conn, read_only=status_only))
        done_count = len(found) - len(pending)
        if status_only:
            pending_names = {item[0] for item in pending}
            for name, digest, _ in found:
                state = "pending" if name in pending_names else "applied"
                out(f"  {state:8} {name}  sha256 {digest}")
            out(f"{done_count} applied, {len(pending)} pending")
            return []
        names = []
        for name, digest, sql in pending:
            apply_one(conn, name, digest, sql)
            out(f"  applied {name}  sha256 {digest}")
            names.append(name)
        out(f"{len(names)} migration(s) applied, {done_count} already applied; schema is up to date"
            if names else f"nothing to do: all {done_count} migration(s) already applied")
        return names
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--database-url", help=f"PostgreSQL connection string (default: ${DATABASE_URL_ENV})")
    parser.add_argument("--migrations-dir", type=Path, default=DEFAULT_MIGRATIONS_DIR)
    parser.add_argument("--status", action="store_true", help="list applied and pending migrations; change nothing")
    parser.add_argument("--seed", nargs="?", const=str(DEFAULT_SEED), metavar="SQL_FILE",
                        help="after migrating, run a seed file in one transaction "
                             "(default: db/seeds/synthetic_seed.sql, SYNTHETIC rows only)")
    args = parser.parse_args(argv)
    database_url = args.database_url or os.environ.get(DATABASE_URL_ENV, "")
    if not database_url:
        print(f"No database URL: set {DATABASE_URL_ENV} or pass --database-url "
              "(local: export CEI_DATABASE_URL=\"$(scripts/pg_local.sh url)\").", file=sys.stderr)
        return 2
    try:
        migrate(database_url, args.migrations_dir, status_only=args.status)
        if args.seed and not args.status:
            conn = connect(database_url)
            try:
                run_sql_file(conn, Path(args.seed))
            finally:
                conn.close()
            print(f"seed loaded: {Path(args.seed).name}")
    except MigrationError as exc:
        sys.stdout.flush()              # in a log the reason comes last, and in one line: scripts/cei shows the last line
        print("MIGRATION FAILED:", " ".join(str(exc).split()), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
