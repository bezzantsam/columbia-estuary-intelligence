"""Offline tests for scripts/store_release.py: pack, restore and the raw-response archive.

The store is built through the project's own Store class with a few made-up rows; they are
test fixtures only and never leave the temp directory.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tarfile
import time

import pytest

from estuary_intelligence.ingest.core import INSTANT, SCHEMA_VERSION, Observation, Station, Store
from estuary_intelligence.ingest.sources import REGISTRY

_PATH = Path(__file__).resolve().parents[2] / "scripts" / "store_release.py"
_spec = importlib.util.spec_from_file_location("store_release", _PATH)
sr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sr)


def _obs(source: str, station: str, ts: str, value: float) -> Observation:
    return Observation(source_id=source, dataset="test", station_id=station, timestamp_utc=ts,
                       time_basis=INSTANT, variable="water_level", aggregation="instant",
                       value=value, unit="m", original_value=str(value), original_unit="m")


def _build(path: Path, rows: list[Observation]) -> None:
    store = Store(path)
    store.upsert_observations(rows, "run-test")
    store.upsert_stations([Station("noaa_coops", "9439040", "Astoria", 46.2, -123.77)])
    store.commit()
    store.close()


ROWS = [
    _obs("noaa_coops", "9439040", "2026-12-01T00:00:00Z", 1.0),
    _obs("noaa_coops", "9439040", "2026-12-01T00:06:00Z", 1.1),
    _obs("noaa_coops", "9440910", "2026-12-03T00:00:00Z", 0.9),
    _obs("usgs_waterdata", "14246900", "2026-11-28T12:00:00Z", 5.5),
]


@pytest.fixture
def packed(tmp_path):
    store = tmp_path / "src" / "cei.sqlite"
    _build(store, ROWS)
    manifest = sr.pack(store, tmp_path / "dist", compression="gzip")
    return store, tmp_path / "dist", manifest


def test_manifest_counts_and_checksums(packed):
    store, dist, manifest = packed
    assert json.loads((dist / "store-manifest.json").read_text()) == manifest
    assert manifest["schema_version"] == SCHEMA_VERSION
    assert manifest["observation_rows"] == 4
    assert manifest["sources"]["noaa_coops"] == {
        "rows": 3, "stations": 2, "variables": 1,
        "first_utc": "2026-12-01T00:00:00Z", "last_utc": "2026-12-03T00:00:00Z"}
    assert manifest["sources"]["usgs_waterdata"]["rows"] == 1
    assert manifest["tables"]["observations"] == {
        "rows": 4, "time_column": "timestamp_utc",
        "first": "2026-11-28T12:00:00Z", "last": "2026-12-03T00:00:00Z"}
    assert manifest["tables"]["stations"]["rows"] == 1
    assert manifest["tables"]["schema_info"]["rows"] == 1
    archive = dist / manifest["archive"]["name"]
    assert manifest["archive"] == {"name": "cei-store.sqlite.gz", "compression": "gzip",
                                   "bytes": archive.stat().st_size, "sha256": sr.sha256_file(archive)}
    assert len(manifest["store"]["sha256"]) == 64 and manifest["store"]["bytes"] > 0
    assert manifest["built_at_utc"].endswith("Z")
    assert not list(dist.glob("*.snapshot"))          # the working copy is removed
    assert sorted(p.name for p in dist.iterdir()) == ["cei-store.sqlite.gz", "store-manifest.json"]


def test_round_trip(packed, tmp_path):
    _, dist, manifest = packed
    target = tmp_path / "restored" / "processed" / "cei.sqlite"
    used = sr.restore(dist / manifest["archive"]["name"], dist / "store-manifest.json", target)
    assert used["store"]["sha256"] == sr.sha256_file(target) == manifest["store"]["sha256"]
    db = sqlite3.connect(target)
    got = db.execute("SELECT source_id, station_id, timestamp_utc, value FROM observations "
                     "ORDER BY source_id, station_id, timestamp_utc").fetchall()
    db.close()
    assert got == sorted((r.source_id, r.station_id, r.timestamp_utc, r.value) for r in ROWS)
    # The restored file opens through the project's Store and accepts more rows.
    store = Store(target)
    assert store.schema_version == SCHEMA_VERSION
    store.upsert_observations([_obs("ndbc", "46029", "2026-12-05T00:00:00Z", 2.0)], "run-2")
    store.commit()
    store.close()
    second = sr.pack(target, tmp_path / "dist2", compression="gzip",
                     previous_manifest=dist / "store-manifest.json")
    assert second["observation_rows"] == 5
    assert second["previous"]["archive_sha256"] == manifest["archive"]["sha256"]
    assert second["previous"]["observation_rows"] == 4


def test_checksum_mismatch_refused(packed, tmp_path):
    _, dist, manifest = packed
    archive = dist / manifest["archive"]["name"]
    data = bytearray(archive.read_bytes())
    data[len(data) // 2] ^= 0xFF
    archive.write_bytes(bytes(data))
    target = tmp_path / "restored" / "cei.sqlite"
    with pytest.raises(sr.StoreReleaseError, match="checksum mismatch"):
        sr.restore(archive, dist / "store-manifest.json", target)
    assert not target.exists()
    assert not list(target.parent.glob("*.restoring"))


def test_tampered_manifest_store_checksum_refused(packed, tmp_path):
    _, dist, manifest = packed
    bad = dict(manifest, store=dict(manifest["store"], sha256="0" * 64))
    (dist / "bad.json").write_text(json.dumps(bad))
    target = tmp_path / "restored" / "cei.sqlite"
    with pytest.raises(sr.StoreReleaseError, match="after decompression"):
        sr.restore(dist / manifest["archive"]["name"], dist / "bad.json", target)
    assert not target.exists()
    assert not list(target.parent.glob("*.restoring"))


def test_overwrite_refused_unless_forced(packed, tmp_path):
    _, dist, manifest = packed
    target = tmp_path / "restored" / "cei.sqlite"
    target.parent.mkdir()
    target.write_bytes(b"something already here")
    archive = dist / manifest["archive"]["name"]
    with pytest.raises(sr.StoreReleaseError, match="refusing to overwrite"):
        sr.restore(archive, dist / "store-manifest.json", target)
    assert target.read_bytes() == b"something already here"
    sr.restore(archive, dist / "store-manifest.json", target, force=True)
    assert sr.sha256_file(target) == manifest["store"]["sha256"]


def test_failed_forced_restore_keeps_existing_store(packed, tmp_path):
    _, dist, manifest = packed
    target = tmp_path / "restored" / "cei.sqlite"
    target.parent.mkdir()
    target.write_bytes(b"keep me")
    archive = dist / manifest["archive"]["name"]
    archive.write_bytes(archive.read_bytes()[:-20])
    with pytest.raises(sr.StoreReleaseError):
        sr.restore(archive, dist / "store-manifest.json", target, force=True)
    assert target.read_bytes() == b"keep me"


def test_fallback_manifest_is_used_when_rolling_one_is_stale(packed, tmp_path):
    store, dist, manifest = packed
    stale = dict(manifest, archive=dict(manifest["archive"], sha256="f" * 64))
    (tmp_path / "stale.json").write_text(json.dumps(stale))
    target = tmp_path / "restored" / "cei.sqlite"
    used = sr.restore(dist / manifest["archive"]["name"],
                      [tmp_path / "stale.json", dist / "store-manifest.json"], target)
    assert used["_manifest_file"].endswith("store-manifest.json")
    assert target.exists()


def test_pack_refuses_corrupt_store_and_missing_store(tmp_path):
    with pytest.raises(sr.StoreReleaseError, match="no store"):
        sr.pack(tmp_path / "missing.sqlite", tmp_path / "dist")
    junk = tmp_path / "junk.sqlite"
    junk.write_bytes(b"this is not a database" * 100)
    with pytest.raises(sr.StoreReleaseError):
        sr.pack(junk, tmp_path / "dist", compression="gzip")
    assert not (tmp_path / "dist" / "store-manifest.json").exists()


def test_pack_refuses_a_store_that_lost_rows(packed, tmp_path):
    _, dist, _ = packed
    smaller = tmp_path / "smaller" / "cei.sqlite"
    _build(smaller, ROWS[:2])
    with pytest.raises(sr.StoreReleaseError, match="row counts fell"):
        sr.pack(smaller, tmp_path / "dist2", compression="gzip",
                previous_manifest=dist / "store-manifest.json")
    assert not (tmp_path / "dist2" / "store-manifest.json").exists()
    assert not list((tmp_path / "dist2").glob("cei-store*"))
    ok = sr.pack(smaller, tmp_path / "dist2", compression="gzip",
                 previous_manifest=dist / "store-manifest.json", allow_shrink=True)
    assert ok["observation_rows"] == 2


@pytest.mark.skipif(shutil.which("zstd") is None, reason="zstd command not installed")
def test_zstd_round_trip(tmp_path):
    store = tmp_path / "cei.sqlite"
    _build(store, ROWS)
    manifest = sr.pack(store, tmp_path / "dist", compression="zstd")
    assert manifest["archive"]["name"] == "cei-store.sqlite.zst"
    target = tmp_path / "out" / "cei.sqlite"
    sr.restore(tmp_path / "dist" / "cei-store.sqlite.zst", tmp_path / "dist" / "store-manifest.json", target)
    assert sr.sha256_file(target) == manifest["store"]["sha256"]


def test_cli_exit_codes(packed, tmp_path, capsys):
    _, dist, manifest = packed
    target = tmp_path / "cli" / "cei.sqlite"
    args = ["restore", "--archive", str(dist / manifest["archive"]["name"]),
            "--manifest", str(dist / "store-manifest.json"), "--store", str(target),
            "--write-manifest", str(tmp_path / "used.json")]
    assert sr.main(args) == 0
    assert json.loads((tmp_path / "used.json").read_text()) == manifest
    assert sr.main(args) == 1                       # second time: store exists
    assert "refusing to overwrite" in capsys.readouterr().err
    assert sr.main(["pack", "--store", str(target), "--out", str(tmp_path / "d3"),
                    "--compression", "gzip", "--run-note", '{"sources": "x"}']) == 0
    assert json.loads((tmp_path / "d3" / "store-manifest.json").read_text())["run"] == {"sources": "x"}


def test_pack_raw_takes_only_source_folders(tmp_path):
    raw = tmp_path / "raw"
    good = raw / "noaa_coops" / "water_level" / "2026-12-21"
    good.mkdir(parents=True)
    (good / "abc.json").write_text('{"data": []}')
    (good / "abc.meta.json").write_text("{}")
    (good / "scene.tif").write_bytes(b"II*\x00")                 # imagery suffix: never packed
    other = raw / "bathymetry"                                    # fetched survey files: not a source folder
    other.mkdir()
    (other / "survey.zip").write_bytes(b"PK")
    (raw / "captures").mkdir()
    (raw / "captures" / "page.html").write_text("<html>")
    info = sr.pack_raw(raw, tmp_path / "dist", "t1", compression="gzip")
    assert info["status"] == "packed" and info["files"] == 2
    assert info["name"] == "raw-t1.tar.gz"
    with tarfile.open(tmp_path / "dist" / "raw-t1.tar.gz") as tar:
        assert sorted(tar.getnames()) == ["raw/noaa_coops/water_level/2026-12-21/abc.json",
                                         "raw/noaa_coops/water_level/2026-12-21/abc.meta.json"]
    assert {"bathymetry", "captures"} <= set(info["skipped"])
    assert json.loads((tmp_path / "dist" / "raw-info.json").read_text()) == info


def test_pack_raw_size_bound_and_empty(tmp_path):
    raw = tmp_path / "raw" / "ndbc" / "stdmet" / "2026-12-21"
    raw.mkdir(parents=True)
    (raw / "big.txt").write_bytes(b"x" * 5000)
    info = sr.pack_raw(tmp_path / "raw", tmp_path / "dist", "t2", compression="gzip", max_bytes=1000)
    assert info["status"] == "skipped_too_large"
    assert not list((tmp_path / "dist").glob("raw-*.tar*"))
    assert sr.pack_raw(tmp_path / "nothing", tmp_path / "dist", "t3")["status"] == "empty"


def test_a_locked_store_is_called_locked_not_unreadable(packed, monkeypatch):
    store, _, _ = packed
    monkeypatch.setattr(sr, "LOCK_WAIT", 0.2)
    writer = sqlite3.connect(store, isolation_level=None)
    writer.execute("BEGIN EXCLUSIVE")
    started = time.monotonic()
    with pytest.raises(sr.StoreReleaseError, match="locked by another program") as caught:
        sr.integrity_check(store)
    writer.close()
    assert "not a readable" not in str(caught.value)
    assert time.monotonic() - started < 3               # it is LOCK_WAIT that is waited for, not SQLite's 5 s


def test_pack_raw_counts_what_it_packed_not_what_it_saw_first(tmp_path, monkeypatch):
    _raw_file(tmp_path / "raw", "noaa_coops")
    add = tarfile.TarFile.add

    def add_after_a_late_write(tar, name, *args, **kwargs):
        Path(name).write_text("longer than it was when the files were listed, and still a made-up page")
        add(tar, name, *args, **kwargs)

    monkeypatch.setattr(tarfile.TarFile, "add", add_after_a_late_write)
    info = sr.pack_raw(tmp_path / "raw", tmp_path / "dist", "t", compression="gzip")
    with tarfile.open(tmp_path / "dist" / "raw-t.tar.gz") as tar:
        assert info["uncompressed_bytes"] == sum(m.size for m in tar.getmembers())
    assert info["sources"] == {"noaa_coops": 1}


def _raw_file(raw: Path, source: str) -> None:
    folder = raw / source / "dataset" / "2026-12-21"
    folder.mkdir(parents=True)
    (folder / "abc.html").write_text(f"made-up page of {source}")


def _names(archive: Path) -> set[str]:
    with tarfile.open(archive) as tar:
        return {name.split("/")[1] for name in tar.getnames()}


def test_pack_raw_withholds_every_wdfw_and_odfw_source_and_says_why(tmp_path):
    raw = tmp_path / "raw"
    for source in REGISTRY:
        _raw_file(raw, source)
    info = sr.pack_raw(raw, tmp_path / "dist", "t1", compression="gzip")
    restricted = {s for s in REGISTRY if s.startswith(("wdfw", "odfw"))}
    assert len(restricted) >= 8                      # the registry holds both agencies today
    assert _names(tmp_path / "dist" / "raw-t1.tar.gz") == set(REGISTRY) - restricted
    assert {w["source"] for w in info["withheld"]} == restricted
    assert all(w["files"] == 1 for w in info["withheld"])
    reasons = {w["source"]: w["reason"] for w in info["withheld"]}
    assert "non-commercial" in reasons["wdfw_crc"] and "All rights reserved" in reasons["odfw_halibut"]
    assert json.loads((tmp_path / "dist" / "raw-info.json").read_text()) == info


def test_pack_raw_includes_restricted_sources_only_when_told_to(tmp_path, capsys):
    raw = tmp_path / "raw"
    _raw_file(raw, "noaa_coops")
    _raw_file(raw, "wdfw_crc")
    args = ["pack-raw", "--raw-dir", str(raw), "--compression", "gzip", "--out"]
    assert sr.main([*args, str(tmp_path / "public"), "--label", "t"]) == 0
    assert _names(tmp_path / "public" / "raw-t.tar.gz") == {"noaa_coops"}
    assert sr.main([*args, str(tmp_path / "private"), "--label", "t", "--include-restricted"]) == 0
    assert _names(tmp_path / "private" / "raw-t.tar.gz") == {"noaa_coops", "wdfw_crc"}
    assert json.loads((tmp_path / "private" / "raw-info.json").read_text())["withheld"] == []


def test_a_run_of_only_restricted_sources_packs_nothing(tmp_path):
    _raw_file(tmp_path / "raw", "odfw_buoy10")
    info = sr.pack_raw(tmp_path / "raw", tmp_path / "dist", "t", compression="gzip")
    assert info["status"] == "empty"
    assert [w["source"] for w in info["withheld"]] == ["odfw_buoy10"]
    assert not list((tmp_path / "dist").glob("raw-*.tar*"))


@pytest.mark.parametrize("source_id, title", [
    ("wdfw_new_survey", "Weekly survey"),                    # agency only in the id
    ("coast_crab", "ODFW crab landings by port (PDF)"),      # agency only in the title
])
def test_a_newly_registered_agency_source_is_withheld_without_being_listed(tmp_path, monkeypatch, source_id, title):
    new = type("NewSource", (), {"source_id": source_id, "title": title})
    monkeypatch.setitem(REGISTRY, source_id, new)
    _raw_file(tmp_path / "raw", source_id)
    _raw_file(tmp_path / "raw", "noaa_coops")
    info = sr.pack_raw(tmp_path / "raw", tmp_path / "dist", "t", compression="gzip")
    assert [w["source"] for w in info["withheld"]] == [source_id]
    assert _names(tmp_path / "dist" / "raw-t.tar.gz") == {"noaa_coops"}


def test_every_source_that_reads_a_wdfw_or_odfw_site_is_withheld():
    # Catches a new source whose id and title both forget to name the agency.
    for source_id, cls in REGISTRY.items():
        code = Path(sys.modules[cls.__module__].__file__).read_text(encoding="utf-8")
        if "wdfw.wa.gov" in code or "dfw.state.or.us" in code:
            assert sr.withheld_reason(source_id, cls.title), f"{source_id} reads an agency site but would be published"


WORKFLOWS = _PATH.parents[1] / ".github" / "workflows"
RAW_FILE = "data/raw/wdfw_crc/report/2026-12-21/abc.pdf"
_STEP = re.compile(r"^\s*- (?=(?:name|id|if|uses|run|env|with|shell|working-directory|timeout-minutes)\s*:)")
_ACTION = re.compile(r"\buses:\s*(?!actions/(?:checkout|setup-python)@)")
_SENDS = re.compile(r"\bgit (?:add|commit|push)\b|\bgh \w|\bcurl\b")
_WORKSPACE = re.compile(r"\$\{\{\s*github\.workspace\s*\}\}|\$\{?GITHUB_WORKSPACE\}?")
_EVERYTHING = ("", ".", "*", "**")


def _path(word: str) -> str:
    return re.sub(r"^(?:\./)+", "", word).rstrip("/")


def _takes_in_raw_files(path: str) -> bool:
    """Whether naming ``path`` (a file, folder or glob) hands over something under data/raw."""
    glob = "".join({"**": ".*", "*": "[^/]*", "?": "[^/]"}.get(part) or re.escape(part)
                   for part in re.split(r"(\*\*|\*|\?)", path))
    return path.startswith("data/raw/") or re.fullmatch(f"{glob}(?:/.*)?", RAW_FILE) is not None


def raw_files_published(workflow: str) -> list[str]:
    """Words in a workflow that hand unfiltered raw files to somebody else.

    ``data/raw`` may only be named as the input of pack-raw, which filters it. A step that
    publishes (any action except checkout and setup-python; git, gh or curl) may not name a
    parent folder or a glob that takes it in either, however the path is written.
    """
    steps: list[list[str]] = [[]]
    for line in workflow.splitlines():
        if _STEP.match(line):
            steps.append([])
        if not line.lstrip().startswith("#"):
            steps[-1].append(line)
    found = []
    for lines in steps[1:]:
        step = _WORKSPACE.sub(".", "\n".join(lines))
        action = _ACTION.search(step) is not None
        words = [w for w in re.split(r"[\s'\"=;,|&()<>]+", step) if w]
        for before, word in zip(["", *words], words):
            path = _path(word)
            if before in ("--raw-dir", "--data-dir") and path in ("data", "data/raw"):
                continue
            if path in _EVERYTHING:
                bad = action                         # in a shell command "." is mostly not a path
            else:
                bad = _takes_in_raw_files(path) and (action or path.startswith("data/raw") or _SENDS.search(step))
            if bad or word == "--include-restricted":
                found.append(word)
        for arguments in re.findall(r"\bgit add\b([^\n;&|]*)", step):
            found += [w for w in arguments.split() if _path(w) in _EVERYTHING or w in ("-A", "--all", "-u")]
    return found


@pytest.mark.parametrize("path", sorted(WORKFLOWS.glob("*.yml")), ids=lambda p: p.name)
def test_no_public_workflow_publishes_restricted_raw_files(path):
    assert raw_files_published(path.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("bad", [
    "          path: data/raw/", "          path: data", "          path: .", '          path: "data/**"',
    "          path: ./data/raw/wdfw_crc", "          path: data/r*/", "          path: |\n            data/raw/",
    "          path: ${{ github.workspace }}/data",
])
def test_the_workflow_check_sees_every_way_of_naming_an_upload(bad):
    text = (WORKFLOWS / "live-ingest.yml").read_text(encoding="utf-8")
    good = "          path: |\n            data/processed/cei.sqlite\n            outputs/live_run/"
    assert text.count(good) == 1
    assert raw_files_published(text.replace(good, bad))


@pytest.mark.parametrize("command", [
    "git add -f data/raw", "git add -A", "git add .", "gh release upload x data/raw/odfw_halibut/a.html",
    "tar -cf dist/all.tar data/raw", "cp -r data/raw/wdfw_crc dist",
    "python scripts/store_release.py pack-raw --raw-dir data/raw --out dist --label x --include-restricted",
])
def test_the_workflow_check_sees_commits_and_copies(command):
    assert raw_files_published(f"    steps:\n      - run: {command}\n")


def test_captures_are_committed_only_by_the_script_that_refuses_agency_files():
    texts = {p.name: p.read_text(encoding="utf-8") for p in WORKFLOWS.glob("*.yml")}
    assert [name for name, text in texts.items() if "captures" in text] == ["capture.yml"]
    assert "scripts/ci_capture.py" in texts["capture.yml"]
    assert not [name for name, text in texts.items() if "GITHUB_ACTIONS" in text]   # what the refusal looks at
