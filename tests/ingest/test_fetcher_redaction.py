"""A credential in a request URL must not reach the error text of a failed fetch."""
from __future__ import annotations

import pytest
import requests

from estuary_intelligence.ingest.core import Fetcher, Request, SourceUnavailable, redact_text

FAKE = "SYNTHETIC-NOT-A-KEY-123"  # synthetic test value, not a credential


class _Response:
    status_code = 403
    content = b"forbidden"
    headers: dict = {}


class _StatusSession:
    def get(self, url, **kwargs):
        return _Response()


class _RaisingSession:
    def get(self, url, **kwargs):
        raise requests.ConnectionError(f"failed for url: {url}")


@pytest.mark.parametrize("session", [_StatusSession(), _RaisingSession()])
def test_failed_fetch_error_has_no_key(session):
    fetcher = Fetcher(None, session=session, retries=0, sleep=lambda s: None)
    request = Request(url=f"https://example.invalid/items?api_key={FAKE}&limit=1",
                      params=None, dataset="continuous")
    with pytest.raises(SourceUnavailable) as caught:
        fetcher.get(request)
    assert FAKE not in str(caught.value)
    assert "api_key=REDACTED" in str(caught.value)


def test_redact_text_leaves_other_parameters():
    assert redact_text(f"x?limit=5&api_key={FAKE}") == "x?limit=5&api_key=REDACTED"


def test_sqlite_store_run_error_is_redacted(tmp_path):
    from estuary_intelligence.ingest.core import Store
    from datetime import date
    store = Store(tmp_path / "cei.sqlite")
    run_id = store.start_run("usgs_waterdata", "backfill", date(2026, 11, 1), date(2026, 11, 2))
    store.finish_run(run_id, "failed", 1, 0, f"ValueError: bad next link https://x.invalid/?api_key={FAKE}")
    (error,) = store.db.execute("SELECT error FROM ingest_runs WHERE run_id=?", (run_id,)).fetchone()
    assert FAKE not in error and "api_key=REDACTED" in error


def test_insitu_request_error_has_no_key():
    from estuary_intelligence import insitu

    class _Bad:
        def raise_for_status(self):
            raise requests.HTTPError(f"403 Client Error: Forbidden for url: https://x.invalid/?api_key={FAKE}")

    class _Session:
        def get(self, url, **kwargs):
            return _Bad()

    with pytest.raises(requests.HTTPError) as caught:
        insitu._request_json("https://x.invalid/", {"api_key": FAKE}, session=_Session())
    assert FAKE not in str(caught.value) and "api_key=REDACTED" in str(caught.value)
