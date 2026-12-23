"""Dashboard builder: reads only what is in the store, never fills gaps."""
from datetime import date, datetime, timezone
import json

from estuary_intelligence.ingest.core import Fetcher, Observation, ParseResult, Request, run_source
from estuary_intelligence.ingest.dashboard import DATA_MARKER, build_dashboard, build_payload, render

from .conftest import FakeResponse, FakeSession

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


class Flow:
    """Three daily river-flow values with a missing day and one impossible reading."""
    source_id = "usgs_waterdata"
    title = "test flow"
    max_chunk_days = 30
    update_overlap_days = 1

    def plan(self, start, end, fetch):
        return [Request("https://example.test/flow", None, "daily", "USGS-14144700")]

    def parse(self, payload):
        def obs(day, value, variable="discharge", aggregation="daily_mean", dataset="daily"):
            return Observation(self.source_id, dataset, "USGS-14144700", f"{day}T00:00:00Z", "local_standard_day",
                               variable, aggregation, value, "m3/s", str(value), "m3/s",
                               raw_sha256=payload.sha256)
        return ParseResult([obs("2026-12-17", 4000.0), obs("2026-12-18", 4200.0), obs("2026-12-20", 4600.0),
                            obs("2026-12-19", 9e9)])


def _filled(store):
    session = FakeSession([("", FakeResponse(b"{}"))])
    run_source(Flow(), date(2026, 12, 17), date(2026, 12, 20), store, Fetcher(None, session=session))
    return store


def test_payload_plots_stored_values_only_and_leaves_gaps(store):
    payload = build_payload(_filled(store).db, NOW, titles={"usgs_waterdata": "USGS"})
    flow = next(c for c in payload["charts"] if c["id"] == "flow")
    vancouver = next(s for s in flow["series"] if s["name"] == "Vancouver")
    # The out-of-range reading on the 19th is screened out and the day stays empty.
    assert vancouver["points"] == [["2026-12-17", 4000.0], ["2026-12-18", 4200.0], ["2026-12-20", 4600.0]]
    assert payload["flagged_rows"] == 1
    assert next(s for s in flow["series"] if s["name"] == "The Dalles")["points"] == []
    (health,) = payload["health"]
    assert (health["state"], health["rows"], health["days_behind"]) == ("current", 4, 1)
    assert all(t["value"] is None for t in payload["tiles"])   # nothing stored for the tile series


def test_health_marks_stale_and_seasonal_sources(store):
    db = _filled(store).db
    late = datetime(2027, 1, 15, tzinfo=timezone.utc)
    assert build_payload(db, late, titles={})["health"][0]["state"] == "behind"
    db.execute("UPDATE observations SET source_id = 'wdfw_creel'")
    db.execute("UPDATE ingest_runs SET source_id = 'wdfw_creel'")
    assert build_payload(db, late, titles={})["health"][0]["state"] == "seasonal"


def test_render_embeds_data_and_writes_one_file(store, tmp_path):
    _filled(store)
    store.db.commit()
    path = next(row[2] for row in store.db.execute("PRAGMA database_list"))
    out = tmp_path / "dash" / "index.html"
    payload = build_dashboard(type(out)(path), out, NOW)
    html = out.read_text(encoding="utf-8")
    assert DATA_MARKER not in html and '"generated_utc":"2026-12-21T12:00:00Z"' in html
    assert "http://" not in html.replace("http://www.w3.org/2000/svg", "") and "https://" not in html
    assert json.loads(json.dumps(payload))["total_rows"] == 4
    assert "<\\/script>" in render({"x": "</script>"})
