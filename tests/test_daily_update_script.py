"""scripts/daily_update.sh, run for real with zsh against a stand-in for the project's Python.

The stand-in records each command it is given and exits with the code the test chose, so these
tests check the script's own behaviour: what it runs, what it logs and how it exits.
"""
from pathlib import Path
import shutil
import subprocess

import pytest

ZSH = shutil.which("zsh")
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "daily_update.sh"
FAKE_PYTHON = """#!/bin/sh
if [ "$*" = scripts/offsite_backup.py ]; then
  echo backup >> calls.txt
  echo "$PATH" > backup_path.txt
  exit {backup}
fi
echo "$3" >> calls.txt
case "$3" in
  update) exit {update} ;;
  dashboard) exit {dashboard} ;;
esac
exit 99
"""

pytestmark = pytest.mark.skipif(ZSH is None, reason="daily_update.sh needs zsh, which is not installed here")


def run_job(repo: Path, update: int, dashboard: int, backup: int = 0):
    (repo / "scripts").mkdir()
    shutil.copy(SCRIPT, repo / "scripts" / "daily_update.sh")
    python = repo / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text(FAKE_PYTHON.format(update=update, dashboard=dashboard, backup=backup))
    python.chmod(0o755)
    # The environment launchd gives a job: no Homebrew folder on PATH.
    done = subprocess.run([ZSH, str(repo / "scripts" / "daily_update.sh")], capture_output=True, text=True, timeout=30,
                          env={"HOME": str(repo), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"})
    (log,) = (repo / "outputs" / "logs").glob("update_*.log")
    return done, (repo / "calls.txt").read_text().split(), log.read_text()


def test_good_run_rebuilds_the_dashboard_and_exits_zero(tmp_path):
    done, calls, log = run_job(tmp_path, update=0, dashboard=0)
    assert calls == ["update", "dashboard", "backup"]
    assert "exit=0" in log
    assert (done.returncode, done.stderr) == (0, "")


def test_failed_source_still_rebuilds_the_dashboard_and_reports_the_failure(tmp_path):
    done, calls, log = run_job(tmp_path, update=3, dashboard=0)
    assert calls == ["update", "dashboard", "backup"]
    assert "exit=3" in log
    assert done.returncode == 3


def test_failed_dashboard_build_is_logged_and_fails_the_run(tmp_path):
    done, _, log = run_job(tmp_path, update=0, dashboard=1)
    assert "dashboard build failed" in log
    assert done.returncode != 0


def test_failed_backup_is_logged_and_fails_the_run_after_everything_else(tmp_path):
    done, calls, log = run_job(tmp_path, update=0, dashboard=0, backup=1)
    assert calls == ["update", "dashboard", "backup"]
    assert "off-site backup failed" in log
    assert done.returncode == 1


def test_backup_still_runs_when_ingest_and_dashboard_fail_and_keeps_the_first_exit_code(tmp_path):
    done, calls, _ = run_job(tmp_path, update=3, dashboard=1, backup=1)
    assert calls == ["update", "dashboard", "backup"]
    assert done.returncode == 3


def test_backup_can_find_the_homebrew_programs(tmp_path):
    run_job(tmp_path, update=0, dashboard=0)
    path = (tmp_path / "backup_path.txt").read_text().strip().split(":")
    assert "/opt/homebrew/bin" in path          # gh and zstd
    assert path[0] == "/usr/bin"                # added at the end: system programs keep priority
