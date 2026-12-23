"""ODFW Columbia River catch-area (Leadbetter Pt. to Cape Falcon) weekly salmon update parser tests.

Fixture: ``odfw_ocean_nof_sport_update_2026_20261221.pdf``, the whole real file
https://dfw.state.or.us/MRP/salmon/docs/2026_NOF_Sport_Update.pdf, downloaded 2026-12-21
(177,473 bytes, Last-Modified 2026-09-22 19:08 GMT, "Updated through September 13, 2026"), plus the
excerpt of the index page (lines 424-433). Hand-checked values were read from the rendered page 1 and the
text layout of page 2 of that PDF, not from the parser's own output.
"""
from datetime import date

import pytest

from estuary_intelligence.ingest.core import Fetcher, RawArchive, run_source
from estuary_intelligence.ingest.sources import REGISTRY
from estuary_intelligence.ingest.sources.odfw_ocean_sport import (
    INDEX_URL, STATION_OR, STATION_WA_OR, VARIABLES, OdfwOceanSport, discover_reports,
    extract_words, parse_pages, parse_period)
from estuary_intelligence.ingest.units import CANONICAL_UNITS

from .conftest import FakeResponse, FakeSession, fixture_bytes

pytest.importorskip("pypdf")
PDF = "odfw_ocean_nof_sport_update_2026_20261221.pdf"
INDEX = "odfw_ocean_nof_catchindex_excerpt_20261221.html"
URL = "https://dfw.state.or.us/MRP/salmon/docs/2026_NOF_Sport_Update.pdf"
CTX = {"start": "2026-01-01", "end": "2026-12-31", "year": 2026}


@pytest.fixture(scope="module")
def pages():
    return extract_words(fixture_bytes(PDF))


def result(pages_, start="2026-01-01", end="2026-12-31"):
    return OdfwOceanSport().parse_extracted(pages_, {**CTX, "start": start, "end": end}, "sha")


def get(rows, station, variable, start):
    hit = [r for r in rows if r.station_id == station and r.variable == variable
           and r.timestamp_utc == f"{start}T00:00:00Z"]
    assert len(hit) == 1, (station, variable, start, hit)
    return hit[0]


def test_registered_and_variables_are_canonical():
    assert REGISTRY["odfw_ocean_sport"] is OdfwOceanSport
    assert all(CANONICAL_UNITS[v] == "count" for v in VARIABLES)


def test_discovers_the_season_link():
    assert discover_reports(fixture_bytes(INDEX).decode()) == {2026: URL}
    with pytest.raises(ValueError, match="two different"):
        discover_reports('<a href="docs/2026_NOF_Sport_Update.pdf">a</a>'
                         '<a href="old/2026_NOF_Sport_Update.pdf">b</a>')


def test_plan_requests_only_linked_years_in_the_window():
    session = FakeSession([("catchindex.asp", FakeResponse(fixture_bytes(INDEX), ctype="text/html",
                                                           url=INDEX_URL))])
    fetcher = Fetcher(None, session=session, sleep=lambda s: None)
    reqs = OdfwOceanSport().plan(date(2026, 6, 1), date(2026, 9, 30), fetcher)
    assert [r.url for r in reqs] == [URL] and reqs[0].context["year"] == 2026
    assert OdfwOceanSport().plan(date(2025, 1, 1), date(2025, 12, 31), fetcher) == []


def test_parse_period_labels():
    assert parse_period("June 15-21", 2026) == (date(2026, 6, 15), date(2026, 6, 21))
    assert parse_period("Jun. 29-Jul. 5", 2026) == (date(2026, 6, 29), date(2026, 7, 5))
    assert parse_period("Aug. 31 - Sept. 6", 2026) == (date(2026, 8, 31), date(2026, 9, 6))
    with pytest.raises(ValueError):
        parse_period("Smarch 3-9", 2026)


def test_parsed_structure(pages):
    parsed = parse_pages(pages, 2026)
    assert parsed["year"] == 2026 and parsed["through"] == date(2026, 9, 13)
    for key in ("oregon", "wa_or"):
        weeks = parsed["tables"][key]
        assert [w["start"] for w in weeks][0] == date(2026, 6, 8) and len(weeks) == 17
        assert [w["has_figures"] for w in weeks] == [False] + [True] * 13 + [False] * 3
    # ODFW's own per-angler figure for WA & OR June 15-21 does not follow from the counts (0.80)
    assert len(parsed["warnings"]) == 1 and "wa_or June 15-21" in parsed["warnings"][0]


def test_oregon_hand_checked_values(pages):
    """Page 1, "Preliminary Oregon Effort and Catch ... through 9/13/2026" (rendered page)."""
    res = result(pages)
    rows = res.observations
    # row "August 10-16": 5,572 trips; harvested Coho 5,322, Chinook 2,454; released Coho 3,476, Chinook 1,696
    want = {"est_angler_trips": 5572, "est_coho_retained": 5322, "est_chinook_retained": 2454,
            "est_coho_released": 3476, "est_chinook_released": 1696}
    got = {v: get(rows, STATION_OR, v, "2026-08-10") for v in want}
    assert {v: r.value for v, r in got.items()} == want
    assert got["est_angler_trips"].original_value == "5,572"
    # row "June 15-21" (first week with numbers): 63 / 9 / 39 / 1 / 18
    assert [get(rows, STATION_OR, v, "2026-06-15").value for v in want] == [63, 9, 39, 1, 18]
    # row "Jun. 29-Jul. 5" starts Monday June 29; "Aug. 31 - Sept. 6" starts August 31
    assert get(rows, STATION_OR, "est_coho_released", "2026-06-29").value == 205
    assert get(rows, STATION_OR, "est_chinook_released", "2026-08-31").value == 19
    # row "Sept. 7-13": Chinook harvested 3 and released 3
    assert get(rows, STATION_OR, "est_chinook_retained", "2026-09-07").value == 3
    assert get(rows, STATION_OR, "est_chinook_released", "2026-09-07").value == 3
    # "June 8-14" and "Sept. 14-20"... print only NA: no rows
    assert not [r for r in rows if r.timestamp_utc[:10] in ("2026-06-08", "2026-09-14", "2026-09-21")]


def test_blank_cells_are_null_missing_not_zero(pages):
    rows = result(pages).observations
    # row "August 24-30": Chinook harvested and Chinook released are blank (red-shaded in the PDF)
    for v in ("est_chinook_retained", "est_chinook_released"):
        r = get(rows, STATION_OR, v, "2026-08-24")
        assert (r.value, r.original_value, r.quality_flag) == (None, "", "missing")
    assert get(rows, STATION_OR, "est_coho_retained", "2026-08-24").value == 128
    # row "Aug. 31 - Sept. 6": Chinook harvested blank, released 19
    assert get(rows, STATION_OR, "est_chinook_retained", "2026-08-31").quality_flag == "missing"


def test_wa_or_hand_checked_values_and_fields(pages):
    """Page 2, "Preliminary WA & OR Effort & Catch ... through 9/13/2026"."""
    res = result(pages)
    rows = [r for r in res.observations if r.station_id == STATION_WA_OR]
    assert {r.variable for r in rows} == {"est_angler_trips", "est_coho_retained", "est_chinook_retained"}
    assert len(rows) == 13 * 3
    # row "August 10-16": 11,988 trips, Coho 10,588, Chinook 4,555
    assert [get(rows, STATION_WA_OR, v, "2026-08-10").value
            for v in ("est_angler_trips", "est_coho_retained", "est_chinook_retained")] == [11988, 10588, 4555]
    # row "August 24-30": Chinook printed 0 here and stays 0
    zero = get(rows, STATION_WA_OR, "est_chinook_retained", "2026-08-24")
    assert (zero.value, zero.original_value, zero.quality_flag) == (0, "0", None)
    for r in res.observations:
        assert r.source_id == "odfw_ocean_sport" and r.dataset == "ocean_salmon_columbia_catch_area_weekly"
        assert r.time_basis == "local_stat_week" and r.aggregation == "stat_week_total"
        assert r.unit == "count" and r.original_unit == "count" and r.latitude is None
        assert r.qualifier.endswith("through=2026-09-13; preliminary") and "period=" in r.qualifier
    q = get(rows, STATION_WA_OR, "est_angler_trips", "2026-06-29").qualifier
    assert q == "period=2026-06-29/2026-07-05; table=wa_or; through=2026-09-13; preliminary"
    assert len(res.observations) == 13 * 5 + 13 * 3
    assert {s.station_id for s in res.stations} == {STATION_OR, STATION_WA_OR}
    assert "wa_or June 15-21" in res.note


def test_totals_and_per_angler_columns_are_not_stored(pages):
    rows = result(pages).observations
    assert not [r for r in rows if r.value in (19225, 22616, 47689, 52292)]
    assert {r.variable for r in rows} == set(VARIABLES)


def test_window_filter_uses_the_week_start(pages):
    assert len(result(pages, "2026-08-10", "2026-08-10").observations) == 5 + 3
    res = result(pages, "2026-10-01", "2026-12-31")
    assert res.observations == [] and "no weeks with figures" in res.note


def _mutated(pages, find, replace=None, drop=False, dx=0.0, ymin=0.0, ymax=1e9, once=False):
    out, done = [], False
    for page in pages:
        items = []
        for x, y, t in page:
            if t == find and ymin <= y <= ymax and not (once and done):
                done = True
                if drop:
                    continue
                x, t = x + dx, replace or t
            items.append((x, y, t))
        out.append(items)
    return out


@pytest.mark.parametrize("find,kw,why", [
    ("5,572", dict(replace="5,573"), "add up"),
    ("1,696", dict(replace="1,697"), "add up"),
    ("19,225", dict(replace="19,226"), "add up"),
    ("5,572", dict(dx=9.0), "fits no column"),
    ("Chinook", dict(replace="Steelhead"), "species columns"),
    ("9/13/2026", dict(replace="9/14/2026", once=True), "'through' dates differ"),
    ("Preliminary 2026 Oregon Ocean Recreational Salmon Estimates:",
     dict(replace="Preliminary 2025 Oregon Ocean Recreational Salmon Estimates:"), "link year"),
    ("Preliminary 2026 Oregon Ocean Recreational Salmon Estimates:",
     dict(replace="FINAL 2026 Oregon Ocean Recreational Salmon Estimates:"), "title"),
    ("August 10-16", dict(replace="August 10-17"), "Monday-Sunday"),
    ("August 10-16", dict(replace="August 11-17"), "Monday-Sunday"),
    ("22,616", dict(replace="22,617", ymin=590, ymax=610), "differ from the landings block"),
])
def test_anything_unexpected_is_skipped_with_a_note_not_guessed(pages, find, kw, why):
    """Edits of the real extracted items, made in memory only, to show what gets skipped."""
    changed = _mutated(pages, find, **kw)
    with pytest.raises(ValueError, match=why):
        parse_pages(changed, 2026)
    res = result(changed)
    assert res.observations == [] and res.note.startswith("SKIPPED 2026 Columbia catch-area update")


def test_missing_table_is_skipped(pages):
    changed = [[i for i in page if "WA & OR" not in i[2]] for page in pages]
    with pytest.raises(ValueError, match="expected the Oregon and WA & OR tables"):
        parse_pages(changed, 2026)


def test_not_a_pdf_is_skipped():
    with pytest.raises(ValueError, match="not a PDF"):
        extract_words(b"<html>moved</html>")


def test_end_to_end_real_pdf_through_the_store(tmp_path, store):
    session = FakeSession([
        ("catchindex.asp", FakeResponse(fixture_bytes(INDEX), ctype="text/html", url=INDEX_URL)),
        ("2026_NOF_Sport_Update.pdf", FakeResponse(fixture_bytes(PDF), ctype="application/pdf")),
    ])
    src = OdfwOceanSport()
    archive = RawArchive(tmp_path / "raw", src.source_id)
    report = run_source(src, date(2026, 6, 1), date(2026, 9, 30), store,
                        Fetcher(archive, session=session, sleep=lambda s: None))
    assert report.status == "succeeded" and report.observations == 104 and report.requests == 1
    value, flag, original = store.db.execute(
        "SELECT value, quality_flag, original_value FROM observations WHERE station_id=? AND "
        "variable='est_coho_released' AND timestamp_utc='2026-08-03T00:00:00Z'", (STATION_OR,)).fetchone()
    assert (value, flag, original) == (1937, None, "1,937")
    assert store.db.execute("SELECT COUNT(*) FROM stations").fetchone()[0] == 2
    raw_path, = store.db.execute("SELECT archive_path FROM raw_files").fetchone()
    assert open(raw_path, "rb").read() == fixture_bytes(PDF)      # archived byte for byte


def test_http_404_is_recorded_not_parsed():
    from .conftest import fetch_one
    from estuary_intelligence.ingest.core import Request
    req = Request(URL, None, dataset="x", station_id=None, allow_status=(404,), context=CTX)
    _, res = fetch_one(OdfwOceanSport(), req, b"gone", status=404, ctype="text/html")
    assert res.observations == [] and "HTTP 404" in res.note and res.note.startswith("SKIPPED")
