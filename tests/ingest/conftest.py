"""Offline test helpers. Fixtures are trimmed excerpts of real provider responses
captured 2026-12-20 UTC (see fixtures/README.md); no network is used in tests."""
from __future__ import annotations

from datetime import date
from pathlib import Path
from urllib.parse import urlencode

import pytest

from estuary_intelligence.ingest.core import Fetcher, RawArchive, Request, Store

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class FakeResponse:
    def __init__(self, content: bytes, status: int = 200, ctype: str = "application/json", url: str = ""):
        self.content, self.status_code, self.url = content, status, url
        self.headers = {"Content-Type": ctype}


class FakeSession:
    """Returns canned responses by matching a substring of the full request URL."""

    def __init__(self, routes: list[tuple[str, FakeResponse]]):
        self.routes = list(routes)
        self.calls: list[str] = []

    def get(self, url, params=None, timeout=None, headers=None):
        full = url + ("?" + urlencode(params) if params else "")
        self.calls.append(full)
        for needle, response in self.routes:
            if needle in full:
                return response
        raise AssertionError(f"unexpected request {full}")


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "cei.sqlite")
    yield s
    s.close()


def fetch_one(source, request: Request, content: bytes, status: int = 200, ctype: str = "application/json",
              archive_root: Path | None = None):
    """Fetch a single canned response through the real Fetcher and parse it."""
    session = FakeSession([("", FakeResponse(content, status, ctype, request.url))])
    archive = RawArchive(archive_root, source.source_id) if archive_root else None
    payload = Fetcher(archive, session=session, sleep=lambda s: None).get(request)
    return payload, source.parse(payload)


D = date
