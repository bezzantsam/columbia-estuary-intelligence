"""A person's scene review: the ``review`` command, and what a later ``load-scenes`` does with it.

Offline. Reviews are made in a temporary database on a scene loaded from a copy of one real
record; the notes are test text. No scene of the repository is marked as reviewed.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
import pty
import resource
import select
import shlex
import shutil
import signal
import subprocess
import sys
import termios
import threading
import time

import pytest

from estuary_intelligence.pg import api, cli, scenes, validate
from estuary_intelligence.pg.scenes import load_scene_records, review_scene
from estuary_intelligence.pg.store import PgStore, describe, iso_z

from ._readlayer_fixtures import call
from .conftest import REPO_ROOT
from .test_explorer_page_script import NODE, _node, page, run_node  # noqa: F401
from .test_plume_page_script import CASES_FILE, plume_page  # noqa: F401
from .test_scene_loader import WIND_MATCHED, _copy_scene, _json

PROVIDER = "sentinel-2-l2a"
NOTE = "TEST note: preview is clear over the river mouth"


@pytest.fixture
def record(pg_store, tmp_path):
    """The path of a copied record, loaded once. Tests may rewrite the copy."""
    path = _copy_scene(WIND_MATCHED, tmp_path / "records")
    assert load_scene_records(path, pg_store).ok
    return path


def _review(url, *arguments) -> int:
    return cli.main(["review", *arguments, "--database-url", url])


def _load(url, record) -> int:
    return cli.main(["load-scenes", str(record), "--database-url", url])


def _notes(capsys) -> list[str]:
    """The lines that scripts/cei start shows as warnings."""
    return [line for line in capsys.readouterr().err.splitlines() if line.startswith("NOTE: ")]


def _stored(conn) -> tuple:
    row = conn.execute("SELECT manual_review_status, manual_review_note, manual_reviewed_at_utc, record_sha256 "
                       "FROM cei.scene WHERE provider_scene_id = %s", (WIND_MATCHED,)).fetchone()
    conn.rollback()
    return row


def _change(path, text: str) -> str:
    """Rewrite the copied record with other content; returns the SHA-256 of the file as it was."""
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    content = _json(path)
    content["attribution"] = text
    path.write_text(json.dumps(content), encoding="utf-8")
    return before


def test_the_command_records_a_review_and_prints_what_changed(pg_url, pg_store, record, capsys):
    assert _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE) == 0
    status, note, reviewed_at, _ = _stored(pg_store.db)
    assert (status, note) == ("accepted", NOTE) and reviewed_at is not None
    database, was, now, kept = capsys.readouterr().out.splitlines()
    assert database == f"database: {describe(pg_store.db)}"
    assert WIND_MATCHED in was and "was pending" in was and "inspect the preview" in was
    assert WIND_MATCHED in now and "now accepted" in now and NOTE in now
    sha, loaded_at = pg_store.db.execute("SELECT record_sha256, loaded_at_utc FROM cei.scene").fetchone()
    assert f"record {sha[:8]}" in now and iso_z(loaded_at) in now        # which record it was
    assert "scene_reviews.jsonl" in kept and "commit" in kept and "public" in kept
    assert _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "rejected", "--note", "TEST: haze") == 0
    _, was, now, _ = capsys.readouterr().out.splitlines()
    assert "was accepted" in was and NOTE in was and "now rejected" in now


def test_loading_the_same_record_again_keeps_the_review(pg_url, pg_store, record):
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE)
    before = _stored(pg_store.db)
    report = load_scene_records(record, pg_store)
    assert _stored(pg_store.db) == before and before[0] == "accepted"
    assert report.ok and report.reviews_outdated == []


@pytest.fixture
def before_0012(database_factory):
    """A store in a database of its own, where a decision can still lack its note or time."""
    with PgStore(database_factory(True)) as store:
        store.db.execute("ALTER TABLE cei.scene DROP CONSTRAINT scene_decision_has_note_and_time")
        store.db.commit()
        yield store


def test_a_status_set_by_hand_before_0012_survives_loading_the_same_record(before_0012, tmp_path):
    store, record = before_0012, _copy_scene(WIND_MATCHED, tmp_path / "records")
    assert load_scene_records(record, store).ok
    store.db.execute("UPDATE cei.scene SET manual_review_status = 'rejected', manual_review_note = 'TEST by hand'")
    store.db.commit()
    load_scene_records(record, store)
    assert _stored(store.db)[:3] == ("rejected", "TEST by hand", None)
    for text in ("TEST: other content", "TEST: a third content"):
        _change(record, text)
        assert load_scene_records(record, store).reviews_outdated == [WIND_MATCHED]
        status, note, when, _ = _stored(store.db)
        assert status == "pending" and when is None
        assert "rejected, time not recorded" in note and note.endswith(": TEST by hand")


def test_a_decision_written_in_a_record_file_does_not_count_and_is_not_lost(pg_url, pg_store, record, capsys):
    """A record has no review time, so what it says is not a review. The scene loads as pending, with those words."""
    content = _json(record)
    content["usability"]["manual_review"] = "accepted: TEST clear"
    record.write_text(json.dumps(content), encoding="utf-8")
    for _ in range(2):
        assert _load(pg_url, record) == 0
        status, note, when, _ = _stored(pg_store.db)
        assert (status, when) == ("pending", None) and note.startswith("pending: ")
        assert "accepted: TEST clear" in note and "pg review" in note
    assert _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE) == 0
    assert _load(pg_url, record) == 0 and _stored(pg_store.db)[:2] == ("accepted", NOTE)
    capsys.readouterr()
    assert cli.main(["validate", "--records-dir", str(record.parents[1]), "--database-url", pg_url]) == 0


def test_a_changed_record_makes_the_scene_pending_and_keeps_the_earlier_review_in_the_note(
        pg_url, pg_store, record, capsys):
    """The review was of the old record: it must not count for the new one, and must not disappear."""
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE)
    reviewed_at = _stored(pg_store.db)[2]
    old_sha = _change(record, "TEST: other content")
    capsys.readouterr()
    assert _load(pg_url, record) == 0
    (line,) = _notes(capsys)
    assert "need a new review" in line and WIND_MATCHED in line
    status, note, when, sha = _stored(pg_store.db)
    assert status == "pending" and when == reviewed_at and sha != old_sha
    for part in ("the record changed after this review", "accepted", f"{reviewed_at:%Y-%m-%dT%H:%M:%SZ}", old_sha, NOTE):
        assert part in note
    # Neither the same record again nor a third one loses it.
    assert load_scene_records(record, pg_store).reviews_outdated == [WIND_MATCHED]
    _change(record, "TEST: a third content")
    load_scene_records(record, pg_store)
    assert _stored(pg_store.db)[:3] == ("pending", note, reviewed_at)
    # A new review is of the record that is stored now.
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "rejected", "--note", "TEST: cloud")
    assert load_scene_records(record, pg_store).reviews_outdated == []
    assert _stored(pg_store.db)[:2] == ("rejected", "TEST: cloud")


def test_a_scene_nobody_reviewed_follows_its_record(pg_store, record):
    content = _json(record)
    content["usability"]["manual_review"] = "pending: TEST other wording"
    record.write_text(json.dumps(content), encoding="utf-8")
    assert load_scene_records(record, pg_store).reviews_outdated == []
    assert _stored(pg_store.db)[:3] == ("pending", "pending: TEST other wording", None)


def test_pending_takes_a_review_back_and_needs_no_note(pg_url, pg_store, record):
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE)
    assert _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "pending") == 0
    assert _stored(pg_store.db)[:2] == ("pending", None)
    _change(record, "TEST: other content")
    assert load_scene_records(record, pg_store).reviews_outdated == []       # no words that could mislead
    assert _stored(pg_store.db)[:2] == ("pending", None)


def test_a_note_on_a_pending_scene_is_marked_when_the_record_changes(pg_url, pg_store, record):
    """The note describes the image of the old record."""
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "pending", "--note", "TEST: look at the haze again")
    reviewed_at = _stored(pg_store.db)[2]
    load_scene_records(record, pg_store)
    assert _stored(pg_store.db)[:3] == ("pending", "TEST: look at the haze again", reviewed_at)
    old_sha = _change(record, "TEST: other content")
    for _ in range(2):                                                       # the mark is put there once
        assert load_scene_records(record, pg_store).reviews_outdated == [WIND_MATCHED]
        status, note, when, _ = _stored(pg_store.db)
        assert (status, when) == ("pending", reviewed_at) and note.count("the record changed after this review") == 1
        assert old_sha in note and note.endswith(": TEST: look at the haze again")


# ----------------------------------------------------------------- what the page says about it

@pytest.mark.skipif(NODE is None, reason="node is not installed, so the page's JavaScript is not tested here")
def test_the_page_tells_the_four_states_of_a_review_apart(pg_url, pg_store, record, page, plume_page, reviews_file):  # noqa: F811
    """With what the loader, the command and the API really write; the page and that rule once came apart.
    The satellite page has the same rule and words in its own script: it has to say the same each time."""
    def shown() -> dict:
        response = call(api.create_app(pg_url), f"/scenes/{PROVIDER}/{WIND_MATCHED}")
        done = _node("scene", page=json.dumps({**json.loads(page), "scene": response.json()}))
        assert done.returncode == 0, done.stderr
        said = json.loads(done.stdout)
        answer = call(api.create_app(pg_url), "/scenes", f"provider={PROVIDER}&limit=200&offset=0").json()
        done = run_node(CASES_FILE, "scene", page=json.dumps({**json.loads(plume_page), "answer": answer}))
        assert done.returncode == 0, done.stderr
        satellite = json.loads(done.stdout)
        assert (satellite["review"], satellite["words"]) == (said["list"], said["detail"])
        assert satellite["slideshow"] == (0 if said["list"] == "Rejected" else 1)
        assert f" {int(said['list'] in ('Accepted', 'Rejected'))} of 1 reviewed by a person." in satellite["sub"]
        return said

    first = shown()
    assert first["list"] == "Not yet" and first["detail"] == "No person has reviewed this image yet."
    # The commands as they stand on the page, given to the real program.
    for command, status in zip(first["commands"], ("accepted", "rejected"), strict=True):
        address, python, dash_m, module, *arguments = shlex.split(command)
        assert (address, python, dash_m, module) == (
            "CEI_DATABASE_URL=$(scripts/pg_local.sh url)", ".venv/bin/python", "-m", "estuary_intelligence.pg")
        assert "--note" not in arguments                                               # the program asks for it
        assert cli.main([*arguments, "--database-url", pg_url]) == 2                   # and refuses without a terminal
        assert not reviews_file.exists() and _stored(pg_store.db)[0] == "pending"
    assert cli.main([*arguments, "--note", NOTE, "--database-url", pg_url]) == 0
    time_shown = f"{_stored(pg_store.db)[2]:%Y-%m-%d %H:%M} UTC"
    reviewed = shown()
    assert reviewed["list"] == "Rejected" and "rejected it" in reviewed["detail"]
    assert NOTE in reviewed["detail"] and time_shown in reviewed["detail"]
    _change(record, "TEST: other content")
    load_scene_records(record, pg_store)
    outdated = shown()
    assert outdated["list"] == "Due again" and "its record changed after a person reviewed it" in outdated["detail"]
    assert f"The earlier review: rejected, on {time_shown}.Its note: {NOTE}" in outdated["detail"]
    assert _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "pending") == 0
    taken_back = shown()
    assert taken_back["list"] == "Due again" and "a person set it to pending" in taken_back["detail"]
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "pending", "--note", NOTE)
    _change(record, "TEST: once more")
    load_scene_records(record, pg_store)
    both = shown()
    assert both["list"] == "Due again" and "The earlier review" not in both["detail"]
    assert "a person set it to pending" in both["detail"] and "record changed after that" in both["detail"]
    assert both["detail"].endswith(f"Their note: {NOTE}")


# ----------------------------------------------------------------- the note that the command asks for

def _listen_to_ctrl_c() -> None:
    """In the new process: the terminal is its own, and Ctrl-C counts even when the tests run in the background."""
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    signal.signal(signal.SIGINT, signal.SIG_DFL)


# In place of the shell: runs the command, then writes what the shell would read next to a file, half a line included.
_SHELL = ("import os, select, subprocess, sys, termios, tty; code = subprocess.call(sys.argv[2:]); tty.setcbreak(0, termios.TCSANOW);"
          "left = os.read(0, 4096) if select.select([0], [], [], 0.5)[0] else b''; open(sys.argv[1], 'wb').write(left); sys.exit(code)")


def _in_a_terminal(tmp_path, url, answer: bytes, *arguments, before=b"", shell=False) -> tuple[int, str]:
    """Run ``pg review`` in a terminal of its own and type ``answer`` when it asks. Returns exit code and screen.

    ``before`` is in the terminal when the command starts. With ``shell``, the file ``left`` gets what a shell would read next.

    Ctrl-C is pressed again after a silence, as a person would: Python can miss one in the moment it starts to wait.
    """
    keyboard, terminal = pty.openpty()
    try:
        os.write(keyboard, before)
        process = subprocess.Popen(
            [*([sys.executable, "-c", _SHELL, str(tmp_path / "left")] if shell else []),
             sys.executable, "-m", "estuary_intelligence.pg", "review", PROVIDER, WIND_MATCHED, *arguments,
             "--reviews-file", str(tmp_path / "reviews.jsonl"), "--database-url", url],
            stdin=terminal, stdout=terminal, stderr=terminal, cwd=REPO_ROOT, start_new_session=True,
            preexec_fn=_listen_to_ctrl_c,
            env={**os.environ, "PYTHONPATH": str(REPO_ROOT / "src"), "TERM": "dumb"})
        os.close(terminal)
        screen, asked, silences = b"", False, 0
        while True:
            if not select.select([keyboard], [], [], 5)[0]:
                silences += 1
                if silences < 6:
                    if asked and answer == b"\x03":
                        os.write(keyboard, answer)
                    continue
                process.kill()
                raise AssertionError(f"the command waits: {screen!r}")
            try:
                part = os.read(keyboard, 4096)
            except OSError:                                         # how Linux says that the other end is closed
                part = b""
            if not part:
                break
            screen += part
            if not asked and b"What did you see?" in screen:
                asked = True                                        # a thread, because a long answer waits until it is read
                threading.Thread(target=os.write, args=(keyboard, answer), daemon=True).start()
        return process.wait(timeout=30), screen.decode("utf-8", "replace")
    finally:
        os.close(keyboard)


def test_a_typed_note_is_stored_as_it_was_typed(tmp_path, pg_url, pg_store, record):
    """In the command itself the shell changed these characters, or ran them."""
    typed = """TEST: 5 % haze, it's "clear" $5 $(date) `date` \\ 3 °C; done!"""
    code, screen = _in_a_terminal(tmp_path, pg_url, typed.encode() + b"\n", "--status", "accepted")
    assert code == 0, screen
    assert _stored(pg_store.db)[:2] == ("accepted", typed)
    assert _lines(tmp_path / "reviews.jsonl")[0]["note"] == typed


@pytest.mark.parametrize("answer", [b"\n", b"  \n", b"\x04", b"\x03"], ids=["enter", "spaces", "ctrl-d", "ctrl-c"])
def test_an_empty_answer_records_nothing(tmp_path, pg_url, pg_store, record, answer):
    before = _stored(pg_store.db)
    code, screen = _in_a_terminal(tmp_path, pg_url, answer, "--status", "rejected")
    assert code == 2 and "nothing is recorded" in screen and "Traceback" not in screen
    assert _stored(pg_store.db) == before and not (tmp_path / "reviews.jsonl").exists()


@pytest.mark.parametrize("answer", [
    b"TEST: haze\ntouch pasted\n", b"TEST: haze\ntouch pasted", b"TEST: haze\r\ntouch pasted\r\n", b"TEST: haze\n\n\ntouch pasted\n",
    b"TEST: haze\n" + b"touch pasted; " * 200 + b"\n"], ids=["two lines", "no end", "windows", "blank lines", "long"])
def test_more_than_one_line_records_nothing_and_leaves_nothing_for_the_shell(tmp_path, pg_url, pg_store, record, answer):
    """The shell ran the second line of a pasted note as a command."""
    before = _stored(pg_store.db)
    code, screen = _in_a_terminal(tmp_path, pg_url, answer, "--status", "accepted", shell=True)
    assert code == 2 and "more than one line, so nothing is recorded" in screen and "Traceback" not in screen, screen
    assert _stored(pg_store.db) == before and not (tmp_path / "reviews.jsonl").exists()
    assert (tmp_path / "left").read_bytes() == b""


def test_a_note_with_only_empty_lines_after_it_is_one_line(tmp_path, pg_url, pg_store, record):
    assert _in_a_terminal(tmp_path, pg_url, b"TEST: haze\n\n", "--status", "accepted", shell=True)[0] == 0
    assert _stored(pg_store.db)[:2] == ("accepted", "TEST: haze") and (tmp_path / "left").read_bytes() == b""


@pytest.mark.parametrize("before", [b"pasted review --status rejected\n", b"pasted", b"pasted " * 100 + b"\n"],
                         ids=["a line", "half a line", "long"])
def test_what_waits_before_the_question_does_not_become_the_note(tmp_path, pg_url, pg_store, record, before):
    """Both commands of the page pasted at once: the second one was the note of the first."""
    code, screen = _in_a_terminal(tmp_path, pg_url, b"TEST: typed\n", "--status", "accepted", before=before)
    assert code == 0, screen
    assert _stored(pg_store.db)[:2] == ("accepted", "TEST: typed")
    assert "typed or pasted before" in screen


def test_only_a_missing_note_that_is_needed_is_asked_for(tmp_path, pg_url, pg_store, record):
    for arguments, status in ((("--status", "accepted", "--note", NOTE), 0), (("--status", "pending"), 0), (("--status", "maybe"), 2)):
        code, screen = _in_a_terminal(tmp_path, pg_url, b"", *arguments)
        assert code == status and "What did you see?" not in screen, screen


# ----------------------------------------------------------------- which record is reviewed

def test_a_record_file_that_is_not_loaded_yet_cannot_be_reviewed(pg_url, pg_store, tmp_path, monkeypatch, capsys,
                                                                 reviews_file):
    """The person looks at the files on disk, so the stored record has to be the one that is there."""
    monkeypatch.setattr(scenes, "REPO_ROOT", tmp_path)
    record = _copy_scene(WIND_MATCHED, tmp_path / "records")
    load_scene_records(record, pg_store, repo_root=tmp_path)
    before = _stored(pg_store.db)
    _change(record, "TEST: other content")
    accept = (pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE)
    assert _review(*accept) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and len(captured.err.splitlines()) == 1 and "run load-scenes first" in captured.err
    assert _stored(pg_store.db) == before and not reviews_file.exists()
    load_scene_records(record, pg_store, repo_root=tmp_path)
    assert _review(*accept) == 0 and _stored(pg_store.db)[0] == "accepted"
    record.unlink()                                      # a database can also be used without the files
    assert _review(*accept) == 0


def _review_that_waits(pg_url, pg_store, meanwhile, *arguments) -> int:
    """Run ``review`` while ``pg_store`` holds the scene; commit ``pg_store`` only when it waits."""
    meanwhile()
    code = []
    thread = threading.Thread(target=lambda: code.append(_review(pg_url, PROVIDER, WIND_MATCHED, *arguments)))
    thread.start()
    with PgStore(pg_url) as other:
        deadline = time.monotonic() + 20
        while not other.db.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
                                   " AND wait_event_type = 'Lock'").fetchone()[0]:
            other.db.rollback()
            assert time.monotonic() < deadline and thread.is_alive(), "review did not wait"
            time.sleep(0.02)
    pg_store.commit()
    thread.join(20)
    return code[0]


@pytest.mark.parametrize("changed", [True, False])
def test_a_load_that_ends_while_review_waits_stops_it_only_if_the_record_is_another(
        pg_url, pg_store, record, capsys, reviews_file, changed):
    if changed:
        _change(record, "TEST: other content")
    run_id = pg_store.start_run("scene_records", "scene_load", datetime(2026, 1, 1).date(), datetime(2026, 1, 1).date())
    pg_store.commit()
    code = _review_that_waits(
        pg_url, pg_store, lambda: scenes.write_scene(pg_store, scenes.read_record_file(record), run_id),
        "--status", "accepted", "--note", NOTE)
    status = _stored(pg_store.db)[0]
    if changed:
        captured = capsys.readouterr()
        assert (code, status) == (2, "pending") and not reviews_file.exists()
        assert len(captured.err.splitlines()) == 1 and "loaded again" in captured.err
    else:
        assert (code, status) == (0, "accepted")


def test_a_scene_without_a_record_file_cannot_be_reviewed(seeded_pg_url, reviews_file, capsys):
    """The SYNTHETIC seed: there is no image, and a line without a hash could never be used again."""
    with PgStore(seeded_pg_url) as store:
        provider, scene_id = store.db.execute(
            "SELECT provider, provider_scene_id FROM cei.scene WHERE record_sha256 IS NULL LIMIT 1").fetchone()
    assert _review(seeded_pg_url, provider, scene_id, "--status", "accepted", "--note", NOTE) == 2
    assert "no record" in capsys.readouterr().err and not reviews_file.exists()


# ----------------------------------------------------------------- the reviews file

def _lines(path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _new_database(database_factory, record) -> tuple:
    """What a reset or a new computer gives: an empty database, migrated, with the records loaded."""
    url = database_factory(migrated=True)
    assert _load(url, record) == 0
    with PgStore(url) as store:
        return url, _stored(store.db)


def test_each_review_adds_one_line_with_nobody_in_it(pg_url, pg_store, record, reviews_file):
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", "TEST: clear, 3 \u00b0C,\nsecond row")
    first = reviews_file.read_bytes()
    _, _, reviewed_at, sha = _stored(pg_store.db)
    assert _lines(reviews_file) == [{
        "provider": PROVIDER, "provider_scene_id": WIND_MATCHED, "record_sha256": sha, "status": "accepted",
        "note": "TEST: clear, 3 \u00b0C,\nsecond row", "reviewed_at_utc": iso_z(reviewed_at)}]
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "pending")
    assert reviews_file.read_bytes().startswith(first) and [x["status"] for x in _lines(reviews_file)] == [
        "accepted", "pending"]
    reviews_file.write_bytes(first.rstrip(b"\n"))         # as an editor may leave it
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "rejected", "--note", "TEST: haze")
    assert [x["status"] for x in _lines(reviews_file)] == ["accepted", "rejected"]


def test_a_review_comes_back_on_a_new_database(pg_url, pg_store, record, database_factory, capsys):
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "rejected", "--note", "TEST: haze")
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE)
    capsys.readouterr()
    url, stored = _new_database(database_factory, record)
    assert stored == _stored(pg_store.db) and stored[:2] == ("accepted", NOTE)
    (line,) = _notes(capsys)
    assert "taken from" in line and "scene_reviews.jsonl" in line and WIND_MATCHED in line
    assert _load(url, record) == 0 and _notes(capsys) == []                  # nothing new, nothing to say


@pytest.mark.parametrize("arguments", [("accepted", "--note", NOTE), ("rejected", "--note", "TEST: haze"),
                                       ("pending", "--note", "TEST: look again"), ("pending",)])
def test_a_new_database_ends_as_the_old_one_when_the_record_has_changed(
        pg_url, pg_store, record, database_factory, arguments):
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", *arguments)
    original = record.read_bytes()
    _change(record, "TEST: other content")
    old = load_scene_records(record, pg_store)
    url, stored = _new_database(database_factory, record)
    assert stored == _stored(pg_store.db) and stored[0] == "pending"
    assert old.reviews_outdated == ([WIND_MATCHED] if len(arguments) > 1 else [])
    record.write_bytes(original)                         # the record the person did see: the review counts again
    load_scene_records(record, pg_store)
    assert _load(url, record) == 0
    with PgStore(url) as store:
        assert _stored(store.db) == _stored(pg_store.db)
    assert _stored(pg_store.db)[0] == arguments[0]


def test_the_newest_line_counts_wherever_it_stands(pg_url, pg_store, record, reviews_file, database_factory):
    """Two computers, one repository: a merge can put the lines in any order."""
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE)
    (line,) = _lines(reviews_file)
    newest = datetime.fromisoformat(line["reviewed_at_utc"].replace("Z", "+00:00"))
    older = {**line, "status": "rejected", "note": "TEST: older", "reviewed_at_utc": iso_z(newest - timedelta(hours=1))}
    other = {**line, "provider_scene_id": "TEST_ANOTHER_SCENE", "status": "rejected",
             "reviewed_at_utc": iso_z(newest + timedelta(hours=1))}
    reviews_file.write_text("\n".join(json.dumps(x) for x in (line, older, other)) + "\n\n", encoding="utf-8")
    assert _new_database(database_factory, record)[1][:2] == ("accepted", NOTE)
    line.update(status="rejected", note="TEST: from the other computer",
                reviewed_at_utc=iso_z(newest + timedelta(hours=2)))
    with reviews_file.open("a", encoding="utf-8") as file:
        file.write(json.dumps(line) + "\n")
    report = load_scene_records(record, pg_store)
    assert report.reviews_from_file == [WIND_MATCHED]
    assert _stored(pg_store.db)[:2] == ("rejected", "TEST: from the other computer")


def test_a_corrected_line_reaches_the_database(pg_url, pg_store, record, reviews_file):
    """The note is public, so a person may have to take a word out of it."""
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE)
    reviews_file.write_text(reviews_file.read_text(encoding="utf-8").replace(NOTE, "TEST: clear"), encoding="utf-8")
    assert load_scene_records(record, pg_store).reviews_from_file == [WIND_MATCHED]
    assert _stored(pg_store.db)[:2] == ("accepted", "TEST: clear")


def test_a_review_that_only_the_database_has_is_kept_and_named(pg_url, pg_store, record, reviews_file, capsys):
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "rejected", "--note", "TEST: haze")
    older = reviews_file.read_bytes()
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE)
    stored = _stored(pg_store.db)
    for leave in (lambda: reviews_file.write_bytes(older), reviews_file.unlink):
        leave()
        capsys.readouterr()
        assert _load(pg_url, record) == 0 and _stored(pg_store.db) == stored
        (line,) = _notes(capsys)
        assert WIND_MATCHED in line and "only in this database" in line and "review" in line


def test_a_review_made_during_a_load_is_not_called_missing(pg_url, pg_store, record, monkeypatch):
    """`review` writes the file while it holds the scene, so the load has to read it after that."""
    write_scene = scenes.write_scene

    def review_first(store, parsed, run_id):
        assert _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE) == 0
        return write_scene(store, parsed, run_id)

    monkeypatch.setattr(scenes, "write_scene", review_first)
    report = load_scene_records(record, pg_store)
    assert (report.reviews_not_in_file, report.reviews_from_file) == ([], [])
    assert _stored(pg_store.db)[0] == "accepted"


def test_a_file_that_cannot_be_written_leaves_the_database_as_it_was(pg_url, pg_store, record, tmp_path, monkeypatch,
                                                                    capsys):
    before = _stored(pg_store.db)
    capsys.readouterr()
    monkeypatch.setattr(scenes, "REVIEWS_FILE", tmp_path / "no folder" / "scene_reviews.jsonl")
    assert _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and len(captured.err.splitlines()) == 1
    assert "scene_reviews.jsonl" in captured.err and "not recorded" in captured.err
    assert _stored(pg_store.db) == before


@pytest.mark.parametrize("fault", ["disk full after 40 bytes", "fsync"])
def test_a_failed_write_leaves_the_file_exactly_as_it_was(pg_url, pg_store, record, reviews_file, monkeypatch, capsys,
                                                          fault):
    """A part of a line would stop every later load; a whole one would count although `review` said it does not."""
    def fsync_fails(fd):
        raise OSError(5, "TEST: input/output error")

    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE)
    reviews_file.write_bytes(reviews_file.read_bytes().rstrip(b"\n"))         # the harder case: two writes in one
    before, stored = reviews_file.read_bytes(), _stored(pg_store.db)
    reject = (pg_url, PROVIDER, WIND_MATCHED, "--status", "rejected", "--note", "TEST: haze")
    capsys.readouterr()
    limits = resource.getrlimit(resource.RLIMIT_FSIZE)
    with monkeypatch.context() as patch:
        if fault == "fsync":
            patch.setattr(os, "fsync", fsync_fails)
        else:
            resource.setrlimit(resource.RLIMIT_FSIZE, (len(before) + 40, limits[1]))
        try:
            code = _review(*reject)
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, limits)
    captured = capsys.readouterr()
    assert code == 2 and len(captured.err.splitlines()) == 1 and "cannot write" in captured.err
    assert reviews_file.read_bytes() == before and _stored(pg_store.db) == stored
    assert _review(*reject) == 0 and _load(pg_url, record) == 0             # "repeat it when that works"
    assert _stored(pg_store.db)[0] == "rejected"


def test_a_review_waits_while_another_one_writes(pg_url, pg_store, record, reviews_file):
    """Taking back a failed write must not cut off the line of another reviewer."""
    code = []
    review = threading.Thread(target=lambda: code.append(
        _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE)))
    with reviews_file.open("ab") as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        review.start()
        review.join(1)
        assert review.is_alive() and reviews_file.read_bytes() == b""
    review.join(20)
    assert code == [0] and [x["status"] for x in _lines(reviews_file)] == ["accepted"]


def test_a_trial_with_its_own_file_leaves_the_reviews_alone(pg_url, pg_store, record, reviews_file, tmp_path,
                                                            database_factory, capsys):
    """The file belongs to the checkout, not to the database, so a second database needs a second file."""
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "rejected", "--note", "TEST: haze")
    mine, trial, second = reviews_file.read_bytes(), tmp_path / "trial.jsonl", database_factory(migrated=True)
    load = ["load-scenes", str(record), "--reviews-file", str(trial), "--database-url", second]
    assert cli.main(load) == 0 and _notes(capsys) == []
    assert _review(second, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", "TEST only trying the command",
                   "--reviews-file", str(trial)) == 0
    said = capsys.readouterr().out
    with PgStore(second) as store:
        assert _stored(store.db)[0] == "accepted" and f"database: {describe(store.db)}" in said
    assert "trial.jsonl" in said and "commit" not in said
    assert [x["note"] for x in _lines(trial)] == ["TEST only trying the command"] and reviews_file.read_bytes() == mine
    assert cli.main(load) == 0 and _load(pg_url, record) == 0 and _notes(capsys) == []
    assert _stored(pg_store.db)[0] == "rejected"


def test_a_review_dated_in_the_future_stops_a_new_one_until_its_date_is_corrected(pg_url, pg_store, record, reviews_file,
                                                                                 capsys):
    """By a wrong clock or a typing error. The next load would put it back over every decision made since."""
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE)
    (line,) = _lines(reviews_file)
    ahead = {**line, "reviewed_at_utc": iso_z(datetime.now(timezone.utc) + timedelta(hours=1))}
    reviews_file.write_text(json.dumps(ahead) + "\n", encoding="utf-8")
    assert _load(pg_url, record) == 0
    before, stored = reviews_file.read_bytes(), _stored(pg_store.db)
    reject = (pg_url, PROVIDER, WIND_MATCHED, "--status", "rejected", "--note", "TEST: haze")
    capsys.readouterr()
    assert _review(*reject) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and len(captured.err.splitlines()) == 1
    assert ahead["reviewed_at_utc"] in captured.err and "scene_reviews.jsonl" in captured.err
    assert reviews_file.read_bytes() == before and _stored(pg_store.db) == stored
    reviews_file.write_text(json.dumps(line) + "\n", encoding="utf-8")        # as the message says; no load needed
    assert _review(*reject) == 0 and _load(pg_url, record) == 0
    assert _stored(pg_store.db)[:2] == ("rejected", "TEST: haze")


def test_a_line_whose_scene_is_not_in_the_database_is_named(pg_url, pg_store, record, reviews_file, capsys):
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE)
    (line,) = _lines(reviews_file)
    with reviews_file.open("a", encoding="utf-8") as file:
        for wrong in ({"provider_scene_id": "TEST_TYPED_WRONG"}, {"provider": "TEST_sentinel"}):
            file.write(json.dumps({**line, **wrong}) + "\n")
    capsys.readouterr()
    assert _load(pg_url, record) == 0
    (note,) = _notes(capsys)
    assert f"{PROVIDER}/TEST_TYPED_WRONG" in note and f"TEST_sentinel/{WIND_MATCHED}" in note
    assert f"{PROVIDER}/{WIND_MATCHED}" not in note


def test_a_database_that_does_not_confirm_gets_the_review_from_the_file(pg_url, pg_store, record, monkeypatch, capsys):
    import psycopg

    def connection_lost(self):
        raise psycopg.OperationalError("TEST: the connection was lost")

    before = _stored(pg_store.db)
    capsys.readouterr()
    with monkeypatch.context() as patch:
        patch.setattr(PgStore, "commit", connection_lost)
        assert _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and len(captured.err.splitlines()) == 1
    assert "scene_reviews.jsonl" in captured.err and "load-scenes" in captured.err
    assert _stored(pg_store.db) == before
    assert _load(pg_url, record) == 0 and _stored(pg_store.db)[:2] == ("accepted", NOTE)


@pytest.mark.parametrize("change", [
    "<<<<<<< HEAD", "[]", {"status": "approved"}, {"record_sha256": "abc"}, {"note": None}, {"note": " "},
    {"note": 5},
    {"provider": ""}, {"provider_scene_id": None}, {"reviewed_at_utc": "2026-12-27T10:00:00"}, {"reviewed_at_utc": None}])
def test_a_line_that_cannot_be_read_stops_the_load(pg_url, pg_store, record, reviews_file, capsys, change):
    """It could be the newest decision: loading on would show an older one as if it still held."""
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE)
    stored = _stored(pg_store.db)
    line = change if isinstance(change, str) else json.dumps({**_lines(reviews_file)[0], **change})
    with reviews_file.open("a", encoding="utf-8") as file:
        file.write(line + "\n")
    before = reviews_file.read_bytes()
    capsys.readouterr()
    for command in (["load-scenes", str(record)],
                    ["review", PROVIDER, WIND_MATCHED, "--status", "rejected", "--note", "TEST: haze"]):
        code = cli.main([*command, "--database-url", pg_url])
        captured = capsys.readouterr()
        assert code == 2 and len(captured.err.splitlines()) == 1 and "scene_reviews.jsonl line 2" in captured.err
    assert _stored(pg_store.db) == stored and reviews_file.read_bytes() == before


@pytest.mark.parametrize("migrated, words", [(True, "REJECTED"), (False, "migration 0010")])
def test_in_the_log_of_scripts_cei_the_reason_is_the_last_line(database_factory, tmp_path, migrated, words):
    """`scripts/cei start` shows the last line of its log, where both streams of this command go."""
    broken = tmp_path / "TEST_SCENE" / "first_scene_record.json"
    broken.parent.mkdir()
    broken.write_text("{}", encoding="utf-8")
    log = tmp_path / "start.log"
    with log.open("w") as out:
        code = subprocess.run([sys.executable, "-m", "estuary_intelligence.pg", "load-scenes", str(broken),
                               "--reviews-file", str(tmp_path / "scene_reviews.jsonl")], stdout=out,
                              stderr=subprocess.STDOUT, timeout=60, cwd=REPO_ROOT, env={
                                  **os.environ, "PYTHONPATH": "src", "CEI_DATABASE_URL": database_factory(migrated)},
                              ).returncode
    assert code == (1 if migrated else 2) and words in log.read_text(encoding="utf-8").splitlines()[-1]


@pytest.mark.parametrize("unit", ["TEST knots", "TEST\nknots"], ids=["one_line", "a_line_break_in_the_data"])
def test_scripts_cei_start_shows_why_a_migration_stops_and_what_to_do(database_factory, tmp_path, unit):
    """The real start script and the real migrations, on a database at 0011 with two rows that break a rule of 0012."""
    from psycopg.conninfo import conninfo_to_dict
    from estuary_intelligence.pg.migrate import migrate
    from test_cei_script import FAKE_PG_LOCAL, Repo, one_line, program

    folder, url = tmp_path / "migrations", database_factory()
    shutil.copytree(REPO_ROOT / "db" / "migrations", folder)
    for later in sorted(folder.glob("*.sql"))[11:]:
        later.unlink()
    migrate(url, folder, out=lambda text: None)
    with PgStore(url) as store:
        assert load_scene_records(_copy_scene(WIND_MATCHED, tmp_path / "records"), store).ok
        store.db.execute("UPDATE cei.scene SET manual_review_status = 'accepted'")
        store.db.execute("UPDATE cei.scene_condition SET original_unit = %s WHERE variable = 'wind_speed'", (unit,))
        store.db.commit()

    (tmp_path / "clone").mkdir()
    repo = Repo(tmp_path / "clone")
    program(repo.path, "scripts/pg_local.sh", FAKE_PG_LOCAL.replace(
        "postgresql://cei@127.0.0.1:${CEI_PG_PORT:-55432}/cei", url))
    program(repo.path, ".venv/bin/python", f"""#!/bin/sh
case "$*" in *" migrate") PYTHONPATH="{REPO_ROOT / 'src'}" exec "{sys.executable}" "$@" ;; esac
exec bin/python3 "$@"
""")
    (repo.path / "installed").touch()
    (repo.path / ".pgdata").mkdir()
    port = conninfo_to_dict(url).get("port", "5432")
    (repo.path / ".pgdata" / "postmaster.pid").write_text(f"1\n2\n3\n{port}\n")
    line = one_line(repo.cei("start", CEI_PG_PORT=None))
    for words in ("MIGRATION FAILED", "0012_", WIND_MATCHED, "is accepted without", "pg review", "TEST knots", "migrate again"):
        assert words in line, line
    assert repo.steps() == ["pg start"], "nothing runs after the step that failed"


@pytest.fixture(scope="module")
def file_in_a_module_fixture():
    return scenes.REVIEWS_FILE


def test_the_reviews_file_of_the_repository_is_never_the_one_of_a_test(file_in_a_module_fixture, reviews_file):
    """Also not in a fixture of a wider scope, which runs before ``reviews_file``."""
    assert scenes.REVIEWS_FILE == reviews_file != file_in_a_module_fixture
    for path in (reviews_file, file_in_a_module_fixture):
        assert REPO_ROOT not in path.parents


@pytest.mark.parametrize("arguments, words", [
    ([PROVIDER, "TEST_NO_SUCH_SCENE", "--status", "accepted", "--note", NOTE], "TEST_NO_SUCH_SCENE"),
    (["landsat", WIND_MATCHED, "--status", "accepted", "--note", NOTE], "landsat"),
    ([PROVIDER, WIND_MATCHED, "--status", "approved", "--note", NOTE], "--status"),
    ([PROVIDER, WIND_MATCHED, "--note", NOTE], "--status"),
    ([PROVIDER, WIND_MATCHED, "--status", "accepted"], "--note"),
    ([PROVIDER, WIND_MATCHED, "--status", "rejected", "--note", "  "], "--note"),
])
def test_a_wrong_command_says_so_in_one_line_and_changes_nothing(pg_url, pg_store, record, capsys, arguments, words):
    before = _stored(pg_store.db)
    capsys.readouterr()
    assert _review(pg_url, *arguments) != 0
    captured = capsys.readouterr()
    assert captured.out == "" and len(captured.err.splitlines()) == 1 and words in captured.err
    assert _stored(pg_store.db) == before


def test_a_database_without_migration_0010_is_named_as_the_cause(database_factory, tmp_path, capsys):
    """Not the records: load-scenes would refuse all 30 of them, one by one."""
    from estuary_intelligence.pg.migrate import connect, migrate

    record = _copy_scene(WIND_MATCHED, tmp_path / "records")
    pg_url = database_factory()                     # its own database: pg_url is shared, and this one is altered
    migrate(pg_url, out=lambda text: None)
    conn = connect(pg_url)
    conn.execute("ALTER TABLE cei.scene DROP COLUMN manual_reviewed_at_utc CASCADE")
    conn.commit()
    conn.close()
    for command in (["load-scenes", str(record)], ["review", PROVIDER, WIND_MATCHED, "--status", "pending"],
                    ["validate"], ["validate", "--records-dir", str(record.parents[1])]):
        assert cli.main([*command, "--database-url", pg_url]) == 2
        captured = capsys.readouterr()
        assert len(captured.err.splitlines()) == 1 and "migration 0010" in captured.err and "migrate" in captured.err
        assert "REJECTED" not in captured.err


def test_validate_accepts_a_recorded_review_but_not_a_status_without_a_time(before_0012, tmp_path):
    store, record = before_0012, _copy_scene(WIND_MATCHED, tmp_path / "records")
    assert load_scene_records(record, store).ok

    def result():
        found = {r.name: r for r in validate.run_checks(store.db, record.parents[1])}["record_scene_fields"]
        store.db.rollback()
        return found

    review_scene(store, PROVIDER, WIND_MATCHED, "accepted", NOTE)
    assert result().passed, result().examples
    store.db.execute("UPDATE cei.scene SET manual_reviewed_at_utc = NULL")
    store.db.commit()
    assert result().offending == 1 and "accepted without a review time" in result().examples[0]


def test_the_api_returns_the_review_and_its_time(pg_url, pg_store, record):
    app = api.create_app(pg_url)
    assert call(app, "/scenes").json()["items"][0]["manual_reviewed_at_utc"] is None
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE)
    scene = call(app, "/scenes", "manual_review_status=accepted").json()["items"][0]
    assert scene["manual_review_note"] == NOTE and scene["manual_reviewed_at_utc"].endswith("Z")
    assert "manual_reviewed_at_utc" in api.openapi_document()["components"]["schemas"]["Scene"]["properties"]
