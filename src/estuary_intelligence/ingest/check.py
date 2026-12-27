"""Reachability check: can this machine reach each source right now?

    python -m estuary_intelligence.ingest check --source all

For every source it plans a small recent window and makes the *first* planned
request (plus any request the source's own planning needs, such as an index
page). It writes nothing: no raw archive, no store rows. A source counts as
``reachable`` only when the provider answered with an accepted HTTP status.
``format_changed`` means it answered, but the index page the plan needs no longer
holds what the source looks for.
This confirms network access and that the endpoint still answers; it does not
confirm the response parses, which the ingest tests and a real backfill do.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, timedelta

from .core import Fetcher, redact_url


@dataclass
class CheckResult:
    source_id: str
    status: str            # reachable | unreachable | format_changed | nothing_planned
    http_status: int | None = None
    bytes: int | None = None
    url: str | None = None
    error: str | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def check_source(source, fetcher: Fetcher, today: date | None = None) -> CheckResult:
    """Plan a two-day window ending two days ago and fetch the first request."""
    today = today or date.today()
    start, end = today - timedelta(days=3), today - timedelta(days=2)
    sid = source.source_id
    try:
        requests_ = source.plan(start, end, fetcher)
    except ValueError as exc:  # the index page arrived and the source could not read it
        return CheckResult(sid, "format_changed", error=f"{type(exc).__name__}: {str(exc)[:300]}")
    except Exception as exc:  # planning itself may need the network (index pages)
        return CheckResult(sid, "unreachable", error=f"{type(exc).__name__}: {str(exc)[:300]}")
    if not requests_:
        return CheckResult(sid, "nothing_planned",
                           error=f"no request planned for {start}..{end} (seasonal or lagged source)")
    first = requests_[0]
    try:
        payload = fetcher.get(first)
    except Exception as exc:
        return CheckResult(sid, "unreachable", url=redact_url(first.url),
                           error=f"{type(exc).__name__}: {str(exc)[:300]}")
    return CheckResult(sid, "reachable", http_status=payload.status, bytes=len(payload.content),
                       url=payload.final_url)
