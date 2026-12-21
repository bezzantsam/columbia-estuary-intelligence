"""ODFW weekly ocean recreational salmon estimates (by port) parser tests.

Fixtures were captured on a GitHub runner 2026-12-21 17:06 UTC (fixtures/README.md): the text
layer of seven weekly PDFs as extracted by pypdf 7.4.2 (unedited), one real PDF (week 33) for
the end-to-end path, and whole lines of the index page. All 2026 reports share one layout.

Hand-checked values were read from the rendered page 1 (the only page) of the captured PDF,
not from the text extract: the row and column are named beside each one.
"""
from datetime import date
import importlib.util
import json
from pathlib import Path

import pytest

from estuary_intelligence.ingest.core import Fetcher, RawArchive, run_source
from estuary_intelligence.ingest.sources import REGISTRY
from estuary_intelligence.ingest.sources.odfw_ocean_salmon import (
    INDEX_URL, PORTS, STORED, OdfwOceanSalmon, discover_weeks, parse_text, read_cell)
from estuary_intelligence.ingest.units import CANONICAL_UNITS

from .conftest import FakeResponse, FakeSession, fixture_bytes

INDEX = "odfw_ocean_salmon_catchindex_excerpt_20261221.html"
PDF_33 = "odfw_ocean_salmon_Wk_33_2026_20261221.pdf"
BASE = "https://dfw.state.or.us/MRP/salmon/docs/"
WEEKS = (11, 19, 25, 33, 37, 39, 44)


def url(week: int) -> str:
    return f"{BASE}Wk_{week}_2026_Sport_Salmon_Estimates.pdf"


def text(week: int) -> str:
    return fixture_bytes(f"odfw_ocean_salmon_Wk_{week}_2026_pypdf_text_20261221.txt").decode("utf-8")


def result_for(week: int, start=date(2026, 1, 1), end=date(2026, 12, 31), txt=None):
    ctx = {"start": start.isoformat(), "end": end.isoformat(), "year": 2026, "week": week}
    return OdfwOceanSalmon().parse_extracted(txt if txt is not None else text(week), ctx, "sha")


def get(rows, port, variable):
    hit = [r for r in rows if r.station_id == f"ocean_port_{port}" and r.variable == variable]
    assert len(hit) == 1, (port, variable, hit)
    return hit[0]


def test_registered():
    assert REGISTRY["odfw_ocean_salmon"] is OdfwOceanSalmon


def test_discovers_only_weekly_sport_links():
    links = discover_weeks(fixture_bytes(INDEX).decode())
    # weeks 11-44 are linked (the newest twice: headline and list); troll PDFs are not picked up
    assert links == {(2026, w): url(w) for w in range(11, 45)}
    with pytest.raises(ValueError, match="two different"):
        discover_weeks('<a href="docs/Wk_11_2026_Sport_Salmon_Estimates.pdf">a</a>'
                       '<a href="old/Wk_11_2026_Sport_Salmon_Estimates.pdf">b</a>')


def test_plan_fetches_index_and_selects_weeks_near_the_window():
    session = FakeSession([("catchindex.asp", FakeResponse(fixture_bytes(INDEX), ctype="text/html",
                                                           url=INDEX_URL))])
    fetcher = Fetcher(None, session=session, sleep=lambda s: None)
    reqs = OdfwOceanSalmon().plan(date(2026, 8, 10), date(2026, 8, 16), fetcher)
    assert [r.context["week"] for r in reqs] == [31, 32, 33, 34, 35]   # 14-day margin each side
    assert reqs[2].url == url(33) and reqs[2].allow_status == (404,)
    assert reqs[2].context == {"start": "2026-08-10", "end": "2026-08-16", "year": 2026, "week": 33}
    assert OdfwOceanSalmon().plan(date(2025, 1, 1), date(2025, 12, 31), fetcher) == []   # not linked
    assert len(OdfwOceanSalmon().plan(date(2026, 1, 1), date(2026, 12, 31), fetcher)) == 34


@pytest.mark.parametrize("week,start,end", [
    (11, date(2026, 3, 9), date(2026, 3, 15)), (19, date(2026, 5, 4), date(2026, 5, 10)),
    (25, date(2026, 6, 15), date(2026, 6, 21)), (33, date(2026, 8, 10), date(2026, 8, 16)),
    (37, date(2026, 9, 7), date(2026, 9, 13)), (39, date(2026, 9, 21), date(2026, 9, 27)),
    (44, date(2026, 10, 26), date(2026, 11, 1)),
])
def test_every_fixture_parses_with_printed_week_and_all_ports(week, start, end):
    parsed = parse_text(text(week), 2026, week)
    assert (parsed["year"], parsed["week"], parsed["start"], parsed["end"]) == (2026, week, start, end)
    assert [p["name"] for p in parsed["ports"]] == list(PORTS)
    rows = result_for(week).observations
    assert len(rows) == 12 * 6


def test_week_33_hand_checked_values_and_fields():
    """Wk_33_2026_Sport_Salmon_Estimates.pdf, page 1, "Through Week 33 (August 10 - August 16)"."""
    res = result_for(33)
    rows = res.observations
    # row "Astoria": Angler trips Weekly 2026 = 5,572, Cumulative 2026 = 16,631;
    # Chinook Weekly 2,454, Cumulative 6,714; Coho Weekly 5,322, Cumulative 18,320
    astoria = {r.variable: r for r in rows if r.station_id == "ocean_port_astoria"}
    assert {v: r.value for v, r in astoria.items()} == {
        "est_angler_trips": 5572, "est_angler_trips_cumulative": 16631,
        "est_chinook_retained": 2454, "est_chinook_retained_cumulative": 6714,
        "est_coho_retained": 5322, "est_coho_retained_cumulative": 18320}
    assert astoria["est_angler_trips"].original_value == "5,572"
    assert astoria["est_coho_retained"].aggregation == "stat_week_total"
    assert astoria["est_coho_retained_cumulative"].aggregation == "season_cumulative"
    # row "Brookings": Chinook Cumulative 2026 = 6,270; row "Garibaldi": Coho Weekly = 3,017
    assert get(rows, "brookings", "est_chinook_retained_cumulative").value == 6270
    assert get(rows, "garibaldi", "est_coho_retained").value == 3017
    # row "Port Orford": trips and Chinook "*", Coho Weekly and Cumulative 2026 = 0
    orford = get(rows, "port_orford", "est_angler_trips")
    assert (orford.value, orford.original_value, orford.quality_flag) == (None, "*", "not_sampled")
    assert get(rows, "port_orford", "est_coho_retained").value == 0
    # row "Gold Beach": Weekly 0 / 0 / 0 with Cumulative 335 / 118 / 11
    gold = get(rows, "gold_beach", "est_chinook_retained")
    assert (gold.value, gold.quality_flag) == (0, "zero_effort")
    cum = get(rows, "gold_beach", "est_angler_trips_cumulative")
    assert (cum.value, cum.quality_flag) == (335, None)
    for r in rows:
        assert r.source_id == "odfw_ocean_salmon" and r.dataset == "ocean_sport_salmon_weekly"
        assert r.timestamp_utc == "2026-08-10T00:00:00Z" and r.time_basis == "local_stat_week"
        assert r.qualifier == "stat_week=33; period=2026-08-10/2026-08-16; preliminary"
        assert r.unit == CANONICAL_UNITS[r.variable] == "count" and r.original_unit == "count"
        assert r.latitude is None and r.longitude is None
    stations = {s.station_id: s for s in res.stations}
    assert len(stations) == 12 and stations["ocean_port_astoria"].extra["columbia_river_port"] is True
    assert stations["ocean_port_newport"].extra["columbia_river_port"] is False
    assert stations["ocean_port_astoria"].latitude is None


def test_prior_year_columns_and_total_row_are_not_stored():
    rows = result_for(33).observations
    assert {r.variable for r in rows} == {v for v, _ in STORED.values()}
    assert not [r for r in rows if "total" in r.station_id]
    # Astoria's 2025 and 2024 cumulative angler trips (13,109 and 12,013) appear nowhere
    assert not [r for r in rows if r.value in (13109, 12013)]


def test_week_19_closed_cells_and_counts_printed_beside_a_closure_mark():
    """Wk_19_2026_Sport_Salmon_Estimates.pdf, page 1, "Through Week 19 (May 04 - May 10)"."""
    rows = result_for(19).observations
    # row "Astoria": "**" under angler trips, "****" under Chinook, "***" under Coho
    for variable, cell, flag in (("est_angler_trips", "**", "closed_salmon"),
                                 ("est_chinook_retained", "****", "closed_chinook"),
                                 ("est_coho_retained_cumulative", "***", "closed_coho")):
        r = get(rows, "astoria", variable)
        assert (r.value, r.original_value, r.quality_flag) == (None, cell, flag)
    # row "Newport": Coho Weekly "***3", Cumulative "***3"; row "Brookings": "***2", "***2";
    # the printed Coho Total is 5 and 5, i.e. ODFW counts them
    newport = get(rows, "newport", "est_coho_retained")
    assert (newport.value, newport.original_value, newport.quality_flag) == (
        3, "***3", "closed_coho_with_count")
    assert get(rows, "brookings", "est_coho_retained_cumulative").value == 2
    assert parse_text(text(19))["total"][8:10] == ["5", "5"]
    # row "Brookings": Angler trips Weekly 665, Cumulative 4,145; Chinook Weekly 366
    assert get(rows, "brookings", "est_angler_trips").value == 665
    assert get(rows, "brookings", "est_angler_trips_cumulative").value == 4145
    assert get(rows, "brookings", "est_chinook_retained").value == 366
    # row "Bandon": trips 0, Chinook 0, Coho "***": the zeros are flagged, the closed cell stays closed
    assert get(rows, "bandon", "est_angler_trips").quality_flag == "zero_effort"
    assert get(rows, "bandon", "est_coho_retained").quality_flag == "closed_coho"


def test_other_mixed_cells_in_weeks_37_and_39():
    r = get(result_for(37).observations, "astoria", "est_chinook_retained")
    assert (r.value, r.original_value, r.quality_flag) == (3, "****3", "closed_chinook_with_count")
    r = get(result_for(39).observations, "astoria", "est_angler_trips")
    assert (r.value, r.original_value, r.quality_flag) == (5, "**5", "closed_salmon_with_count")


def test_first_week_astoria_closed_everywhere_is_null_not_zero():
    rows = [r for r in result_for(11).observations if r.station_id == "ocean_port_astoria"]
    assert len(rows) == 6 and all(r.value is None and r.quality_flag.startswith("closed_") for r in rows)


def test_read_cell():
    assert read_cell("1,234") == (1234.0, None) and read_cell("0") == (0.0, None)
    assert read_cell("*") == (None, "not_sampled")
    for bad in ("*****", "12*", "1,23", "-", "n/a", ""):
        with pytest.raises(ValueError):
            read_cell(bad)


def test_window_filter_uses_the_printed_week_start():
    assert len(result_for(33, date(2026, 8, 10), date(2026, 8, 10)).observations) == 72
    res = result_for(33, date(2026, 8, 11), date(2026, 8, 31))
    assert res.observations == [] and "outside this window" in res.note


@pytest.mark.parametrize("old,new,why", [
    ("PRELIMINARY 2026", "FINAL 2026", "layout"),
    ("NUMBER OF FISH HARVESTED", "NUMBER OF FISH RELEASED", "layout"),
    ("****Area closed to Chinook salmon fishing", "****Area closed", "legend"),
    ("Astoria 5,572", "Ilwaco 5,572", "port rows"),
    ("Astoria 5,572", "Astoria 5,573", "printed Total"),
    ("Astoria 5,572", "Astoria n/a", "unreadable"),
    ("Astoria 5,572", "Astoria", "unreadable"),
    ("Through Week 33", "Through Week 34", "link says week 33"),
    ("(August 10 - August 16)", "(August 10 - August 17)", "Monday-Sunday"),
    ("PRELIMINARY 2026", "PRELIMINARY 2025", "link year"),
])
def test_anything_unexpected_is_skipped_with_a_note_not_guessed(old, new, why):
    """Synthetic edits of the real week-33 text, made in memory only, to show what gets skipped."""
    original = text(33)
    assert old in original
    changed = original.replace(old, new, 1)
    with pytest.raises(ValueError, match=why):
        parse_text(changed, 2026, 33)
    res = result_for(33, txt=changed)
    assert res.observations == [] and res.note.startswith("SKIPPED week 33 of 2026")


def test_end_to_end_real_pdf_and_a_linked_week_the_server_does_not_have(tmp_path, store):
    pytest.importorskip("pypdf")
    session = FakeSession([
        ("catchindex.asp", FakeResponse(fixture_bytes(INDEX), ctype="text/html", url=INDEX_URL)),
        ("Wk_33_2026_Sport", FakeResponse(fixture_bytes(PDF_33), ctype="application/pdf")),
        ("_2026_Sport", FakeResponse(b"The resource you are looking for has been removed.",
                                     status=404, ctype="text/html")),
    ])
    src = OdfwOceanSalmon()
    report = run_source(src, date(2026, 8, 10), date(2026, 8, 16), store,
                        Fetcher(RawArchive(tmp_path / "raw", src.source_id), session=session,
                                sleep=lambda s: None))
    assert report.status == "succeeded" and report.observations == 72 and report.requests == 5
    assert sum("SKIPPED" in n and "HTTP 404" in n for n in report.notes) == 4
    value, flag = store.db.execute(
        "SELECT value, quality_flag FROM observations WHERE station_id='ocean_port_astoria' "
        "AND variable='est_chinook_retained'").fetchone()
    assert (value, flag) == (2454, None)
    assert store.db.execute("SELECT COUNT(*) FROM stations").fetchone()[0] == 12


def test_capture_job_saves_index_links_and_only_listed_weeks(tmp_path):
    path = Path(__file__).resolve().parents[2] / "scripts" / "ci_capture.py"
    spec = importlib.util.spec_from_file_location("ci_capture_ocean_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    class FakeCapture:
        def __init__(self, root):
            self.root, self.calls = root, []

        def get(self, url, name, params=None, keep=True):
            self.calls.append((url, name))
            return fixture_bytes(INDEX)

    cap = FakeCapture(tmp_path)
    links = module.capture_odfw_ocean_salmon(cap, weeks=(11, 44), pause=0)
    assert cap.calls == [(module.ODFW_OCEAN_SALMON, "odfw_ocean_salmon_catchindex.html"),
                         (url(11), "odfw_ocean_salmon_Wk_11_2026_Sport.pdf"),
                         (url(44), "odfw_ocean_salmon_Wk_44_2026_Sport.pdf")]
    saved = json.loads((tmp_path / "odfw_ocean_salmon_sport_links.json").read_text())
    assert len(saved) == len(links) == 34 and len(saved[-1]["link_texts"]) == 2
    assert "odfw_ocean_salmon" in module.JOBS and module.main(["no_such_job"]) == 2
