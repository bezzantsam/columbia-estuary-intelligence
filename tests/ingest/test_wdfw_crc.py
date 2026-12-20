"""WDFW Washington State Sport Catch Report (2020, publication 02326) parser tests.

Fixtures (captured 2026-12-20 on a GitHub runner, see fixtures/README.md):
* ``wdfw_crc_2020_pages_pypdf_words_20261220.json``: the positioned words that
  ``pdf_words.page_words`` (pypdf 7.4.2) extracted from report pages 26, 38, 56
  and 62 (Tables 6-7, 23, 27 and 28, 31), unedited;
* ``wdfw_crc_2020_pages_26_38_56_62_20261220.pdf``: those four pages copied out of
  the real 9.2 MB PDF with pypdf's PdfWriter (content streams unchanged);
* ``wdfw_publication_02326_excerpt_20261220.html``: the publication page's title,
  heading and download link, cut from the captured page.
"""
from copy import deepcopy
from datetime import date
import json

import pytest

from estuary_intelligence.ingest.core import Fetcher, RawArchive, run_source
from estuary_intelligence.ingest.pdf_words import Word
from estuary_intelligence.ingest.sources.wdfw_crc import (
    PUBLICATIONS, VARIABLES, WdfwCrc, discover_pdf, extract_pages, parse_salmon_monthly,
    parse_steelhead, parse_sturgeon, parse_weekly)
from estuary_intelligence.ingest.units import CANONICAL_UNITS

from .conftest import FakeResponse, FakeSession, fixture_bytes

WORDS = "wdfw_crc_2020_pages_pypdf_words_20261220.json"
PDF = "wdfw_crc_2020_pages_26_38_56_62_20261220.pdf"
PAGE = "wdfw_publication_02326_excerpt_20261220.html"
PAGE_URL = PUBLICATIONS[2020]
PDF_URL = "https://wdfw.wa.gov/sites/default/files/publications/02326/wdfw02326.pdf"
ALL = {"start": "2020-01-01", "end": "2021-12-31", "report_year": 2020, "page_url": PAGE_URL}


def pages() -> dict[int, list[Word]]:
    data = json.loads(fixture_bytes(WORDS))
    return {int(n): [Word.from_list(w) for w in ws] for n, ws in data["pages"].items()}


def parse(pg=None, ctx=ALL):
    return WdfwCrc().parse_pages(pg if pg is not None else pages(), ctx, "sha")


def edit(pg, page, old_text, y_near, new_text=None, dx=0.0):
    """Copy of ``pg`` with one word (by page, text and approximate y) changed or moved."""
    pg = deepcopy(pg)
    hits = [i for i, w in enumerate(pg[page]) if w.text == old_text and abs(w.y - y_near) < 1.5]
    assert len(hits) == 1, (old_text, y_near, hits)
    w = pg[page][hits[0]]
    pg[page][hits[0]] = Word(w.x0 + dx, w.x1 + dx, w.y, new_text if new_text is not None else w.text)
    return pg


def one(rows, **kw):
    hit = [r for r in rows if all(getattr(r, k) == v for k, v in kw.items())]
    assert len(hit) == 1, (kw, hit)
    return hit[0]


def test_discovers_the_report_pdf_from_the_publication_page():
    html = fixture_bytes(PAGE).decode()
    assert discover_pdf(html, PAGE_URL, 2020) == PDF_URL
    with pytest.raises(ValueError, match="not the 2021"):
        discover_pdf(html, PAGE_URL, 2021)
    with pytest.raises(ValueError, match="one report PDF"):
        discover_pdf(html.replace("wdfw02326.pdf", "wdfw02326.html"), PAGE_URL, 2020)


def test_plan_fetches_page_only_for_overlapping_license_year():
    session = FakeSession([("publications/02326", FakeResponse(fixture_bytes(PAGE), ctype="text/html",
                                                               url=PAGE_URL))])
    fetcher = Fetcher(None, session=session, sleep=lambda s: None)
    reqs = WdfwCrc().plan(date(2021, 2, 1), date(2021, 6, 1), fetcher)   # Feb-Mar 2021 is license year 2020
    assert [r.url for r in reqs] == [PDF_URL]
    assert reqs[0].context == {"start": "2021-02-01", "end": "2021-06-01", "report_year": 2020,
                               "page_url": PAGE_URL}
    assert WdfwCrc().plan(date(2021, 4, 1), date(2022, 12, 31), fetcher) == []
    assert len(session.calls) == 1


def test_weekly_area1_tables():
    pg = pages()
    ocean, b10 = parse_weekly(pg, "ocean"), parse_weekly(pg, "buoy10")
    assert (ocean["table"], b10["table"]) == (6, 7)
    assert [d["first"] for d in ocean["rows"]] == [date(2020, 6, 15), date(2020, 6, 22), date(2020, 6, 29),
                                                  date(2020, 7, 6), date(2020, 7, 13), date(2020, 7, 20)]
    assert len(b10["rows"]) == 8 and b10["rows"][-1]["kind"] == "period"
    rows = parse().observations
    r = one(rows, station_id="columbia_r_01_buoy10", dataset="salmon_area1_weekly",
            timestamp_utc="2020-08-17T00:00:00Z", variable="est_angler_trips")
    assert (r.value, r.original_value, r.time_basis, r.aggregation) == (
        10018, "10,018", "local_stat_week", "stat_week_estimate")
    assert r.qualifier == "period=2020-08-17/2020-08-23; week_ending=2020-08-23; report=2020; table=7"
    last = one(rows, station_id="columbia_r_01_buoy10", dataset="salmon_area1_weekly",
               timestamp_utc="2020-09-28T00:00:00Z", variable="est_coho_retained")
    assert (last.value, last.time_basis, last.aggregation) == (157, "local_period", "period_estimate")
    assert last.qualifier.startswith("period=2020-09-28/2020-10-31;")
    coho = one(rows, station_id="marine_area_1_ocean", timestamp_utc="2020-07-06T00:00:00Z",
               variable="est_coho_retained")
    assert coho.value == 3985


def test_blank_cells_and_blank_weeks_are_null():
    rows = parse().observations
    pink = one(rows, station_id="marine_area_1_ocean", timestamp_utc="2020-07-06T00:00:00Z",
               variable="est_pink_retained")
    assert pink.value is None and pink.quality_flag == "blank" and pink.original_value == ""
    closed = [r for r in rows if r.station_id == "columbia_r_01_buoy10" and r.dataset == "salmon_area1_weekly"
              and r.timestamp_utc == "2020-09-07T00:00:00Z"]   # "September 13" row, printed empty
    assert len(closed) == 7 and all(r.value is None and r.quality_flag == "blank" for r in closed)
    assert all(r.value is None or r.value >= 0 for r in rows)


def test_freshwater_salmon_statistical_months_match_buoy10_weeks():
    t = parse_salmon_monthly(pages())
    assert t["table"] == 23 and t["years"] == (2020, 2021) and set(t["blocks"]) == {"519", "521"}
    rows = parse().observations
    month = {r.timestamp_utc[:7]: r.value for r in rows if r.dataset == "freshwater_salmon_monthly"
             and r.station_id == "columbia_r_01_buoy10" and r.variable == "est_chinook_retained"}
    weeks = [r for r in rows if r.dataset == "salmon_area1_weekly" and r.station_id == "columbia_r_01_buoy10"
             and r.variable == "est_chinook_retained" and r.value is not None]
    aug = sum(r.value for r in weeks if "2020-08-10" <= r.timestamp_utc[:10] <= "2020-08-24")
    sep = sum(r.value for r in weeks if "2020-08-31" <= r.timestamp_utc[:10] <= "2020-09-21")
    assert (month["2020-08"], month["2020-09"], month["2020-10"]) == (aug, sep, 3) == (4196, 352, 3)
    feb = one(rows, station_id="columbia_below_bonneville", variable="est_chinook_retained",
              timestamp_utc="2021-02-01T00:00:00Z")
    assert feb.value == 1 and feb.time_basis == "local_stat_month"
    assert feb.qualifier == "stat_month=Feb; license_year=2020-2021; crc=521; report=2020; table=23"
    jacks = [r.value for r in rows if r.station_id == "columbia_below_bonneville"
             and r.variable == "est_jack_chinook_retained" and r.value is not None]
    assert sum(jacks) == 1264


def test_sturgeon_and_steelhead_calendar_months():
    st = parse_sturgeon(pages())
    assert st["table"] == 27 and len(st["areas"]) == 10
    sh = parse_steelhead(pages())
    assert sh["table"] == 31 and [e["section"] for e in sh["sections"]] == [
        "01", "02", "03", "04", "05", "06", "07", "08", "09", "12", "14"]
    rows = parse().observations
    r02 = one(rows, dataset="sturgeon_monthly", station_id="columbia_r_02", timestamp_utc="2020-09-01T00:00:00Z")
    assert (r02.value, r02.variable, r02.time_basis) == (70, "est_white_sturgeon_retained", "local_month")
    assert one(rows, dataset="sturgeon_monthly", station_id="cowlitz_r_below_mayfield_dam",
               timestamp_utc="2020-09-01T00:00:00Z").value == 14
    w = one(rows, dataset="steelhead_monthly", station_id="columbia_r_02",
            variable="est_winter_steelhead_retained", timestamp_utc="2021-03-01T00:00:00Z")
    assert w.value == 41 and w.qualifier == "license_year=2020-2021; crc=521; report=2020; table=31"
    b10 = [r.value for r in rows if r.dataset == "steelhead_monthly" and r.station_id == "columbia_r_01_buoy10"
           and r.value is not None]
    assert sorted(b10) == [75, 115]


def test_row_counts_fields_and_stations():
    res = parse()
    assert len(res.observations) == 458 and sum(r.value is not None for r in res.observations) == 135
    for r in res.observations:
        assert r.source_id == "wdfw_crc" and r.variable in VARIABLES
        assert r.unit == CANONICAL_UNITS[r.variable] == "count" and r.latitude is None
        assert r.timestamp_utc.endswith("T00:00:00Z")
    keys = [(r.dataset, r.station_id, r.variable, r.aggregation, r.timestamp_utc) for r in res.observations]
    assert len(keys) == len(set(keys))
    ids = {s.station_id for s in res.stations}
    assert {"marine_area_1_ocean", "columbia_r_01_buoy10", "columbia_below_bonneville", "columbia_r_02"} <= ids


def test_window_filter():
    ctx = {**ALL, "start": "2020-08-01", "end": "2020-08-31"}
    res = parse(ctx=ctx)
    assert {r.timestamp_utc[:7] for r in res.observations} == {"2020-08"}
    empty = parse(ctx={**ALL, "start": "2019-01-01", "end": "2019-12-31"})
    assert empty.observations == [] and "no rows" in empty.note


def test_wrong_report_year_raises():
    with pytest.raises(ValueError, match="expected 2021"):
        parse(ctx={**ALL, "report_year": 2021})


@pytest.mark.parametrize("change,match", [
    # Buoy 10 week ending Aug 16: Chinook 1,270 -> 1,271 breaks species = total
    (dict(page=26, old_text="1,270", y_near=324.7, new_text="1,271"), "species"),
    # Area 1 ocean: Coho 1,435 moved under the Pink column: column totals no longer match
    (dict(page=26, old_text="1,435", y_near=480.9, dx=67.0), "printed total|species"),
    # a cell between two columns
    (dict(page=26, old_text="1,435", y_near=480.9, dx=30.0), "under no column"),
    # week ending label that is not a Sunday
    (dict(page=26, old_text="21", y_near=510.9, new_text="20"), "not a Sunday"),
    # Table 23 Buoy 10 Aug Chinook moved to Sep: two cells in one column
    (dict(page=38, old_text="4,196", y_near=505.6, dx=36.3), "two cells"),
    # Table 23 Columbia below Bonneville Coho Sep 515 -> 516: month and block totals disagree
    (dict(page=38, old_text="515", y_near=432.9, new_text="516"), "printed total"),
    # sturgeon Columbia R 02 Sep 70 -> 71
    (dict(page=56, old_text="70", y_near=499.8, new_text="71"), "printed total"),
    # steelhead Columbia R 01 Jun 115 -> 116
    (dict(page=62, old_text="115", y_near=506.0, new_text="116"), "printed total"),
    # unknown species word in Table 23
    (dict(page=38, old_text="Coho", y_near=491.2, new_text="Kokanee"), "unknown species"),
])
def test_layout_or_value_problems_raise(change, match):
    with pytest.raises(ValueError, match=match):
        parse(edit(pages(), **change))


def test_missing_table_raises():
    pg = pages()
    del pg[56]
    with pytest.raises(ValueError, match="sturgeon"):
        parse(pg)


def test_end_to_end_real_pdf_pages(tmp_path, store):
    pytest.importorskip("pypdf")
    extracted = extract_pages(fixture_bytes(PDF))
    fixture = pages()
    assert [[w.to_list() for w in extracted[i + 1]] for i in range(4)] == \
        [[w.to_list() for w in fixture[n]] for n in (26, 38, 56, 62)]
    session = FakeSession([   # PDF route first: its URL also contains "publications/02326"
        ("wdfw02326.pdf", FakeResponse(fixture_bytes(PDF), ctype="application/pdf", url=PDF_URL)),
        ("publications/02326", FakeResponse(fixture_bytes(PAGE), ctype="text/html", url=PAGE_URL)),
    ])
    src = WdfwCrc()
    report = run_source(src, date(2020, 4, 1), date(2021, 3, 31), store,
                        Fetcher(RawArchive(tmp_path / "raw", src.source_id), session=session,
                                sleep=lambda s: None))
    assert report.status == "succeeded" and report.observations == 458 and report.requests == 1
    n, = store.db.execute("SELECT COUNT(*) FROM observations WHERE source_id='wdfw_crc'").fetchone()
    assert n == 458
    path, = store.db.execute("SELECT archive_path FROM raw_files").fetchone()
    assert path.endswith(".pdf") and open(path, "rb").read() == fixture_bytes(PDF)
    # the publication page fetched while planning is archived too
    assert list((tmp_path / "raw" / "wdfw_crc" / "publication_page").glob("*/*.html"))


def test_non_pdf_raises():
    with pytest.raises(ValueError, match="not a PDF"):
        extract_pages(b"<html>")
