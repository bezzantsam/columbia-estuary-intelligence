"""scripts/daily_update.sh, run for real with zsh against stand-ins for the programs it starts.

The stand-in for the project's Python records each command it is given, prints what the test chose
and exits with the code the test chose. PATH holds only a folder made here, so the real
``osascript`` and ``caffeinate`` are out of reach and no test can show a notification.
"""
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time

import pytest

ZSH = shutil.which("zsh")
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "daily_update.sh"
TOOLS = ("mkdir", "date", "sed", "tail", "sleep", "cat", "seq")
FAKE_PYTHON = """#!/bin/sh
if [ "$*" = scripts/offsite_backup.py ]; then step=backup; else step=$3; fi
echo "$step" >> calls.txt
echo "$PATH" > path.txt
cat "$step.out" 2>/dev/null
exit $(cat "$step.exit")
"""
FAKE_OSASCRIPT = """#!/bin/sh
for a in "$@"; do printf '%s\\n' "$a"; done > notification.txt
"""
FAKE_CAFFEINATE = """#!/bin/sh
echo "$PPID $$ $*" > caffeinate.txt
exec sleep 60
"""
NOT_DUE = "off-site backup not due: the newest is store-2026-12-25, the next is due on 2027-01-01\n"
OISST = "[fail] erddap_oisst 2026-11-23..2026-12-25: SourceUnavailable: HTTP 404 from https://example.org\n"
REREAD = "[fail] noaa_coops 2026-10-27..2026-12-26 (weekly re-read): SourceUnavailable: HTTP 503\n"

pytestmark = pytest.mark.skipif(ZSH is None, reason="daily_update.sh needs zsh, which is not installed here")


def program(repo: Path, name: str, text: str) -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


def run_job(repo: Path, update: int = 0, dashboard: int = 0, backup: int = 0, says: str = "", backup_says: str = NOT_DUE,
            osascript: str | None = FAKE_OSASCRIPT, caffeinate: str | None = None):
    for step, code, text in (("update", update, says), ("dashboard", dashboard, ""), ("backup", backup, backup_says)):
        (repo / f"{step}.exit").write_text(str(code))
        (repo / f"{step}.out").write_text(text)
    program(repo, "scripts/daily_update.sh", SCRIPT.read_text())
    program(repo, ".venv/bin/python", FAKE_PYTHON)
    (repo / "bin").mkdir()
    for tool in TOOLS:
        (repo / "bin" / tool).symlink_to(shutil.which(tool))
    if osascript:
        program(repo, "bin/osascript", osascript)
    if caffeinate:
        program(repo, "bin/caffeinate", caffeinate)
    # Like launchd, this environment has no Homebrew folder on PATH.
    done = subprocess.run([ZSH, str(repo / "scripts" / "daily_update.sh")], capture_output=True, text=True, timeout=45,
                          env={"HOME": str(repo), "PATH": str(repo / "bin")})
    (log,) = (repo / "outputs" / "logs").glob("update_*.log")
    return done, (repo / "calls.txt").read_text().split(), log.read_text()


def notification(repo: Path) -> str | None:
    """The text of the notification, or None. Checks that it was passed as data, not as script."""
    path = repo / "notification.txt"
    if not path.exists():
        return None
    script = ["-e", "on run argv", "-e", "display notification (item 1 of argv) with title (item 2 of argv)",
              "-e", "end run"]
    lines = path.read_text().splitlines()
    assert lines[:len(script)] == script
    text, title = lines[len(script):]
    assert title == "Columbia estuary daily update failed"
    return text


def test_good_run_rebuilds_the_dashboard_and_exits_zero(tmp_path):
    done, calls, log = run_job(tmp_path)
    assert calls == ["update", "dashboard", "backup"]
    assert "exit=0" in log
    assert (done.returncode, done.stderr) == (0, "")
    assert notification(tmp_path) is None


def test_failed_source_still_rebuilds_the_dashboard_and_reports_the_failure(tmp_path):
    done, calls, log = run_job(tmp_path, update=3)
    assert calls == ["update", "dashboard", "backup"]
    assert "exit=3" in log
    assert done.returncode == 3


def test_failed_dashboard_build_is_logged_and_fails_the_run(tmp_path):
    done, _, log = run_job(tmp_path, dashboard=1)
    assert "dashboard build failed" in log
    assert done.returncode != 0


def test_failed_backup_is_logged_and_fails_the_run_after_everything_else(tmp_path):
    done, calls, log = run_job(tmp_path, backup=1)
    assert calls == ["update", "dashboard", "backup"]
    assert "off-site backup failed" in log
    assert done.returncode == 1


def test_backup_still_runs_when_ingest_and_dashboard_fail_and_keeps_the_first_exit_code(tmp_path):
    done, calls, _ = run_job(tmp_path, update=3, dashboard=1, backup=1)
    assert calls == ["update", "dashboard", "backup"]
    assert done.returncode == 3


def test_backup_can_find_the_homebrew_programs(tmp_path):
    run_job(tmp_path)
    path = (tmp_path / "path.txt").read_text().strip().split(":")
    assert "/opt/homebrew/bin" in path               # gh and zstd
    assert path[0] == str(tmp_path / "bin")          # added at the end: system programs keep priority


# ------------------------------------------------------------------ telling the owner

DETAILS = " Details are in outputs/logs."


@pytest.mark.parametrize("run, text", [
    ({"update": 1, "says": OISST}, "1 source failed: erddap_oisst. Dashboard rebuilt. Backup not due."),
    ({"update": 1, "says": OISST + OISST + "[skip] ndbc has no stored data; run a backfill with --start first\n"},
     "2 sources failed: erddap_oisst, ndbc. Dashboard rebuilt. Backup not due."),
    ({"update": 1, "says": REREAD},
     "The new data is in, but the weekly re-read of older days failed for noaa_coops."
     " Dashboard rebuilt. Backup not due."),
    ({"update": 1, "says": OISST + REREAD + REREAD.replace("noaa_coops", "ndbc")},
     "1 source failed: erddap_oisst. The weekly re-read of older days failed for noaa_coops, ndbc."
     " Dashboard rebuilt. Backup not due."),
    ({"update": 1, "says": "".join(OISST.replace("erddap_oisst", f"source_{n}") for n in "abcde")},
     "5 sources failed: source_a, source_b, source_c and 2 more. Dashboard rebuilt. Backup not due."),
    ({"update": 1, "says": "Traceback (most recent call last):\n"},
     "The update stopped with an error. Dashboard rebuilt. Backup not due."),
    ({"dashboard": 1}, "All sources updated. Dashboard could not be rebuilt. Backup not due."),
    ({"backup": 1, "backup_says": "[fail] off-site backup: gh release create failed: HTTP 502\n"},
     "All sources updated. Dashboard rebuilt. Backup failed."),
    ({"update": 1, "says": OISST, "backup_says": "off-site backup store-2026-12-26 published: 5 observation rows\n"},
     "1 source failed: erddap_oisst. Dashboard rebuilt. Backup made."),
])
def test_a_failed_run_tells_the_owner_what_failed(tmp_path, run, text):
    _, _, log = run_job(tmp_path, **run)
    assert notification(tmp_path) == text + DETAILS
    assert text in log


def test_text_from_the_log_cannot_become_script_or_fill_the_notification(tmp_path):
    nasty = ('[fail] x" & (do shell script "touch owned") & " 2026-11-23..2026-12-25: bad\n'
             "[fail] $(touch owned) 2026-11-23..2026-12-25: bad\n[skip] `touch owned` has no stored data\n"
             f"[note] ndbc 2026-11-23..2026-12-25: SKIPPED\n[fail] {'a' * 5000} 2026-11-23..2026-12-25: bad\n") + OISST
    run_job(tmp_path, update=1, says=nasty)
    assert notification(tmp_path) == "1 source failed: erddap_oisst. Dashboard rebuilt. Backup not due." + DETAILS
    assert not (tmp_path / "owned").exists()


@pytest.mark.parametrize("osascript", [
    None, "#!/bin/sh\nexit 7\n", "#!/bin/sh\necho $$ > stuck.txt\ntrap '' TERM\nfor n in $(seq 60); do sleep 1; done\n",
], ids=["missing", "failing", "hanging"])
def test_the_notification_cannot_change_the_result_or_hang_the_job(tmp_path, osascript):
    started = time.monotonic()
    done, _, _ = run_job(tmp_path, update=3, says=OISST, osascript=osascript)
    assert (done.returncode, done.stdout, done.stderr) == (3, "", "")
    assert time.monotonic() - started < 30
    if (tmp_path / "stuck.txt").exists():
        with pytest.raises(ProcessLookupError):       # stopped, not left behind
            os.kill(int((tmp_path / "stuck.txt").read_text()), 0)


# ------------------------------------------------------------------ staying awake

def test_the_mac_is_kept_awake_for_this_script_only_and_does_not_hold_it_open(tmp_path):
    started = time.monotonic()
    done, _, _ = run_job(tmp_path, caffeinate=FAKE_CAFFEINATE)
    held = time.monotonic() - started
    parent, own, *arguments = (tmp_path / "caffeinate.txt").read_text().split()
    os.kill(int(own), signal.SIGKILL)                 # this stand-in ignores -w and would run on
    assert arguments == ["-i", "-w", parent]          # its parent is the script
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")
    assert held < 30                                  # the output was not kept open for its 60 s


@pytest.mark.skipif(shutil.which("caffeinate") is None, reason="caffeinate exists only on a Mac")
def test_the_real_caffeinate_ends_with_the_script(tmp_path):
    real = shutil.which("caffeinate")
    run_job(tmp_path, caffeinate=f'#!/bin/sh\necho "$$" > caffeinate.txt\nexec {real} "$@"\n')
    pid = int((tmp_path / "caffeinate.txt").read_text())
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    os.kill(pid, signal.SIGKILL)
    pytest.fail("caffeinate was still running 10 seconds after the script ended")
