"""A credential in a request URL must not reach the error text of a failed fetch."""
from __future__ import annotations

import traceback

import pytest
import requests

from estuary_intelligence.ingest.core import Fetcher, Request, SourceUnavailable, redact_text

FAKE = "SYNTHETIC-NOT-A-KEY-123"  # synthetic test value, not a credential


class _Response:
    status_code = 403
    content = f"forbidden: /items?api_key={FAKE}".encode()      # a provider that repeats the address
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
    # An error nobody catches is printed with everything it was raised from.
    assert FAKE not in "".join(traceback.format_exception(caught.value))


@pytest.mark.parametrize("in_params", [True, False])
@pytest.mark.parametrize("body", [
    '{"query": {"api_key": "%s"}}' % FAKE,                       # as JSON
    "https://example.invalid/login?next=%2Fitems%3Fapi_key%3D" + FAKE,   # an address inside an address
    "x" * (300 - len(FAKE) // 2 - len("api_key=")) + "api_key=" + FAKE,  # cut in the middle by the length limit
])
def test_key_repeated_by_the_provider_in_any_form_is_removed(body, in_params):
    class Session:
        def get(self, url, **kwargs):
            response = _Response()
            response.content = body.encode()
            return response

    fetcher = Fetcher(None, session=Session(), retries=0, sleep=lambda s: None)
    url = "https://example.invalid/items"
    request = Request(url=url if in_params else f"{url}?api_key={FAKE}",
                      params={"api_key": FAKE} if in_params else None, dataset="continuous")
    with pytest.raises(SourceUnavailable) as caught:
        fetcher.get(request)
    assert FAKE[:8] not in str(caught.value)


def test_refused_usgs_next_link_has_no_key():
    from estuary_intelligence.ingest.sources import usgs_waterdata

    here = Request(url=usgs_waterdata.BASE + "continuous/items", params=None, dataset="continuous")
    page = {"links": [{"rel": "next", "href": f"https://example.invalid/items?api_key={FAKE}&offset=1"}]}
    with pytest.raises(ValueError, match="another host") as caught:
        usgs_waterdata._next(here, page, [{}])
    assert FAKE not in str(caught.value) and "api_key=REDACTED" in str(caught.value)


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


def test_insitu_redacted_error_keeps_response_and_request():
    """The re-raised error has redacted text and no chained cause, and still carries the
    ``response`` and ``request`` of the original (status code readable by a caller)."""
    from estuary_intelligence import insitu

    url = f"https://x.invalid/?api_key={FAKE}"
    request = requests.Request("GET", url).prepare()
    response = requests.Response()
    response.status_code = 403
    response.reason = "Forbidden"
    response.url = url
    response.request = request

    class _Session:
        def get(self, url, **kwargs):
            return response                     # the real raise_for_status() builds the HTTPError

    with pytest.raises(requests.HTTPError) as caught:
        insitu._request_json("https://x.invalid/", {"api_key": FAKE}, session=_Session())
    error = caught.value
    assert type(error) is requests.HTTPError
    assert FAKE not in str(error) and "api_key=REDACTED" in str(error) and "403" in str(error)
    assert FAKE not in repr(error) and all(FAKE not in str(arg) for arg in error.args)
    assert error.response is response and error.response.status_code == 403
    assert error.request is request
    assert error.__cause__ is None and error.__suppress_context__      # raised ``from None``


def test_insitu_redacted_connection_error_keeps_its_request_and_class():
    from estuary_intelligence import insitu

    request = requests.Request("GET", f"https://x.invalid/?api_key={FAKE}").prepare()

    class _Session:
        def get(self, url, **kwargs):
            raise requests.ConnectTimeout(f"timed out for url: {request.url}", request=request)

    with pytest.raises(requests.ConnectTimeout) as caught:
        insitu._request_json("https://x.invalid/", {"api_key": FAKE}, session=_Session())
    error = caught.value
    assert FAKE not in str(error) and "api_key=REDACTED" in str(error)
    assert error.request is request and error.response is None
    assert error.__cause__ is None and error.__suppress_context__


def test_insitu_redaction_survives_an_exception_class_with_another_constructor():
    """SYNTHETIC subclass whose constructor takes no message: the fallback is still redacted."""
    from estuary_intelligence import insitu

    class _Odd(requests.RequestException):
        def __init__(self):
            super().__init__(f"odd failure for url: https://x.invalid/?api_key={FAKE}")

    class _Session:
        def get(self, url, **kwargs):
            raise _Odd()

    with pytest.raises(requests.RequestException) as caught:
        insitu._request_json("https://x.invalid/", {"api_key": FAKE}, session=_Session())
    assert FAKE not in str(caught.value) and "api_key=REDACTED" in str(caught.value)
    assert caught.value.__cause__ is None and caught.value.__suppress_context__
