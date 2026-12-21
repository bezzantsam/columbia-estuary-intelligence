"""ODFW lower Columbia season-summary PDF parser tests.

Fixtures (retrieved 2026-12-20): the text layer of the 2009, 2012, 2013, 2017 and 2022 PDFs as
extracted by pypdf 7.4.2 (unedited), the real 2022 PDF (64 KB) and 2013 PDF (91 KB) for the
end-to-end path, the positioned words of the 2013 PDF, and a verbatim excerpt of the index
page's link lists. Expected values were read from the PDFs.
"""
from datetime import date

import pytest

from estuary_intelligence.ingest.core import Fetcher, RawArchive, run_source
from estuary_intelligence.ingest.sources.odfw_buoy10 import PAGE_URL
from estuary_intelligence.ingest.sources.odfw_lcr_summary import (
    OdfwLcrSummary, discover_pdfs, parse_text)
from estuary_intelligence.ingest.units import CANONICAL_UNITS

from .conftest import FakeResponse, FakeSession, fixture_bytes

INDEX = "odfw_columbia_index_lcr_excerpt_20261220.html"
PDF_2022 = "odfw_lcr_2022_20261220.pdf"
PDF_2013 = "odfw_lcr_2013_20261220.pdf"
WORDS_2013 = "odfw_lcr_2013_pypdf_words_20261220.json"
CRM = "https://dfw.state.or.us/fish/OSCRP/CRM/"
OLD = CRM + "LCR%20recreational/{y}%20LCR%20Recreational%20Fisheries%20Season%20and%20Catch%20Summary.pdf"


def text(year: int) -> str:
    return fixture_bytes(f"odfw_lcr_{year}_pypdf_text_20261220.txt").decode("utf-8")


def parse(year: int, start=None, end=None, t=None, words=None):
    ctx = {"start": (start or date(year, 1, 1)).isoformat(),
           "end": (end or date(year, 12, 31)).isoformat(), "year": year}
    return OdfwLcrSummary().parse_extracted(t if t is not None else text(year), ctx, "sha", words=words)


def values(rows, station, ts=None):
    out = {r.variable: r for r in rows if r.station_id == station
           and (ts is None or r.timestamp_utc == f"{ts}T00:00:00Z")}
    assert out, (station, ts)
    return out


def test_discovers_all_fifteen_summaries_by_link_text():
    links = discover_pdfs(fixture_bytes(INDEX).decode())
    expected = {y: OLD.format(y=y) for y in range(2008, 2021)}
    expected[2021] = (CRM + "sport_fishery_updates/docs/2021%20Lower%20Columbia%20River%20Recreational"
                      "%20Fisheries%20Catch%20Summary.pdf")
    expected[2022] = (CRM + "sport_fishery_updates/docs/2022%20Lower%20Columbia%20River%20Recreational"
                      "%20Fisheries%20Season%20and%20Catch%20Summary.pdf")
    assert links == expected   # Buoy 10 links on the same page are not selected


def test_discovery_rejects_a_link_whose_file_year_differs():
    html = fixture_bytes(INDEX).decode().replace("2019%20LCR%20Recreational", "2018%20LCR%20Recreational")
    with pytest.raises(ValueError, match="unexpected file"):
        discover_pdfs(html)


def test_plan_selects_years_overlapping_the_window():
    session = FakeSession([("columbia.asp", FakeResponse(fixture_bytes(INDEX), ctype="text/html",
                                                         url=PAGE_URL))])
    fetcher = Fetcher(None, session=session, sleep=lambda s: None)
    reqs = OdfwLcrSummary().plan(date(2020, 9, 1), date(2021, 3, 1), fetcher)
    assert [r.context["year"] for r in reqs] == [2020, 2021]
    assert reqs[0].url == OLD.format(y=2020)
    assert reqs[0].context == {"start": "2020-09-01", "end": "2021-03-01", "year": 2020}
    assert OdfwLcrSummary().plan(date(2023, 1, 1), date(2026, 12, 31), fetcher) == []


@pytest.mark.parametrize("year,layout,n_periods,n_rows", [
    (2009, "lcr2008", 7, 90), (2012, "lcr2012", 12, 130),
    (2017, "lcr2017", 11, 208), (2022, "lcr2022", 10, 168)])
def test_layout_detection_and_row_counts(year, layout, n_periods, n_rows):
    parsed = parse_text(text(year), year)
    assert parsed["layout"] == layout and len(parsed["periods"]) == n_periods
    assert len(parse(year).observations) == n_rows


def test_buoy10_by_state_2022():
    res = parse(2022)
    oregon = values(res.observations, "buoy10_oregon")
    assert {v: oregon[v].value for v in oregon} == {
        "days_open_chinook": 30, "est_angler_trips": 60041, "est_adult_chinook_retained": 22738,
        "est_adult_chinook_released": 18222, "est_jack_chinook_retained": 0,
        "est_jack_chinook_released": 0, "est_steelhead_retained": 0, "est_steelhead_released": 79,
        "est_sockeye_retained": 0, "est_sockeye_released": 0, "est_adult_coho_retained": 6542,
        "est_adult_coho_released": 3796, "est_jack_coho_retained": 0, "est_jack_coho_released": 0}
    wa = values(res.observations, "buoy10_washington")
    assert (wa["est_angler_trips"].value, wa["est_adult_chinook_retained"].value,
            wa["est_adult_coho_retained"].value) == (25146, 5617, 2305)
    trips = oregon["est_angler_trips"]
    assert trips.original_value == "60,041" and trips.unit == "count" and trips.latitude is None
    assert (trips.timestamp_utc, trips.time_basis, trips.aggregation) == (
        "2022-01-01T00:00:00Z", "local_season", "season_total")
    assert trips.qualifier == ("2022 lcr2022; row=OR Buoy 10 B10-TP ChF, Co; "
                               "season_printed=August 1- October 31")
    assert oregon["days_open_chinook"].unit == "d"
    # the Buoy 10 Total is the states' sum: checked, not stored
    assert {r.station_id for r in res.observations} == {"buoy10_oregon", "buoy10_washington", "lcr_mainstem"}
    assert "printed erratum SK: 4147 vs 4150" in res.note
    for r in res.observations:
        assert r.source_id == "odfw_lcr_summary" and r.unit == CANONICAL_UNITS[r.variable]


def test_buoy10_both_states_2010_2012_layout():
    res = parse(2012)
    both = values(res.observations, "buoy10_both_states")
    assert {v: both[v].value for v in both} == {
        "est_angler_trips": 65070, "est_adult_chinook_retained": 18550,
        "est_adult_chinook_released": 9082, "est_jack_chinook_retained": 0,
        "est_steelhead_retained": 43, "est_steelhead_released": 22, "est_sockeye_retained": 0,
        "est_sockeye_released": 0, "est_adult_coho_retained": 7385, "est_adult_coho_released": 8828}
    assert "season_printed=Aug. 1-Oct. 31" in both["est_angler_trips"].qualifier
    assert "total row not checked (12 cells): LCR Total Feb. 1-Oct." in res.note


def test_mainstem_periods_and_flags_2012():
    rows = parse(2012).observations
    msf = values(rows, "lcr_mainstem", "2012-09-10")
    assert msf["est_angler_trips"].value == 5032 and msf["est_angler_trips"].time_basis == "local_period"
    assert msf["est_angler_trips"].aggregation == "period_total"
    assert msf["est_angler_trips"].qualifier == (
        "2012 lcr2012; period=2012-09-10/2012-09-16; row=Sept 10-16 MSF TP-Warrior ChF, StS, Co")
    july1 = values(rows, "lcr_mainstem", "2012-07-01")["est_angler_trips"]
    assert july1.value == 3281 and "period=2012-07-01/2012-07-01" in july1.qualifier
    july2 = values(rows, "lcr_mainstem", "2012-07-02")
    assert july2["est_sockeye_retained"].value is None
    assert (july2["est_sockeye_retained"].original_value, july2["est_sockeye_retained"].quality_flag) == (
        "Closed", "closed")
    assert july2["est_sockeye_released"].value == 574


def test_days_blank_is_null_and_part_month_period_2022():
    rows = parse(2022).observations
    feb = values(rows, "lcr_mainstem", "2022-02-01")
    assert feb["days_open_chinook"].value is None and feb["days_open_chinook"].quality_flag == "blank"
    assert feb["est_angler_trips"].value == 1885
    sep = values(rows, "lcr_mainstem", "2022-09-01")
    assert (sep["days_open_chinook"].value, sep["est_angler_trips"].value,
            sep["est_adult_chinook_retained"].value) == (17, 11250, 4471)
    june = values(rows, "lcr_mainstem", "2022-06-01")["est_angler_trips"]
    assert "period=2022-06-01/2022-06-15" in june.qualifier


def test_group_with_repeated_month_is_skipped_not_guessed_2009():
    res = parse(2009)
    assert "fall group not stored (period labels do not advance: Aug, Sep, Aug)" in res.note
    starts = sorted({r.timestamp_utc[:10] for r in res.observations if r.station_id == "lcr_mainstem"})
    assert starts == ["2009-02-01", "2009-03-01", "2009-04-01", "2009-05-16", "2009-06-12",
                      "2009-06-16", "2009-07-01"]
    oregon = values(res.observations, "buoy10_oregon")
    assert (oregon["est_angler_trips"].value, oregon["est_adult_coho_retained"].value,
            oregon["est_steelhead_retained"].value) == (41291, 27630, 116)
    assert "days_open_chinook" not in oregon   # no days column before 2014


def words_2013():
    """Positioned word rows of the 2013 PDF (fixture written by pdf_words.page_words, pypdf 7.4.2)."""
    import json
    from estuary_intelligence.ingest.pdf_words import Word, rows
    return rows([Word.from_list(w) for w in json.loads(fixture_bytes(WORDS_2013))])


def test_2009_fall_stays_skipped_even_with_positions():
    # Page 1 of the 2009 PDF prints the three fall rows as "Aug", "Sep", "Aug" (text layer and
    # rendered page agree). Their numbers add to the printed "ChF Totals 3/" row (117,975
    # anglers = 49,506 + 61,005 + 7,464), but the period of the third row is printed nowhere,
    # so the group is not stored. Positions cannot help: no cell is missing.
    t = text(2009)
    assert [ln.split()[0] for ln in t.splitlines()[13:16]] == ["Aug", "Sep", "Aug"]
    fall = [[int(c.replace(",", "")) for c in ln.split()[-10:]] for ln in t.splitlines()[13:16]]
    total = [int(c.replace(",", "")) for c in t.splitlines()[16].split()[-10:]]
    assert t.splitlines()[16].startswith("ChF Totals 3/") and [sum(c) for c in zip(*fall)] == total
    res = parse(2009, words=lambda: pytest.fail("positions must not be needed for 2009"))
    assert "fall group not stored (period labels do not advance: Aug, Sep, Aug)" in res.note
    assert len(res.observations) == 90
    assert not any(r.timestamp_utc[:7] in ("2009-08", "2009-09", "2009-10") for r in res.observations
                   if r.station_id == "lcr_mainstem")


def test_2013_summer_is_skipped_without_positions():
    res = parse(2013)
    assert "summer group not stored (rows with the wrong number of cells: June 16-30 2/" in res.note
    assert len(res.observations) == 121
    starts = {r.timestamp_utc[:10] for r in res.observations if r.station_id == "lcr_mainstem"}
    assert "2013-06-16" not in starts and "2013-07-01" not in starts


def test_2013_summer_recovered_by_column_position():
    """2013 PDF, page 1 (the only page). Hand-checked against the rendered page 2026-12-21:

    row "June 16-30 2/  Astoria Br-Bo  ChR, StS, Sok":  Salmonid Anglers 26,473; Adult Chin.
        Kept 1,820; Sthd Rel'd 292; Sockeye Kept 437; Adult Coho Kept "Closed"; Coho Jx. Kept blank
    row "July 1-31  Astoria Br-Bo  StS, ChR Jacks, Sok 3/":  Salmonid Anglers 25,564; Adult Chin.
        Kept 12; Sthd Kept 4,219; Sthd Rel'd 5,707; Sockeye Rel'd 53; Coho Jx. Kept blank
    row "ChR Totals (June 16-July 31)":  52,037; 1,832; 1,508; 366; 5,073; 5,999; 502; 84; 0; 0; 0
    """
    res = parse(2013, words=words_2013())
    assert len(res.observations) == 143       # 121 + 2 rows x 11 stored columns
    assert "not stored" not in res.note
    assert res.note == ("blank cells placed by column position (June 16-30 2/ Astoria Br-Bo ChR, StS, Sok: "
                        "blank JCoK; July 1-31 Astoria Br-Bo StS, ChR Jacks, Sok 3/: blank JCoK)")
    june = values(res.observations, "lcr_mainstem", "2013-06-16")
    july = values(res.observations, "lcr_mainstem", "2013-07-01")
    assert {v: (june[v].value, june[v].original_value, june[v].quality_flag) for v in june} == {
        "est_angler_trips": (26473, "26,473", None),
        "est_adult_chinook_retained": (1820, "1,820", None),
        "est_adult_chinook_released": (1172, "1,172", None),
        "est_jack_chinook_retained": (324, "324", None),
        "est_steelhead_retained": (854, "854", None),
        "est_steelhead_released": (292, "292", None),
        "est_sockeye_retained": (437, "437", None),
        "est_sockeye_released": (31, "31", None),
        "est_adult_coho_retained": (None, "Closed", "closed"),
        "est_adult_coho_released": (None, "Closed", "closed"),
        "est_jack_coho_retained": (None, "", "blank")}       # blank on the page: NULL, never 0
    assert [july[v].value for v in ("est_angler_trips", "est_adult_chinook_retained",
                                    "est_steelhead_retained", "est_steelhead_released",
                                    "est_sockeye_released", "est_jack_coho_retained")] == [
        25564, 12, 4219, 5707, 53, None]
    assert june["est_angler_trips"].qualifier == (
        "2013 lcr2010; period=2013-06-16/2013-06-30; row=June 16-30 2/ Astoria Br-Bo ChR, StS, Sok")
    assert (june["est_angler_trips"].time_basis, june["est_angler_trips"].aggregation) == (
        "local_period", "period_total")
    # consistent with the printed "ChR Totals (June 16-July 31)" row; the total itself is not stored
    printed_total = {"est_angler_trips": 52037, "est_adult_chinook_retained": 1832,
                     "est_adult_chinook_released": 1508, "est_jack_chinook_retained": 366,
                     "est_steelhead_retained": 5073, "est_steelhead_released": 5999,
                     "est_sockeye_retained": 502, "est_sockeye_released": 84,
                     "est_adult_coho_retained": 0, "est_adult_coho_released": 0,
                     "est_jack_coho_retained": 0}
    assert {v: (june[v].value or 0) + (july[v].value or 0) for v in june} == printed_total
    assert not any(r.value in (52037, 1832, 5999) for r in res.observations if r.station_id == "lcr_mainstem")
    # every row stored without positions is unchanged
    without = parse(2013).observations
    assert [r for r in res.observations if r.timestamp_utc[:10] not in ("2013-06-16", "2013-07-01")] == without


def test_2013_cells_are_not_placed_when_position_is_uncertain():
    from estuary_intelligence.ingest.pdf_words import Word
    rows = words_2013()
    # a cell moved to straddle two columns: nothing is placed, the group stays skipped
    moved = [[Word(w.x0 + 20, w.x1 + 20, w.y, w.text) if (r[0].text, w.text) == ("July", "5,707") else w
              for w in r] for r in rows]
    res = parse(2013, words=moved)
    assert "summer group not stored" in res.note and len(res.observations) == 121
    # a value changed in the text only: the row is no longer found among the positioned words
    t = text(2013).replace("25,564 12 336", "25,564 13 336")
    assert "summer group not stored" in parse(2013, t=t, words=rows).note
    # a value changed in both: placed, then caught by the printed group total
    both = [[Word(w.x0, w.x1, w.y, "13") if (r[0].text, w.text) == ("July", "12") else w for w in r]
            for r in rows]
    with pytest.raises(ValueError, match="summer period rows do not add"):
        parse(2013, t=t, words=both)


def test_2013_end_to_end_real_pdf(tmp_path, store):
    pytest.importorskip("pypdf")
    from estuary_intelligence.ingest.sources.odfw_buoy10 import extract_text
    from estuary_intelligence.ingest.sources.odfw_lcr_summary import pdf_word_rows
    pdf = fixture_bytes(PDF_2013)
    assert extract_text(pdf) == text(2013)                 # the text fixture is this PDF's text layer
    assert [[w.to_list() for w in r] for r in pdf_word_rows(pdf)] == [
        [w.to_list() for w in r] for r in words_2013()]    # and the words fixture its positions
    session = FakeSession([
        ("columbia.asp", FakeResponse(fixture_bytes(INDEX), ctype="text/html", url=PAGE_URL)),
        ("2013%20LCR", FakeResponse(pdf, ctype="application/pdf")),
    ])
    src = OdfwLcrSummary()
    report = run_source(src, date(2013, 1, 1), date(2013, 12, 31), store,
                        Fetcher(RawArchive(tmp_path / "raw", src.source_id), session=session,
                                sleep=lambda s: None))
    assert report.status == "succeeded" and report.observations == 143
    got = dict(store.db.execute(
        "SELECT variable, original_value FROM observations WHERE station_id='lcr_mainstem' "
        "AND timestamp_utc='2013-07-01T00:00:00Z'").fetchall())
    assert (got["est_angler_trips"], got["est_steelhead_released"], got["est_jack_coho_retained"]) == (
        "25,564", "5,707", "")


def test_short_row_skips_its_group_only():
    t = text(2009).replace("July 1-31   2/ LCR ChR, StS, Sok 39,644 507", "July 1-31   2/ LCR ChR, StS, Sok 39,644")
    res = parse(2009, t=t)
    assert "summer group not stored (rows with the wrong number of cells: July 1-31 2/ LCR" in res.note
    starts = {r.timestamp_utc[:10] for r in res.observations if r.station_id == "lcr_mainstem"}
    assert "2009-06-16" not in starts and "2009-07-01" not in starts and "2009-06-12" in starts
    assert values(res.observations, "buoy10_oregon")["est_angler_trips"].value == 41291


def test_short_row_with_days_column_is_caught_by_totals():
    # one cell short reads like a blank "Days" cell; the misalignment fails the group sum
    t = text(2022).replace("Sep TP-BO ChF, Co 17 11,250 4,471 382", "Sep TP-BO ChF, Co 17 11,250 4,471")
    with pytest.raises(ValueError, match="fall period rows do not add"):
        parse_text(t, 2022)


def test_2017_layout_closed_species_and_steelhead_split():
    res = parse(2017)
    may = values(res.observations, "lcr_mainstem", "2017-05-01")
    assert may["est_angler_trips"].value is None and may["est_angler_trips"].quality_flag == "closed"
    assert may["est_steelhead_unclipped_released"].value == 0
    assert "row=May 1-31 TP-Bonn. Closed" in may["est_angler_trips"].qualifier
    oregon = values(res.observations, "buoy10_oregon")
    assert [oregon[v].value for v in (
        "est_angler_trips", "est_adult_chinook_retained", "est_adult_chinook_released",
        "est_steelhead_retained", "est_steelhead_released", "est_steelhead_unknown_origin_released",
        "est_adult_coho_retained", "est_adult_coho_released", "est_sockeye_retained")] == [
        61898, 21530, 4611, 3, 65, 65, 11974, 7645, 0]
    assert "total row not checked (17 cells): Mainstem/Buoy 10 Total" in res.note
    with pytest.raises(ValueError, match="clip status"):
        parse_text(text(2017).replace("Aug TP-Bonn ChF, Co 27,724 3,775 114 236 79 9 732 386 290 56",
                                      "Aug TP-Bonn ChF, Co 27,724 3,775 114 236 79 9 732 386 290 57"), 2017)


def test_window_filter():
    res = parse(2022, date(2022, 6, 1), date(2022, 7, 31))
    assert {r.timestamp_utc[:10] for r in res.observations if r.station_id == "lcr_mainstem"} == {
        "2022-06-01", "2022-06-16", "2022-07-01"}
    assert values(res.observations, "buoy10_oregon")   # season rows go with any window in the year
    assert parse(2022, date(2023, 1, 1), date(2023, 12, 31)).observations == []


def test_totals_mismatch_raises():
    t = text(2022)
    with pytest.raises(ValueError, match="do not add to 'ChF Totals"):
        parse_text(t.replace("Sep TP-BO ChF, Co 17 11,250", "Sep TP-BO ChF, Co 17 11,251"), 2022)
    with pytest.raises(ValueError, match="days open do not add"):
        parse_text(t.replace("Sep TP-BO ChF, Co 17 11,250", "Sep TP-BO ChF, Co 18 11,250"), 2022)
    with pytest.raises(ValueError, match="Oregon \\+ Washington"):
        parse_text(t.replace("30 60,041 22,738", "30 60,041 22,739"), 2022)
    with pytest.raises(ValueError, match="matches no sum"):   # only printed errata are allowed
        parse_text(t.replace("258,309 54,137 29,393 4,395 1,079 4,147", "258,309 54,137 29,393 4,395 1,079 4,146"), 2022)
    with pytest.raises(ValueError, match="matches no sum"):   # both-states row checked via grand total
        parse_text(text(2012).replace("65,070 18,550", "65,070 18,551"), 2012)


def test_altered_layout_raises():
    t = text(2022)
    with pytest.raises(ValueError, match="header layout"):
        parse_text(t.replace("Coho Rel. CPUE CPUE", "Coho Rel. CPUE"), 2022)
    with pytest.raises(ValueError, match="title"):
        parse_text(t.replace("Lower Columbia River Recreational Fisheries Summary, 2022.", "LCR 2022"), 2022)
    with pytest.raises(ValueError, match="does not match"):
        parse_text(t, 2021)
    with pytest.raises(ValueError, match="Buoy 10 row has 14 cells"):
        parse_text(t.replace("30 60,041 22,738 18,222", "60,041 22,738"), 2022)
    with pytest.raises(ValueError, match="does not start with a month"):
        parse_text(t.replace("Aug TP-BO ChF, Co 31", "Late TP-BO ChF, Co 31"), 2022)
    fall_total = next(ln for ln in t.splitlines() if ln.startswith("ChF Totals"))
    with pytest.raises(ValueError, match="group totals, found 2"):
        parse_text(t[: t.index(fall_total)], 2022)


def test_end_to_end_real_pdf(tmp_path, store):
    pytest.importorskip("pypdf")
    session = FakeSession([
        ("columbia.asp", FakeResponse(fixture_bytes(INDEX), ctype="text/html", url=PAGE_URL)),
        ("2022%20Lower%20Columbia", FakeResponse(fixture_bytes(PDF_2022), ctype="application/pdf")),
    ])
    src = OdfwLcrSummary()
    report = run_source(src, date(2022, 1, 1), date(2022, 12, 31), store,
                        Fetcher(RawArchive(tmp_path / "raw", src.source_id), session=session,
                                sleep=lambda s: None))
    assert report.status == "succeeded" and report.observations == 168
    path, = store.db.execute("SELECT archive_path FROM raw_files").fetchone()
    assert path.endswith(".pdf") and open(path, "rb").read() == fixture_bytes(PDF_2022)
    n, = store.db.execute("SELECT COUNT(*) FROM observations WHERE station_id='buoy10_oregon' "
                          "AND variable='est_angler_trips' AND value=60041").fetchone()
    assert n == 1
