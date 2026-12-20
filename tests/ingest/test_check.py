"""Offline tests for the reachability check (no network)."""
from datetime import date

from estuary_intelligence.ingest.check import check_source
from estuary_intelligence.ingest.core import Fetcher
from estuary_intelligence.ingest.sources import REGISTRY, get_source
from estuary_intelligence.ingest.sources.noaa_coops import NoaaCoops
from estuary_intelligence.ingest import cli

from .conftest import FakeResponse, FakeSession


def _fetcher(routes):
    return Fetcher(None, session=FakeSession(routes), retries=0, sleep=lambda s: None)


def test_reachable_reports_status_and_size_and_makes_one_request():
    session = FakeSession([("", FakeResponse(b'{"data": []}', 200))])
    fetcher = Fetcher(None, session=session, retries=0, sleep=lambda s: None)
    res = check_source(NoaaCoops(), fetcher, today=date(2026, 12, 20))
    assert res.status == "reachable" and res.http_status == 200 and res.bytes == 12
    assert len(session.calls) == 1
    assert "begin_date=20261217" in session.calls[0] and "end_date=20261218" in session.calls[0]


def test_http_error_is_unreachable_not_reachable():
    res = check_source(NoaaCoops(), _fetcher([("", FakeResponse(b"Forbidden", 403))]),
                       today=date(2026, 12, 20))
    assert res.status == "unreachable" and "HTTP 403" in res.error


def test_failure_during_planning_is_unreachable():
    class NeedsIndex:
        source_id = "needs_index"

        def plan(self, start, end, fetch):
            raise RuntimeError("index page down")

    res = check_source(NeedsIndex(), _fetcher([]))
    assert res.status == "unreachable" and "index page down" in res.error


def test_empty_plan_is_reported_as_nothing_planned():
    class Seasonal:
        source_id = "seasonal"

        def plan(self, start, end, fetch=None):
            return []

    assert check_source(Seasonal(), _fetcher([])).status == "nothing_planned"


def test_cli_check_exits_nonzero_when_unreachable(monkeypatch, capsys):
    import estuary_intelligence.ingest.check as chk

    def fake(source, fetcher, today=None):
        return chk.CheckResult(source.source_id, "unreachable", error="blocked")

    monkeypatch.setattr(chk, "check_source", fake)
    assert cli.main(["check", "--source", "noaa_coops"]) == 1
    assert '"status": "unreachable"' in capsys.readouterr().out


def test_every_registered_source_can_be_built_for_check():
    for sid in REGISTRY:
        assert get_source(sid).source_id == sid
