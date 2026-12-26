"""ODFW weekly ocean recreational salmon catch and effort estimates, by Oregon port (PDF).

Index page: https://dfw.state.or.us/MRP/salmon/catchindex.asp ("ODFW Ocean Salmon Catch
Index"). It links one PDF per week, ``docs/Wk_NN_YYYY_Sport_Salmon_Estimates.pdf``, as "Week NN
recreational summary (Mon D - Mon D, YYYY)", plus a headline link to the newest of them. The
PDFs are discovered from those links each run; no URL is built for a week the page does not
link. Verified live 2026-12-21: weeks 11-44 of 2026 are linked (34 links); week 17 is linked but
the server answers HTTP 404, which is recorded as "not published" and not retried. The page
links the current season only (no earlier years).

One layout has been seen (all 33 readable 2026 PDFs), a single page titled
"PRELIMINARY 2026 OREGON OCEAN RECREATIONAL SALMON CATCH AND EFFORT ESTIMATES / Through Week
NN (Month DD - Month DD)", with one row per port and a Total row. Each row has twelve cells:

    NUMBER OF ANGLER TRIPS     Weekly <year> | Cumulative <year> <year-1> <year-2>
    NUMBER OF FISH HARVESTED   CHINOOK: the same four columns;  COHO: the same four columns

What is stored: for every port row, the report year's Weekly and Cumulative cells of the three
groups (six values). What is not stored: the prior-year Cumulative columns (the report does not
print the dates they run to), and the Total row, which is used as a check: for each stored
column the port cells must add up to it exactly, or the file is skipped.

What the numbers are: ODFW's preliminary *estimates* of angler trips and salmon harvested (kept)
in the ocean recreational fishery, **by port of landing**. They are reported catch and effort
and nothing else. The report prints no catch-area boundaries and no coordinates. Astoria is the
Oregon port for the Columbia River ocean area (Leadbetter Pt., WA to Cape Falcon, OR), so its
station carries ``extra.columbia_river_port = true``; Washington-port landings from the same
area are not in this report (see ``wdfw_ocean_creel``). Do not add these to ``wdfw_ocean_creel``
rows: that report's Columbia River Area figures already include Oregon.

Cells, following the legend printed on every report (checked word for word in each file):

* a number: stored, ``quality_flag`` NULL;
* ``*`` "Port not sampled"                       -> NULL, ``not_sampled``;
* ``**`` "Area closed to salmon fishing"         -> NULL, ``closed_salmon``;
* ``***`` "Area closed to coho fishing"          -> NULL, ``closed_coho``;
* ``****`` "Area closed to Chinook salmon fishing" -> NULL, ``closed_chinook``;
* stars followed by a number (``***3``, ``****3``, ``**5``; five reports in 2026): the number
  is stored with flag ``closed_coho_with_count`` etc. ODFW's own Total row includes these
  numbers (week 19 coho Total 5 = Newport ``***3`` + Brookings ``***2``), which is why they
  are read as counts; ``original_value`` keeps the cell as printed.

Missing is never zero: a starred cell is NULL. A printed 0 stays 0; when a port's weekly angler
trips are 0 and no weekly fish are printed for it, the weekly cells are flagged ``zero_effort``.

Weekly values come only from that week's own report. They are preliminary: a later report's
Cumulative often differs from the earlier Cumulative plus the Weekly figure, by 1 from rounding
and by more where ODFW revised an earlier week. Nothing is recomputed or reconciled here.

Time: ``timestamp_utc`` is the first local calendar date of the printed week (``T00:00:00Z``
marks a date, not a UTC instant), ``time_basis`` ``local_stat_week``, and ``qualifier`` is
``stat_week=NN; period=YYYY-MM-DD/YYYY-MM-DD; preliminary``. Weekly cells have ``aggregation``
``stat_week_total``, Cumulative cells ``season_cumulative`` (season to the end of that week).
The year comes from the PDF title and must equal the link's; the week number must equal the
link's; the printed dates must fit one Monday-Sunday week. A file that fails any check
(unknown title, header, legend, port name, cell, or a Total that does not add up) is not
guessed at: it is archived, no rows are stored from it, and the run report gets a note starting
``SKIPPED``.

Text extraction uses the optional ``pypdf`` library (``pip install .[pdf]``), imported only
when a PDF is parsed.
"""
from __future__ import annotations

from datetime import date, timedelta
import re
from urllib.parse import urljoin, urlparse

from ..core import LOCAL_STAT_WEEK, Observation, ParseResult, RawPayload, Request, Station
from ..units import to_canonical
from .odfw_buoy10 import PAGE_BREAK, _Links, extract_text

INDEX_URL = "https://dfw.state.or.us/MRP/salmon/catchindex.asp"
SOURCE_ID = "odfw_ocean_salmon"
DATASET = "ocean_sport_salmon_weekly"

# printed port name -> station id suffix. A name not listed here makes the file fail.
PORTS = {
    "Astoria": "astoria", "Garibaldi": "garibaldi", "Pacific City": "pacific_city",
    "Depoe Bay": "depoe_bay", "Newport": "newport", "Florence": "florence",
    "Winchester Bay": "winchester_bay", "Charleston": "charleston", "Bandon": "bandon",
    "Port Orford": "port_orford", "Gold Beach": "gold_beach", "Brookings": "brookings",
}
COLUMBIA_PORT = "Astoria"

# cell index in a printed row -> (variable, aggregation). Indexes 2, 3, 6, 7, 10, 11 are the
# prior-year Cumulative columns, which are read (they must be well formed) but not stored.
STORED = {
    0: ("est_angler_trips", "stat_week_total"),
    1: ("est_angler_trips_cumulative", "season_cumulative"),
    4: ("est_chinook_retained", "stat_week_total"),
    5: ("est_chinook_retained_cumulative", "season_cumulative"),
    8: ("est_coho_retained", "stat_week_total"),
    9: ("est_coho_retained_cumulative", "season_cumulative"),
}
WEEKLY = (0, 4, 8)
VARIABLES = tuple(v for v, _ in STORED.values())

STAR_FLAGS = {1: "not_sampled", 2: "closed_salmon", 3: "closed_coho", 4: "closed_chinook"}
LEGEND = ("*Port not sampled **Area closed to salmon fishing ***Area closed to coho fishing "
          "****Area closed to Chinook salmon fishing")

_PDF_LINK = re.compile(r"/Wk_(\d{1,2})_(\d{4})_Sport_Salmon_Estimates\.pdf$", re.I)
_MONTHS = {m: i for i, m in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split(), start=1)}
_CELL = r"(?:\d{1,3}(?:,\d{3})+|\d+|\*{1,4}\d*)"
_HEAD = re.compile(
    r"OREGON DEPARTMENT OF FISH AND WILDLIFE "
    r"PRELIMINARY (?P<year>\d{4}) OREGON OCEAN RECREATIONAL SALMON CATCH AND EFFORT ESTIMATES "
    r"Through Week (?P<week>\d{1,2}) "
    r"\((?P<m1>[A-Za-z]+)\.? (?P<d1>\d{1,2}) - (?P<m2>[A-Za-z]+)\.? (?P<d2>\d{1,2})\) "
    r"NUMBER OF ANGLER TRIPS NUMBER OF FISH HARVESTED CHINOOK COHO "
    r"Weekly Cumulative Weekly Cumulative Weekly Cumulative "
    r"PORT (?P<years>\d{4}(?: \d{4}){11}) ")
_ROW = re.compile(rf"(?P<name>[A-Z][A-Za-z]*(?: [A-Z][A-Za-z]*)*)(?P<cells>(?: {_CELL}){{12}})(?: |$)")
_STARRED = re.compile(r"(\*{1,4})(\d*)")


def discover_weeks(html: str, base_url: str = INDEX_URL) -> dict[tuple[int, int], str]:
    """{(year, week): absolute PDF URL} for every weekly sport-estimates link on the index page.

    The newest week is linked twice (headline and list); two different URLs for one week raise.
    Last season's weeks stay linked until the first report of the new one (every winter and spring
    capture in the Internet Archive from 2013 to 2025), so a page with none has changed and raises.
    """
    parser = _Links()
    parser.feed(html)
    found: dict[tuple[int, int], str] = {}
    for href in parser.hrefs:
        url = urljoin(base_url, href.strip().replace(" ", "%20"))
        m = _PDF_LINK.search(urlparse(url).path)
        if not m:
            continue
        key = (int(m.group(2)), int(m.group(1)))
        if found.get(key, url) != url:
            raise ValueError(f"two different ODFW ocean salmon PDF links for {key}: {found[key]}, {url}")
        found[key] = url
    if not found:
        raise ValueError(f"{SOURCE_ID}: index page {base_url} has no Wk_NN_YYYY_Sport_Salmon_Estimates.pdf "
                         "link; the page changed")
    return found


def _month(name: str, where: str) -> int:
    try:
        return _MONTHS[name.lower()[:3]]
    except KeyError:
        raise ValueError(f"unrecognized month {name!r} in {where!r}") from None


def read_cell(cell: str) -> tuple[float | None, str | None]:
    """(value, quality_flag) for one printed cell; see the module docstring."""
    m = _STARRED.fullmatch(cell)
    if m:
        flag = STAR_FLAGS[len(m.group(1))]
        if m.group(2):
            return float(m.group(2)), f"{flag}_with_count"
        return None, flag
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+|\d+", cell):
        return float(cell.replace(",", "")), None
    raise ValueError(f"unexpected ODFW ocean salmon cell {cell!r}")


def parse_text(text: str, expected_year: int | None = None, expected_week: int | None = None) -> dict:
    """Parse the extracted text of one weekly PDF.

    Returns {"year", "week", "start", "end", "ports": [{"name", "cells": [12 strings]}],
    "total": [12 strings]}. Raises ValueError on anything not exactly as documented.
    """
    flat = " ".join(text.replace(PAGE_BREAK, " ").split())
    head = _HEAD.match(flat)
    if head is None:
        raise ValueError("title/header text is not the known ODFW ocean recreational salmon layout")
    year, week = int(head["year"]), int(head["week"])
    if expected_year is not None and year != expected_year:
        raise ValueError(f"PDF title year {year} does not match link year {expected_year}")
    if expected_week is not None and week != expected_week:
        raise ValueError(f"PDF says week {week}, link says week {expected_week}")
    want_years = " ".join(str(y) for y in (year, year, year - 1, year - 2) * 3)
    if head["years"] != want_years:
        raise ValueError(f"year column header {head['years']!r} is not {want_years!r}")
    period = f"{head['m1']} {head['d1']} - {head['m2']} {head['d2']}"
    start = date(year, _month(head["m1"], period), int(head["d1"]))
    end = date(year, _month(head["m2"], period), int(head["d2"]))
    monday = start - timedelta(days=start.weekday())
    if end < start or end > monday + timedelta(days=6):
        raise ValueError(f"printed week {period!r} of {year} does not fit one Monday-Sunday week")

    rest = flat[head.end():]
    cut = rest.find(LEGEND)
    if cut < 0:
        raise ValueError("legend for *, **, ***, **** is missing or reworded")
    body, pos, rows = rest[:cut].strip(), 0, []
    while pos < len(body):
        m = _ROW.match(body, pos)
        if m is None:
            raise ValueError(f"unreadable table text at {body[pos:pos + 60]!r}")
        rows.append((m["name"], m["cells"].split()))
        pos = m.end()
    if not rows or rows[-1][0] != "Total":
        raise ValueError("table does not end with a Total row")
    names = [n for n, _ in rows[:-1]]
    unknown = [n for n in names if n not in PORTS]
    if unknown or len(set(names)) != len(names) or not names:
        raise ValueError(f"unexpected or repeated port rows: {unknown or names}")
    for _, cells in rows:
        for c in cells:
            read_cell(c)
    total = rows[-1][1]
    for i, (variable, _) in STORED.items():
        want, _flag = read_cell(total[i])
        if want is None:
            continue
        got = sum(v for v in (read_cell(cells[i])[0] for _, cells in rows[:-1]) if v is not None)
        if got != want:
            raise ValueError(f"week {week} {year} {variable}: ports add to {got:g}, printed Total {want:g}")
    return {"year": year, "week": week, "start": start, "end": end,
            "ports": [{"name": n, "cells": c} for n, c in rows[:-1]], "total": total}


def station_id(port: str) -> str:
    return f"ocean_port_{PORTS[port]}"


def _station(port: str) -> Station:
    name = f"Port of {port}, Oregon: ocean recreational salmon landings (ODFW weekly estimates by port)"
    if port == COLUMBIA_PORT:
        name = ("Port of Astoria, Oregon (Oregon port for the Columbia River ocean area, Leadbetter "
                "Pt. WA to Cape Falcon OR): ocean recreational salmon landings (ODFW weekly "
                "estimates by port)")
    return Station(SOURCE_ID, station_id(port), name, None, None, horizontal_datum=None,
                   extra={"port": port, "columbia_river_port": port == COLUMBIA_PORT,
                          "index_page": INDEX_URL})


def _iso_monday(year: int, week: int) -> date | None:
    try:
        return date.fromisocalendar(year, week, 1)
    except ValueError:
        return None


class OdfwOceanSalmon:
    source_id = SOURCE_ID
    title = "ODFW ocean recreational salmon weekly catch and effort estimates by port (Oregon, PDF)"
    max_chunk_days = 36600      # plan once, so the index page is fetched once per run
    update_overlap_days = 35    # reports are preliminary and re-issued for a few weeks
    min_request_interval = 2.0  # one small PDF per week from a state web server

    def plan(self, start: date, end: date, fetch) -> list[Request]:
        """Fetch the index page and request each linked weekly PDF that may fall in [start, end].

        The index does not give machine-readable dates, so a PDF is requested when the Monday of
        its week number (ISO numbering, which the 2026 reports follow) is within 14 days of the
        window. That only decides what is downloaded: rows are kept or dropped in ``parse`` by
        the dates printed in the PDF itself.
        """
        page = fetch.get(Request(INDEX_URL, None, dataset="index_page", station_id=None))
        links = discover_weeks(page.content.decode("utf-8", errors="replace"), page.final_url or INDEX_URL)
        lo, hi = start - timedelta(days=14), end + timedelta(days=14)
        requests_ = []
        for (year, week), url in sorted(links.items()):
            monday = _iso_monday(year, week)
            near = lo <= monday <= hi if monday else start.year <= year <= end.year
            if near:
                requests_.append(Request(
                    url, None, dataset=DATASET, station_id=None, allow_status=(404,),
                    context={"start": start.isoformat(), "end": end.isoformat(),
                             "year": year, "week": week}))
        return requests_

    def parse(self, payload: RawPayload) -> ParseResult:
        ctx = payload.request.context
        label = f"week {ctx.get('week')} of {ctx.get('year')}"
        if payload.status == 404:
            return ParseResult(note=f"SKIPPED {label}: linked on the index page but not published "
                                    f"(HTTP 404): {payload.request.url}")
        try:
            text = extract_text(payload.content)
        except ValueError as exc:
            return ParseResult(note=f"SKIPPED {label}: {exc}")
        return self.parse_extracted(text, ctx, payload.sha256)

    def parse_extracted(self, text: str, ctx: dict, sha256: str | None) -> ParseResult:
        start, end = date.fromisoformat(ctx["start"]), date.fromisoformat(ctx["end"])
        label = f"week {ctx.get('week')} of {ctx.get('year')}"
        try:
            parsed = parse_text(text, ctx.get("year"), ctx.get("week"))
        except ValueError as exc:
            return ParseResult(note=f"SKIPPED {label}: not parsed, no rows stored: {exc}")
        if not (start <= parsed["start"] <= end):
            return ParseResult(note=f"{label} ({parsed['start']}..{parsed['end']}) is outside this window")
        qualifier = (f"stat_week={parsed['week']}; "
                     f"period={parsed['start'].isoformat()}/{parsed['end'].isoformat()}; preliminary")
        rows: list[Observation] = []
        stations: list[Station] = []
        for port in parsed["ports"]:
            cells = port["cells"]
            weekly = [read_cell(cells[i]) for i in WEEKLY]
            zero_effort = weekly[0] == (0.0, None) and all(v in (0.0, None) for v, _ in weekly)
            for i, (variable, aggregation) in STORED.items():
                value, flag = read_cell(cells[i])
                if zero_effort and i in WEEKLY and flag is None:
                    flag = "zero_effort"
                value, unit = to_canonical(variable, value, "count")
                rows.append(Observation(
                    source_id=SOURCE_ID, dataset=DATASET, station_id=station_id(port["name"]),
                    timestamp_utc=f"{parsed['start'].isoformat()}T00:00:00Z",
                    time_basis=LOCAL_STAT_WEEK, variable=variable, aggregation=aggregation,
                    value=value, unit=unit, original_value=cells[i], original_unit="count",
                    quality_flag=flag, qualifier=qualifier, raw_sha256=sha256))
            stations.append(_station(port["name"]))
        return ParseResult(rows, stations)
