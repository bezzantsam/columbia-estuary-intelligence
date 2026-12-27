"""Weekly copy of the whole store and its raw files in a private GitHub repository.

    python scripts/offsite_backup.py            # back up if the newest backup is a week old
    python scripts/offsite_backup.py --now      # back up today, whatever its age
    python scripts/offsite_backup.py --check    # download the newest backup and restore it

A backup is a release named ``store-YYYY-MM-DD`` (UTC). It is uploaded as an unpublished draft
under another name (``incomplete-...``), and only gets its real name, in the same step that
publishes it, after GitHub reports the same size and SHA-256 for every file as this machine. So
a failed attempt never looks like a backup and never takes the name the next attempt needs. Old
backups and left-over drafts are never deleted here.

``--check`` restores into a temporary folder and never touches the real store.

Needs the ``gh`` command, signed in. Otherwise standard library only; packing and restoring are
the functions of store_release.py. See docs/DATA_STORE.md.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tarfile
import tempfile

import store_release as sr

REPO = "bezzantsam/columbia-estuary-data"     # must be private: the raw files include WDFW and ODFW documents
EVERY_DAYS = 7
BACKUP_TAG = re.compile(r"store-\d{4}-\d{2}-\d{2}")
QUICK = 120                                   # seconds for a question to GitHub
TRANSFER = 2 * 3600                           # seconds for all files; a hung upload must not block tomorrow's run


class BackupError(RuntimeError):
    """The backup or the check failed; the message is one clear line."""


@contextmanager
def reading(what: str):
    """Turn cut-off or damaged data into one clear line."""
    try:
        yield
    except (ValueError, KeyError, tarfile.TarError) as exc:
        raise BackupError(f"could not read {what}: {type(exc).__name__}: {exc}") from exc


def gh(*args: str, timeout: int = QUICK) -> str:
    name = f"gh {args[0]} {args[1]}"
    try:
        done = subprocess.run(["gh", *args], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=timeout)
    except FileNotFoundError:
        raise BackupError("the gh command is not on PATH (brew install gh)") from None
    except subprocess.TimeoutExpired:
        raise BackupError(f"{name} did not finish within {timeout} seconds") from None
    if done.returncode != 0:
        raise BackupError(f"{name} failed: {done.stderr.strip()}")
    return done.stdout


def releases_on_github(today: date) -> tuple[list[str], list[str]]:
    """Tags of the published backups, oldest first, and of the unpublished drafts."""
    answer = gh("release", "list", "-R", REPO, "--limit", "1000", "--json", "tagName,isDraft")
    with reading("GitHub's list of releases"):
        rows = json.loads(answer)
        # A tag dated after today (a wrong clock once) would otherwise put backups off until then.
        backups = sorted(r["tagName"] for r in rows if not r["isDraft"] and BACKUP_TAG.fullmatch(r["tagName"])
                         and r["tagName"] <= f"store-{today}")
        return backups, [r["tagName"] for r in rows if r["isDraft"]]


def files_on_github(tag: str) -> dict[str, tuple]:
    """Name -> (size, digest) as GitHub reports them for one release."""
    answer = gh("release", "view", tag, "-R", REPO, "--json", "assets")
    with reading(f"GitHub's list of files in {tag}"):
        return {a["name"]: (a["size"], a.get("digest")) for a in json.loads(answer)["assets"]}


def files_here(folder: Path) -> dict[str, tuple]:
    return {p.name: (p.stat().st_size, f"sha256:{sr.sha256_file(p)}") for p in folder.iterdir()}


def require_same(here: dict[str, tuple], github: dict[str, tuple], outcome: str) -> None:
    """Raise unless both sides hold the same files with the same size and SHA-256."""
    silent = sorted(name for name, (_, digest) in github.items() if not digest)
    if silent:
        raise BackupError(f"GitHub gave no checksum for {', '.join(silent)}, so the upload cannot be checked; {outcome}")
    wrong = sorted(name for name in here.keys() | github.keys() if here.get(name) != github.get(name))
    if wrong:
        raise BackupError(f"size or SHA-256 differs between here and GitHub for {', '.join(wrong)}; {outcome}")


def report_raw_folders(raw: dict, newest: str | None, previous: Path) -> None:
    """Name raw folders that were not packed, or that hold fewer files than in the last backup."""
    if raw["skipped"]:
        print(f"not packed from data/raw: {', '.join(raw['skipped'])}")
    if newest:
        with reading(f"raw-info.json of {newest}"):
            before = json.loads((previous / "raw-info.json").read_text(encoding="utf-8")).get("sources")
        if before is None:      # the first backup listed no folders; every source in its store had one
            before = dict.fromkeys(sr.load_manifest(previous / sr.MANIFEST_NAME).get("sources", {}), 1)
        now = raw["sources"]
        fewer = [f"{name} ({now.get(name, 0)} now)" for name, files in before.items() if now.get(name, 0) < files]
        if fewer:
            print(f"fewer raw files than in {newest}: {', '.join(fewer)}")


def require_space(folder: str, needed: int) -> None:
    free = shutil.disk_usage(folder).free
    text = f"needs about {needed / 1e9:.1f} GB of temporary space, {free / 1e9:.1f} GB is free"
    if free < needed:
        raise BackupError(f"not enough disk space: {text}")
    print(text)


def back_up(store: Path, raw_dir: Path, now: bool, allow_shrink: bool) -> None:
    answer = gh("repo", "view", REPO, "--json", "visibility")
    with reading("GitHub's answer about the repository"):
        visibility = json.loads(answer)["visibility"]
    if visibility != "PRIVATE":
        raise BackupError(f"{REPO} is {visibility}, not PRIVATE; nothing was uploaded")
    today = datetime.now(timezone.utc).date()
    tag = f"store-{today}"
    backups, drafts = releases_on_github(today)
    newest = backups[-1] if backups else None
    if newest and not now:
        due = date.fromisoformat(newest.removeprefix("store-")) + timedelta(days=EVERY_DAYS)
        if today < due:
            print(f"off-site backup not due: the newest is {newest}, the next is due on {due}")
            return
    if newest == tag:
        raise BackupError(f"{tag} is already published; the next can be made tomorrow (UTC)")
    if drafts:
        print(f"unfinished uploads from failed attempts, not backups, safe to delete by hand: {', '.join(drafts)}")

    if not store.is_file():
        raise BackupError(f"no store at {store}")
    store_bytes = store.stat().st_size
    raw_files, *_ = sr.select_raw(raw_dir, include_restricted=True)      # the files pack_raw will take
    raw_bytes = sum(p.stat().st_size for p in raw_files)
    with tempfile.TemporaryDirectory(prefix="cei-offsite-backup-") as tmp:
        # The plain copies of the store and of the raw files are never there at the same time.
        # The compressed ones are; they came to 8% of the originals on 2026-12-25, a quarter is allowed for.
        require_space(tmp, max(store_bytes, raw_bytes) + (store_bytes + raw_bytes) // 4)
        previous = Path(tmp, "previous")
        if newest:
            gh("release", "download", newest, "-R", REPO, "-p", sr.MANIFEST_NAME, "-p", "raw-info.json",
               "-D", str(previous))
        out = Path(tmp, "backup")
        # The store comes first: an ingest writes a raw file before its rows, so whatever it adds
        # meanwhile, no row in this copy of the store lacks its raw file.
        manifest = sr.pack(store, out, previous_manifest=previous / sr.MANIFEST_NAME if newest else None,
                           allow_shrink=allow_shrink)
        # No bound on the plain size: what counts is GitHub's limit per file, which pack_raw checks.
        raw = sr.pack_raw(raw_dir, out, f"{today:%Y%m%d}-full", max_bytes=sys.maxsize, include_restricted=True)
        if raw["status"] != "packed":
            raise BackupError(f"the raw files in {raw_dir} could not be packed: {raw['status']}")
        report_raw_folders(raw, newest, previous)
        local = files_here(out)

        draft = f"incomplete-{tag}-{datetime.now(timezone.utc):%H%M%S}"
        gh("release", "create", draft, *(str(out / name) for name in sorted(local)), "-R", REPO, "--draft",
           "--title", f"Unfinished backup, do not use ({draft})",
           "--notes", "Being uploaded, or left behind by a failed attempt. Not a backup.", timeout=TRANSFER)
        require_same(local, files_on_github(draft), f"not published, left as draft {draft}")
        summary = (f"{manifest['observation_rows']:,} observation rows from {len(manifest['sources'])} sources "
                   f"and {raw['files']:,} raw files")
        gh("release", "edit", draft, "-R", REPO, "--draft=false", "--tag", tag,
           "--title", f"Full store and raw files, {today}",
           "--notes", f"{summary}. Private: the raw files include WDFW and ODFW documents that may not be "
                      "republished. Size and SHA-256 of every file were compared after the upload. "
                      "To restore, see docs/DATA_STORE.md in the code repository.")
    print(f"off-site backup {tag} published: {summary}, {sum(size for size, _ in local.values()) / 1e6:.0f} MB")


def check_newest() -> None:
    backups, _ = releases_on_github(datetime.now(timezone.utc).date())
    if not backups:
        raise BackupError(f"there is no backup in {REPO}")
    tag = backups[-1]
    remote = files_on_github(tag)
    with tempfile.TemporaryDirectory(prefix="cei-offsite-check-") as tmp:
        print(f"checking {tag}")
        require_space(tmp, sum(size for size, _ in remote.values()))
        down = Path(tmp, "download")
        gh("release", "download", tag, "-R", REPO, "-D", str(down), timeout=TRANSFER)
        require_same(files_here(down), remote, f"{tag} was not restored")
        manifest = sr.load_manifest(down / sr.MANIFEST_NAME)
        with reading("raw-info.json"):
            raw = json.loads((down / "raw-info.json").read_text(encoding="utf-8"))
            plain_bytes = manifest["store"]["bytes"] + raw["uncompressed_bytes"]
        require_space(tmp, plain_bytes)

        sr.restore(down / manifest["archive"]["name"], down / sr.MANIFEST_NAME, Path(tmp, "restored", "cei.sqlite"))
        plain = Path(tmp, "raw.tar")
        sr.decompress(down / raw["name"], plain, raw["compression"])
        with reading(raw["name"]), tarfile.open(plain) as tar:
            sizes = [member.size for member in tar if member.isfile()]
        if (len(sizes), sum(sizes)) != (raw["files"], raw["uncompressed_bytes"]):
            raise BackupError(f"{raw['name']} holds {len(sizes)} raw files ({sum(sizes)} bytes), "
                              f"raw-info.json says {raw['files']} ({raw['uncompressed_bytes']} bytes)")
    print(sr.summary_markdown(manifest))
    print(f"check passed: {tag} restores to {manifest['observation_rows']:,} observation rows, "
          f"and its archive holds {len(sizes):,} raw files")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    what = p.add_mutually_exclusive_group()
    what.add_argument("--now", action="store_true", help="back up even if the newest backup is under a week old")
    what.add_argument("--check", action="store_true", help="download the newest backup, restore it and report")
    p.add_argument("--store", type=Path, default=Path("data/processed/cei.sqlite"))
    p.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    p.add_argument("--allow-shrink", action="store_true",
                   help="back up although a source or table has fewer rows than in the newest backup")
    args = p.parse_args(argv)
    try:
        if args.check:
            check_newest()
        else:
            back_up(args.store, args.raw_dir, args.now, args.allow_shrink)
    except (BackupError, sr.StoreReleaseError, sqlite3.Error, OSError) as exc:
        print(f"[fail] off-site backup: {' '.join(str(exc).split())}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    # Leave through the normal exit when stopped, so the temporary folder is still deleted.
    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda *_: sys.exit("[fail] off-site backup: stopped before it finished"))
    raise SystemExit(main())
