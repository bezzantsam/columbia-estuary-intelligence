"""``scripts/iee505_test_results.py``: which server it uses and when it refuses to write.

The script is loaded as a module and its command runner is replaced by a stub, so no test here
runs the suite, contacts a database or touches ``docs/iee505/TEST_RESULTS.md``: the stubbed run
writes into ``tmp_path``. Every command output below is SYNTHETIC text made for the test.
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "iee505_test_results.py"
SYNTHETIC_HEAD = "5y17he71c0000000000000000000000000000000"          # SYNTHETIC, not a commit
SYNTHETIC_PASSWORD = "SYNTHETIC-NOT-A-PASSWORD-123"                   # SYNTHETIC test value


@pytest.fixture
def script():
    spec = importlib.util.spec_from_file_location("iee505_test_results_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)            # importing runs nothing: the work is in main()
    return module


def test_the_server_comes_from_the_environment_with_the_documented_default(script):
    from .conftest import DEFAULT_ADMIN_URL, TEST_DATABASE_URL_ENV

    assert script.TEST_DATABASE_URL_ENV == TEST_DATABASE_URL_ENV == "CEI_TEST_DATABASE_URL"
    assert script.DEFAULT_TEST_DATABASE_URL == DEFAULT_ADMIN_URL
    assert script.admin_database_url({}) == DEFAULT_ADMIN_URL
    assert script.admin_database_url({TEST_DATABASE_URL_ENV: ""}) == DEFAULT_ADMIN_URL
    other = "postgresql://cei@127.0.0.1:55440/postgres"
    assert script.admin_database_url({TEST_DATABASE_URL_ENV: other}) == other


def test_no_port_or_psql_call_is_hard_coded_outside_the_default(script):
    text = SCRIPT.read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if "55432" in line]
    assert len(lines) == 3 and all("postgresql://cei@127.0.0.1:55432/postgres" in line for line in lines)
    assert "psql " not in text


@pytest.mark.parametrize("status, blocking", [
    ("", []),
    (" M docs/iee505/TEST_RESULTS.md", []),
    ("M  docs/iee505/TEST_RESULTS.md\n", []),
    (" M tests/pg/test_repo_hygiene.py", ["tests/pg/test_repo_hygiene.py"]),
    (" M docs/iee505/TEST_RESULTS.md\n?? docs/iee505/DEMO.md", ["docs/iee505/DEMO.md"]),
    ("R  docs/a.md -> docs/iee505/TEST_RESULTS.md", []),
    ("R  docs/iee505/TEST_RESULTS.md -> docs/b.md\nA  src/x.py", ["docs/b.md", "src/x.py"]),
    ('?? "docs/iee505/TEST RESULTS.md"', ["docs/iee505/TEST RESULTS.md"]),
    (" M docs/iee505/TEST_RESULTS.md.bak", ["docs/iee505/TEST_RESULTS.md.bak"]),
])
def test_only_the_results_file_itself_may_be_changed(script, status, blocking):
    assert script.blocking_paths(status) == blocking


class _Runner:
    """Stub for the script's ``sh`` and ``py``: canned SYNTHETIC output, and a log of what was asked."""

    def __init__(self, status: str):
        self.status = status
        self.commands: list[str] = []
        self.environments: list[dict] = []

    def sh(self, cmd, env=None):
        self.commands.append(cmd)
        self.environments.append(dict(env or {}))
        if cmd.startswith("git status"):
            return 0, self.status
        if cmd.startswith("git rev-parse HEAD"):
            return 0, SYNTHETIC_HEAD
        if cmd.startswith("git rev-parse --abbrev-ref"):
            return 0, "synthetic-branch"
        if "-v |" in cmd:
            return 0, "tests/pg/synthetic_a.py 3 2 1 0\ntests/pg/synthetic_b.py 4 4 0 0"
        if "grep -cE" in cmd:
            return 0, "0"
        if "pytest" in cmd:
            return 0, "SYNTHETIC pytest output: 7 passed"
        return 0, "SYNTHETIC output"

    def py(self, code, *args, env=None):
        self.commands.append("py " + " ".join(args))
        self.environments.append(dict(env or {}))
        if not args:
            return 0, "db.synthetic.invalid:6543"
        if args[0] == "select version()":
            return 0, "PostgreSQL 99.9 SYNTHETIC"
        return 0, "postgres"


def _stubbed(script, monkeypatch, tmp_path, status: str) -> _Runner:
    runner = _Runner(status)
    monkeypatch.setattr(script, "sh", runner.sh)
    monkeypatch.setattr(script, "py", runner.py)
    monkeypatch.setattr(script, "ROOT", tmp_path)          # a write can only land in tmp_path
    (tmp_path / "docs" / "iee505").mkdir(parents=True)
    return runner


@pytest.mark.parametrize("status", [" M src/estuary_intelligence/pg/query.py",
                                    " M docs/iee505/TEST_RESULTS.md\n?? db/migrations/0007_synthetic.sql"])
def test_a_dirty_tree_is_refused_before_anything_runs(script, monkeypatch, tmp_path, capsys, status):
    runner = _stubbed(script, monkeypatch, tmp_path, status)
    assert script.main() == 2
    assert runner.commands == ["git status --short"]       # no test run, no query
    assert not (tmp_path / script.RESULTS_FILE).exists()
    message = capsys.readouterr().err
    assert "NOT WRITTEN" in message and status.splitlines()[-1][3:] in message


def test_a_clean_tree_records_the_commit_under_test_and_the_server_without_its_url(script, monkeypatch, tmp_path,
                                                                                    capsys):
    url = f"postgresql://cei:{SYNTHETIC_PASSWORD}@db.synthetic.invalid:6543/postgres"
    monkeypatch.setenv(script.TEST_DATABASE_URL_ENV, url)
    runner = _stubbed(script, monkeypatch, tmp_path, " M docs/iee505/TEST_RESULTS.md")
    assert script.main() == 0
    written = (tmp_path / script.RESULTS_FILE).read_text(encoding="utf-8")
    assert f"| Commit under test (`git rev-parse HEAD`) | `{SYNTHETIC_HEAD}` |" in written
    assert "clean working tree of that commit" in written
    assert "db.synthetic.invalid:6543" in written and "55432/postgres`). The tests create" in written
    assert "127.0.0.1:55432, local cluster" not in written and "psql" not in written
    assert SYNTHETIC_PASSWORD not in written and url not in written
    assert SYNTHETIC_PASSWORD not in capsys.readouterr().err
    assert all(SYNTHETIC_PASSWORD not in command for command in runner.commands)       # never on a command line
    with_server = [env for command, env in zip(runner.commands, runner.environments)
                   if command.startswith("py ") or ("-m pytest" in command and env.get(script.TEST_DATABASE_URL_ENV)
                                                    != script.NODB)]
    assert with_server and all(env == {script.TEST_DATABASE_URL_ENV: url} for env in with_server)
    assert "| **Total** | 7 | 6 | 1 | 0 |" in written


def test_the_text_around_the_output_names_documents_that_exist_and_counts_no_skip(script, monkeypatch, tmp_path):
    """The output blocks are current by construction. The prose between them is not, so it states no count."""
    _stubbed(script, monkeypatch, tmp_path, "")
    assert script.main() == 0
    written = (tmp_path / script.RESULTS_FILE).read_text(encoding="utf-8")
    named = set(re.findall(r"`(docs/iee505/[\w./\-]+\.md)`", written))
    assert "docs/iee505/TRACEABILITY.md" in named
    assert [name for name in sorted(named) if not (REPO_ROOT / name).is_file()] == []
    assert not re.search(r"thirteen|fourteen|14th|one more result", written, re.IGNORECASE)


def test_the_counts_per_file_cover_every_test_file_that_the_matrix_cites(script, monkeypatch, tmp_path):
    """A requirement whose test file is not listed would have no recorded result of its own."""
    runner = _stubbed(script, monkeypatch, tmp_path, "")
    assert script.main() == 0
    written = (tmp_path / script.RESULTS_FILE).read_text(encoding="utf-8")
    listed, = re.findall(r"^\.venv/bin/python -m pytest (.+) -v$", written, re.MULTILINE)
    assert any(f"-m pytest {listed} -v" in command for command in runner.commands)      # the text is what ran
    matrix = (REPO_ROOT / "docs" / "iee505" / "TRACEABILITY.md").read_text(encoding="utf-8")
    cited = set(re.findall(r"`(tests/[\w/]+\.py)::", matrix))
    assert len(cited) >= 10
    assert [name for name in sorted(cited) if not name.startswith(tuple(listed.split()))] == []


def test_a_tree_changed_by_the_runs_is_not_written(script, monkeypatch, tmp_path):
    runner = _stubbed(script, monkeypatch, tmp_path, "")
    calls = {"n": 0}
    original = runner.sh

    def sh(cmd, env=None):
        if cmd.startswith("git status"):
            calls["n"] += 1
            return 0, ("" if calls["n"] == 1 else "?? results/synthetic_leftover.txt")
        return original(cmd, env)

    monkeypatch.setattr(script, "sh", sh)
    with pytest.raises(AssertionError, match="changed the working tree"):
        script.main()
    assert not (tmp_path / script.RESULTS_FILE).exists()


def test_the_host_and_port_snippet_prints_no_credential(script, monkeypatch):
    """The one piece run for real: a subprocess that parses a SYNTHETIC URL and connects to nothing."""
    pytest.importorskip("psycopg")
    monkeypatch.setattr(script, "PY", sys.executable)         # CI has no .venv
    url = f"postgresql://cei:{SYNTHETIC_PASSWORD}@db.synthetic.invalid:6543/postgres"
    code, text = script.py(script._WHERE, env={script.TEST_DATABASE_URL_ENV: url})
    assert (code, text) == (0, "db.synthetic.invalid:6543")
