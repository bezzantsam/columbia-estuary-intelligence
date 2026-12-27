"""Pack and restore the ingestion store for a durable home (GitHub Release assets).

    python scripts/store_release.py pack --store data/processed/cei.sqlite --out dist
    python scripts/store_release.py restore --archive dist/cei-store.sqlite.zst \
        --manifest dist/store-manifest.json --store data/processed/cei.sqlite
    python scripts/store_release.py pack-raw --raw-dir data/raw --out dist --label 20261221T120000Z-1

``pack`` checks the store, copies it with the SQLite backup API (a consistent snapshot even
if something else has it open), compresses the copy and writes ``store-manifest.json``:
build time, git commit, schema version, sizes and SHA-256 of both the compressed and the
uncompressed file, and row counts per table and per source with first and last timestamps.

``restore`` verifies the archive against a manifest before anything is written, decompresses
beside the target, verifies the result (size, SHA-256, integrity check, row counts) and only
then moves it into place. It refuses to overwrite an existing store unless ``--force``.

``pack-raw`` archives the raw provider responses of one run (``data/raw``) as a separate,
size-bounded file. Only folders named after a registered ingestion source are included, so
nothing from ``captures/``, no downloaded bathymetry files and no imagery can get in. Files
from WDFW and ODFW are left out as well, because those agencies limit republication;
``--include-restricted`` adds them, for private storage only.

Standard library only. zstd is used through the ``zstd`` command when it is installed
(GitHub-hosted runners have it); otherwise gzip. See docs/DATA_STORE.md.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tarfile

MANIFEST_VERSION = 1
MANIFEST_NAME = "store-manifest.json"
ARCHIVE_STEM = "cei-store.sqlite"
EXTENSIONS = {"zstd": ".zst", "gzip": ".gz"}
ASSET_LIMIT_BYTES = 2 * 1024 ** 3            # GitHub: each release asset must be under 2 GiB
WARN_FRACTION = 0.75                          # manifest carries a warning past this share of the limit
DEFAULT_RAW_MAX_BYTES = 1024 ** 3             # uncompressed raw responses packed per run, at most
# Never packed, whatever folder they are in (imagery and bulk downloads).
BLOCKED_SUFFIXES = (".tif", ".tiff", ".jp2", ".zip", ".part", ".sqlite")
# Agencies whose files must not be made public here, and why. A source belongs to one if its id,
# title or web address names it, so a new source is covered without being listed here.
RESTRICTED_AGENCIES = (
    (("wdfw", "dfw.wa.gov"), "WDFW allows its documents to be passed on only for non-commercial use and "
                             "with a set notice (wdfw.wa.gov/privacy, section H)"),
    (("odfw", "dfw.state.or.us"), 'ODFW pages say "All rights reserved"'),
)
# Timestamp column per table, for first/last values in the manifest.
TIME_COLUMNS = {
    "observations": "timestamp_utc", "raw_files": "retrieved_at_utc",
    "ingest_runs": "started_at_utc", "stations": "updated_at_utc",
    "bathymetry_assets": "retrieved_at_utc",
}
CHUNK = 1024 * 1024
LOCK_WAIT = 300                               # seconds to wait for an ingest that is writing to the store


class StoreReleaseError(RuntimeError):
    """A check failed; nothing was overwritten."""


# ----------------------------------------------------------------------------- helpers

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def utc_stamp() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def git_commit(cwd: Path | None = None) -> str | None:
    """Commit of the code that built the store: GITHUB_SHA on a runner, else ``git rev-parse``."""
    if os.environ.get("GITHUB_SHA"):
        return os.environ["GITHUB_SHA"]
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True,
                             cwd=cwd or Path(__file__).resolve().parent, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 and out.stdout.strip() else None


def choose_compression(requested: str = "auto") -> str:
    if requested == "auto":
        return "zstd" if shutil.which("zstd") else "gzip"
    if requested == "zstd" and not shutil.which("zstd"):
        raise StoreReleaseError("zstd was requested but the zstd command is not installed")
    if requested not in EXTENSIONS:
        raise StoreReleaseError(f"unknown compression {requested!r}")
    return requested


def compress(src: Path, dst: Path, method: str) -> None:
    if method == "zstd":
        proc = subprocess.run(["zstd", "-q", "-f", "-T0", "-10", str(src), "-o", str(dst)],
                              capture_output=True, text=True)
        if proc.returncode != 0:
            raise StoreReleaseError(f"zstd failed: {proc.stderr.strip()}")
    else:
        # mtime=0 so the same input gives the same bytes
        with src.open("rb") as fin, dst.open("wb") as raw, \
                gzip.GzipFile(filename="", mode="wb", fileobj=raw, compresslevel=6, mtime=0) as fout:
            shutil.copyfileobj(fin, fout, CHUNK)


def decompress(src: Path, dst: Path, method: str) -> None:
    if method == "zstd":
        if not shutil.which("zstd"):
            raise StoreReleaseError("this archive is zstd-compressed; install the zstd command "
                                    "(brew install zstd / apt-get install zstd) and retry")
        proc = subprocess.run(["zstd", "-q", "-d", "-f", str(src), "-o", str(dst)],
                              capture_output=True, text=True)
        if proc.returncode != 0:
            raise StoreReleaseError(f"zstd failed: {proc.stderr.strip()}")
    elif method == "gzip":
        try:
            with gzip.open(src, "rb") as fin, dst.open("wb") as fout:
                shutil.copyfileobj(fin, fout, CHUNK)
        except (OSError, EOFError) as exc:
            raise StoreReleaseError(f"gzip failed: {exc}") from exc
    else:
        raise StoreReleaseError(f"unknown compression {method!r} in manifest")


def integrity_check(path: Path) -> None:
    """Raise unless SQLite reports the file as a sound database."""
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=LOCK_WAIT)
        try:
            rows = [r[0] for r in db.execute("PRAGMA integrity_check")]
        finally:
            db.close()
    except sqlite3.Error as exc:
        if "locked" in str(exc):
            raise StoreReleaseError(f"{path} was locked by another program for {LOCK_WAIT} seconds, probably "
                                    "an ingest that is still writing; try again when it is done") from exc
        raise StoreReleaseError(f"{path} is not a readable SQLite database: {exc}") from exc
    if rows != ["ok"]:
        raise StoreReleaseError(f"integrity check failed for {path}: {'; '.join(rows[:5])}")


def store_counts(path: Path) -> dict:
    """Schema version, rows per table and per source (with first/last timestamps)."""
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        names = [r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        schema_version = None
        if "schema_info" in names:
            row = db.execute("SELECT value FROM schema_info WHERE key='schema_version'").fetchone()
            schema_version = row[0] if row else None
        tables = {}
        for name in names:
            entry: dict = {"rows": db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]}
            col = TIME_COLUMNS.get(name)
            if col and col in {r[1] for r in db.execute(f'PRAGMA table_info("{name}")')}:
                lo, hi = db.execute(f'SELECT MIN({col}), MAX({col}) FROM "{name}"').fetchone()
                entry.update({"time_column": col, "first": lo, "last": hi})
            tables[name] = entry
        sources = {}
        if "observations" in names:
            for sid, n, st, var, lo, hi in db.execute(
                    "SELECT source_id, COUNT(*), COUNT(DISTINCT station_id), COUNT(DISTINCT variable), "
                    "MIN(timestamp_utc), MAX(timestamp_utc) FROM observations GROUP BY source_id "
                    "ORDER BY source_id"):
                sources[sid] = {"rows": n, "stations": st, "variables": var,
                                "first_utc": lo, "last_utc": hi}
    finally:
        db.close()
    return {"schema_version": schema_version, "tables": tables, "sources": sources}


def backup_copy(src: Path, dst: Path) -> None:
    """Consistent snapshot of ``src`` at ``dst`` through the SQLite backup API."""
    source = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=LOCK_WAIT)
    try:
        target = sqlite3.connect(dst)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()


def load_manifest(path: Path) -> dict:
    try:
        manifest = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StoreReleaseError(f"cannot read manifest {path}: {exc}") from exc
    try:
        manifest["archive"]["sha256"], manifest["archive"]["compression"], manifest["store"]["sha256"]
    except (KeyError, TypeError) as exc:
        raise StoreReleaseError(f"manifest {path} lacks archive/store checksums") from exc
    return manifest


def shrunk_sources(previous: dict, current: dict) -> list[str]:
    """Sources (and tables) whose row count is lower than in the previous manifest."""
    out = []
    for sid, old in (previous.get("sources") or {}).items():
        new = (current.get("sources") or {}).get(sid, {}).get("rows", 0)
        if new < old.get("rows", 0):
            out.append(f"source {sid}: {old['rows']} -> {new}")
    for name, old in (previous.get("tables") or {}).items():
        new = (current.get("tables") or {}).get(name, {}).get("rows", 0)
        if new < old.get("rows", 0):
            out.append(f"table {name}: {old['rows']} -> {new}")
    return out


# ----------------------------------------------------------------------------- pack

def pack(store: Path, out_dir: Path, compression: str = "auto",
         previous_manifest: Path | None = None, allow_shrink: bool = False,
         raw_info: Path | None = None, extra: dict | None = None) -> dict:
    """Snapshot, compress and describe the store. Returns the manifest (also written to disk)."""
    store, out_dir = Path(store), Path(out_dir)
    if not store.is_file():
        raise StoreReleaseError(f"no store at {store}")
    integrity_check(store)
    method = choose_compression(compression)
    out_dir.mkdir(parents=True, exist_ok=True)
    snapshot = out_dir / f"{ARCHIVE_STEM}.snapshot"
    archive = out_dir / (ARCHIVE_STEM + EXTENSIONS[method])
    try:
        backup_copy(store, snapshot)
        integrity_check(snapshot)
        counts = store_counts(snapshot)
        previous = None
        if previous_manifest is not None:
            previous = load_manifest(previous_manifest)
            lost = shrunk_sources(previous, counts)
            if lost and not allow_shrink:
                raise StoreReleaseError(
                    "row counts fell below the previous manifest; refusing to pack "
                    "(pass --allow-shrink if this is intended): " + "; ".join(lost))
        compress(snapshot, archive, method)
        manifest = {
            "manifest_version": MANIFEST_VERSION,
            "built_at_utc": utc_stamp(),
            "git_commit": git_commit(),
            "schema_version": counts["schema_version"],
            "store": {"name": ARCHIVE_STEM, "bytes": snapshot.stat().st_size,
                      "sha256": sha256_file(snapshot)},
            "archive": {"name": archive.name, "compression": method,
                        "bytes": archive.stat().st_size, "sha256": sha256_file(archive)},
            "observation_rows": counts["tables"].get("observations", {}).get("rows", 0),
            "sources": counts["sources"],
            "tables": counts["tables"],
            "contents": "Public agency observations as ingested by the pipelines in this "
                        "repository. Not a research result. No satellite imagery.",
        }
    finally:
        snapshot.unlink(missing_ok=True)
    if previous is not None:
        manifest["previous"] = {
            "built_at_utc": previous.get("built_at_utc"),
            "git_commit": previous.get("git_commit"),
            "archive_sha256": previous["archive"]["sha256"],
            "observation_rows": previous.get("observation_rows"),
        }
    if raw_info is not None:
        manifest["raw_archive"] = json.loads(Path(raw_info).read_text(encoding="utf-8"))
    if extra:
        manifest["run"] = extra
    warnings = []
    if manifest["archive"]["bytes"] >= ASSET_LIMIT_BYTES:
        archive.unlink(missing_ok=True)
        raise StoreReleaseError(
            f"compressed store is {manifest['archive']['bytes']} bytes, over the 2 GiB release "
            "asset limit; split the store before packing (see docs/DATA_STORE.md)")
    if manifest["archive"]["bytes"] >= WARN_FRACTION * ASSET_LIMIT_BYTES:
        warnings.append(f"compressed store is at {manifest['archive']['bytes'] / ASSET_LIMIT_BYTES:.0%} "
                        "of the 2 GiB release asset limit; split it soon (docs/DATA_STORE.md)")
    manifest["warnings"] = warnings
    (out_dir / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


# ----------------------------------------------------------------------------- restore

def pick_manifest(archive: Path, manifests: list[Path]) -> tuple[dict, Path, str]:
    """First manifest whose archive SHA-256 matches the file. Raises if none does."""
    if not manifests:
        raise StoreReleaseError("no manifest given")
    actual = sha256_file(archive)
    seen = []
    for path in manifests:
        manifest = load_manifest(path)
        if manifest["archive"]["sha256"] == actual:
            return manifest, path, actual
        seen.append(f"{Path(path).name} expects {manifest['archive']['sha256'][:16]}…")
    raise StoreReleaseError(
        f"checksum mismatch: {archive.name} has SHA-256 {actual}, which matches no manifest "
        f"({'; '.join(seen)}). Nothing was restored.")


def restore(archive: Path, manifests: list[Path] | Path, store: Path, force: bool = False) -> dict:
    """Verify ``archive`` against a manifest and put the store at ``store``. Returns the manifest used."""
    archive, store = Path(archive), Path(store)
    if isinstance(manifests, (str, Path)):
        manifests = [Path(manifests)]
    if not archive.is_file():
        raise StoreReleaseError(f"no archive at {archive}")
    if store.exists() and not force:
        raise StoreReleaseError(f"{store} already exists; refusing to overwrite it (pass --force)")
    manifest, used, _ = pick_manifest(archive, list(manifests))
    if archive.stat().st_size != manifest["archive"]["bytes"]:
        raise StoreReleaseError("archive size differs from the manifest")
    store.parent.mkdir(parents=True, exist_ok=True)
    tmp = store.with_name(store.name + ".restoring")
    try:
        decompress(archive, tmp, manifest["archive"]["compression"])
        if tmp.stat().st_size != manifest["store"]["bytes"]:
            raise StoreReleaseError("decompressed store size differs from the manifest")
        actual = sha256_file(tmp)
        if actual != manifest["store"]["sha256"]:
            raise StoreReleaseError(f"checksum mismatch after decompression: got {actual}, "
                                    f"manifest says {manifest['store']['sha256']}")
        integrity_check(tmp)
        counts = store_counts(tmp)
        expected = {k: v["rows"] for k, v in manifest.get("tables", {}).items()}
        got = {k: v["rows"] for k, v in counts["tables"].items()}
        if expected != got:
            raise StoreReleaseError(f"row counts differ from the manifest: manifest {expected}, file {got}")
        for stale in (store.with_name(store.name + "-journal"), store.with_name(store.name + "-wal"),
                      store.with_name(store.name + "-shm")):
            stale.unlink(missing_ok=True)
        tmp.replace(store)
    finally:
        tmp.unlink(missing_ok=True)
    manifest["_manifest_file"] = str(used)
    return manifest


# ----------------------------------------------------------------------------- raw archive

def raw_sources() -> dict[str, str]:
    """Top-level ``data/raw`` folders that hold source files: every registered source and its title."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    try:
        from estuary_intelligence.ingest.sources import REGISTRY
        from estuary_intelligence.ingest.bathymetry_catalog import SOURCE_ID
    finally:
        sys.path.pop(0)
    return {**{source_id: cls.title for source_id, cls in REGISTRY.items()}, SOURCE_ID: "Bathymetry catalog"}


def withheld_reason(*names: str) -> str | None:
    """Why files of the source with this id, title or address may not be published, or None if they may."""
    text = " ".join(names).lower()
    return next((why for marks, why in RESTRICTED_AGENCIES if any(m in text for m in marks)), None)


def select_raw(raw_dir: Path, include_restricted: bool = False) -> tuple[list[Path], dict, list[str], list[dict]]:
    """What ``pack_raw`` takes from ``raw_dir``: (files, how many per source, skipped, withheld)."""
    sources = raw_sources()
    files, skipped, withheld, packed = [], [], [], {}
    if raw_dir.is_dir():
        for top in sorted(p for p in raw_dir.iterdir() if p.is_dir()):
            if top.name not in sources:
                skipped.append(top.name)
                continue
            found = sorted(p for p in top.rglob("*") if p.is_file() and not p.is_symlink())
            reason = withheld_reason(top.name, sources[top.name])
            if reason and not include_restricted:
                withheld.append({"source": top.name, "files": len(found), "reason": reason})
                continue
            blocked = [p for p in found if p.name.lower().endswith(BLOCKED_SUFFIXES)]
            skipped += [str(p.relative_to(raw_dir)) for p in blocked]
            files += [p for p in found if p not in blocked]
            packed[top.name] = len(found) - len(blocked)
    return files, packed, skipped, withheld


def pack_raw(raw_dir: Path, out_dir: Path, label: str, compression: str = "auto",
             max_bytes: int = DEFAULT_RAW_MAX_BYTES, include_restricted: bool = False) -> dict:
    """Archive one run's raw responses as ``raw-<label>.tar.<ext>``.

    Returns a small description (also written as ``raw-info.json``). Files that may not be
    republished are left out and listed under ``withheld`` unless ``include_restricted`` is set,
    which is for private storage only. When there is nothing to pack, or the files exceed
    ``max_bytes``, no archive is written and ``status`` says why; the store is unaffected either
    way (it records each response's SHA-256 and source URL).
    """
    raw_dir, out_dir = Path(raw_dir), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    files, packed, skipped, withheld = select_raw(raw_dir, include_restricted)
    total = sum(p.stat().st_size for p in files)
    info: dict = {"label": label, "files": len(files), "uncompressed_bytes": total, "sources": packed,
                  "skipped": skipped[:50], "withheld": withheld, "max_bytes": max_bytes}
    if not files:
        info["status"] = "empty"
    elif total > max_bytes:
        info["status"] = "skipped_too_large"
    else:
        method = choose_compression(compression)
        tar_path = out_dir / f"raw-{label}.tar"
        archive = out_dir / f"raw-{label}.tar{EXTENSIONS[method]}"
        try:
            with tarfile.open(tar_path, "w") as tar:
                for path in files:
                    tar.add(path, arcname=str(Path("raw") / path.relative_to(raw_dir)), recursive=False)
                # A file may have changed since it was listed; what counts is what went in.
                info["uncompressed_bytes"] = sum(member.size for member in tar.getmembers())
            compress(tar_path, archive, method)
        finally:
            tar_path.unlink(missing_ok=True)
        if archive.stat().st_size >= ASSET_LIMIT_BYTES:
            archive.unlink()
            info["status"] = "skipped_too_large"
        else:
            info.update({"status": "packed", "name": archive.name, "compression": method,
                         "bytes": archive.stat().st_size, "sha256": sha256_file(archive)})
    (out_dir / "raw-info.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    return info


# ----------------------------------------------------------------------------- CLI

def summary_markdown(manifest: dict) -> str:
    lines = [f"Store built {manifest['built_at_utc']} at commit {(manifest.get('git_commit') or 'unknown')[:12]}, "
             f"schema {manifest.get('schema_version')}: {manifest['observation_rows']:,} observation rows, "
             f"{manifest['archive']['bytes']:,} bytes compressed ({manifest['archive']['compression']}), "
             f"{manifest['store']['bytes']:,} bytes uncompressed.", "",
             "| source | rows | stations | first UTC | last UTC |", "|---|---:|---:|---|---|"]
    for sid, s in manifest["sources"].items():
        lines.append(f"| {sid} | {s['rows']:,} | {s['stations']} | {s['first_utc']} | {s['last_utc']} |")
    prev = manifest.get("previous")
    if prev:
        lines += ["", f"Built on the store of {prev.get('built_at_utc')} "
                      f"({prev.get('observation_rows'):,} observation rows before this run)."]
    for w in manifest.get("warnings", []):
        lines += ["", f"**Warning:** {w}"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("pack", help="snapshot, compress and describe the store")
    a.add_argument("--store", type=Path, default=Path("data/processed/cei.sqlite"))
    a.add_argument("--out", type=Path, default=Path("dist"))
    a.add_argument("--compression", choices=["auto", "zstd", "gzip"], default="auto")
    a.add_argument("--previous-manifest", type=Path, default=None,
                   help="manifest of the store this one was built on; packing fails if any row count fell")
    a.add_argument("--allow-shrink", action="store_true")
    a.add_argument("--raw-info", type=Path, default=None, help="raw-info.json from pack-raw, copied into the manifest")
    a.add_argument("--run-note", default=None, help="JSON object describing the run, copied into the manifest")
    r = sub.add_parser("restore", help="verify an archive against its manifest and install the store")
    r.add_argument("--archive", type=Path, required=True)
    r.add_argument("--manifest", type=Path, action="append", required=True,
                   help="manifest to verify against; repeat to give fallbacks (first match wins)")
    r.add_argument("--store", type=Path, default=Path("data/processed/cei.sqlite"))
    r.add_argument("--force", action="store_true", help="overwrite an existing store")
    r.add_argument("--write-manifest", type=Path, default=None,
                   help="copy the manifest that matched the archive to this path")
    w = sub.add_parser("pack-raw", help="archive one run's raw responses (size-bounded, sources only)")
    w.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    w.add_argument("--out", type=Path, default=Path("dist"))
    w.add_argument("--label", required=True)
    w.add_argument("--compression", choices=["auto", "zstd", "gzip"], default="auto")
    w.add_argument("--max-bytes", type=int, default=DEFAULT_RAW_MAX_BYTES)
    w.add_argument("--include-restricted", action="store_true",
                   help="also pack WDFW and ODFW files; only for an archive kept in private storage")
    args = p.parse_args(argv)
    try:
        if args.command == "pack":
            extra = json.loads(args.run_note) if args.run_note else None
            manifest = pack(args.store, args.out, args.compression, args.previous_manifest,
                            args.allow_shrink, args.raw_info, extra)
            print(summary_markdown(manifest))
        elif args.command == "restore":
            manifest = restore(args.archive, args.manifest, args.store, args.force)
            if args.write_manifest:
                shutil.copyfile(manifest["_manifest_file"], args.write_manifest)
            print(f"restored {args.store}: {manifest['observation_rows']:,} observation rows, "
                  f"schema {manifest.get('schema_version')}, built {manifest['built_at_utc']}, "
                  f"SHA-256 {manifest['store']['sha256']} (verified against {manifest['_manifest_file']})")
        else:
            info = pack_raw(args.raw_dir, args.out, args.label, args.compression, args.max_bytes,
                            args.include_restricted)
            print(json.dumps(info))
    except StoreReleaseError as exc:
        print(f"[fail] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
