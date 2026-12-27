"""scripts/offsite_backup.py against a stand-in for the ``gh`` program.

The stand-in keeps "releases" in a folder, records every call and can be told to misbehave, so
nothing here reaches GitHub. The store holds a few made-up rows.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time

import pytest

from estuary_intelligence.ingest.core import INSTANT, Observation, Store

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "offsite_backup.py"
sys.path.insert(0, str(SCRIPT.parent))
import offsite_backup
import store_release as sr

REPO = "bezzantsam/columbia-estuary-data"
FAKE_GH = '''#!{python} -IS
import argparse, fnmatch, hashlib, json, os, shutil, sys, time
from pathlib import Path

home = Path(os.environ["FAKE_GH"])
fault = json.loads((home / "fault.json").read_text())
releases = json.loads((home / "releases.json").read_text())
with (home / "calls.jsonl").open("a") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\\n")

def fail(text):
    sys.exit(text)

def save():
    (home / "releases.json").write_text(json.dumps(releases))

def find(tag):
    for r in releases:
        if r["tagName"] == tag:
            return r
    fail("release not found")

def pick(row, fields):
    print(json.dumps([{{k: r[k] for k in fields.split(",")}} for r in row] if isinstance(row, list)
                     else {{k: row[k] for k in fields.split(",")}}))

p = argparse.ArgumentParser(allow_abbrev=False)
p.add_argument("-R")
p.add_argument("--json")
p.add_argument("--limit", type=int)
p.add_argument("--draft", nargs="?", const="true")
p.add_argument("--title")
p.add_argument("--notes")
p.add_argument("--tag")
p.add_argument("-D")
p.add_argument("-p", action="append")
p.add_argument("args", nargs="+")
a = p.parse_intermixed_args(sys.argv[1:])
command, args = " ".join(a.args[:2]), a.args[2:]
if command in fault.get("offline", []):
    fail("error connecting to api.github.com")
if command in fault.get("cut_off", []):
    print('{{"assets": [{{"na')
elif command == "repo view":
    pick({{"visibility": fault.get("visibility", "PRIVATE")}}, a.json)
elif a.R != "{repo}":
    fail("wrong repository")
elif command == "release list":
    pick(releases[: a.limit], a.json)
elif command == "release view":
    pick(find(args[0]), a.json)
elif command == "release create":
    rid = str(len(releases) + 1)
    folder = home / "files" / rid
    folder.mkdir(parents=True)
    release = {{"id": rid, "tagName": args[0], "isDraft": a.draft == "true", "name": a.title, "assets": []}}
    releases.insert(0, release)
    save()
    if fault.get("upload") == "hang":
        time.sleep(60)
    for n, name in enumerate(args[1:]):
        if fault.get("upload") == "fail" and n == 1:
            fail("HTTP 502: Bad Gateway")
        copy = folder / Path(name).name
        shutil.copy(name, copy)
        digest = hashlib.sha256(copy.read_bytes()).hexdigest()
        size = copy.stat().st_size
        if fault.get("digest") and copy.name.startswith(fault["digest"]):
            digest = "0" * 64
        if fault.get("size") and copy.name.startswith(fault["size"]):
            size -= 1
        release["assets"].append({{"name": copy.name, "size": size,
                                  "digest": None if fault.get("no_digest") else "sha256:" + digest}})
        save()
elif command == "release edit":
    release = find(args[0])
    if any(r["tagName"] == a.tag and not r["isDraft"] for r in releases):
        fail("HTTP 422: Validation Failed: tag_name already_exists")
    release.update(tagName=a.tag, isDraft=a.draft != "false", name=a.title)
    save()
elif command == "release download":
    Path(a.D).mkdir(parents=True, exist_ok=True)
    for path in (home / "files" / find(args[0])["id"]).iterdir():
        if a.p is None or any(fnmatch.fnmatch(path.name, p) for p in a.p):
            shutil.copy(path, a.D)
else:
    fail("the stand-in does not know: " + command)
'''


def day(ago: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=ago)).strftime("store-%Y-%m-%d")


class Setup:
    """A made-up store and raw folder, and the stand-in GitHub they are backed up to."""

    def __init__(self, root: Path, monkeypatch, capsys):
        self.root, self.github, self.tmp, self.capsys = root, root / "github", root / "tmp", capsys
        monkeypatch.chdir(root)
        # Only the stand-in is on PATH. Some machines have zstd in /usr/bin; without it the archives are
        # gzip everywhere.
        monkeypatch.setenv("PATH", str(root / "bin"))
        monkeypatch.setenv("FAKE_GH", str(self.github))
        monkeypatch.setattr(tempfile, "tempdir", str(self.tmp))
        for folder in (self.github, self.tmp, root / "bin"):
            folder.mkdir()
        gh = root / "bin" / "gh"
        gh.write_text(FAKE_GH.format(python=sys.executable, repo=REPO))
        gh.chmod(0o755)
        (self.github / "releases.json").write_text("[]")
        self.fault()
        self.store = root / "data" / "processed" / "cei.sqlite"
        self.fill_store(5)
        for source in ("noaa_coops", "wdfw_crc"):
            folder = root / "data" / "raw" / source / "dataset" / "2026-12-21"
            folder.mkdir(parents=True)
            (folder / "abc.json").write_text(f'{{"made_up": "{source}"}}')

    def fill_store(self, rows: int) -> None:
        self.store.unlink(missing_ok=True)
        store = Store(self.store)
        store.upsert_observations([
            Observation(source_id="noaa_coops", dataset="test", station_id="9439040", timestamp_utc=f"2026-12-01T00:{n:02}:00Z",
                        time_basis=INSTANT, variable="water_level", aggregation="instant", value=1.0, unit="m",
                        original_value="1.0", original_unit="m") for n in range(rows)], "run-test")
        store.commit()
        store.close()

    def fault(self, **kind) -> None:
        (self.github / "fault.json").write_text(json.dumps(kind))

    def run(self, *args: str) -> str:
        """A run that must succeed; returns what it printed."""
        code = offsite_backup.main(list(args))
        out, err = self.capsys.readouterr()
        assert (code, err) == (0, "")
        assert list(self.tmp.iterdir()) == [], "the temporary folder was left behind"
        return out

    def fails(self, *args: str) -> str:
        """A run that must fail; returns its one line of explanation."""
        code = offsite_backup.main(list(args))
        out, err = self.capsys.readouterr()
        assert code == 1, out + err
        assert list(self.tmp.iterdir()) == [], "the temporary folder was left behind"
        (line,) = err.splitlines()
        return line

    def releases(self) -> list[dict]:
        return json.loads((self.github / "releases.json").read_text())

    def published(self) -> list[str]:
        return [r["tagName"] for r in self.releases() if not r["isDraft"]]

    def calls(self) -> list[str]:
        path = self.github / "calls.jsonl"
        return [" ".join(json.loads(line)[:2]) for line in path.read_text().splitlines()] if path.exists() else []

    def earlier_backup(self, ago: int, draft: bool = False) -> None:
        """Put a complete backup of the present data on the stand-in GitHub, dated ``ago`` days back."""
        folder = self.github / "files" / "1"
        sr.pack_raw(self.root / "data" / "raw", folder, "earlier-full", include_restricted=True)
        sr.pack(self.store, folder)
        assets = [{"name": p.name, "size": p.stat().st_size, "digest": f"sha256:{sr.sha256_file(p)}"}
                  for p in folder.iterdir()]
        (self.github / "releases.json").write_text(json.dumps(
            [{"id": "1", "tagName": day(ago), "isDraft": draft, "name": "earlier", "assets": assets}]))


@pytest.fixture
def s(tmp_path, monkeypatch, capsys):
    return Setup(tmp_path, monkeypatch, capsys)


def test_first_backup_is_checked_then_published(s):
    out = s.run()
    assert "GB of temporary space" in out and "5 observation rows" in out
    (release,) = s.releases()
    assert (release["tagName"], release["isDraft"]) == (day(0), False)
    today = day(0).removeprefix("store-").replace("-", "")
    assert sorted(a["name"] for a in release["assets"]) == [
        "cei-store.sqlite.gz", f"raw-{today}-full.tar.gz", "raw-info.json", "store-manifest.json"]
    assert s.calls() == ["repo view", "release list", "release create", "release view", "release edit"]
    # The real raw files are past pack-raw's default size bound, which is meant for one workflow run.
    info = json.loads((s.github / "files" / "1" / "raw-info.json").read_text())
    assert info["max_bytes"] > 100 * sr.DEFAULT_RAW_MAX_BYTES
    # The private copy holds everything, the restricted agency files included.
    with tarfile.open(s.github / "files" / "1" / f"raw-{today}-full.tar.gz") as tar:
        assert {n.split("/")[1] for n in tar.getnames()} == {"noaa_coops", "wdfw_crc"}


def test_nothing_is_uploaded_unless_github_says_private(s):
    for visibility in ("PUBLIC", "INTERNAL"):
        s.fault(visibility=visibility)
        assert visibility in s.fails("--now")
    assert set(s.calls()) == {"repo view"}


@pytest.mark.parametrize("ago, due", [(6, False), (7, True)])
def test_a_backup_is_due_after_seven_days(s, ago, due):
    s.earlier_backup(ago)
    assert ("not due" in s.run()) is not due
    assert s.published() == ([day(0), day(ago)] if due else [day(ago)])


def test_now_backs_up_early_but_only_once_a_day(s):
    s.earlier_backup(1)
    s.run("--now")
    assert s.published() == [day(0), day(1)]
    assert "already published" in s.fails("--now")
    assert s.published() == [day(0), day(1)]
    assert s.calls().count("release create") == 1        # refused before packing and uploading again


def test_a_tag_dated_in_the_future_does_not_put_backups_off(s):
    s.earlier_backup(-300)
    s.run()
    assert day(0) in s.published()


@pytest.mark.parametrize("fault, says", [
    ({"digest": "cei-store"}, "cei-store.sqlite.gz"),
    ({"size": "raw-info"}, "raw-info.json"),
    ({"upload": "fail"}, "502"),
    ({"no_digest": True}, "GitHub gave no checksum for cei-store.sqlite.gz"),
    ({"cut_off": ["release view"]}, "could not read GitHub's list of files"),
    ({"offline": ["release view"]}, "release view"),
    ({"offline": ["release edit"]}, "release edit"),
])
def test_a_failed_upload_is_never_a_backup_and_never_blocks_the_next(s, fault, says):
    s.earlier_backup(8)
    s.fault(**fault)
    assert says in s.fails()
    assert s.published() == [day(8)]
    (draft,) = [r for r in s.releases() if r["isDraft"]]
    assert not draft["tagName"].startswith("store-") and "do not use" in draft["name"]
    s.fault()
    assert draft["tagName"] in s.run()                # says what was left behind
    assert s.published() == [day(0), day(8)]
    assert not [c for c in s.calls() if "delete" in c]


def test_a_draft_with_a_backup_name_does_not_count_or_get_in_the_way(s):
    s.earlier_backup(0, draft=True)
    assert "no backup" in s.fails("--check")
    s.run()
    assert s.published() == [day(0)]


def test_an_unreadable_release_list_is_a_failure_not_a_first_backup(s):
    s.earlier_backup(8)
    s.fault(offline=["release list"])
    assert "release list" in s.fails()
    assert "release create" not in s.calls()


@pytest.mark.parametrize("command, says", [
    ("repo view", "could not read GitHub's answer about the repository"),
    ("release list", "could not read GitHub's list of releases"),
])
def test_an_answer_that_was_cut_off_is_one_clear_line(s, command, says):
    s.fault(cut_off=[command])
    assert says in s.fails()
    assert "release create" not in s.calls()


def test_raw_files_are_packed_after_the_store_so_every_row_has_its_file(s, monkeypatch):
    pack = sr.pack

    def pack_while_an_ingest_finishes(*args, **kwargs):
        manifest = pack(*args, **kwargs)
        (s.root / "data" / "raw" / "noaa_coops" / "dataset" / "2026-12-21" / "late.json").write_text("{}")
        return manifest

    monkeypatch.setattr(sr, "pack", pack_while_an_ingest_finishes)
    assert "3 raw files" in s.run()
    with tarfile.open(next((s.github / "files" / "1").glob("raw-*.tar.gz"))) as tar:
        assert "raw/noaa_coops/dataset/2026-12-21/late.json" in tar.getnames()


def test_lost_and_skipped_raw_folders_are_named_but_do_not_stop_the_backup(s):
    s.earlier_backup(8)
    shutil.rmtree(s.root / "data" / "raw" / "wdfw_crc")
    (s.root / "data" / "raw" / "retired_source").mkdir()
    out = s.run()
    assert f"fewer raw files than in {day(8)}: wdfw_crc (0 now)" in out
    assert "not packed from data/raw: retired_source" in out
    assert s.published() == [day(0), day(8)]


def test_nothing_is_said_about_raw_folders_when_none_is_lost(s):
    s.earlier_backup(8)
    out = s.run()
    assert "fewer raw files" not in out and "not packed" not in out


def test_lost_raw_folders_are_named_against_the_first_backup_which_listed_none(s):
    s.earlier_backup(8)
    info = s.github / "files" / "1" / "raw-info.json"
    info.write_text(json.dumps({k: v for k, v in json.loads(info.read_text()).items() if k != "sources"}))
    shutil.rmtree(s.root / "data" / "raw" / "noaa_coops")          # the source that has rows in the store
    assert f"fewer raw files than in {day(8)}: noaa_coops (0 now)" in s.run()


def test_a_store_that_lost_rows_is_not_backed_up(s):
    s.earlier_backup(8)
    s.fill_store(3)
    assert "5 -> 3" in s.fails()
    assert "release create" not in s.calls()
    s.run("--allow-shrink")
    assert s.published() == [day(0), day(8)]


def test_missing_raw_files_are_not_passed_over(s):
    assert "raw files" in s.fails("--raw-dir", str(s.root / "nowhere"))
    assert "release create" not in s.calls()


def test_too_little_disk_space_stops_before_packing_and_says_how_much_is_needed(s):
    with s.store.open("r+b") as fh:
        fh.truncate(4 * 10 ** 12)                        # 4 TB on paper, nothing on disk
    line = s.fails()
    assert "disk space" in line and "5000.0 GB" in line
    assert "release create" not in s.calls()


def test_only_files_that_will_be_packed_count_towards_the_disk_space(s):
    raw = s.root / "data" / "raw"
    for name in ("bathymetry/survey.zip", "SCENE_1/SCENE_1_sr.tif", "noaa_coops/dataset/2026-12-21/def.json.part"):
        (raw / name).parent.mkdir(parents=True, exist_ok=True)
        with (raw / name).open("wb") as fh:
            fh.truncate(4 * 10 ** 12)          # 4 TB on paper, nothing on disk
    s.run()
    assert s.published() == [day(0)]


def test_a_raw_file_that_gets_its_final_name_meanwhile_does_not_stop_the_backup(s, monkeypatch):
    part = s.root / "data" / "raw" / "noaa_coops" / "dataset" / "2026-12-21" / "def.json.part"
    part.write_text("{}")
    is_file = Path.is_file

    def then_renamed(path, **kwargs):
        """What an ingest does between the moment the file is seen and the moment its size is asked."""
        answer = is_file(path, **kwargs)
        if path.name == part.name and answer:
            path.rename(path.with_suffix(""))
        return answer

    monkeypatch.setattr(Path, "is_file", then_renamed)
    s.run()
    assert s.published() == [day(0)] and not part.exists()


def test_missing_gh_is_named(s):
    (s.root / "bin" / "gh").unlink()
    assert "gh" in s.fails()


def test_being_stopped_removes_the_temporary_copy_and_publishes_nothing(s):
    s.fault(upload="hang")
    job = subprocess.Popen([sys.executable, str(SCRIPT)], env={**os.environ, "TMPDIR": str(s.tmp)}, text=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    deadline = time.monotonic() + 60
    while "release create" not in s.calls() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert list(s.tmp.iterdir())
    job.send_signal(signal.SIGTERM)
    _, err = job.communicate(timeout=30)
    assert job.returncode == 1 and "stopped" in err
    assert list(s.tmp.iterdir()) == []
    assert s.published() == []


def test_check_restores_the_newest_backup_and_leaves_the_store_alone(s):
    s.earlier_backup(9)
    s.fill_store(7)
    s.run()
    before = s.store.read_bytes()
    out = s.run("--check")
    assert day(0) in out and "| noaa_coops | 7 |" in out and "2 raw files" in out
    assert s.store.read_bytes() == before
    assert [p.name for p in s.store.parent.iterdir()] == ["cei.sqlite"]


def _replace_asset(s: Setup, name: str, data: bytes, honest: bool) -> None:
    """Change a stored file; ``honest`` also updates what GitHub reports about it."""
    (s.github / "files" / "1" / name).write_bytes(data)
    if honest:
        releases = s.releases()
        for asset in releases[0]["assets"]:
            if asset["name"] == name:
                asset.update(size=len(data), digest="sha256:" + hashlib.sha256(data).hexdigest())
        (s.github / "releases.json").write_text(json.dumps(releases))


def test_check_fails_on_a_damaged_download_store_or_raw_archive(s):
    s.earlier_backup(0)
    files = s.github / "files" / "1"
    raw = next(files.glob("raw-*.tar.gz"))
    good_store, good_raw = (files / "cei-store.sqlite.gz").read_bytes(), raw.read_bytes()
    _replace_asset(s, "cei-store.sqlite.gz", good_store[:-9], honest=False)
    line = s.fails("--check")
    assert "differs between here and GitHub" in line and "cei-store.sqlite.gz" in line
    _replace_asset(s, "cei-store.sqlite.gz", good_store[:-9], honest=True)
    assert "checksum mismatch" in s.fails("--check")
    _replace_asset(s, "cei-store.sqlite.gz", good_store, honest=True)
    with tarfile.open(s.root / "short.tar.gz", "w:gz") as tar:      # one of the two raw files
        tar.add(s.root / "data" / "raw" / "noaa_coops" / "dataset" / "2026-12-21" / "abc.json", arcname="raw/abc.json")
    _replace_asset(s, raw.name, (s.root / "short.tar.gz").read_bytes(), honest=True)
    assert "raw files" in s.fails("--check")
    _replace_asset(s, raw.name, gzip.compress(b"not a tar file" * 100), honest=True)
    assert f"could not read {raw.name}" in s.fails("--check")
    _replace_asset(s, raw.name, good_raw, honest=True)
    s.run("--check")
