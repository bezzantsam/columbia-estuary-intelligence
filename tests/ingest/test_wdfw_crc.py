"""WDFW Washington State Sport Catch Report parser tests (reports 2018-2021).

Fixtures (see fixtures/README.md), all derived unedited from PDFs and pages captured on a
GitHub runner (2020 monthly/weekly pages 2026-12-20; everything else 2026-12-21):
* ``wdfw_crc_<year>_pages_pypdf_words_*.json``: the positioned words that
  ``pdf_words.page_words`` (pypdf 7.4.2) extracted from the report pages holding the parsed
  tables (2020: pages 26, 38, 56, 62 = Tables 6-7, 23, 27, 31; page 24 = Table 4 is in
  ``wdfw_crc_2020_table4_page_24_pypdf_words_20261221.json``);
* ``wdfw_crc_<year>_pages_<n>_..._20261221.pdf``: those pages copied out of the real PDF
  with pypdf's PdfWriter (content streams unchanged);
* ``wdfw_publication_<id>_excerpt_*.html``: the publication page's title, heading and
  download link, cut from the captured page.

"Hand-checked" values below were read from the rendered page image of the fixture PDF and
compared with the positioned words; each says which printed page, row and column it is.
"""
from copy import deepcopy
from datetime import date
import json

import pytest

from estuary_intelligence.ingest.core import Fetcher, RawArchive, run_source
from estuary_intelligence.ingest.pdf_words import Word
from estuary_intelligence.ingest.sources.wdfw_crc import (
    ANNUAL_COLUMNS, ERRATA, KNOWN_ROUNDING, PUBLICATIONS, VARIABLES, WdfwCrc, discover_pdf, extract_pages,
    parse_annual, parse_salmon_monthly, parse_steelhead, parse_sturgeon, parse_weekly)
from estuary_intelligence.ingest.units import CANONICAL_UNITS

from .conftest import FakeResponse, FakeSession, fixture_bytes

WORDS = "wdfw_crc_2020_pages_pypdf_words_20261220.json"
WORDS_T4 = "wdfw_crc_2020_table4_page_24_pypdf_words_20261221.json"
PDF = "wdfw_crc_2020_pages_24_26_38_56_62_20261221.pdf"
# report year -> (publication id, words JSON, page-excerpt PDF, its pages, publication page excerpt)
OTHER = {
    2018: ("02158", "wdfw_crc_2018_pages_pypdf_words_20261221.json",
           "wdfw_crc_2018_pages_26_38_56_62_63_20261221.pdf", (26, 38, 56, 62, 63),
           "wdfw_publication_02158_excerpt_20261221.html"),
    2019: ("02257", "wdfw_crc_2019_pages_pypdf_words_20261221.json",
           "wdfw_crc_2019_pages_26_39_56_62_20261221.pdf", (26, 39, 56, 62),
           "wdfw_publication_02257_excerpt_20261221.html"),
    2021: ("02469", "wdfw_crc_2021_pages_pypdf_words_20261221.json",
           "wdfw_crc_2021_pages_26_37_56_61_20261221.pdf", (26, 37, 56, 61),
           "wdfw_publication_02469_excerpt_20261221.html"),
}
PAGE = "wdfw_publication_02326_excerpt_20261220.html"
PAGE_URL = PUBLICATIONS[2020]
PDF_URL = "https://wdfw.wa.gov/sites/default/files/publications/02326/wdfw02326.pdf"
ALL = {"start": "2020-01-01", "end": "2021-12-31", "report_year": 2020, "page_url": PAGE_URL}
EVERYTHING = {**ALL, "start": "1971-01-01"}


def _words(name: str) -> dict[int, list[Word]]:
    data = json.loads(fixture_bytes(name))
    return {int(n): [Word.from_list(w) for w in ws] for n, ws in data["pages"].items()}


def pages() -> dict[int, list[Word]]:
    """The 2020 report's parsed pages: 24 (Table 4), 26, 38, 56, 62."""
    return {**_words(WORDS), **_words(WORDS_T4)}


def year_pages(year: int) -> dict[int, list[Word]]:
    return _words(OTHER[year][1])


def parse_year(year: int, pg=None, **ctx):
    full = {"start": f"{year}-01-01", "end": f"{year + 1}-12-31", "report_year": year,
            "page_url": PUBLICATIONS[year], **ctx}
    return WdfwCrc().parse_pages(pg if pg is not None else year_pages(year), full, "sha")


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


def _page_routes():
    routes = [("publications/02326", FakeResponse(fixture_bytes(PAGE), ctype="text/html", url=PAGE_URL))]
    for year, (pub, _w, _p, _n, excerpt) in OTHER.items():
        routes.append((f"publications/{pub}", FakeResponse(fixture_bytes(excerpt), ctype="text/html",
                                                           url=PUBLICATIONS[year])))
    return routes


def test_other_years_publication_pages_state_their_year_and_link_one_pdf():
    assert sorted(PUBLICATIONS) == [2018, 2019, 2020, 2021]
    for year, (pub, _w, _p, _n, excerpt) in OTHER.items():
        html = fixture_bytes(excerpt).decode()
        assert PUBLICATIONS[year] == f"https://wdfw.wa.gov/publications/{pub}"
        assert discover_pdf(html, PUBLICATIONS[year], year) == \
            f"https://wdfw.wa.gov/sites/default/files/publications/{pub}/wdfw{pub}.pdf"
        with pytest.raises(ValueError, match="is not the"):
            discover_pdf(html, PUBLICATIONS[year], year + 1)


def test_plan_fetches_page_only_for_overlapping_license_year():
    session = FakeSession(_page_routes())
    fetcher = Fetcher(None, session=session, sleep=lambda s: None)
    reqs = WdfwCrc().plan(date(2020, 11, 1), date(2020, 12, 31), fetcher)   # inside license year 2020 only
    assert [r.url for r in reqs] == [PDF_URL]
    assert reqs[0].context == {"start": "2020-11-01", "end": "2020-12-31", "report_year": 2020,
                               "page_url": PAGE_URL}
    assert len(session.calls) == 1
    assert WdfwCrc().plan(date(2022, 4, 1), date(2023, 12, 31), fetcher) == []   # no report listed after 2021
    assert len(session.calls) == 1
    reqs = WdfwCrc().plan(date(2021, 2, 1), date(2021, 6, 1), fetcher)   # Feb-Mar 2021 is license year 2020
    assert [r.context["report_year"] for r in reqs] == [2020, 2021]
    reqs = WdfwCrc().plan(date(2021, 2, 1), date(2021, 3, 31), fetcher)
    assert [r.context["report_year"] for r in reqs] == [2020]
    reqs = WdfwCrc().plan(date(2018, 6, 1), date(2022, 1, 1), fetcher)
    assert [r.context["report_year"] for r in reqs] == [2018, 2019, 2020, 2021]
    # before the 2018 report only the 2020 report (its annual table starts in 1971) has rows
    reqs = WdfwCrc().plan(date(1990, 1, 1), date(1995, 12, 31), fetcher)
    assert [r.context["report_year"] for r in reqs] == [2020]
    assert WdfwCrc().plan(date(1960, 1, 1), date(1970, 12, 31), fetcher) == []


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
    assert res.note is None   # nothing skipped, no rounding differences in the 2020 report
    annual = [r for r in res.observations if r.dataset == "salmon_annual_by_area"]
    assert len(annual) == 21 and {r.timestamp_utc for r in annual} == {"2020-04-01T00:00:00Z"}   # Table 4 row 2020
    monthly = [r for r in res.observations if r.dataset != "salmon_annual_by_area"]
    assert len(monthly) == 458 and sum(r.value is not None for r in monthly) == 135
    for r in res.observations:
        assert r.source_id == "wdfw_crc" and r.variable in VARIABLES
        assert r.unit == CANONICAL_UNITS[r.variable] == "count" and r.latitude is None
        assert r.timestamp_utc.endswith("T00:00:00Z")
    keys = [(r.dataset, r.station_id, r.variable, r.aggregation, r.timestamp_utc) for r in res.observations]
    assert len(keys) == len(set(keys))
    ids = {s.station_id for s in res.stations}
    assert {"marine_area_1_ocean", "columbia_r_01_buoy10", "columbia_below_bonneville", "columbia_r_02"} <= ids
    assert ids == {r.station_id for r in res.observations}
    # section 09 is printed as separate reaches, so its id carries the printed reach name
    assert "columbia_r_09_i_182_bridge_to_old_hanford_townsite" in ids and "columbia_r_09" not in ids


def test_window_filter():
    ctx = {**ALL, "start": "2020-08-01", "end": "2020-08-31"}
    res = parse(ctx=ctx)
    assert {r.timestamp_utc[:7] for r in res.observations} == {"2020-08"}
    empty = parse(ctx={**ALL, "start": "1960-01-01", "end": "1970-12-31"})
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
    assert [[w.to_list() for w in extracted[i + 1]] for i in range(5)] == \
        [[w.to_list() for w in fixture[n]] for n in (24, 26, 38, 56, 62)]
    session = FakeSession([   # PDF route first: its URL also contains "publications/02326"
        ("wdfw02326.pdf", FakeResponse(fixture_bytes(PDF), ctype="application/pdf", url=PDF_URL)),
        *_page_routes(),
    ])
    src = WdfwCrc()
    report = run_source(src, date(2020, 4, 1), date(2021, 3, 31), store,
                        Fetcher(RawArchive(tmp_path / "raw", src.source_id), session=session,
                                sleep=lambda s: None))
    # 458 weekly/monthly rows plus the 21 columns of Table 4's 2020 row
    assert report.status == "succeeded" and report.observations == 479 and report.requests == 1
    n, = store.db.execute("SELECT COUNT(*) FROM observations WHERE source_id='wdfw_crc'").fetchone()
    assert n == 479
    path, = store.db.execute("SELECT archive_path FROM raw_files").fetchone()
    assert path.endswith(".pdf") and open(path, "rb").read() == fixture_bytes(PDF)
    # the publication page fetched while planning is archived too
    assert list((tmp_path / "raw" / "wdfw_crc" / "publication_page").glob("*/*.html"))


def test_non_pdf_raises():
    with pytest.raises(ValueError, match="not a PDF"):
        extract_pages(b"<html>")


# --------------------------------------------------------------------------- Table 4 (2020 report)

def test_annual_salmon_by_area_table4():
    t = parse_annual(pages())
    assert (t["table"], t["years"], t["page"], t["skipped"]) == (4, (1971, 2020), 24, [])
    assert [y for y, _ in t["rows"]] == list(range(1971, 2021))
    rows = [r for r in parse(ctx=EVERYTHING).observations if r.dataset == "salmon_annual_by_area"]
    assert len(rows) == 50 * 21 and sum(r.value is not None for r in rows) == 871
    assert {r.variable for r in rows} == {"est_salmon_retained"} and {r.unit for r in rows} == {"count"}
    assert {r.aggregation for r in rows} == {"annual_estimate"} and {r.time_basis for r in rows} == {"local_period"}
    assert all("table=4" in r.qualifier and "report=2020" in r.qualifier for r in rows)
    # hand-checked, printed page 16 (PDF page 24), row 2020: Area 1 = 9,936 (equals the Table 6 season
    # total), Total = 372,284, Freshwater = 219,529; Area 1A is blank (in the freshwater total since 2002)
    a1 = one(rows, station_id="annual_salmon_area_1", timestamp_utc="2020-04-01T00:00:00Z")
    assert (a1.value, a1.original_value) == (9936, "9,936")
    assert a1.qualifier == ("period=2020-04-01/2021-03-31; year=2020; year_basis=license_year; "
                            "column=Area 1; report=2020; table=4")
    assert one(rows, station_id="annual_salmon_total", timestamp_utc="2020-04-01T00:00:00Z").value == 372284
    assert one(rows, station_id="annual_salmon_freshwater", timestamp_utc="2020-04-01T00:00:00Z").value == 219529
    blank = one(rows, station_id="annual_salmon_area_1a", timestamp_utc="2020-04-01T00:00:00Z")
    assert (blank.value, blank.quality_flag, blank.original_value) == (None, "blank", "")
    # hand-checked, row 1982 (first year Area 1A is printed separately): Area 1 = 102,769, Area 1A = 13,069
    y82 = {r.station_id: r for r in rows if r.timestamp_utc == "1982-01-01T00:00:00Z"}
    assert (y82["annual_salmon_area_1"].value, y82["annual_salmon_area_1a"].value) == (102769, 13069)
    assert "period=1982-01-01/1982-12-31; year=1982; year_basis=calendar_year" in y82["annual_salmon_area_1"].qualifier
    # hand-checked, row 1994: Area 3 and Area 4 print "Closed"; Area 1 blank; Area 1A = 1,069
    y94 = {r.station_id: r for r in rows if r.timestamp_utc == "1994-01-01T00:00:00Z"}
    for sid in ("annual_salmon_area_3", "annual_salmon_area_4"):
        assert (y94[sid].value, y94[sid].quality_flag, y94[sid].original_value) == (None, "fishery_closed", "Closed")
    assert y94["annual_salmon_area_1"].quality_flag == "blank" and y94["annual_salmon_area_1a"].value == 1069
    # 1999 covers 15 months (the table's own note)
    y99 = one(rows, station_id="annual_salmon_total", timestamp_utc="1999-01-01T00:00:00Z")
    assert y99.value == 239317 and "period=1999-01-01/2000-03-31; year=1999; year_basis=jan_1999_to_mar_2000" in y99.qualifier
    names = {s.station_id: s.name for s in parse(ctx=EVERYTHING).stations}
    assert names["annual_salmon_area_2_1"] == "Area 2-1 (column of Table 4, Annual Sport Salmon Catch 1971-2020)"
    assert len([s for s in names if s.startswith("annual_salmon_")]) == len(ANNUAL_COLUMNS) == 21


def test_annual_row_that_does_not_add_up_is_skipped_and_counted():
    # 2020 row: Area 1 9,936 -> 9,937, so the printed areas no longer add to the printed Total
    pg = edit(pages(), page=24, old_text="9,936", y_near=95.4, new_text="9,937")
    t = parse_annual(pg)
    assert t["skipped"] == [(2020, "printed areas add to 372,285, printed Total 372,284")]
    res = parse(pg, ctx=EVERYTHING)
    annual = [r for r in res.observations if r.dataset == "salmon_annual_by_area"]
    assert len(annual) == 49 * 21 and not any(r.timestamp_utc.startswith("2020") for r in annual)
    assert res.note.startswith("1 printed row(s) skipped, not stored: Table 4 year 2020:")


@pytest.mark.parametrize("change,match", [
    (dict(page=24, old_text="9,936", y_near=95.4, dx=15.0), "right-aligned columns"),
    (dict(page=24, old_text="1A", y_near=548.3, new_text="1B"), "column headers"),
    (dict(page=24, old_text="1994", y_near=330.9, new_text="1995"), "year rows"),
    (dict(page=24, old_text="Closed", y_near=330.9, new_text="n/a", dx=-31.0), "two words|unexpected cell"),
])
def test_annual_layout_problems_raise(change, match):
    with pytest.raises(ValueError, match=match):
        if change["old_text"] == "Closed":   # two "Closed" words on the 1994 row: change the first
            pg = pages()
            i = next(i for i, w in enumerate(pg[24]) if w.text == "Closed")
            w = pg[24][i]
            pg[24][i] = Word(w.x0, w.x1, w.y, "n/a")
            parse_annual(pg)
        else:
            parse_annual(edit(pages(), **change))


def test_annual_table_is_only_read_from_the_2020_report():
    assert not any(r.dataset == "salmon_annual_by_area" for y in OTHER for r in
                   parse_year(y, start="1971-01-01").observations)


# --------------------------------------------------------------------------- 2018, 2019, 2021 reports

def test_2021_report_hand_checked_values_and_skipped_row():
    res = parse_year(2021)
    rows = res.observations
    by = {}
    for r in rows:
        by[r.dataset] = by.get(r.dataset, 0) + 1
    assert by == {"salmon_area1_weekly": 140, "freshwater_salmon_monthly": 84, "sturgeon_monthly": 132,
                  "steelhead_monthly": 96}
    assert sum(r.value is not None for r in rows) == 163
    # printed page 18 (PDF page 26), Table 6, row "August 15", column Coho: 5,001
    assert one(rows, station_id="marine_area_1_ocean", timestamp_utc="2021-08-09T00:00:00Z",
               variable="est_coho_retained").value == 5001
    # same page, Table 7, row "August 22": Chinook 1,551, Angler Trips 5,901
    b10 = {r.variable: r.value for r in rows if r.station_id == "columbia_r_01_buoy10"
           and r.dataset == "salmon_area1_weekly" and r.timestamp_utc == "2021-08-16T00:00:00Z"}
    assert (b10["est_chinook_retained"], b10["est_angler_trips"]) == (1551, 5901)
    # Table 7 last row "Sep 27-Oct 31": Coho 314, a printed multi-week period
    last = one(rows, station_id="columbia_r_01_buoy10", timestamp_utc="2021-09-27T00:00:00Z",
               variable="est_coho_retained")
    assert (last.value, last.time_basis) == (314, "local_period")
    # Table 6 row "August 22" prints Year 2022 in the 2021 table: skipped and counted, not stored
    assert not [r for r in rows if r.station_id == "marine_area_1_ocean" and r.timestamp_utc == "2021-08-16T00:00:00Z"]
    assert "1 printed row(s) skipped, not stored: Table 6 row 'August 22'" in res.note
    assert "7 printed total(s) differ" in res.note
    # Table 6 row "August 29": Chinook 364 + Coho 4,301 = 4,665, printed Total Salmon 4,664 -> flagged
    aug29 = [r for r in rows if r.station_id == "marine_area_1_ocean" and r.timestamp_utc == "2021-08-23T00:00:00Z"]
    flagged = {r.variable: r for r in aug29 if r.quality_flag == "row_total_mismatch"}
    assert set(flagged) == {"est_chinook_retained", "est_coho_retained", "est_salmon_retained"}
    assert flagged["est_chinook_retained"].value == 364 and flagged["est_salmon_retained"].value == 4664
    assert flagged["est_chinook_retained"].qualifier.endswith("; report=2021; table=6; printed_row_total=4,664")
    assert one(aug29, variable="est_angler_trips").quality_flag is None
    # PDF page 37, Table 23: CRC 519 Chinook Aug 2,806 = Table 7 weeks ending Aug 8-29 (65+676+1,551+514);
    # CRC 521 Sockeye Jun 270
    aug = one(rows, dataset="freshwater_salmon_monthly", station_id="columbia_r_01_buoy10",
              variable="est_chinook_retained", timestamp_utc="2021-08-01T00:00:00Z")
    assert aug.value == 2806 == 65 + 676 + 1551 + 514
    assert aug.qualifier == "stat_month=Aug; license_year=2021-2022; crc=519; report=2021; table=23"
    assert one(rows, dataset="freshwater_salmon_monthly", station_id="columbia_below_bonneville",
               variable="est_sockeye_retained", timestamp_utc="2021-06-01T00:00:00Z").value == 270
    # PDF page 56, Table 27, row "Columbia R 02: Tongue Pt. Rocky Pt. to Longview Br.": May 598, Sep 89
    st = {r.timestamp_utc[:7]: r.value for r in rows if r.dataset == "sturgeon_monthly"
          and r.station_id == "columbia_r_02"}
    assert (st["2021-05"], st["2021-06"], st["2021-09"], st["2021-07"]) == (598, 301, 89, None)
    assert one(rows, dataset="sturgeon_monthly", station_id="deep_river_wahkiakum_co",
               timestamp_utc="2021-05-01T00:00:00Z").value == 16
    # PDF page 61, Table 31 (S/W column headed "Race" this year), "Columbia R 02" CRC 521:
    # S Jun 264, W Mar 132
    assert one(rows, dataset="steelhead_monthly", station_id="columbia_r_02",
               variable="est_summer_steelhead_retained", timestamp_utc="2021-06-01T00:00:00Z").value == 264
    w = one(rows, dataset="steelhead_monthly", station_id="columbia_r_02",
            variable="est_winter_steelhead_retained", timestamp_utc="2022-03-01T00:00:00Z")
    assert w.value == 132 and w.qualifier == "license_year=2021-2022; crc=521; report=2021; table=31"


def test_2019_report_hand_checked_values():
    res = parse_year(2019)
    rows = res.observations
    by = {}
    for r in rows:
        by[r.dataset] = by.get(r.dataset, 0) + 1
    assert by == {"salmon_area1_weekly": 182, "freshwater_salmon_monthly": 72, "sturgeon_monthly": 156,
                  "steelhead_monthly": 168}
    assert sum(r.value is not None for r in rows) == 194
    assert res.note.startswith("4 printed total(s) differ") and "skipped" not in res.note
    # PDF page 26, Table 6, row "July 14": Coho 5,319; row "October 13" is printed with no numbers
    assert one(rows, station_id="marine_area_1_ocean", timestamp_utc="2019-07-08T00:00:00Z",
               variable="est_coho_retained").value == 5319
    empty = [r for r in rows if r.station_id == "marine_area_1_ocean" and r.timestamp_utc == "2019-10-07T00:00:00Z"]
    assert len(empty) == 7 and all(r.value is None and r.quality_flag == "blank" for r in empty)
    # Table 7, row "August 18": Chinook 1,218, Angler Trips 6,138
    b10 = {r.variable: r.value for r in rows if r.station_id == "columbia_r_01_buoy10"
           and r.dataset == "salmon_area1_weekly" and r.timestamp_utc == "2019-08-12T00:00:00Z"}
    assert (b10["est_chinook_retained"], b10["est_angler_trips"]) == (1218, 6138)
    # PDF page 39, Table 23: CRC 519 Chinook Aug 2,530, Coho Sep 2,447; CRC 521 Chinook Apr 731, Mar 43
    m = {(r.station_id, r.variable, r.timestamp_utc[:7]): r.value for r in rows
         if r.dataset == "freshwater_salmon_monthly"}
    assert m[("columbia_r_01_buoy10", "est_chinook_retained", "2019-08")] == 2530
    assert m[("columbia_r_01_buoy10", "est_coho_retained", "2019-09")] == 2447
    assert m[("columbia_below_bonneville", "est_chinook_retained", "2019-04")] == 731
    assert m[("columbia_below_bonneville", "est_chinook_retained", "2020-03")] == 43
    # PDF page 56, Table 27, row "Columbia R 01: Buoy 10 to Tongue Pt.-Rocky Pt.": May 139, Jun 402
    st = {r.timestamp_utc[:7]: r.value for r in rows if r.dataset == "sturgeon_monthly"
          and r.station_id == "columbia_r_01_buoy10"}
    assert (st["2019-05"], st["2019-06"]) == (139, 402)
    # row "Columbia R 08: McNary Dam - Hwy 395 Bridge in Pasco": 13+71+28+13 = 125, printed Total 126
    r08 = [r for r in rows if r.dataset == "sturgeon_monthly" and r.station_id == "columbia_r_08"
           and r.value is not None]
    assert sorted(r.value for r in r08) == [13, 13, 28, 71]
    assert all(r.quality_flag == "row_total_mismatch" and r.qualifier.endswith("printed_row_total=126") for r in r08)
    # PDF page 62, Table 31, "Columbia R 01" CRC 519: S May 32, Jun 136, Jul 98; W Feb 4
    sh = {(r.variable, r.timestamp_utc[:7]): r.value for r in rows if r.dataset == "steelhead_monthly"
          and r.station_id == "columbia_r_01_buoy10"}
    assert (sh[("est_summer_steelhead_retained", "2019-05")], sh[("est_summer_steelhead_retained", "2019-06")],
            sh[("est_summer_steelhead_retained", "2019-07")], sh[("est_winter_steelhead_retained", "2020-02")]) == \
        (32, 136, 98, 4)
    # section 09 is printed as two reaches (CRC 534, 535): two stations, not one
    nine = {r.station_id: r.qualifier for r in rows if r.dataset == "steelhead_monthly"
            and r.station_id.startswith("columbia_r_09")}
    assert {k: v.split("; ")[1] for k, v in nine.items()} == {
        "columbia_r_09_hwy_395_bridge_to_i_182_bridge": "crc=534",
        "columbia_r_09_i_182_bridge_to_old_hanford_townsite": "crc=535"}


def test_2018_report_hand_checked_values_and_block_over_a_page_break():
    res = parse_year(2018)
    rows = res.observations
    by = {}
    for r in rows:
        by[r.dataset] = by.get(r.dataset, 0) + 1
    assert by == {"salmon_area1_weekly": 133, "freshwater_salmon_monthly": 96, "sturgeon_monthly": 144,
                  "steelhead_monthly": 204}
    assert sum(r.value is not None for r in rows) == 168
    assert res.note.startswith("7 printed total(s) differ") and "skipped" not in res.note
    # PDF page 26, Table 6, row "August 12": Chinook 393, Coho 4,279, Angler Trips 7,107
    wk = {r.variable: r.value for r in rows if r.station_id == "marine_area_1_ocean"
          and r.timestamp_utc == "2018-08-06T00:00:00Z"}
    assert (wk["est_chinook_retained"], wk["est_coho_retained"], wk["est_angler_trips"]) == (393, 4279, 7107)
    # Table 7, row "August 19": Chinook 2,206
    assert one(rows, station_id="columbia_r_01_buoy10", dataset="salmon_area1_weekly",
               timestamp_utc="2018-08-13T00:00:00Z", variable="est_chinook_retained").value == 2206
    # PDF page 38, Table 23: CRC 519 Chinook Aug 3,255, Coho Aug 2,279; CRC 521 Chinook Apr 2,047, Sep 2,792
    m = {(r.station_id, r.variable, r.timestamp_utc[:7]): r.value for r in rows
         if r.dataset == "freshwater_salmon_monthly"}
    assert m[("columbia_r_01_buoy10", "est_chinook_retained", "2018-08")] == 3255
    assert m[("columbia_r_01_buoy10", "est_coho_retained", "2018-08")] == 2279
    assert m[("columbia_below_bonneville", "est_chinook_retained", "2018-04")] == 2047
    assert m[("columbia_below_bonneville", "est_chinook_retained", "2018-09")] == 2792
    # PDF page 56, Table 27, row "Columbia R 01: Buoy 10 to Tongue Pt.-Rocky Pt.": May 256, Jun 357
    st = {r.timestamp_utc[:7]: r.value for r in rows if r.dataset == "sturgeon_monthly"
          and r.station_id == "columbia_r_01_buoy10"}
    assert (st["2018-05"], st["2018-06"]) == (256, 357)
    # Table 31 runs over PDF pages 62-63. Page 62, "Columbia R 01" CRC 519, S: May 7, Jun 47, Jul 60, Aug 8;
    # page 63, "Columbia R 09: I-182 Bridge to old Hanford townsite" CRC 535, S: Apr 108, Mar 71
    t = parse_steelhead(year_pages(2018))
    assert t["pages"] == [62, 63] and [e["code"] for e in t["sections"]] == [
        "519", "521", "523", "525", "527", "529", "531", "533", "534", "535", "536", "539", "545"]
    sh = {(r.station_id, r.timestamp_utc[:7]): r.value for r in rows if r.dataset == "steelhead_monthly"
          and r.variable == "est_summer_steelhead_retained"}
    assert [sh[("columbia_r_01_buoy10", f"2018-0{mo}")] for mo in (5, 6, 7, 8)] == [7, 47, 60, 8]
    assert sh[("columbia_r_09_i_182_bridge_to_old_hanford_townsite", "2018-04")] == 108
    assert sh[("columbia_r_09_i_182_bridge_to_old_hanford_townsite", "2019-03")] == 71


def test_every_listed_rounding_difference_and_erratum_is_met():
    for year in OTHER:
        seen = []
        pg = year_pages(year)
        for t in (parse_weekly(pg, "ocean"), parse_weekly(pg, "buoy10"), parse_salmon_monthly(pg),
                  parse_sturgeon(pg), parse_steelhead(pg)):
            seen += t["rounding"]
        assert sorted(seen) == sorted(KNOWN_ROUNDING[year])
        assert all(d.split("printed total ")[0] for d in seen)
    assert 2020 not in KNOWN_ROUNDING and [(e.report, e.table, e.row) for e in ERRATA] == [(2021, "ocean", "August 22")]


@pytest.mark.parametrize("year,change,match", [
    # 2021 Table 6 "August 15" Coho 5,001 -> 5,002: an unlisted difference raises (rounding is not assumed)
    (2021, dict(page=26, old_text="5,001", y_near=396.0, new_text="5,002"), "printed total"),
    # 2021 Table 6 "August 29" Chinook 364 -> 363 makes the row add up, so the listed difference is gone
    (2021, dict(page=26, old_text="364", y_near=367.4, new_text="363"), "printed total|not found"),
    # 2021 Table 6 "August 22": Year corrected to 2021 -> the erratum no longer matches the page
    (2021, dict(page=26, old_text="2022", y_near=381.6, new_text="2021"), "recheck the erratum"),
    # 2019 Table 27 R 08 Total 126 -> 128: beyond what the listed difference says
    (2019, dict(page=56, old_text="126", y_near=376.0, new_text="128"), "printed total"),
    # 2018 Table 31 page 63: "Columbia R 09 ... 535" Apr 108 moved under May
    (2018, dict(page=63, old_text="108", y_near=410.4, dx=29.0), "printed total|two cells"),
    # 2018 Table 23 CRC 519 Chinook Aug 3,255 -> 3,256
    (2018, dict(page=38, old_text="3,255", y_near=210.3, new_text="3,256"), "printed total"),
])
def test_other_years_value_or_layout_problems_raise(year, change, match):
    with pytest.raises(ValueError, match=match):
        parse_year(year, edit(year_pages(year), **change))


def test_a_report_year_that_is_not_listed_is_not_parsed():
    pg = year_pages(2019)
    for n in pg:   # make it look like a 2017 report: every "2019" -> "2017", "2020" -> "2018"
        pg[n] = [Word(w.x0, w.x1, w.y, w.text.replace("2019", "2017").replace("2020", "2018")) for w in pg[n]]
    with pytest.raises(ValueError, match="2017 report's layout has not been checked|not a Sunday"):
        WdfwCrc().parse_pages(pg, {"start": "2017-01-01", "end": "2018-12-31"}, "sha")


@pytest.mark.parametrize("year", sorted(OTHER))
def test_end_to_end_other_years_real_pdf_pages(year, tmp_path, store):
    pytest.importorskip("pypdf")
    pub, words, pdf, page_numbers, excerpt = OTHER[year]
    extracted = extract_pages(fixture_bytes(pdf))
    fixture = year_pages(year)
    assert [[w.to_list() for w in extracted[i + 1]] for i in range(len(page_numbers))] == \
        [[w.to_list() for w in fixture[n]] for n in page_numbers]
    pdf_url = f"https://wdfw.wa.gov/sites/default/files/publications/{pub}/wdfw{pub}.pdf"
    session = FakeSession([   # the 2020 report is fetched too when the window has a Table 4 year (2018, 2019)
        (f"wdfw{pub}.pdf", FakeResponse(fixture_bytes(pdf), ctype="application/pdf", url=pdf_url)),
        ("wdfw02326.pdf", FakeResponse(fixture_bytes(PDF), ctype="application/pdf", url=PDF_URL)),
        *_page_routes(),
    ])
    src = WdfwCrc()
    report = run_source(src, date(year, 4, 1), date(year + 1, 3, 31), store,
                        Fetcher(RawArchive(tmp_path / "raw", src.source_id), session=session,
                                sleep=lambda s: None))
    own = len(parse_year(year, start=f"{year}-04-01", end=f"{year + 1}-03-31").observations)
    annual = 21 if year < 2020 else 0   # Table 4's row for this year, from the 2020 report
    assert report.status == "succeeded" and report.requests == (2 if annual else 1)
    assert own > 400 and report.observations == own + annual
    by = dict(store.db.execute("SELECT dataset, COUNT(*) FROM observations WHERE source_id='wdfw_crc' "
                               "GROUP BY dataset").fetchall())
    assert by.get("salmon_annual_by_area", 0) == annual
    assert any("differ from their printed parts by rounding" in n for n in report.notes)


# --------------------------------------------------------------------------- capture script

def test_capture_script_fetches_listed_pages_and_only_parsed_years_pdfs(tmp_path):
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[2] / "scripts" / "ci_capture.py"
    spec = importlib.util.spec_from_file_location("ci_capture_wdfw_under_test", path)
    cc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cc)
    assert {y: u for y, u in cc.WDFW_CRC_PUBLICATIONS.items() if y in PUBLICATIONS} == PUBLICATIONS
    assert sorted(cc.WDFW_CRC_PDF_YEARS) == sorted(PUBLICATIONS)
    excerpts = {PAGE_URL: PAGE, **{PUBLICATIONS[y]: OTHER[y][4] for y in OTHER}}

    class Cap:
        root, calls = tmp_path, []

        def get(self, url, name, params=None, keep=True, max_file=None):
            self.calls.append((url, name, max_file))
            if url in excerpts:
                return fixture_bytes(excerpts[url])
            return b"<html><title>Something else</title></html>" if "/publications/0" in url and \
                not url.endswith(".pdf") else b"%PDF-"

    cap = Cap()
    found = cc.capture_wdfw_crc(cap, pause=0)
    assert sorted(found) == [2018, 2019, 2020, 2021]   # the other pages here do not state their year
    pdfs = [c for c in cap.calls if c[0].endswith(".pdf")]
    assert [c[1] for c in pdfs] == ["wdfw_wdfw02469.pdf", "wdfw_wdfw02326.pdf", "wdfw_wdfw02257.pdf",
                                    "wdfw_wdfw02158.pdf"]
    assert all(c[2] == cc.WDFW_CRC_MAX_FILE > 15_017_710 for c in pdfs)
    links = json.loads((tmp_path / "wdfw_crc_report_links.json").read_text())
    assert links["not_used"]["2017"] == "page does not state this report year"
    assert cc.selected_targets(tmp_path / "missing.txt") == list(cc.TARGETS)
    (tmp_path / "t.txt").write_text("# only this\nwdfw_crc\n")
    assert cc.selected_targets(tmp_path / "t.txt") == ["wdfw_crc"]
    (tmp_path / "t.txt").write_text("nope\n")
    with pytest.raises(SystemExit):
        cc.selected_targets(tmp_path / "t.txt")
