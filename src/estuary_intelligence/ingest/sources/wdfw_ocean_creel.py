"""WDFW ocean sport salmon quota report: Columbia River Area (including Oregon).

Pages (HTML, no API, no query parameters):

* https://wdfw.wa.gov/fishing/reports/creel/ocean           (current season)
* https://wdfw.wa.gov/fishing/reports/creel/ocean/archives  (linked from the
  current page's "Previous Years" section as the "report archives webpage")

Verified live 2026-12-19/20. The current page holds the 2026 season: area
headings are ``<h2>`` accordion titles ("Coastwide Ocean Totals", "Columbia
River Area (including Oregon)", "Westport", "La Push", "Neah Bay") and the year
appears only in the "Updated: October 6, 2026" line. The archives page holds
2016-2025, each season under ``<h2>YYYY Ocean Sport Salmon Quota Report</h2>``
with the same areas as ``<h3>`` headings. Only the Columbia River Area table is
ingested (Leadbetter Point, WA to Cape Falcon, OR: WDFW Marine Area 1 plus
Oregon's waters north of Cape Falcon).

Each table row is one WDFW statistical week (or the open days of it):
Stat Week | Dates | Number of anglers | Number of Chinook | Number of coho |
Cumulative Chinook | Cumulative Coho | Percent of coho quota | Percent of
Chinook guideline | Pink Catch | Catch per angler trip (Chinook/Coho/all).
Header wording varies by year ("# of anglers", "Cum. Chinook", "StatWeek",
"Numberof Pink"...), so columns are matched by normalized name and an unknown
column raises. 2016-2018 tables have no pink / catch-per-trip columns.

What the numbers are: the landed catch and angler counts WDFW tallies to track
quota attainment ("... Chinook (96% of the area guideline) and 52,291 coho ...
have been landed"). The page does not say whether a figure is a dockside sample
or an expanded estimate, so variables are named after the page's own words
(``anglers``, ``chinook_landed``...) and documented as quota-report figures,
not as sampled counts. Percent-of-quota and catch-per-angler-trip columns are
derived by WDFW from these counts and the quotas; they are not ingested (the
raw HTML is archived unchanged).

Rules applied:

* blank -> None ``missing``; "-"/"—" -> None ``not_reported``; "closed" ->
  None ``fishery_closed``. Never zero. ``original_value`` keeps the cell text.
* A row whose weekly counts are all literal 0 is kept as 0 and flagged
  ``zero_effort``.
* Lines beginning "*" in the area's section (e.g. "*731 landed-catch-equivalent
  Chinook non-retention mortalities projected ...") go into ``qualifier`` of the
  cumulative rows, which they describe.

Time: ``timestamp_utc`` is the first local calendar date of the row's period
(``T00:00:00Z`` marks a date, not a UTC instant), ``time_basis`` is
``local_stat_week`` and the period is spelled out in ``qualifier`` as
``stat_week=NN; period=YYYY-MM-DD/YYYY-MM-DD``. Weekly figures have
``aggregation`` ``stat_week_total``; cumulative figures ``season_cumulative``
(season total through the end of that period). Every full week on the pages runs
Monday-Sunday, so a period that does not fit inside one Monday-Sunday week
raises: that is how a wrong season year (e.g. the current page still showing
last season) is caught instead of silently mislabelled. No coordinates are
given, so latitude/longitude stay None.
"""
from __future__ import annotations

from datetime import date, timedelta
from html.parser import HTMLParser
import re

from ..core import LOCAL_STAT_WEEK, Observation, ParseResult, RawPayload, Request, Station
from ..units import to_canonical

URL = "https://wdfw.wa.gov/fishing/reports/creel/ocean"
ARCHIVE_URL = "https://wdfw.wa.gov/fishing/reports/creel/ocean/archives"
SOURCE_ID = "wdfw_ocean_creel"
DATASET = "ocean_salmon_quota_report"
STATION = "ocean_ma1_columbia"
STATION_NAME = ("Columbia River ocean salmon area, Leadbetter Point WA to Cape Falcon OR "
                "(WDFW Marine Area 1 incl. Oregon), WDFW ocean sport salmon quota report")

# column key -> normalized-header test (letters only, lower case)
COLUMNS = {
    "stat_week": lambda h: h == "statweek",
    "dates": lambda h: h == "dates",
    "anglers": lambda h: h in ("numberofanglers", "ofanglers"),
    "chinook_landed": lambda h: h in ("numberofchinook", "ofchinook"),
    "coho_landed": lambda h: h in ("numberofcoho", "ofcoho"),
    "chinook_landed_cumulative": lambda h: h in ("cumulativechinook", "cumchinook"),
    "coho_landed_cumulative": lambda h: h in ("cumulativecoho", "cumcoho"),
    "pink_landed": lambda h: h in ("pinkcatch", "numberofpink", "ofpink"),
    "_percent": lambda h: (h.startswith("percentof") or h.startswith("of"))
    and ("quota" in h or "guideline" in h),
    "_cpue": lambda h: "peranglertrip" in h,
}
REQUIRED = ("stat_week", "dates", "anglers", "chinook_landed", "coho_landed",
            "chinook_landed_cumulative", "coho_landed_cumulative")
WEEKLY = ("anglers", "chinook_landed", "coho_landed", "pink_landed")
CUMULATIVE = ("chinook_landed_cumulative", "coho_landed_cumulative")
VARIABLES = WEEKLY + CUMULATIVE

MONTHS = {m: i for i, m in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split(), start=1)}
_YEAR_SECTION = re.compile(r"^(\d{4}) ocean sport salmon quota report$", re.I)
_COLUMBIA = re.compile(r"^columbia river\s+area\b", re.I)
_UPDATED = re.compile(r"Updated:\s*([A-Z][a-z]+)\.?\s+(\d{1,2}),\s*(\d{4})")
_MISSING = {"": "missing", "-": "not_reported", "—": "not_reported", "–": "not_reported",
            "closed": "fishery_closed"}


class _PageParser(HTMLParser):
    """Flatten the page into ordered events: ("h", level, text), ("table", rows), ("text", s)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.events: list[tuple] = []
        self._heading: str | None = None
        self._htext = ""
        self._rows: list | None = None
        self._row: list | None = None
        self._cell: list | None = None
        self._is_th = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("h2", "h3") and self._rows is None:
            self._heading, self._htext = tag, ""
        elif tag == "table":
            if self._rows is not None:
                raise ValueError("nested table in WDFW ocean quota page")
            self._rows = []
        elif tag == "tr" and self._rows is not None:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            if a.get("colspan") not in (None, "1") or a.get("rowspan") not in (None, "1"):
                raise ValueError("unexpected colspan/rowspan in WDFW ocean quota table")
            self._cell, self._is_th = [], tag == "th"
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")
        elif tag in ("p", "li", "div", "br") and self._rows is None and self._heading is None:
            self.events.append(("text", "\n"))

    def handle_endtag(self, tag):
        if tag == self._heading:
            self.events.append(("h", tag, _clean(self._htext)))
            self._heading = None
        elif tag in ("td", "th") and self._cell is not None:
            self._row.append((_clean("".join(self._cell)), self._is_th))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self._rows.append(self._row)
            self._row = None
        elif tag == "table" and self._rows is not None:
            self.events.append(("table", self._rows))
            self._rows = None

    def handle_data(self, data):
        if self._heading is not None:
            self._htext += data
        elif self._cell is not None:
            self._cell.append(data)
        elif self._rows is None:
            self.events.append(("text", data))


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def _norm_header(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


def _month(name: str, text: str) -> int:
    try:
        return MONTHS[name.lower()[:3]]
    except KeyError:
        raise ValueError(f"unrecognized month in WDFW ocean period {text!r}") from None


def parse_period(text: str, year: int) -> tuple[date, date]:
    """'Jun 20-21', 'Jun 29- Jul 5', 'Jul 28 -Aug 3', 'Sep 3', '30-Sep' -> (first, last) dates."""
    t = _clean(text)
    m = re.fullmatch(r"([A-Za-z]{3,5})\.?\s*(\d{1,2})\s*-\s*(?:([A-Za-z]{3,5})\.?\s*)?(\d{1,2})", t)
    if m:
        start = date(year, _month(m.group(1), t), int(m.group(2)))
        end = date(year, _month(m.group(3) or m.group(1), t), int(m.group(4)))
    elif m := re.fullmatch(r"([A-Za-z]{3,5})\.?\s*(\d{1,2})", t):
        start = end = date(year, _month(m.group(1), t), int(m.group(2)))
    elif m := re.fullmatch(r"(\d{1,2})-([A-Za-z]{3,5})", t):     # spreadsheet-style "30-Sep"
        start = end = date(year, _month(m.group(2), t), int(m.group(1)))
    else:
        raise ValueError(f"unrecognized WDFW ocean period date {text!r}")
    monday = start - timedelta(days=start.weekday())
    if end < start or end > monday + timedelta(days=6):
        raise ValueError(f"WDFW ocean period {text!r} does not fit one Monday-Sunday week in "
                         f"{year}; season year inferred wrongly or page layout changed")
    return start, end


def _cell_value(text: str) -> tuple[float | None, str | None]:
    t = _clean(text)
    if t.lower() in _MISSING:
        return None, _MISSING[t.lower()]
    if re.fullmatch(r"\d{1,3}(,\d{3})*|\d+", t):
        return float(t.replace(",", "")), None
    raise ValueError(f"unexpected WDFW ocean count cell {text!r}")


def _map_columns(header: list[str], year: int) -> list[str]:
    keys = []
    for raw in header:
        h = _norm_header(raw)
        hit = [k for k, test in COLUMNS.items() if test(h)]
        if len(hit) != 1:
            raise ValueError(f"unexpected {year} Columbia River Area table columns: {header}")
        keys.append(hit[0])
    named = [k for k in keys if not k.startswith("_")]
    if len(named) != len(set(named)) or any(k not in keys for k in REQUIRED):
        raise ValueError(f"unexpected {year} Columbia River Area table columns: {header}")
    return keys


def parse_page(html: str) -> list[dict]:
    """Return one dict per Columbia River Area table row, for every season on the page."""
    parser = _PageParser()
    parser.feed(html)
    parser.close()
    updated = _UPDATED.search(re.sub(r"<[^>]+>", " ", html))
    page_year = int(updated.group(3)) if updated else None

    year: int | None = None          # season from a "YYYY Ocean Sport Salmon Quota Report" heading
    in_columbia = False
    tables: dict[int, dict] = {}
    current: dict | None = None
    for event in parser.events:
        kind = event[0]
        if kind == "h":
            _, level, text = event
            m = _YEAR_SECTION.match(text)
            if m:
                year, in_columbia = int(m.group(1)), False
            elif _COLUMBIA.match(text):
                season = year if year is not None else page_year
                if season is None:
                    raise ValueError("Columbia River Area heading with no season year on the page")
                if season in tables:
                    raise ValueError(f"two Columbia River Area sections for {season}")
                current = tables[season] = {"year": season, "rows": None, "notes": ""}
                in_columbia = True
            else:
                if level == "h2":        # any other h2 ends a season section
                    year = None
                in_columbia = False
        elif kind == "table" and in_columbia:
            if current["rows"] is not None:
                raise ValueError(f"more than one Columbia River Area table for {current['year']}")
            current["rows"] = event[1]
        elif kind == "text" and in_columbia:
            current["notes"] += event[1]

    if not tables:
        raise ValueError("no Columbia River Area table found on WDFW ocean quota page")
    records = []
    for season, sec in sorted(tables.items()):
        rows = sec["rows"]
        if not rows:
            raise ValueError(f"{season} Columbia River Area heading has no table")
        if not all(is_th for _, is_th in rows[0]):
            raise ValueError(f"{season} Columbia River Area table has no header row")
        keys = _map_columns([t for t, _ in rows[0]], season)
        footnotes = [ln for ln in (_clean(x) for x in sec["notes"].split("\n")) if ln.startswith("*")]
        last_end = None
        for row in rows[1:]:
            cells = [t for t, _ in row]
            if len(cells) != len(keys):
                raise ValueError(f"{season} Columbia River Area row has {len(cells)} cells: {cells}")
            named = {k: c for k, c in zip(keys, cells) if not k.startswith("_")}
            if not re.fullmatch(r"\d{1,2}", named["stat_week"]):
                raise ValueError(f"unexpected {season} stat week {named['stat_week']!r}")
            start, end = parse_period(named["dates"], season)
            if last_end is not None and start <= last_end:
                raise ValueError(f"{season} Columbia River Area periods overlap or are out of order")
            last_end = end
            records.append({"year": season, "start": start, "end": end,
                            "stat_week": int(named["stat_week"]), "cells": named,
                            "footnotes": " ".join(footnotes) or None})
    return records


class WdfwOceanCreel:
    source_id = SOURCE_ID
    title = "WDFW ocean sport salmon quota report, Columbia River Area (weekly)"
    max_chunk_days = 7320       # both pages hold every season; avoid refetching per year
    update_overlap_days = 28    # weekly report; recent weeks get revised

    def plan(self, start: date, end: date, fetch=None) -> list[Request]:
        ctx = {"start": start.isoformat(), "end": end.isoformat()}
        return [Request(URL, None, dataset=DATASET, station_id=STATION, context=ctx),
                Request(ARCHIVE_URL, None, dataset=DATASET, station_id=STATION, context=ctx)]

    def parse(self, payload: RawPayload) -> ParseResult:
        ctx = payload.request.context
        start, end = date.fromisoformat(ctx["start"]), date.fromisoformat(ctx["end"])
        records = parse_page(payload.content.decode("utf-8", errors="strict"))
        rows: list[Observation] = []
        for rec in records:
            if not (start <= rec["start"] <= end):
                continue
            cells = rec["cells"]
            period = (f"stat_week={rec['stat_week']}; "
                      f"period={rec['start'].isoformat()}/{rec['end'].isoformat()}")
            values = {v: _cell_value(cells[v]) for v in VARIABLES if v in cells}
            weekly = [values[v] for v in WEEKLY if v in values]
            zero_row = all(val == 0 and flag is None for val, flag in weekly)
            for variable, (value, flag) in values.items():
                cumulative = variable in CUMULATIVE
                if zero_row and not cumulative:
                    flag = "zero_effort"
                qualifier = period
                if cumulative and rec["footnotes"]:
                    qualifier = f"{period}; {rec['footnotes']}"
                value, unit = to_canonical(variable, value, "count")
                rows.append(Observation(
                    source_id=SOURCE_ID, dataset=DATASET, station_id=STATION,
                    timestamp_utc=f"{rec['start'].isoformat()}T00:00:00Z",
                    time_basis=LOCAL_STAT_WEEK, variable=variable,
                    aggregation="season_cumulative" if cumulative else "stat_week_total",
                    value=value, unit=unit, original_value=_clean(cells[variable]),
                    original_unit="count", quality_flag=flag, qualifier=qualifier,
                    raw_sha256=payload.sha256))
        if not rows:
            page = "archives page" if payload.request.url == ARCHIVE_URL else "current-season page"
            return ParseResult(note=f"{page} has no Columbia River Area rows in this window")
        station = Station(SOURCE_ID, STATION, STATION_NAME, None, None, horizontal_datum=None,
                          extra={"pages": [URL, ARCHIVE_URL]})
        return ParseResult(rows, [station])
