"""ODFW ORBS sport halibut: index links and season-page parser.

Fixtures are trimmed excerpts of real pages captured 2026-12-20 on a hosted runner (verbatim
line ranges of each page; see fixtures/README.md): the index page and the 2008, 2014, 2023 and
2025 season pages. Together they cover the layouts seen: the 2005-2013 template with
abbreviated ports and side-by-side Spring/Summer tables, 2014-2017 two-week Washington cells,
2018+ ``Total lbs`` with a two-column nearshore ``Dates`` cell, and the 2023 page with a nested
table inside a cell and a row printed twice."""
from datetime import date
import importlib.util
import json
import os
from pathlib import Path

import pytest

from estuary_intelligence.ingest import core
from estuary_intelligence.ingest.core import Fetcher, RawArchive, Request, run_source
from estuary_intelligence.ingest.sources import REGISTRY
from estuary_intelligence.ingest.sources import odfw_halibut as hal
from estuary_intelligence.ingest.sources.odfw_halibut import (ERRATA, INDEX_URL, OdfwHalibut,
                                                              parse_dates, parse_index,
                                                              parse_season_page, season_records)
from estuary_intelligence.ingest.units import CANONICAL_UNITS, LB_TO_KG, PLAUSIBLE_RANGES, to_canonical

from .conftest import FakeResponse, FakeSession, fetch_one, fixture_bytes

INDEX = "odfw_halibut_index_excerpt_20261220.html"
BASE = "https://dfw.state.or.us/MRP/finfish/halibut/estimates/"
PAGES = {y: f"odfw_halcatch_{y}_excerpt_20261220.html" for y in (2008, 2014, 2023, 2025)}


def _page() -> str:
    return fixture_bytes(INDEX).decode("utf-8")


def _html(year: int) -> str:
    return hal.page_text(fixture_bytes(PAGES[year]))


def _records(year: int, html: str | None = None) -> list[dict]:
    return season_records(parse_season_page(html if html is not None else _html(year), year))


def _one(recs, station, stamp, fishery=None):
    hit = [r for r in recs if r["station"] == station and r["stamp"] == stamp
           and (fishery is None or r["fishery"] == fishery)]
    assert len(hit) == 1, (station, stamp, hit)
    return hit[0]


# --------------------------------------------------------------------------- index page

def test_index_yields_every_linked_season_resolved_against_the_index():
    years = parse_index(_page())
    assert list(years) == list(range(2002, 2027))
    assert years[2026] == BASE + "halcatch2026.asp"      # linked twice (button + list): same URL
    assert years[2005] == BASE + "halcatch2005.asp"
    assert years[2004] == BASE + "halcatch2004.html"     # 2002-2004 pages end in .html
    assert years[2002] == BASE + "halcatch2002.html"
    assert all(u.startswith(BASE) for u in years.values())


def test_source_is_registered():
    assert REGISTRY["odfw_halibut"] is OdfwHalibut
    assert INDEX_URL == "https://dfw.state.or.us/MRP/finfish/halibut/estimates.asp"
    assert (hal.STAT_WEEK, hal.PERIOD, hal.SEASON) == (core.LOCAL_STAT_WEEK, core.LOCAL_PERIOD,
                                                       core.LOCAL_SEASON)


def test_changed_index_layout_raises():
    page = _page()
    with pytest.raises(ValueError, match="heading"):
        parse_index(page.replace("Oregon Sport Landings of Pacific Halibut by Year", "Halibut"))
    with pytest.raises(ValueError, match="no link for years \\[2015\\]"):
        parse_index(page.replace('<li><a href="estimates/halcatch2015.asp">2015</a></li>', ""))
    with pytest.raises(ValueError, match="labelled"):
        parse_index(page.replace('halcatch2019.asp">2019<', 'halcatch2019.asp">2018<'))
    with pytest.raises(ValueError, match="unexpected"):
        parse_index(page.replace('estimates/halcatch2010.asp">2010', 'estimates/2010.pdf">2010'))
    with pytest.raises(ValueError, match="unexpected"):           # off-site year link
        parse_index(page.replace('estimates/halcatch2009.asp">', 'https://example.org/halcatch2009.asp">'))
    with pytest.raises(ValueError, match="two pages for 2026"):
        parse_index(page.replace('<a href="estimates/halcatch2026.asp"><img',
                                 '<a href="estimates/halcatch2026.html"><img'))
    with pytest.raises(ValueError, match="no per-year"):
        parse_index("<html><body><p>Oregon Sport Landings of Pacific Halibut by Year</p></body></html>")


# --------------------------------------------------------------------------- plan

class _IndexFetcher:
    def __init__(self):
        self.calls = []

    def get(self, request):
        self.calls.append(request.url)
        return core.RawPayload(request, 200, fixture_bytes(INDEX), "text/html", "2026-12-20T00:00:00Z",
                               request.url, "x")


def test_plan_requests_linked_pages_for_overlapping_seasons_only():
    fetch = _IndexFetcher()
    reqs = OdfwHalibut().plan(date(2014, 3, 1), date(2015, 2, 1), fetch)
    assert fetch.calls == [INDEX_URL]
    assert [r.url for r in reqs] == [BASE + "halcatch2014.asp", BASE + "halcatch2015.asp"]
    assert [r.context["year"] for r in reqs] == [2014, 2015]
    assert all(r.params is None and r.dataset == "season_page" for r in reqs)
    assert OdfwHalibut().plan(date(2030, 1, 1), date(2030, 12, 31), _IndexFetcher()) == []


# --------------------------------------------------------------------------- 2008: old template

def test_2008_columbia_weekly_values_side_by_side_labels_and_footnote():
    recs = _records(2008)
    assert {(r["fishery"], r["station"]) for r in recs} == {
        ("spring_all_depth", "columbia_river_subarea_oregon"),
        ("spring_all_depth", "columbia_river_subarea_washington"),
        ("summer_all_depth", "columbia_river_subarea_oregon"),
        ("summer_all_depth", "columbia_river_subarea_washington"),
        ("all_fisheries", "southern_oregon_subarea")}
    wk18 = _one(recs, "columbia_river_subarea_oregon", date(2008, 5, 1))
    assert wk18["value_lb"] == 705 and wk18["fishery"] == "spring_all_depth"
    assert wk18["basis"] == "local_stat_week" and wk18["aggregation"] == "stat_week_total"
    assert wk18["qualifier"] == "stat_week=18; period=2008-05-01/2008-05-04; dates=May 1-4; table=Spring:"
    assert _one(recs, "columbia_river_subarea_washington", date(2008, 5, 26))["value_lb"] == 2309
    star = _one(recs, "columbia_river_subarea_washington", date(2008, 8, 1))
    assert star["value_lb"] == 1067 and star["original"] == "1,067 *" and star["flag"] == "footnote"
    assert "Includes 888 lbs plus 179 lbs of illegal harvest" in star["qualifier"]
    assert "table=Summer:" in star["qualifier"]
    south, = [r for r in recs if r["station"] == "southern_oregon_subarea"]
    assert (south["value_lb"], south["basis"], south["aggregation"], south["stamp"]) == (
        0, "local_season", "season_total", date(2008, 1, 1))
    assert south["qualifier"] == "line=Total lbs. taken: 0"


# --------------------------------------------------------------------------- 2014: two-week cells

def test_2014_two_week_washington_cells_are_periods_and_oregon_stays_weekly():
    recs = [r for r in _records(2014) if r["subarea"] == "columbia_river_subarea"]
    wa = _one(recs, "columbia_river_subarea_washington", date(2014, 5, 1), "spring_all_depth")
    assert wa["value_lb"] == 1438 and wa["basis"] == "local_period" and wa["aggregation"] == "period_total"
    assert wa["qualifier"].startswith("weeks=18+19; period=2014-05-01/2014-05-11; dates=May 1-4 | May 8-11")
    assert "two-week estimate" in wa["qualifier"]
    assert not [r for r in recs if r["station"].endswith("washington") and r["stamp"] == date(2014, 5, 8)]
    assert _one(recs, "columbia_river_subarea_oregon", date(2014, 5, 8), "spring_all_depth")["value_lb"] == 153
    near = _one(recs, "columbia_river_subarea_oregon", date(2014, 5, 5), "nearshore")
    assert near["basis"] == "local_period" and near["qualifier"].startswith(
        "weeks=19-23; period=2014-05-05/2014-06-04; dates=May 5-June 4")


def test_2014_errata_replace_misprints_and_flag_inconsistent_row():
    page = parse_season_page(_html(2014), 2014)
    used = [ERRATA[i] for i in page.errata_used]
    assert [(e.row, e.kind) for e in used] == [("28", "replace"), ("29", "replace"),
                                               ("32", "row_total"), ("43", "replace")]
    recs = season_records(page)
    wk32 = [r for r in recs if r["stamp"] == date(2014, 8, 4) and r["fishery"] == "nearshore"]
    assert len(wk32) == 8 and {r["flag"] for r in wk32} == {"row_total_mismatch"}
    assert _one(wk32, "central_coast_subarea_garibaldi", date(2014, 8, 4))["value_lb"] == 841
    assert "printed_row_total=1,578" in wk32[0]["qualifier"]
    wk43 = _one(recs, "central_coast_subarea_newport", date(2014, 10, 20))     # "Oct 20-67" in print
    assert wk43["value_lb"] is None and wk43["flag"] == "missing"
    assert "period=2014-10-20/2014-10-26; dates=Oct 20-26" in wk43["qualifier"]


def test_erratum_must_still_match_the_printed_text(monkeypatch):
    with pytest.raises(ValueError, match=r"ERRATA\[\d+\].*recheck"):
        parse_season_page(_html(2014).replace(">2.682<", ">2,682<"), 2014)
    monkeypatch.setattr(hal, "ERRATA", [e for e in ERRATA if not (e.year == 2014 and e.row == "32")])
    with pytest.raises(ValueError, match="ports sum to 1338, printed total 1578"):
        parse_season_page(_html(2014), 2014)


# --------------------------------------------------------------------------- 2023: nested table, duplicate row

def test_2023_duplicate_row_dropped_and_table_total_mismatch_flagged():
    page = parse_season_page(_html(2023), 2023)
    assert sorted(ERRATA[i].kind for i in page.errata_used) == [
        "duplicate_row", "row_total", "row_total", "row_total", "table_total"]
    recs = season_records(page)
    south = [r for r in recs if r["station"] == "southern_oregon_subarea"]
    assert len(south) == 26 and [r["value_lb"] for r in south if r["stamp"] == date(2023, 8, 28)] == [369]
    wk36 = _one(recs, "central_coast_subarea_newport", date(2023, 8, 28))
    assert wk36["value_lb"] == 1815 and wk36["flag"] == "row_total_mismatch"
    assert "printed_row_total=10,504" in wk36["qualifier"]
    wk32 = _one(recs, "central_coast_subarea_newport", date(2023, 7, 31))
    assert wk32["value_lb"] == 6363 and wk32["flag"] == "table_total_mismatch"
    assert "printed_table_total=Landed lbs 37,826" in wk32["qualifier"]
    # the "Remaining lbs" cell holds a nested layout table; it must not end the data table early
    assert max(r["stamp"] for r in recs if r["fishery"] == "summer_all_depth") == date(2023, 10, 23)


# --------------------------------------------------------------------------- 2025: current layout

def test_2025_listed_days_nearshore_start_only_and_southern_subarea():
    recs = _records(2025)
    wk24 = _one(recs, "columbia_river_subarea_washington", date(2025, 6, 9), "all_depth")
    assert wk24["value_lb"] == 1361
    assert wk24["qualifier"] == ("stat_week=24; period=2025-06-09/2025-06-15; "
                                 "dates=Jun 9, 10, 12, 13, 15; table=All-depth halibut")
    wk40 = _one(recs, "columbia_river_subarea_oregon", date(2025, 9, 29), "all_depth")
    assert "period=2025-09-29/2025-09-30; dates=Sept. 29 & 30" in wk40["qualifier"]
    near = _one(recs, "columbia_river_subarea_oregon", date(2025, 1, 1), "nearshore")
    assert (near["basis"], near["aggregation"], near["value_lb"]) == ("local_season", "season_total", 0)
    assert near["qualifier"].startswith("start=2025-05-05; dates=Open Mondays-Wednesdays inside the "
                                        "40-fathom line beginning May 5")
    south = [r for r in recs if r["station"] == "southern_oregon_subarea"]
    assert len(south) == 27 and {r["fishery"] for r in south} == {"all_fisheries"}
    assert _one(south, "southern_oregon_subarea", date(2025, 9, 1))["value_lb"] == 1132
    assert sum(r["value_lb"] for r in south) == 5362        # printed "Landed lbs" 5,360: within rounding
    assert sum(r["value_lb"] for r in recs if r["fishery"] == "all_depth") == 17286    # printed 17,285


def test_parse_emits_kg_observations_with_original_pounds():
    src = OdfwHalibut()
    req = Request(BASE + "halcatch2025.asp", None, dataset="season_page",
                  context={"start": "2025-06-01", "end": "2025-06-30", "year": 2025})
    _, res = fetch_one(src, req, fixture_bytes(PAGES[2025]), ctype="text/html")
    obs = {(o.station_id, o.timestamp_utc): o for o in res.observations}
    o = obs[("columbia_river_subarea_washington", "2025-06-16T00:00:00Z")]
    assert o.variable == "est_halibut_landed_net_weight" and o.unit == "kg"
    assert o.value == pytest.approx(2271 * 0.45359237) and o.original_value == "2,271"
    assert o.original_unit == "lb" and o.dataset == "all_depth" and o.time_basis == "local_stat_week"
    assert o.latitude is None and o.raw_sha256
    # window filter keeps rows whose printed period overlaps June: weeks starting in late May and
    # the nearshore season row (year label); nothing from July on
    assert {x.timestamp_utc[:10] for x in res.observations if x.timestamp_utc < "2025-06"} == {
        "2025-01-01", "2025-05-26", "2025-05-29"}
    assert max(x.timestamp_utc for x in res.observations) < "2025-07"
    st = {s.station_id: s for s in res.stations}["columbia_river_subarea_oregon"]
    assert st.extra["columbia_river_subarea"] is True and st.latitude is None
    assert st.name.startswith("Columbia River subarea")


def test_unit_conversion_is_exact():
    assert LB_TO_KG == 0.45359237
    assert to_canonical("est_halibut_landed_net_weight", 1000.0, "lb") == (453.59237, "kg")
    assert CANONICAL_UNITS["est_halibut_landed_net_weight"] == "kg"
    assert PLAUSIBLE_RANGES["est_halibut_landed_net_weight"] == (0.0, 50000.0)


# --------------------------------------------------------------------------- validation and layout changes

def test_totals_are_checked():
    html = _html(2025)
    with pytest.raises(ValueError, match="ports sum to 2568"):                 # week 18: 113 -> 213
        parse_season_page(html.replace(">113<", ">213<", 1), 2025)
    with pytest.raises(ValueError, match="Landed lbs"):
        parse_season_page(html.replace(">17,285<", ">18,285<", 1), 2025)
    with pytest.raises(ValueError, match="Landed lbs"):                        # southern Pounds column
        parse_season_page(html.replace(">5,360<", ">5,460<", 1), 2025)


def test_layout_changes_raise():
    html = _html(2025)
    with pytest.raises(ValueError, match="unknown ODFW halibut column 'Idaho'"):
        parse_season_page(html.replace(">Oregon<", ">Idaho<", 1), 2025)
    with pytest.raises(ValueError, match="does not name season 2024"):
        parse_season_page(html, 2024)
    with pytest.raises(ValueError, match="no fishery label"):
        parse_season_page(html.replace("All-depth halibut", "Halibut table"), 2025)
    with pytest.raises(ValueError, match="unrecognized ODFW halibut dates"):
        parse_season_page(html.replace(">May 15, 16, &amp; 18<", ">mid-May<"), 2025)
    with pytest.raises(ValueError, match="unexpected ODFW halibut number cell"):
        parse_season_page(html.replace(">2,068<", ">lots<"), 2025)
    with pytest.raises(ValueError, match="no week-by-port tables"):
        parse_season_page("<html><title>2025 Sport Halibut Estimates</title><p>moved</p></html>", 2025)


def test_wrong_season_year_is_caught_by_monday_sunday_check():
    html = _html(2025).replace("estimates 2025", "estimates 2024")
    with pytest.raises(ValueError, match="week 24 dates 'Jun 9, 10, 12, 13, 15' do not fit one "
                                         "Monday-Sunday week in 2024"):
        parse_season_page(html, 2024)


def test_parse_dates_forms():
    d = date
    days, start_only = parse_dates("May 1, 2, & 4", 2025)
    assert (days[0], days[-1], start_only) == (d(2025, 5, 1), d(2025, 5, 4), False)
    days, _ = parse_dates("Aug 18-22,24", 2025)
    assert (days[0], days[-1]) == (d(2025, 8, 18), d(2025, 8, 24))
    assert parse_dates("Jun 30 - Jul 6", 2025)[0] == [d(2025, 6, 30), d(2025, 7, 6)]
    assert parse_dates("Aug. 31-Sept. 2", 2012)[0] == [d(2012, 8, 31), d(2012, 9, 2)]
    assert parse_dates("June 22 through Sep. 30 (daily)", 2015)[0] == [d(2015, 6, 22), d(2015, 9, 30)]
    assert parse_dates("Open Mondays-Wednesdays, May 10 through June 23", 2021)[0] == [
        d(2021, 5, 10), d(2021, 6, 23)]
    assert parse_dates("Open Monday-Wednesday from May 1 through June 8", 2016)[0] == [
        d(2016, 5, 1), d(2016, 6, 8)]
    assert parse_dates("Aug. 10--12", 2020)[0] == [d(2020, 8, 10), d(2020, 8, 12)]
    assert parse_dates("Open Mondays-Wednesdays inside the 40-fathom line beginning May 5", 2025) == (
        [d(2025, 5, 5)], True)
    for bad in ("Oct 20-67", "Sept 4-100", "mid-May", "4-6", "May 9, 3"):
        with pytest.raises(ValueError):
            parse_dates(bad, 2014)


def test_labels_and_subarea_headings():
    f = hal.fishery_of
    assert f("Spring:") == "spring_all_depth" and f("Summer All-Depth") == "summer_all_depth"
    assert f("SPRING all-depth halibut (May- July)") == "spring_all_depth"
    assert f("All-depth halibut > Closed for the year.") == "all_depth"
    assert f("Nearshore (40-Fathom) Fishery by Port:") == "nearshore" and f("40-Fathom Fishery") == "nearshore"
    assert f("Spring (May-July) All-Depth Fishery by Port:") == "spring_all_depth"
    assert f("Central coast total quota = nearshore + spring all-depth + summer all-depth = 181,908 lbs") is None
    assert f("Washington generates a two-week estimate every other week.") is None
    s = hal.subarea_of
    assert s("Columbia River Subarea (Leadbetter Pt. to Cape Falcon)") == "columbia_river_subarea"
    assert s("Columbia River \u2013 Closed for 2025") == "columbia_river_subarea"
    assert s("Central Oregon Coast Subarea - Closed for 2024") == "central_coast_subarea"
    assert s("South Coast Subarea (South of Humbug Mt.)") == "southern_oregon_subarea"
    assert s("Columbia River total quota = nearshore + all-depth = 10,254 lbs") is None


def test_errata_entries_are_well_formed():
    assert len(ERRATA) == 24
    for e in ERRATA:
        assert e.kind in {"replace", "row_total", "table_total", "duplicate_row"} and e.why
        assert e.subarea in hal.SUBAREAS and e.fishery in hal.FISHERIES and 2005 <= e.year <= 2026
        assert (e.kind == "replace") == bool(e.replacement)


def test_summary_layout_years_are_archived_not_parsed():
    src = OdfwHalibut()
    req = Request(BASE + "halcatch2003.html", None, dataset="season_page",
                  context={"start": "2003-01-01", "end": "2003-12-31", "year": 2003})
    old = b"<html><body><table><tr><td>Charter</td><td>Private</td></tr></table></body></html>"
    _, res = fetch_one(src, req, old, ctype="text/html")
    assert res.observations == [] and "charter/private summary layout" in res.note
    week_table = b"<html><body><table><tr><td>Wk</td><td>Dates</td><td>Total</td></tr></table></body></html>"
    with pytest.raises(ValueError, match="layout changed"):
        fetch_one(src, req, week_table, ctype="text/html")


def test_run_through_store_archives_index_and_page(tmp_path, store):
    src = OdfwHalibut()
    session = FakeSession([("halcatch2025", FakeResponse(fixture_bytes(PAGES[2025]), ctype="text/html")),
                           ("estimates.asp", FakeResponse(fixture_bytes(INDEX), ctype="text/html"))])
    report = run_source(src, date(2025, 1, 1), date(2025, 12, 31), store,
                        Fetcher(RawArchive(tmp_path / "raw", src.source_id), session=session))
    assert report.requests == 1 and report.observations == 65
    n, = store.db.execute("SELECT COUNT(*) FROM observations WHERE source_id='odfw_halibut'").fetchone()
    assert n == 65
    datasets = {d for d, in store.db.execute("SELECT DISTINCT dataset FROM observations")}
    assert datasets == {"all_depth", "nearshore", "all_fisheries"}
    path, = [p for p, in store.db.execute("SELECT archive_path FROM raw_files")]
    assert open(path, "rb").read() == fixture_bytes(PAGES[2025])


# --------------------------------------------------------------------------- every captured season (opt-in)

ROWS_PER_YEAR = {2005: 434, 2006: 315, 2007: 297, 2008: 332, 2009: 186, 2010: 161, 2011: 226,
                 2012: 238, 2013: 142, 2014: 263, 2015: 267, 2016: 320, 2017: 266, 2018: 283,
                 2019: 347, 2020: 343, 2021: 357, 2022: 304, 2023: 248, 2024: 221, 2025: 281, 2026: 188}


@pytest.mark.skipif(not os.environ.get("CEI_HALIBUT_CAPTURES"),
                    reason="set CEI_HALIBUT_CAPTURES to a folder holding the 25 captured season pages")
def test_every_captured_season_parses_and_uses_every_erratum():
    folder = Path(os.environ["CEI_HALIBUT_CAPTURES"])
    links = json.loads((folder / "odfw_halibut_year_links.json").read_text())
    used, counts = set(), {}
    for year, url in links.items():
        year = int(year)
        if year in hal.SUMMARY_LAYOUT_YEARS:
            continue
        content = (folder / f"odfw_halcatch_{year}{Path(url).suffix}").read_bytes()
        page = parse_season_page(hal.page_text(content), year)
        used |= set(page.errata_used)
        counts[year] = len(season_records(page))
    assert counts == ROWS_PER_YEAR
    assert used == set(range(len(ERRATA)))


# --------------------------------------------------------------------------- capture script

def _load_capture_script():
    path = Path(__file__).resolve().parents[2] / "scripts" / "ci_capture.py"
    spec = importlib.util.spec_from_file_location("ci_capture_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakeCapture:
    def __init__(self, root):
        self.root, self.calls = root, []

    def get(self, url, name, params=None, keep=True):
        self.calls.append((url, name))
        return b"<html></html>"


def test_capture_step_fetches_exactly_the_linked_pages(tmp_path):
    cap_mod = _load_capture_script()
    cap = _FakeCapture(tmp_path)
    years = cap_mod.capture_halibut_years(cap, fixture_bytes(INDEX), pause=0)
    assert len(cap.calls) == 25 == len(years)
    assert cap.calls[0] == (BASE + "halcatch2026.asp", "odfw_halcatch_2026.asp")
    assert cap.calls[-1] == (BASE + "halcatch2002.html", "odfw_halcatch_2002.html")
    saved = json.loads((tmp_path / "odfw_halibut_year_links.json").read_text())
    assert saved["2011"] == BASE + "halcatch2011.asp"


def test_capture_step_fetches_nothing_when_layout_changed(tmp_path):
    cap_mod = _load_capture_script()
    cap = _FakeCapture(tmp_path)
    assert cap_mod.capture_halibut_years(cap, b"<html>moved</html>", pause=0) == {}
    assert cap.calls == []
    assert "heading" in json.loads((tmp_path / "odfw_halibut_year_links.json").read_text())["error"]
