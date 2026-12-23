"""ODFW Buoy 10 PDF summary parser tests.

Fixtures (retrieved 2026-12-20): the text layer of each linked season PDF as
extracted by pypdf 7.4.2 (B10_2023..2026, unedited), one real PDF (B10_2023,
77 KB) for the end-to-end path, and an excerpt of the index page's link list.
"""
from datetime import date
import re

import pytest

from estuary_intelligence.ingest.core import Fetcher, RawArchive, run_source
from estuary_intelligence.ingest.sources.odfw_buoy10 import (
    LAYOUTS, PAGE_URL, OdfwBuoy10, discover_pdfs, extract_text, parse_text)
from estuary_intelligence.ingest.units import CANONICAL_UNITS

from .conftest import FakeResponse, FakeSession, fixture_bytes

INDEX = "odfw_columbia_index_excerpt_20261220.html"
PDF_2023 = "odfw_B10_2023_20261220.pdf"
BASE = "https://dfw.state.or.us/fish/OSCRP/CRM/sport_fishery_updates/docs/"


def text(year: int) -> str:
    return fixture_bytes(f"odfw_B10_{year}_pypdf_text_20261220.txt").decode("utf-8")


def rows_for(year: int, start=None, end=None):
    ctx = {"start": (start or date(year, 1, 1)).isoformat(),
           "end": (end or date(year, 12, 31)).isoformat(), "year": year}
    return OdfwBuoy10().parse_extracted(text(year), ctx, "sha")


def get(rows, day, variable):
    hit = [r for r in rows if r.timestamp_utc == f"{day}T00:00:00Z" and r.variable == variable]
    assert len(hit) == 1, (day, variable, hit)
    return hit[0]


def test_discovers_only_b10_links_on_the_page():
    links = discover_pdfs(fixture_bytes(INDEX).decode())
    assert links == {y: f"{BASE}B10_{y}.pdf" for y in (2023, 2024, 2025, 2026)}


def test_plan_fetches_page_and_selects_overlapping_seasons():
    session = FakeSession([("columbia.asp", FakeResponse(fixture_bytes(INDEX), ctype="text/html",
                                                         url=PAGE_URL))])
    fetcher = Fetcher(None, session=session, sleep=lambda s: None)
    reqs = OdfwBuoy10().plan(date(2024, 6, 1), date(2025, 7, 15), fetcher)
    assert [r.url for r in reqs] == [f"{BASE}B10_2024.pdf", f"{BASE}B10_2025.pdf"]
    assert reqs[0].context == {"start": "2024-06-01", "end": "2025-07-15", "year": 2024}
    assert OdfwBuoy10().plan(date(2022, 1, 1), date(2022, 12, 31), fetcher) == []   # not linked


@pytest.mark.parametrize("year,layout,n_days,first,last", [
    (2023, "catch_summary", 91, date(2023, 7, 31), date(2023, 10, 29)),
    (2024, "sample_summary", 88, date(2024, 8, 1), date(2024, 10, 27)),
    (2025, "catch_summary", 94, date(2025, 8, 1), date(2025, 11, 2)),
    (2026, "catch_summary", 93, date(2026, 8, 1), date(2026, 11, 1)),
])
def test_layout_detection_and_day_rows(year, layout, n_days, first, last):
    parsed = parse_text(text(year), year)
    assert parsed["layout"] == layout and len(parsed["days"]) == n_days
    assert parsed["days"][0]["date"] == first and parsed["days"][-1]["date"] == last


def test_catch_summary_values_and_fields():
    rows = rows_for(2026).observations
    aug1 = {r.variable: r for r in rows if r.timestamp_utc == "2026-08-01T00:00:00Z"}
    assert set(aug1) == {v for v in LAYOUTS["catch_summary"]["columns"] if v}
    assert [aug1[v].value for v in ("est_boats", "est_angler_trips", "est_chinook_retained",
                                    "est_coho_retained", "est_steelhead_retained", "est_total_retained",
                                    "est_chinook_released", "est_coho_released",
                                    "est_steelhead_released")] == [453, 1589, 404, 226, 0, 630, 148, 122, 0]
    assert aug1["est_angler_trips"].original_value == "1,589"
    for r in rows:
        assert r.source_id == "odfw_buoy10" and r.station_id == "buoy10_odfw"
        assert r.time_basis == "local_day" and r.aggregation == "daily_estimate"
        assert r.unit == CANONICAL_UNITS[r.variable] == "count" and r.latitude is None


def test_sample_summary_uses_distinct_variables():
    rows = rows_for(2024).observations
    assert {r.variable for r in rows} == {
        "sampled_boats", "sampled_anglers", "sampled_chinook_kept", "sampled_coho_kept",
        "sampled_steelhead_kept", "sampled_total_kept", "reported_chinook_released",
        "reported_coho_released", "reported_steelhead_released"}
    assert get(rows, "2024-08-01", "sampled_anglers").value == 201
    assert get(rows, "2024-08-01", "reported_coho_released").value == 18
    assert {r.aggregation for r in rows} == {"daily_sample_count"}
    # never collides with WDFW creel variable names
    assert not {r.variable for r in rows} & {"boats_sampled", "anglers_sampled", "chinook_kept", "coho_kept"}


def test_blank_rows_are_null_not_zero():
    rows = rows_for(2025).observations
    blank = get(rows, "2025-11-01", "est_coho_retained")
    assert blank.value is None and blank.original_value == "" and blank.quality_flag == "blank"


def test_zero_effort_keeps_effort_zero_but_catch_null():
    rows = rows_for(2023).observations
    trips = get(rows, "2023-08-21", "est_angler_trips")
    assert trips.value == 0 and trips.quality_flag == "zero_effort"
    chinook = get(rows, "2023-08-21", "est_chinook_retained")
    assert chinook.value is None and chinook.original_value == "0" and chinook.quality_flag == "zero_effort"
    # a real zero with effort stays zero
    steel = get(rows, "2023-08-01", "est_steelhead_retained")
    assert steel.value == 0 and steel.quality_flag is None


def test_window_filter_and_season_note():
    res = rows_for(2025, date(2025, 9, 1), date(2025, 9, 7))
    assert {r.timestamp_utc[:10] for r in res.observations} == {f"2025-09-0{d}" for d in range(1, 8)}
    assert res.note and "Clatsop Spit" in res.note
    assert rows_for(2025, date(2025, 1, 1), date(2025, 6, 30)).observations == []


def test_unrecognized_layout_raises():
    t = text(2026)
    with pytest.raises(ValueError, match="title"):
        parse_text(t.replace("Catch Summary Report", "Harvest Report"), 2026)
    with pytest.raises(ValueError, match="header"):
        parse_text(t.replace("Est. Angler", "Angler"), 2026)
    with pytest.raises(ValueError, match="unrecognized lines"):
        parse_text(t + "\nNew column: Sockeye\n", 2026)
    with pytest.raises(ValueError, match="does not match"):
        parse_text(t, 2025)


def test_misaligned_or_short_rows_raise():
    t = text(2026)
    with pytest.raises(ValueError, match="cells"):
        parse_text(t.replace("1-Aug 453 1,589 404", "1-Aug 453 1,589"), 2026)
    with pytest.raises(ValueError, match="printed total"):
        parse_text(t.replace("1-Aug 453 1,589 404 226 0 630", "1-Aug 453 1,589 405 225 0 630"), 2026)
    with pytest.raises(ValueError, match="add to total"):
        parse_text(t.replace("1-Aug 453 1,589 404 226 0 630", "1-Aug 453 1,589 404 226 0 631"), 2026)


def test_end_to_end_real_pdf(tmp_path, store):
    pytest.importorskip("pypdf")
    assert extract_text(fixture_bytes(PDF_2023)).count("Aug") > 20
    session = FakeSession([
        ("columbia.asp", FakeResponse(fixture_bytes(INDEX), ctype="text/html", url=PAGE_URL)),
        ("B10_2023.pdf", FakeResponse(fixture_bytes(PDF_2023), ctype="application/pdf")),
    ])
    src = OdfwBuoy10()
    report = run_source(src, date(2023, 7, 1), date(2023, 12, 31), store,
                        Fetcher(RawArchive(tmp_path / "raw", src.source_id), session=session,
                                sleep=lambda s: None))
    assert report.status == "succeeded" and report.observations == 91 * 9
    path, = store.db.execute("SELECT archive_path FROM raw_files").fetchone()
    assert path.endswith(".pdf") and open(path, "rb").read() == fixture_bytes(PDF_2023)


def test_non_pdf_and_image_only_raise():
    with pytest.raises(ValueError, match="not a PDF"):
        extract_text(b"<html>")
    pypdf = pytest.importorskip("pypdf")
    import io
    w = pypdf.PdfWriter()
    w.add_blank_page(100, 100)
    buf = io.BytesIO()
    w.write(buf)
    with pytest.raises(ValueError, match="no text layer"):
        extract_text(buf.getvalue())


def test_real_image_only_pdf_is_refused():
    """Page 1 of ODFW's 2008 'Lower Columbia River and Buoy 10 Recreational Fisheries' report
    (CRM/reports/08_reports/08_col_sport_report.pdf, 116-page scan, captured 2026-12-21): no text
    layer, so it is skipped with an error instead of guessed (no OCR)."""
    pytest.importorskip("pypdf")
    with pytest.raises(ValueError, match="no text layer"):
        extract_text(fixture_bytes("odfw_crm_2008_col_sport_report_page1_20261221.pdf"))


@pytest.mark.parametrize("year", [2023, 2025, 2026])
def test_daily_total_plus_clatsop_spit_equals_printed_combined_total(year):
    parsed = parse_text(text(year), year)
    assert len(parsed["season_extra"]) == 2          # the cross-check ran on both printed lines


def test_combined_total_mismatch_raises():
    t = text(2025)
    line = next(l for l in t.splitlines() if re.match(r"Combined\s+Grand\s+Total", l.strip()))
    bad = line.replace("67,784", "67,785")
    assert bad != line
    with pytest.raises(ValueError, match="Combined Grand Total column 1"):
        parse_text(t.replace(line, bad), 2025)
    with pytest.raises(ValueError, match="exactly one Clatsop"):
        parse_text(t.replace(line, ""), 2025)


def test_season_totals_from_rows_match_printed_combined_line():
    rows = rows_for(2023).observations
    trips = sum(r.value for r in rows if r.variable == "est_angler_trips")
    assert trips == 56648 and trips + 2028 == 58676   # Combined Grand Total line, same PDF
