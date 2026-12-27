"""A person's scene review: the ``review`` command, and what a later ``load-scenes`` does with it.

Offline. Reviews are made in a temporary database on a scene loaded from a copy of one real
record; the notes are test text. No scene of the repository is marked as reviewed.
"""
from __future__ import annotations

import hashlib
import json

import pytest

from estuary_intelligence.pg import api, cli, validate
from estuary_intelligence.pg.query import connect_readonly
from estuary_intelligence.pg.scenes import load_scene_records

from ._readlayer_fixtures import call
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
    was, now = capsys.readouterr().out.splitlines()
    assert WIND_MATCHED in was and "was pending" in was and "inspect the preview" in was
    assert WIND_MATCHED in now and "now accepted" in now and NOTE in now
    assert _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "rejected", "--note", "TEST: haze") == 0
    was, now = capsys.readouterr().out.splitlines()
    assert "was accepted" in was and NOTE in was and "now rejected" in now


def test_loading_the_same_record_again_keeps_the_review(pg_url, pg_store, record):
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE)
    before = _stored(pg_store.db)
    report = load_scene_records(record, pg_store)
    assert _stored(pg_store.db) == before and before[0] == "accepted"
    assert report.ok and report.reviews_outdated == []


def test_a_status_set_by_hand_also_survives_loading_the_same_record(pg_store, record):
    pg_store.db.execute("UPDATE cei.scene SET manual_review_status = 'rejected', manual_review_note = 'TEST by hand'")
    pg_store.db.commit()
    load_scene_records(record, pg_store)
    assert _stored(pg_store.db)[:3] == ("rejected", "TEST by hand", None)
    for text in ("TEST: other content", "TEST: a third content"):
        _change(record, text)
        assert load_scene_records(record, pg_store).reviews_outdated == [WIND_MATCHED]
        status, note, when, _ = _stored(pg_store.db)
        assert status == "pending" and when is None
        assert "rejected, time not recorded" in note and note.endswith(": TEST by hand")


def test_a_changed_record_makes_the_scene_pending_and_keeps_the_earlier_review_in_the_note(
        pg_url, pg_store, record, capsys):
    """The review was of the old record: it must not count for the new one, and must not disappear."""
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE)
    reviewed_at = _stored(pg_store.db)[2]
    old_sha = _change(record, "TEST: other content")
    capsys.readouterr()
    assert cli.main(["load-scenes", str(record), "--database-url", pg_url]) == 0
    assert f"needs a new review: {WIND_MATCHED}" in capsys.readouterr().out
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
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "pending", "--note", "TEST: look at the haze again")
    _change(record, "TEST: other content")
    assert load_scene_records(record, pg_store).reviews_outdated == []
    assert _stored(pg_store.db)[:2] == ("pending", "TEST: look at the haze again")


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
    conn.execute("ALTER TABLE cei.scene DROP COLUMN manual_reviewed_at_utc")
    conn.commit()
    conn.close()
    for command in (["load-scenes", str(record)], ["review", PROVIDER, WIND_MATCHED, "--status", "pending"]):
        assert cli.main([*command, "--database-url", pg_url]) == 2
        captured = capsys.readouterr()
        assert len(captured.err.splitlines()) == 1 and "migration 0010" in captured.err and "migrate" in captured.err
        assert "REJECTED" not in captured.err


def test_validate_accepts_a_recorded_review_but_not_a_status_without_a_time(pg_url, pg_store, record):
    """The record always says pending. Only a review made with the command may differ from it."""
    def result():
        conn = connect_readonly(pg_url)
        try:
            return {r.name: r for r in validate.run_checks(conn, record.parents[1])}["record_scene_fields"]
        finally:
            conn.close()

    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE)
    assert result().passed, result().examples
    pg_store.db.execute("UPDATE cei.scene SET manual_reviewed_at_utc = NULL")
    pg_store.db.commit()
    assert result().offending == 1 and "manual_review_status" in result().examples[0]


def test_the_api_returns_the_review_and_its_time(pg_url, pg_store, record):
    app = api.create_app(pg_url)
    assert call(app, "/scenes").json()["items"][0]["manual_reviewed_at_utc"] is None
    _review(pg_url, PROVIDER, WIND_MATCHED, "--status", "accepted", "--note", NOTE)
    scene = call(app, "/scenes", "manual_review_status=accepted").json()["items"][0]
    assert scene["manual_review_note"] == NOTE and scene["manual_reviewed_at_utc"].endswith("Z")
    assert "manual_reviewed_at_utc" in api.openapi_document()["components"]["schemas"]["Scene"]["properties"]
