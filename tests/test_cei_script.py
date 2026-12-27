"""scripts/cei, run for real with bash against stand-ins for the programs it starts.

The stand-ins (Python, pg_local.sh, psql, curl, open) write each command they are given to calls.txt
and exit with the code the test chose. PATH holds only a folder made here: no database, no network
and no browser is within reach. The stand-in for the API is a process that only waits, so that
stopping it, and leaving other processes alone, is tested on real processes.
"""
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import time

import pytest

from estuary_intelligence.pg.api import DEFAULT_PORT

BASH = "/bin/bash" if Path("/bin/bash").exists() else shutil.which("bash")     # on a Mac this is bash 3.2
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "cei"
PG_LOCAL = SCRIPT.with_name("pg_local.sh")
TOOLS = ("cat", "cksum", "cp", "dirname", "find", "grep", "mkdir", "mktemp", "nohup", "ps", "rm", "sed", "sleep", "sort",
         "tail", "tr", "xargs")
FAKE_PYTHON = """#!/bin/sh
case "$*" in
  "-c import sys"*) exit 0 ;;                                   # is it new enough?
  "-c import psycopg"*) test -f installed; exit ;;
  "-m pip --version"*) exit 0 ;;
  "-m pip install"*) step=pip; : > installed ;;
  "-m venv .venv") step=venv; mkdir -p .venv/bin; cp bin/python3 .venv/bin/python ;;
  "scripts/store_release.py restore"*) step=restore; mkdir -p data/processed; echo sample > data/processed/cei.sqlite ;;
  "-m estuary_intelligence.pg load-scenes results/first_scenes") step=load-scenes ;;
  "-m estuary_intelligence.pg copy-sqlite --sqlite data/processed/cei.sqlite") step=copy-sqlite ;;
  "-m estuary_intelligence.pg validate --records-dir results/first_scenes") step=validate ;;
  "-m estuary_intelligence.pg validate"*) step="without the record files: $*" ;;
  "-m estuary_intelligence.pg "*) step=$3 ;;
  "-m estuary_intelligence.ingest dashboard") step=dashboard; mkdir -p outputs/dashboard
     echo page > outputs/dashboard/index.html ;;
  *) step="unexpected: $*" ;;
esac
echo "$step" >> calls.txt
echo "$CEI_DATABASE_URL" > url.txt
echo "${PYTHONPATH:-}" > pythonpath.txt
cat "$step.err" >&2 2>/dev/null
cat "$step.out" 2>/dev/null
test ! -f "$step.exit" || exit "$(cat "$step.exit")"
if [ "$step" = serve ]; then test -f mute || : > answers; while :; do sleep 0.2; done; fi
exit 0
"""
FAKE_PG_LOCAL = """#!/bin/sh
case "$1" in
  status) test ! -f status.exit || { echo "pg_local: 'pg_ctl' not found on PATH" >&2; exit "$(cat status.exit)"; }
     test -f .pgdata/postmaster.pid || exit 3 ;;
  url) echo "postgresql://cei@127.0.0.1:${CEI_PG_PORT:-55432}/cei" ;;
  *) echo "pg $1" >> calls.txt
     test ! -f "pg.exit" || { echo "pg_local: server did not start; see server.log" >&2; exit 1; }
     mkdir -p .pgdata
     if [ "$1" = start ]; then printf '1\\n2\\n3\\n%s\\n' "${CEI_PG_PORT:-55432}" > .pgdata/postmaster.pid
     else rm .pgdata/postmaster.pid; fi ;;
esac
"""
FAKE_PSQL = """#!/bin/sh
cat psql.out        # a missing file is a query that fails
"""
# Health is ok from the moment the API runs until the test removes "answers". A download gets some text.
FAKE_CURL = """#!/bin/sh
for a in "$@"; do last=$a; done
case "$last" in
  */health) test -f answers && echo '{"status":"ok","api_version":"1"}' ;;
  */app) test -f app ;;
  https://github.com/*) echo "download ${last##*/}" >> calls.txt
     test ! -f offline || { echo "curl: (6) Could not resolve host: github.com" >&2; exit 6; }
     while [ "$1" != -o ]; do shift; done; echo data > "$2" ;;
  *) echo "unexpected curl $*" >> calls.txt; exit 1 ;;
esac
"""
FAKE_OPEN = """#!/bin/sh
echo "open $1" >> calls.txt
"""
SETUP = ["venv", "pip"]
LOAD = ["pg start", "migrate", "load-scenes"]
FROM_STORE = ["copy-sqlite", "dashboard"]
SERVE = ["validate", "serve"]

pytestmark = pytest.mark.skipif(BASH is None, reason="scripts/cei needs bash, which is not installed here")


def program(repo: Path, name: str, text: str) -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Repo:
    """A folder that looks like a fresh clone, and the environment the script runs in."""

    def __init__(self, path: Path):
        self.path = path
        program(path, "scripts/cei", SCRIPT.read_text())
        program(path, "scripts/pg_local.sh", FAKE_PG_LOCAL)
        for name, text in (("python3", FAKE_PYTHON), ("psql", FAKE_PSQL), ("curl", FAKE_CURL), ("open", FAKE_OPEN)):
            program(path, f"bin/{name}", text)
        for name in ("initdb", "pg_ctl", "createdb", "zstd"):
            program(path, f"bin/{name}", "#!/bin/sh\n")
        for tool in TOOLS:
            (path / "bin" / tool).symlink_to(shutil.which(tool))
        (path / "src" / "estuary_intelligence").mkdir(parents=True)
        (path / "src" / "estuary_intelligence" / "code.py").write_text("one = 1\n")
        (path / "psql.out").write_text("30|65,728|2026-12-19 23:54 UTC|172\n")
        self.env = {"HOME": str(path), "PATH": str(path / "bin"), "CEI_NO_OPEN": "1",
                    "CEI_PG_PORT": str(free_port()), "CEI_API_PORT": str(free_port())}

    def cei(self, *words: str, **env):
        """Run it from another folder; a variable given as None is unset."""
        full = {k: v for k, v in {**self.env, **env}.items() if v is not None}
        (self.path / "elsewhere").mkdir(exist_ok=True)
        done = subprocess.run([BASH, str(self.path / "scripts" / "cei"), *words], capture_output=True, text=True,
                              timeout=60, cwd=self.path / "elsewhere", env=full)
        assert "Traceback" not in done.stdout + done.stderr
        assert "line " not in done.stderr, "an error of bash itself: " + done.stderr
        return done

    def steps(self) -> list[str]:
        """What was called since the last time this was asked."""
        path = self.path / "calls.txt"
        lines = path.read_text().splitlines() if path.exists() else []
        path.unlink(missing_ok=True)
        return lines

    def store(self, text: str = "real readings") -> Path:
        path = self.path / "data" / "processed" / "cei.sqlite"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    @property
    def pid_file(self) -> Path:
        return self.path / "outputs" / "run" / "api.pid"

    def api_pid(self) -> int:
        return int(self.pid_file.read_text().splitlines()[0])


@pytest.fixture
def repo(tmp_path):
    made = Repo(tmp_path)
    pids = []
    real_cei = made.cei

    def cei(*words, **env):
        done = real_cei(*words, **env)
        if made.pid_file.exists():
            pids.append(made.api_pid())
        return done

    made.cei = cei
    yield made
    for pid in set(pids):
        command = subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "command="], capture_output=True, text=True).stdout
        if str(tmp_path) in command or ".venv/bin/python -m estuary_intelligence.pg serve" in command:
            os.kill(pid, signal.SIGKILL)


def alive(pid: int) -> bool:
    """Running, not merely waiting to be collected by its parent."""
    state = subprocess.run(["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


def one_line(done) -> str:
    """The failure: exactly one line on stderr, and a non-zero exit."""
    assert done.returncode != 0
    (line,) = done.stderr.splitlines()
    assert line.startswith("cei: ")
    return line


# ------------------------------------------------------------------ start

def test_a_fresh_clone_with_a_store_runs_every_step_in_order(repo):
    repo.store()
    done = repo.cei("start")
    assert (done.returncode, done.stderr) == (0, "")
    assert repo.steps() == SETUP + LOAD + FROM_STORE + SERVE
    assert (repo.path / "url.txt").read_text().strip().endswith(f":{repo.env['CEI_PG_PORT']}/cei")
    said = done.stdout
    assert "10 minutes" in said and said.index("10 minutes") < said.index("Checking the stored data")
    for fact in (f"http://127.0.0.1:{repo.env['CEI_API_PORT']}/", "30", "65,728", "2026-12-19 23:54 UTC (7 days ago)", "none"):
        assert fact in said
    assert alive(repo.api_pid())


def test_without_a_store_the_scenes_alone_are_enough_and_sample_is_named_once(repo):
    done = repo.cei("start")
    assert done.returncode == 0
    assert repo.steps() == SETUP + LOAD + SERVE
    assert sum("scripts/cei sample" in line for line in done.stdout.splitlines()) == 1


@pytest.mark.parametrize("step", ["venv", "pip", "migrate", "load-scenes", "copy-sqlite", "dashboard", "validate"])
def test_start_stops_at_the_first_failure_with_one_plain_line(repo, step):
    repo.store()
    (repo.path / f"{step}.exit").write_text("1")
    (repo.path / f"{step}.err").write_text('Traceback (most recent call last):\n  File "x"\nOSError: disk is full\n')
    line = one_line(repo.cei("start"))
    assert "OSError: disk is full" in line and "Correct that" not in line
    assert "scripts/cei start again. If it fails again, show outputs/run/start.log to whoever helps you" in line
    everything = SETUP + LOAD + FROM_STORE + SERVE
    assert repo.steps() == everything[:everything.index(step) + 1]
    assert not repo.pid_file.exists()


def test_a_python_environment_that_cannot_be_repaired_is_to_be_renamed(repo):
    (repo.path / "venv.exit").write_text("1")
    assert f'mv "{repo.path}/.venv" "{repo.path}/.venv-old"' in one_line(repo.cei("start"))


def test_a_database_that_does_not_start_stops_everything(repo):
    (repo.path / "pg.exit").write_text("1")
    line = one_line(repo.cei("start"))
    assert "server did not start" in line and "Restart the computer" in line
    assert repo.steps() == SETUP + ["pg start"]


def test_a_step_that_fails_without_a_word_does_not_quote_the_step_before(repo):
    (repo.path / "migrate.out").write_text("schema is up to date\n")
    (repo.path / "load-scenes.exit").write_text("1")
    line = one_line(repo.cei("start"))
    assert "schema is up to date" not in line and "no reason" in line


def test_an_environment_without_the_database_driver_gets_it_and_is_not_made_again(repo):
    program(repo.path, ".venv/bin/python", FAKE_PYTHON)
    assert repo.cei("start").returncode == 0
    assert repo.steps() == ["pip"] + LOAD + SERVE


@pytest.mark.parametrize("word", ["start", "sample"])
def test_a_python_that_is_too_old_is_said(repo, word):
    program(repo.path, "bin/python3", "#!/bin/sh\nexit 1\n")
    assert "Python 3.11 or newer" in one_line(repo.cei(word))
    assert repo.steps() == []


@pytest.mark.parametrize("version, accepted", [((3, 10, 14), False), ((3, 11, 0), True)])
def test_the_oldest_python_is_3_11(repo, version, accepted):
    """The question is answered by a real Python that is told to be of this version."""
    real = f"""exec '{sys.executable}' -c 'import sys; sys.version_info = {version}; exec(sys.argv[1])' "$2" ;;"""
    first = '"-c import sys"*) '
    assert first + "exit 0 ;;" in FAKE_PYTHON
    program(repo.path, "bin/python3", FAKE_PYTHON.replace(first + "exit 0 ;;", first + real))
    assert (repo.cei("start").returncode == 0) is accepted
    assert (repo.steps()[:1] == ["venv"]) is accepted


def test_missing_postgresql_is_said_before_anything_is_installed(repo):
    (repo.path / "bin" / "initdb").unlink()
    assert "brew install postgresql@17" in one_line(repo.cei("start"))
    assert repo.steps() == []


def test_progress_of_the_copy_is_shown_and_rows_left_out_become_a_warning(repo):
    repo.store()
    (repo.path / "copy-sqlite.err").write_text(
        "ndbc: 5000/9000 rows read, 5000 written\nndbc: 9000/9000 rows read, 8999 written\n"
        "NOTE: 1 row(s) were not copied; see unknown_vocabulary / invalid in the report.\n")
    (repo.path / "validate.out").write_text(
        "PASS  a_check    offending=0  x\nWARN  odd_values    offending=3  y\n2 checks: 1 passed, 1 warning(s), 0 failed\n")
    said = repo.cei("start").stdout
    assert "ndbc: 9000/9000 rows read" in said
    assert "ndbc: 5000/9000" not in said                 # not a terminal: only the end of each source
    assert "1 row(s) were not copied" in said and "odd_values" in said


@pytest.mark.parametrize("store", [True, False])
def test_a_scene_that_needs_a_new_review_is_a_warning_with_or_without_a_store(repo, store):
    if store:
        repo.store()
        (repo.path / "copy-sqlite.err").write_text("NOTE: 1 row(s) were not copied.\n")
    (repo.path / "load-scenes.out").write_text("run 1: 30 record file(s) read, 30 scene(s) loaded\n")
    (repo.path / "load-scenes.err").write_text(
        "NOTE: 1 scene(s) need a new review, because the record changed: S2A_ONE.\n"
        "NOTE: 1 review(s) are only in this database: S2A_TWO.\n")
    done = repo.cei("start")
    assert done.returncode == 0
    lines = done.stdout.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("  Warnings        1 scene(s) need a new review"))
    shown = [line.strip() for line in lines[at + 1:-1]]                 # one line each, below one another
    assert shown == ["1 review(s) are only in this database: S2A_TWO."] + ["1 row(s) were not copied."] * store


def checks_that_fail(repo: Repo, *names: str) -> None:
    """The answer of ``validate`` when these checks fail; its real lines are in tests/pg/test_validate.py."""
    (repo.path / "validate.exit").write_text("1")
    (repo.path / "validate.out").write_text(
        "PASS  a_check    offending=0  x\n" + "".join(f"FAIL  {name}    offending=1  y\n" for name in names)
        + "NOTE: 1 scene(s) differ from their record file: SYNTHETIC_ONE. Load it again: load-scenes outputs/one\n"
        + f"19 checks: {19 - len(names)} passed, 0 warning(s), {len(names)} failed\nFAILED: {', '.join(names)}\n")


@pytest.mark.parametrize("names", [["record_files_vs_scenes"], ["record_files_vs_scenes", "record_condition_values"]])
def test_a_scene_without_its_record_file_is_a_warning_with_the_way_out(repo, names):
    checks_that_fail(repo, *names)
    done = repo.cei("start")
    assert done.returncode == 0, done.stderr
    assert repo.steps() == SETUP + LOAD + SERVE
    closing = done.stdout[done.stdout.index("Columbia Estuary Intelligence is running."):]
    assert "Warnings        1 scene(s) differ from their record file: SYNTHETIC_ONE. Load it again: load-scenes outputs/one" in closing
    assert " ".join(names) in closing and "start again" not in done.stdout


@pytest.mark.parametrize("names", [["orphan_run_references"], ["record_files_vs_scenes", "orphan_run_references"],
                                   ["orphan_run_references", "record_files_vs_scenes"]])
def test_a_broken_rule_of_the_database_still_stops_the_start(repo, names):
    checks_that_fail(repo, *names)
    line = one_line(repo.cei("start"))
    assert ", ".join(names) in line and "section 5" in line
    assert "start again" not in line                       # the same rows would be found again
    assert repo.steps() == SETUP + LOAD + ["validate"]


# ------------------------------------------------------------------ start, again

def test_a_second_start_refreshes_the_data_and_leaves_a_healthy_server_alone(repo):
    repo.store()
    repo.cei("start")
    first = repo.api_pid()
    repo.steps()
    done = repo.cei("start", CEI_PG_PORT=None, CEI_API_PORT=None)      # it still knows its own ports
    assert done.returncode == 0
    assert repo.steps() == LOAD + ["copy-sqlite", "validate"]          # the page is newer than the store
    assert repo.api_pid() == first and alive(first)
    assert f"127.0.0.1:{repo.env['CEI_API_PORT']}/" in done.stdout


def test_the_dashboard_is_built_again_only_when_the_store_is_newer(repo):
    store = repo.store()
    repo.cei("start")
    repo.steps()
    later = time.time() + 60
    os.utime(store, (later, later))
    repo.cei("start")
    assert repo.steps() == LOAD + FROM_STORE + ["validate"]


@pytest.mark.parametrize("change", ["code", "address", "sick", "dead"])
def test_the_server_is_started_again_when_it_has_to_be(repo, change):
    repo.cei("start")
    first = repo.api_pid()
    repo.steps()
    env = {}
    if change == "code":
        (repo.path / "src" / "estuary_intelligence" / "code.py").write_text("one = 2\n")
    elif change == "address":
        env = {"CEI_API_PORT": str(free_port())}
    elif change == "dead":
        os.kill(first, signal.SIGKILL)
    else:
        (repo.path / "answers").unlink()                # it runs but does not answer; a new one will
    assert repo.cei("start", **env).returncode == 0
    assert repo.steps() == LOAD + SERVE
    assert repo.api_pid() != first and alive(repo.api_pid()) and not alive(first)


def test_a_server_that_ends_at_once_is_reported_with_its_own_words(repo):
    (repo.path / "serve.exit").write_text("1")
    (repo.path / "serve.err").write_text("API NOT STARTED: could not bind 127.0.0.1:1 (OSError)\n")
    line = one_line(repo.cei("start"))
    assert "API NOT STARTED: could not bind" in line and "show outputs/run/api.log to whoever helps you" in line


def test_a_server_that_never_answers_is_a_failure(repo):
    text = SCRIPT.read_text()
    assert text.count("SECONDS + 60") == 1
    program(repo.path, "scripts/cei", text.replace("SECONDS + 60", "SECONDS + 1"))      # the same, without the wait
    (repo.path / "mute").touch()
    line = one_line(repo.cei("start"))
    assert "no answer after 60 seconds" in line and "outputs/run/api.log" in line


def test_the_code_of_this_folder_is_used_wherever_the_package_was_installed_from(repo):
    assert repo.cei("start", PYTHONPATH="/somewhere/else").returncode == 0
    assert (repo.path / "pythonpath.txt").read_text() == "src\n"


def test_counts_that_cannot_be_read_are_no_success(repo):
    repo.cei("start")
    (repo.path / "psql.out").unlink()
    done = repo.cei("start")
    assert "the database does not answer" in one_line(done) and "show .pgdata/server.log" in done.stderr
    done = repo.cei("status")
    assert "not everything runs" in one_line(done) and "cannot be read" in done.stdout


# ------------------------------------------------------------------ other people's ports and processes

@pytest.mark.parametrize("name", ["CEI_API_PORT", "CEI_PG_PORT"])
def test_a_port_in_use_by_another_program_is_named_before_anything_runs(repo, name):
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = str(other.getsockname()[1])
        line = one_line(repo.cei("start", **{name: port}))
    assert port in line and f"{name}=" in line
    assert repo.steps() == []


def test_a_taken_new_port_does_not_cost_the_running_server(repo):
    repo.cei("start")
    first = repo.api_pid()
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        one_line(repo.cei("start", CEI_API_PORT=str(other.getsockname()[1])))
    assert alive(first)


def test_the_database_is_not_looked_for_on_a_port_that_is_not_its_own(repo):
    """Otherwise a second clone would load its data into the first one's database."""
    repo.cei("start")
    repo.steps()
    line = one_line(repo.cei("start", CEI_PG_PORT=str(free_port())))
    assert repo.env["CEI_PG_PORT"] in line and "scripts/cei stop" in line
    assert repo.steps() == []


@pytest.mark.parametrize("same_start", [False, True], ids=["another-start-time", "another-program"])
def test_a_recorded_number_that_now_belongs_to_another_program_is_left_alone(repo, same_start):
    repo.cei("start")
    ours = repo.api_pid()
    _, started, *rest = repo.pid_file.read_text().splitlines()
    words = ["sleep", "60"] if same_start else [BASH, "-c", "sleep 60; : estuary_intelligence.pg serve"]
    other = subprocess.Popen(words)
    try:
        if same_start:
            started = " ".join(subprocess.run(["ps", "-p", str(other.pid), "-o", "lstart="], capture_output=True, text=True,
                                              env={**os.environ, "TZ": "UTC", "LC_ALL": "C"}).stdout.split())
        else:
            started = "Thu Jan 1 00:00:00 2026"
        repo.pid_file.write_text("\n".join([str(other.pid), started, *rest]) + "\n")
        assert repo.cei("status").returncode == 1
        assert repo.cei("stop").returncode == 0
        assert other.poll() is None
    finally:
        other.kill()
        other.wait()
        os.kill(ours, signal.SIGKILL)


# ------------------------------------------------------------------ stop and status

def test_stop_ends_the_server_and_the_database_and_keeps_the_data(repo):
    store = repo.store()
    repo.cei("start")
    pid = repo.api_pid()
    repo.steps()
    done = repo.cei("stop", CEI_PG_PORT=None, CEI_API_PORT=None)
    assert (done.returncode, done.stderr) == (0, "")
    assert repo.steps() == ["pg stop"]
    assert not alive(pid) and not repo.pid_file.exists()
    assert store.read_text() == "real readings" and (repo.path / ".pgdata").is_dir()
    again = repo.cei("stop")
    assert again.returncode == 0 and "not running" in again.stdout
    assert repo.steps() == []


@pytest.mark.parametrize("command", ["stop", "status", "start"])
def test_only_exit_3_of_pg_local_means_that_the_database_does_not_run(repo, command):
    repo.cei("start")
    repo.steps()
    (repo.path / "status.exit").write_text("127")               # for example: pg_ctl is not on this terminal's PATH
    done = repo.cei(command)
    line = one_line(done)
    assert "'pg_ctl' not found" in line and f"scripts/cei {command} again" in line
    assert "not running" not in done.stdout + done.stderr
    assert repo.steps() == []


def test_a_database_that_does_not_stop_is_no_success(repo):
    repo.cei("start")
    (repo.path / "pg.exit").write_text("1")
    line = one_line(repo.cei("stop"))
    assert "Database: stopping" in line and "scripts/cei stop again" in line and "outputs/run/stop.log" in line


def test_status_is_zero_only_when_healthy_and_changes_nothing(repo):
    before = sorted(p.name for p in repo.path.iterdir()) + ["elsewhere"]
    done = repo.cei("status")
    line = one_line(done)
    assert "scripts/cei start" in line and "wait for it" in line      # a first start copies for minutes
    assert sorted(p.name for p in repo.path.iterdir()) == sorted(before)
    repo.cei("start")
    repo.steps()
    done = repo.cei("status", CEI_PG_PORT=None, CEI_API_PORT=None)
    assert (done.returncode, done.stderr) == (0, "")
    for fact in (f"127.0.0.1:{repo.env['CEI_API_PORT']}/", "30", "65,728", "(7 days ago)"):
        assert fact in done.stdout
    (repo.path / "answers").unlink()
    assert repo.cei("status").returncode == 1
    assert repo.steps() == []


def test_status_sees_that_the_server_is_gone(repo):
    repo.cei("start")
    os.kill(repo.api_pid(), signal.SIGKILL)
    assert repo.cei("status").returncode == 1


@pytest.mark.parametrize("hours, text", [("0", "less than an hour ago"), ("5", "5 hours ago"), ("72", "3 days ago")])
def test_the_age_of_the_newest_reading_is_in_plain_words(repo, hours, text):
    (repo.path / "psql.out").write_text(f"30|1|2026-12-19 23:54 UTC|{hours}\n")
    assert text in repo.cei("start").stdout


def test_no_reading_yet_is_said_and_is_no_error(repo):
    (repo.path / "psql.out").write_text("30|0||\n")
    done = repo.cei("start")
    assert done.returncode == 0 and "none yet" in done.stdout


# ------------------------------------------------------------------ pg_local.sh: is it really our database?

@pytest.mark.parametrize("command, folder, running", [
    ("/usr/bin/postgres -D {pgdata} -p 55432 -h 127.0.0.1", "{pgdata}", True),
    ("/usr/bin/postgres -D {link} -p 55432 -h 127.0.0.1", "{link}", True),       # started by another name of the folder
    ("sleep 90", "{pgdata}", False),
    ("less notes about postgres", "{pgdata}", False),
    ("/usr/bin/postgres -D {pgdata}-other -p 55432", "{pgdata}", False),
    ("/usr/bin/postgres -D {other} -p 55432", "{other}", False),                 # .pgdata was copied with its pid file
    ("", "{pgdata}", False),
], ids=["ours", "ours-by-a-link", "sleep", "less", "longer-name", "copied-folder", "gone"])
def test_a_left_over_pid_file_does_not_make_another_program_our_database(tmp_path, command, folder, running):
    """Everything here is made up: the number, ps and pg_ctl. No process is looked at or signalled."""
    repo = tmp_path / "repo"
    names = {"pgdata": repo.resolve() / ".pgdata", "link": tmp_path / "link" / ".pgdata", "other": tmp_path / "other"}
    program(repo, "scripts/pg_local.sh", PG_LOCAL.read_text())
    for made in (names["pgdata"], names["other"]):
        made.mkdir()
    (tmp_path / "link").symlink_to(repo)
    (names["pgdata"] / "PG_VERSION").write_text("17\n")
    (names["pgdata"] / "postmaster.pid").write_text(f"4321\n{folder.format(**names)}\n1766800000\n55439\n")
    (tmp_path / "command").write_text(command.format(**names) + "\n")
    program(tmp_path, "bin/ps", f"#!/bin/sh\ncat '{tmp_path}/command'\n")
    program(tmp_path, "bin/pg_ctl", f"#!/bin/sh\necho \"$*\" >> '{tmp_path}/pg_ctl.txt'\n")
    for tool in ("cat", "dirname", "basename"):
        (tmp_path / "bin" / tool).symlink_to(shutil.which(tool))

    def pg_local(word):
        return subprocess.run([BASH, str(repo / "scripts" / "pg_local.sh"), word], capture_output=True, text=True,
                              timeout=30, env={"PATH": str(tmp_path / "bin")})
    assert pg_local("status").returncode == (0 if running else 3)
    # The address is the one it listens on, not the one a new terminal would choose: 55432 may be another copy's.
    assert f":{55439 if running else 55432}/" in pg_local("url").stdout
    assert ("127.0.0.1:55439 " in pg_local("status").stdout) is running
    assert pg_local("stop").returncode == 0
    asked = (tmp_path / "pg_ctl.txt").read_text() if (tmp_path / "pg_ctl.txt").exists() else ""
    assert (" stop" in asked) is running


# ------------------------------------------------------------------ the page

@pytest.mark.parametrize("no_open, page, opened", [(None, True, True), ("1", True, False), (None, False, False)])
def test_the_page_is_opened_only_if_it_is_there_and_wanted(repo, no_open, page, opened):
    if page:
        (repo.path / "app").touch()
    done = repo.cei("start", CEI_NO_OPEN=no_open)
    assert done.returncode == 0
    address = f"http://127.0.0.1:{repo.env['CEI_API_PORT']}/app"
    assert ([c for c in repo.steps() if c.startswith("open")] == [f"open {address}"]) is opened
    assert (address in done.stdout) is page


# ------------------------------------------------------------------ sample

def test_sample_downloads_checks_and_leaves_no_download_behind(repo):
    done = repo.cei("sample")
    assert (done.returncode, done.stderr) == (0, "")
    assert repo.steps() == ["download cei-store.sqlite.zst", "download store-manifest.json", "restore"]
    assert "scripts/cei start" in done.stdout
    assert [p.name for p in (repo.path / "outputs" / "run").iterdir()] == ["sample.log"]


def test_sample_never_touches_an_existing_store(repo):
    store = repo.store()
    assert "data/processed/cei.sqlite" in one_line(repo.cei("sample"))
    assert repo.steps() == []
    assert store.read_text() == "real readings"


def test_sample_without_zstd_or_without_a_network_says_what_to_do(repo):
    (repo.path / "offline").touch()
    line = one_line(repo.cei("sample"))
    assert "Could not resolve host" in line and "internet" in line
    assert repo.steps() == ["download cei-store.sqlite.zst"]
    (repo.path / "bin" / "zstd").unlink()
    assert "brew install zstd" in one_line(repo.cei("sample"))
    assert repo.steps() == []


# ------------------------------------------------------------------ the script itself

def test_the_default_port_is_the_one_of_the_api():
    assert f"CEI_API_PORT:-{DEFAULT_PORT}}}" in SCRIPT.read_text()


@pytest.mark.parametrize("words", [(), ("restart",), ("start", "now")])
def test_anything_else_shows_the_usage(repo, words):
    done = repo.cei(*words)
    assert done.returncode == 2 and "start|stop|status|sample" in done.stderr
    assert repo.steps() == []


@pytest.mark.parametrize("word", ["status", "stop", "start", "reset"])
@pytest.mark.parametrize("project, written", [
    ("jos\u00e9", "/Users/josM-CM-)/.pgdata"),      # how ps writes the accent without a UTF-8 locale
    ("plain", ".pgdata"),                           # started by hand: pg_ctl -D .pgdata start
], ids=["accent", "relative"])
def test_a_postgres_that_may_be_ours_is_never_called_stopped(tmp_path, project, written, word):
    """'Not running' would let reset delete the folder under a running server."""
    repo = tmp_path / project
    program(repo, "scripts/pg_local.sh", PG_LOCAL.read_text())
    data = repo.resolve() / ".pgdata"
    data.mkdir()
    (data / "PG_VERSION").write_text("17\n")
    (data / "postmaster.pid").write_text(f"4321\n{data}\n")
    for name in ("pg_ctl", "initdb", "psql", "createdb"):
        program(repo, f"bin/{name}", f"#!/bin/sh\necho {name} >>'{tmp_path}/calls.txt'\n")
    program(repo, "bin/ps", f"#!/bin/sh\necho '/opt/pg/bin/postgres -D {written} -p 55432'\n")
    done = subprocess.run([BASH, str(repo / "scripts" / "pg_local.sh"), word], capture_output=True, text=True,
                          env={"PATH": f"{repo / 'bin'}:/usr/bin:/bin"}, timeout=30)
    assert done.returncode == 1 and "cannot tell" in done.stderr
    assert (data / "PG_VERSION").exists() and not (tmp_path / "calls.txt").exists()
