"""ODFW Ocean Recreational Boat Survey (ORBS) sport Pacific halibut landings, Oregon, by week and port.

Index: https://dfw.state.or.us/MRP/finfish/halibut/estimates.asp (captured on a hosted runner
2026-12-20 17:14 UTC, sha256 0ec29908...e1448a, footer "last updated: 05/13/2025"). The index
holds **no catch numbers**: a list of links to one page per season (heading "Oregon Sport
Landings of Pacific Halibut by Year"; ``estimates/halcatch2005.asp`` ... ``halcatch2026.asp``,
2002-2004 end in ``.html``) and prose "Estimate Methods" (weekly estimates per port, boat type
and trip type; catch in pounds **net weight**, i.e. dressed, head off, from a length-weight
table). Its worked "EXAMPLE" box (130 boats x 50% x 3 fish x 18.6 lb) is illustrative and is
never stored. ``parse_index`` reads the season links from the index's own ``<a href>``s; no
season URL is constructed or guessed.

Season pages (25 captured 2026-12-20 on a hosted runner, one per season 2002-2026), two families:

* **2005-2026, week-by-port tables** (parsed). Under each subarea heading ("Columbia River
  Subarea (Leadbetter Pt. to Cape Falcon)", "Columbia River - Closed for 2023", "Central
  Coast", "Central Oregon Coast Subarea", "South Coast Subarea (South of Humbug Mt.)",
  "Southern Oregon Coast"...) comes one table per fishery, each preceded by a label ("Spring:",
  "Summer All-Depth", "Nearshore (40-Fathom)", "40-Fathom Fishery by Port:", "SUMMER all-depth
  halibut (August-October)"...). 2008-2013 print the Columbia "Spring:"/"Summer:" labels side
  by side above two side-by-side tables, so labels are matched to tables in page order.
  Header: ``Wk``/``WK``/``ID`` | ``Dates`` | ports or states | ``Total``/``Total lbs``
  (Southern Oregon prints only ``Pounds``). Columbia River columns are Oregon and Washington
  landings; Central Coast columns are ports, abbreviated in 2005-2010 (``Gar``, ``PCity``/``PC``,
  ``Dep``, ``Npt``, ``Flo``, ``Winch``, ``Charl``, ``Band``, ``PortO``/``POrf``). Columbia
  nearshore tables from 2016 have no week column ("Open Mondays-Wednesdays, May 10 through
  June 23" across two columns). 2014-2017 Columbia tables print one Washington value (and
  total) spanning two week rows ("Washington generates a two-week estimate every other
  week"). After the weeks: ``Total lbs`` / ``Landed lbs`` / ``Landed pounds`` / ``Lbs landed
  thru July 6`` (partial totals, 2011), then quota, remaining, percent, transfer and balance.
* **2002-2004, charter/private summary tables** (not parsed; the page is archived and parse
  returns a note). They print season-to-date Oregon and Washington totals ("Oregon (thru May
  25)", Washington "NA" cells), opening-by-opening rows split by boat type and other subareas
  ("North-central", "South-central").

Stored, at the resolution printed (never disaggregated or summed):

* ``est_halibut_landed_net_weight`` in kg (pounds net weight x 0.45359237 exactly;
  ``original_value``/``original_unit`` = printed text / ``lb``), one row per port or state
  column per printed period. Station = subarea + column: ``columbia_river_subarea_oregon``,
  ``columbia_river_subarea_washington``, ``central_coast_subarea_<port>``; a table without port
  columns (Southern Oregon ``Pounds``) is stored for the subarea station itself
  (``southern_oregon_subarea``). Row and table totals are **not** stored (they are sums of
  the stored values) but are checked against them.
* dataset = the fishery: ``spring_all_depth``, ``summer_all_depth``, ``all_depth``,
  ``nearshore`` (labels "Nearshore", "40-Fathom", "Nearshore (40-Fathom)"), and
  ``all_fisheries`` for a subarea whose only table (or line) carries no fishery label (Southern
  Oregon / South Coast every year, the Columbia River in 2005). The 2006-2013 Columbia labels
  "Spring"/"Summer" are the subarea's all-depth spring and summer seasons (no separate nearshore
  table then); the printed label is kept in ``qualifier`` (``table=...``). An unlabelled table
  beside other tables raises.
* South Coast season lines 2007-2010 ("Total lbs: 124", "Total lbs. taken: 48", "Total
  landings to date (Sept. 26): 221 lbs.") as ``all_fisheries`` season totals.

Time (local Pacific calendar days; ``T00:00:00Z`` marks a date label, not a UTC instant):

* one week number whose printed dates fall in one Monday-Sunday week: ``local_stat_week``,
  timestamp = first printed date, aggregation ``stat_week_total``, qualifier
  ``stat_week=NN; period=first/last; dates=<printed>``. Week numbers are ODFW's (2012's run
  one ahead of ISO weeks) and are not checked against a calendar; the Monday-Sunday check is
  what catches a wrong season year.
* a row spanning weeks ("19-23", "26+", no week column, or a two-week Washington cell):
  ``local_period``, aggregation ``period_total``, timestamp = first printed date, qualifier
  ``weeks=...; period=first/last; dates=<printed>``; the span may include closed days.
* a row giving only a start ("... beginning May 5") and South Coast lines: ``local_season``,
  aggregation ``season_total``, timestamp ``YYYY-01-01`` (a year label).

Not stored: quota, remaining, percent, transfer and balance rows (management figures and values
derived from them); fish counts and angler trips (not printed on these pages); prose notes
inside tables (the raw HTML is archived unchanged); the 2007 nearshore "Post season" row (52 lb,
no dates printed; it is included in the total check); week rows reading "(Fishery not open this
week)" (2010, 2021: no dates, no numbers).

Cells: blank -> NULL ``missing``; "." -> NULL ``not_sampled`` (2006 legend ". = no sampling
conducted for this fishery"; same mark in 2005, 2007, 2010, 2015, 2016); "-" -> NULL
``not_reported``; "TBD" -> NULL ``not_yet_estimated``; a number with "*" -> value kept,
``footnote`` flag, the page's "*" note in ``qualifier``. Never 0 for a non-number.

Validation (``ValueError``, nothing guessed): the page names the season year; every header
column is a known role; ports/states = the row total (per group of rows where a cell spans
rows); every total row = the sum of the rows since the previous total row (all rows when it
follows another total row), per column; tolerance 0.5 per addend + 0.5 (pages say "Some totals
may not appear correct due to rounding"); periods advance. Known misprints are in ``ERRATA``
with the printed text they must still match; each is covered by a test.

``parse_index`` and the HTML reader use only the standard library, so the capture script can
load this file by path on a runner that has only ``requests`` installed; the package imports
below are skipped there.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlsplit

try:  # package context; absent when scripts/ci_capture.py loads this file by path
    from ..core import Observation, ParseResult, Request, Station
    from ..units import to_canonical
except ImportError:  # pragma: no cover - the capture-script test loads the file this way
    pass

INDEX_URL = "https://dfw.state.or.us/MRP/finfish/halibut/estimates.asp"
YEAR_LIST_HEADING = "Oregon Sport Landings of Pacific Halibut by Year"
SOURCE_ID = "odfw_halibut"
VARIABLE = "est_halibut_landed_net_weight"
_HOST = "dfw.state.or.us"
_YEAR_PATH = re.compile(r"/MRP/finfish/halibut/estimates/halcatch(\d{4})\.(?:asp|html?)", re.I)
_YEAR_TEXT = re.compile(r"\d{4}")

# time_basis values (same strings as core.LOCAL_STAT_WEEK / LOCAL_PERIOD / LOCAL_SEASON)
STAT_WEEK, PERIOD, SEASON = "local_stat_week", "local_period", "local_season"

# Seasons whose page uses the 2002-2004 charter/private summary layout (archived, not parsed).
SUMMARY_LAYOUT_YEARS = frozenset({2002, 2003, 2004})


# --------------------------------------------------------------------------- index page

class _Anchors(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.anchors: list[tuple[str, str]] = []
        self.text: list[str] = []
        self._href: str | None = None
        self._atext: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href, self._atext = dict(attrs).get("href") or "", []

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.anchors.append((self._href, " ".join("".join(self._atext).split())))
            self._href = None

    def handle_data(self, data):
        self.text.append(data)
        if self._href is not None:
            self._atext.append(data)


def parse_index(html: str, base_url: str = INDEX_URL) -> dict[int, str]:
    """Year -> absolute URL of that season's estimates page, as linked from the index.

    Raises ``ValueError`` when the page no longer looks like the index captured on
    2026-12-20: heading missing, a year-named link pointing somewhere unexpected, a
    year-page link whose text is not its year, two URLs for one year, or a gap in the years.
    """
    parser = _Anchors()
    parser.feed(html)
    parser.close()
    text = " ".join(" ".join(parser.text).replace("\xa0", " ").split())
    if YEAR_LIST_HEADING not in text:
        raise ValueError(f"ODFW halibut index: heading {YEAR_LIST_HEADING!r} not found; layout changed")

    years: dict[int, str] = {}
    for href, label in parser.anchors:
        url = urljoin(base_url, href.strip())
        parts = urlsplit(url)
        m = _YEAR_PATH.fullmatch(parts.path)
        on_site = parts.hostname is not None and parts.hostname.lower() in (_HOST, "www." + _HOST)
        if m and on_site and not parts.query and not parts.fragment:
            year = int(m.group(1))
            if label and label != str(year):
                raise ValueError(f"ODFW halibut index: link {href!r} is labelled {label!r}")
            if years.get(year, url) != url:
                raise ValueError(f"ODFW halibut index: two pages for {year}: {years[year]} and {url}")
            years[year] = url
        elif _YEAR_TEXT.fullmatch(label):
            raise ValueError(f"ODFW halibut index: year link {label!r} points to unexpected {url!r}")
    if not years:
        raise ValueError("ODFW halibut index: no per-year estimate links found; layout changed")
    missing = sorted(set(range(min(years), max(years) + 1)) - set(years))
    if missing:
        raise ValueError(f"ODFW halibut index: no link for years {missing}")
    return dict(sorted(years.items()))


# --------------------------------------------------------------------------- season page reader

def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


@dataclass
class Cell:
    text: str
    colspan: int = 1
    rowspan: int = 1
    erratum: str | None = None      # printed text replaced by an ERRATA entry


@dataclass
class _Frame:
    pos: int
    rows: list = field(default_factory=list)
    row: list | None = None
    cell: list | None = None        # text pieces of the open cell
    span: tuple = (1, 1)
    nested: bool = False
    inline: int = 0                 # depth of tables nested inside a data-table cell


_DATA_HEADER = re.compile(r"(wk|id|week|dates)\b", re.I)
_BLOCK = ("br", "p", "div", "li", "h1", "h2", "h3", "h4", "title")


class _PageReader(HTMLParser):
    """Flatten a season page into ordered events: ("text", str) and ("table", rows of Cell).

    A table whose first cell reads Wk/ID/Week/Dates and that holds no nested layout table is a
    data table; any other table is layout, and its cell text becomes text events in order. A
    table nested inside a data-table cell (2023 "Remaining lbs") is read as that cell's text.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.events: list[tuple] = []
        self._stack: list[_Frame] = []
        self._buf: list[str] = []
        self._skip = 0

    def flush(self):
        text = _clean("".join(self._buf))
        self._buf = []
        if text:
            self.events.append(("text", text))

    @staticmethod
    def _is_data(frame: _Frame) -> bool:
        return bool(frame.rows and frame.rows[0] and _DATA_HEADER.match(frame.rows[0][0].text))

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
            return
        top = self._stack[-1] if self._stack else None
        if top is not None and top.inline:
            if tag == "table":
                top.inline += 1
            elif top.cell is not None and tag in ("br", "p", "div", "td", "tr"):
                top.cell.append(" ")
            return
        if tag == "table":
            if top is not None and top.cell is not None and self._is_data(top):
                top.inline = 1
                return
            self.flush()
            if top is not None:
                top.nested = True
            self._stack.append(_Frame(len(self.events)))
            self.events.append(("tstart",))
        elif top is None:
            if tag in _BLOCK:
                self.flush()
        elif tag == "tr":
            self.flush()
            if top.row is not None:            # previous row left open (2026: no </tr>)
                if top.cell is not None:
                    self._close_cell(top)
                top.rows.append(top.row)
            top.row, top.cell = [], None
        elif tag in ("td", "th") and top.row is not None:
            if top.cell is not None:           # previous cell left open
                self._close_cell(top)
            self.flush()
            a = dict(attrs)
            top.cell, top.span = [], (int(a.get("colspan") or 1), int(a.get("rowspan") or 1))
        elif tag in _BLOCK:
            self.flush()
            if top.cell is not None:
                top.cell.append(" ")

    def _close_cell(self, top: _Frame):
        self.flush()
        top.row.append(Cell(_clean("".join(top.cell)), *top.span))
        top.cell = None

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip -= 1
            return
        top = self._stack[-1] if self._stack else None
        if top is not None and top.inline:
            if tag == "table":
                top.inline -= 1
            return
        if top is None:
            if tag in _BLOCK:
                self.flush()
        elif tag in ("td", "th") and top.cell is not None:
            self._close_cell(top)
        elif tag == "tr" and top.row is not None:
            if top.cell is not None:
                self._close_cell(top)
            top.rows.append(top.row)
            top.row = None
        elif tag == "table":
            if top.row is not None:
                if top.cell is not None:
                    self._close_cell(top)
                top.rows.append(top.row)
            frame = self._stack.pop()
            if not frame.nested and self._is_data(frame):
                del self.events[frame.pos + 1:]
                self.events[frame.pos] = ("table", frame.rows)
            else:
                self.flush()
                del self.events[frame.pos]
        elif tag in _BLOCK:
            self.flush()

    def handle_data(self, data):
        if self._skip:
            return
        top = self._stack[-1] if self._stack else None
        if top is not None and top.cell is not None:
            top.cell.append(data)
        if top is None or not top.inline:
            self._buf.append(data)


def read_page(html: str) -> list[tuple]:
    reader = _PageReader()
    reader.feed(html)
    reader.close()
    while reader._stack:                       # tables never closed: close them at the end
        reader.handle_endtag("table")
    reader.flush()
    return reader.events


# --------------------------------------------------------------------------- vocabulary

SUBAREAS = {
    "columbia_river_subarea": "Columbia River subarea (Leadbetter Pt., WA to Cape Falcon, OR)",
    "central_coast_subarea": "Central Oregon Coast subarea (Cape Falcon to Humbug Mt.)",
    "southern_oregon_subarea": "Southern Oregon / South Coast subarea (south of Humbug Mt.)",
}
_SUFFIX = (r"(?: subarea)?(?: \([^)]*\))?(?: by week and (?:state|port))?"
           r"(?: [-\u2013\u2014] closed for \d{4})?")
_SUBAREA_RE = [
    ("columbia_river_subarea", re.compile(r"columbia river" + _SUFFIX, re.I)),
    ("central_coast_subarea", re.compile(r"central (?:oregon )?coast" + _SUFFIX, re.I)),
    ("southern_oregon_subarea", re.compile(r"(?:south coast|southern oregon(?: coast)?)" + _SUFFIX, re.I)),
]

# letters-only header text -> (station suffix, display name)
COLUMNS = {
    "oregon": ("oregon", "Oregon"), "wa": ("washington", "Washington"),
    "washington": ("washington", "Washington"),
    "gar": ("garibaldi", "Garibaldi"), "garibaldi": ("garibaldi", "Garibaldi"),
    "pc": ("pacific_city", "Pacific City"), "pcity": ("pacific_city", "Pacific City"),
    "paccity": ("pacific_city", "Pacific City"), "pacificcity": ("pacific_city", "Pacific City"),
    "dep": ("depoe_bay", "Depoe Bay"), "depoebay": ("depoe_bay", "Depoe Bay"),
    "npt": ("newport", "Newport"), "newport": ("newport", "Newport"),
    "flo": ("florence", "Florence"), "florence": ("florence", "Florence"),
    "winch": ("winchester_bay", "Winchester Bay"), "winchesterbay": ("winchester_bay", "Winchester Bay"),
    "charl": ("charleston", "Charleston"), "charleston": ("charleston", "Charleston"),
    "band": ("bandon", "Bandon"), "bandon": ("bandon", "Bandon"),
    "porto": ("port_orford", "Port Orford"), "porf": ("port_orford", "Port Orford"),
    "portorford": ("port_orford", "Port Orford"),
}
SUBAREA_COLUMNS = {
    "columbia_river_subarea": {"oregon", "washington"},
    "central_coast_subarea": {"garibaldi", "pacific_city", "depoe_bay", "newport", "florence",
                              "winchester_bay", "charleston", "bandon", "port_orford"},
    "southern_oregon_subarea": set(),
}

FISHERIES = ("spring_all_depth", "summer_all_depth", "all_depth", "nearshore", "all_fisheries")
_LABEL_DROP = {"halibut", "fishery", "by", "port", "closed", "for", "the", "year"}
_LABEL_KEEP = {"spring", "summer", "all", "depth", "nearshore", "40", "fathom"}

MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}

_NUMBER = re.compile(r"-?(?:\d{1,3}(?:,\d{3})+|\d+)")
_NULLS = {"": "missing", ".": "not_sampled", "-": "not_reported", "\u2013": "not_reported",
          "tbd": "not_yet_estimated", "na": "not_available"}
_WEEK = re.compile(r"\d{1,2}(?:\s*-\s*\d{1,2}|\+)?")
_TOTAL_ROW = re.compile(r"(?:total\b|landed\b|lbs landed\b)", re.I)
_NOT_OPEN = re.compile(r"\(?(?:fishery )?not open this week\)?", re.I)
_MGMT_ROW = re.compile(r"quota|remaining|balance|unused|transfer|%", re.I)
_SOUTH_LINE = re.compile(r"total (?:lbs\.?(?: taken)?|landings to date \(([^)]*)\)):\s*([\d,]+)(?: lbs\.?)?",
                         re.I)

# Known misprints on the pages captured 2026-12-20. Every entry names the printed text it must
# still find (or parsing raises, so a corrected page is noticed) and is covered by a test.
# kind "replace": read the printed cell as ``replacement`` (stored cells get quality_flag
#   ``erratum_corrected``; ``original_value`` keeps the printed text).
# kind "row_total": the row's printed total disagrees with its ports/states beyond rounding and
#   neither can be shown wrong from the page; the row check is skipped and the row's stored
#   values get quality_flag ``row_total_mismatch`` and ``printed_row_total=...`` in qualifier.
# kind "table_total": a total row disagrees with the rows; the check is skipped and every value
#   stored from that table gets ``table_total_mismatch`` (if not otherwise flagged) and
#   ``printed_table_total=...`` in qualifier.
# kind "duplicate_row": a week row printed twice with identical cells; the second copy is dropped.
# Row totals and table totals are never stored, so only flags change for the last three kinds.
@dataclass(frozen=True)
class Erratum:
    year: int
    subarea: str
    fishery: str
    row: str              # week label (or dates text) of a data row, or a total row's label
    column: str           # "total", "dates" or a port key; "" for table_total / duplicate_row
    printed: str
    kind: str
    replacement: str = ""
    why: str = ""


_CC, _CR, _SO = "central_coast_subarea", "columbia_river_subarea", "southern_oregon_subarea"
ERRATA = [
    Erratum(2007, _CR, "summer_all_depth", "31", "total", "3,121", "row_total",
            why="Oregon 1,544 + Washington 1,879 = 3,423; both match their printed column totals "
                "(3,852 / 2,678), the printed table total 6,213 matches the row totals instead"),
    Erratum(2007, _CR, "summer_all_depth", "37", "total", "989", "row_total",
            why="Oregon 482 + Washington 522 = 1,004 (see week 31)"),
    Erratum(2007, _CC, "nearshore", "21", "total", "202", "row_total",
            why="Depoe Bay 35 + Newport 137 = 172; other ports '.'"),
    Erratum(2007, _CC, "nearshore", "Total lbs", "", "8,678", "table_total",
            why="printed rows (incl. the 52 lb post-season row) sum to 8,654, or 8,624 with week 21 "
                "taken from its ports; no reading reaches 8,678"),
    Erratum(2011, _CR, "spring_all_depth", "23", "total", "774", "row_total",
            why="Oregon 369 + Washington 403 = 772; column totals 3,008 / 5,775 and table total "
                "8,783 agree with the ports"),
    Erratum(2012, _CR, "spring_all_depth", "29", "total", "0", "row_total",
            why="row total printed 0 beside Oregon 0 and Washington 233; the printed Washington "
                "column total 4,870 and grand total 6,499 include the 233"),
    Erratum(2014, _CC, "nearshore", "28", "total", "2.682", "replace", "2,682",
            why="decimal point printed for the thousands separator; the ports sum to 2,682"),
    Erratum(2014, _CC, "nearshore", "29", "total", "1.123", "replace", "1,123",
            why="decimal point printed for the thousands separator; the ports sum to 1,124"),
    Erratum(2014, _CC, "nearshore", "32", "total", "1,578", "row_total",
            why="ports sum to 1,338; the printed table total 16,125 agrees with 1,578, so a port "
                "cell is probably misprinted, but which one cannot be told"),
    Erratum(2014, _CC, "nearshore", "43", "dates", "Oct 20-67", "replace", "Oct 20-26",
            why="day typo: week 43 between 'Oct 13-19' and 'Oct 27-31' is Oct 20-26; the row "
                "prints no numbers"),
    Erratum(2016, _CC, "spring_all_depth", "22", "total", "31,533", "row_total",
            why="ports sum to 31,543"),
    Erratum(2017, _SO, "all_fisheries", "37", "dates", "Sept 4-100", "replace", "Sept 4-10",
            why="day typo: week 37 of 2017 between 'Aug 28-Sept 3' and 'Sept 11-17' is Sept 4-10"),
    Erratum(2018, _CC, "nearshore", "28", "total", "1,388", "row_total",
            why="ports sum to 1,460"),
    Erratum(2019, _CC, "summer_all_depth", "33", "total", "3,532", "row_total",
            why="Depoe Bay 552 + Newport 3,009 = 3,561; other ports blank"),
    Erratum(2019, _CC, "nearshore", "40", "total", "4,041", "row_total",
            why="Charleston 3,908 + Bandon 30 = 3,938; other ports blank"),
    Erratum(2020, _CC, "nearshore", "33", "total", "1,208", "row_total",
            why="ports sum to 1,202 (6 lb, just over the rounding allowance of 4.5)"),
    Erratum(2021, _CC, "nearshore", "21", "total", "1,222", "row_total",
            why="ports sum to 1,123"),
    Erratum(2023, _CC, "summer_all_depth", "36", "total", "10,504", "row_total",
            why="ports sum to 4,631"),
    Erratum(2023, _CC, "summer_all_depth", "37", "total", "3,475", "row_total",
            why="ports sum to 3,745 (digits transposed in one of the two)"),
    Erratum(2023, _CC, "summer_all_depth", "41", "total", "2,210", "row_total",
            why="ports sum to 2,349"),
    Erratum(2023, _CC, "summer_all_depth", "Landed lbs", "", "37,826", "table_total",
            why="printed row totals sum to 45,184 and the ports to 39,720"),
    Erratum(2023, _SO, "all_fisheries", "36", "", "369", "duplicate_row",
            why="week 36 'Aug 28 - Sept 3' 369 printed twice in a row; the printed total 8,604 "
                "counts it once"),
    Erratum(2024, _CC, "spring_all_depth", "26", "total", "25,466", "row_total",
            why="ports sum to 22,878"),
    Erratum(2026, _CC, "spring_all_depth", "23", "total", "15,467", "row_total",
            why="ports sum to 15,478"),
]
_ERRATA_KINDS = {"replace", "row_total", "table_total", "duplicate_row"}


def _norm_letters(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


def subarea_of(text: str) -> str | None:
    t = _clean(text).rstrip(":")
    for key, pattern in _SUBAREA_RE:
        if pattern.fullmatch(t):
            return key
    return None


def fishery_of(text: str) -> str | None:
    """Fishery code for a table label ("Spring:", "Nearshore (40-Fathom) Fishery by Port:"), else None."""
    t = _clean(text)
    if len(t) > 80:
        return None
    t = re.sub(r">.*$", "", t)                                       # "> Closed for the year."
    t = re.sub(r"\((?:may|aug|august)\b[^)]*\)", "", t, flags=re.I)   # month ranges
    tokens = [w for w in re.findall(r"[a-z0-9]+", t.lower()) if w not in _LABEL_DROP]
    s = set(tokens)
    if not s or not s <= _LABEL_KEEP:
        return None
    if "nearshore" in s or "fathom" in s:
        return None if s & {"spring", "summer", "all"} else "nearshore"
    if "spring" in s and "summer" in s:
        return None
    if "spring" in s:
        return "spring_all_depth"
    if "summer" in s:
        return "summer_all_depth"
    return "all_depth" if s == {"all", "depth"} else None


def _month(name: str, text: str) -> int:
    try:
        return MONTHS[name.lower()[:3]]
    except KeyError:
        raise ValueError(f"unrecognized month in ODFW halibut dates {text!r}") from None


def parse_dates(text: str, year: int) -> tuple[list[date], bool]:
    """Printed dates -> (sorted first/last dates of every printed part, start_only).

    "May 1, 2, & 4", "Aug 18-22,24", "Jun 30 - Jul 6", "Sept. 29 & 30", "May 7- Jun 24",
    "June 22 through Sep. 30 (daily)", "Open Mondays-Wednesdays, May 10 through June 23".
    "Open ... beginning May 5" (no end printed) returns ([May 5], True).
    """
    t = _clean(text).lower().replace("\u2013", "-").replace("\u2014", "-")
    t = _clean(re.sub(r"\([^)]*\)", " ", t))
    m = re.fullmatch(r"open .*\bbeginning ([a-z]{3,5})\.? (\d{1,2})", t)
    if m:
        try:
            return [date(year, _month(m.group(1), text), int(m.group(2)))], True
        except ValueError:
            raise ValueError(f"impossible date in ODFW halibut dates {text!r} ({year})") from None
    t = re.sub(r"^open \w+days?\s*-\s*\w+days?\b,?\s*(?:inside the 40-fathom line\s*)?(?:from|beginning)?",
               "", t)
    t = re.sub(r"\b(?:through|thru)\b", "-", t)
    t = re.sub(r"-+", "-", t)
    days: list[date] = []
    month = None
    for part in re.split(r",|&|\band\b", t):
        part = part.strip()
        if not part:
            continue
        pm = re.fullmatch(r"(?:([a-z]{3,5})\.?\s*)?(\d{1,2})(?:\s*-\s*(?:([a-z]{3,5})\.?\s*)?(\d{1,2}))?", part)
        if not pm:
            raise ValueError(f"unrecognized ODFW halibut dates {text!r}")
        if pm.group(1):
            month = _month(pm.group(1), text)
        if month is None:
            raise ValueError(f"ODFW halibut dates {text!r} start without a month")
        try:
            first = date(year, month, int(pm.group(2)))
            if pm.group(4):
                if pm.group(3):
                    month = _month(pm.group(3), text)
                last = date(year, month, int(pm.group(4)))
            else:
                last = first
        except ValueError:
            raise ValueError(f"impossible date in ODFW halibut dates {text!r} ({year})") from None
        if last < first or (days and first <= days[-1]):
            raise ValueError(f"ODFW halibut dates {text!r} run backwards")
        days += [first, last]
    if not days:
        raise ValueError(f"no dates in ODFW halibut dates {text!r}")
    return days, False


def cell_value(text: str) -> tuple[float | None, str | None]:
    """Printed cell -> (pounds or None, quality flag)."""
    t = _clean(text)
    star = t.endswith("*")
    core = t.rstrip("*").strip()
    if not star and core.lower() in _NULLS:
        return None, _NULLS[core.lower()]
    if _NUMBER.fullmatch(core):
        return float(core.replace(",", "")), ("footnote" if star else None)
    raise ValueError(f"unexpected ODFW halibut number cell {text!r}")


def _is_number(text: str) -> bool:
    return bool(_NUMBER.fullmatch(_clean(text).rstrip("*").strip()))


# --------------------------------------------------------------------------- table parsing

@dataclass
class _Slot:
    cell: Cell
    origin: bool          # True in the row where the cell starts
    origin_row: int


def _grid(rows: list[list[Cell]]) -> list[list[_Slot | None]]:
    """Expand colspan/rowspan so every row has one slot per grid column."""
    grid: list[list[_Slot | None]] = []
    carry: dict[int, tuple[Cell, int, int]] = {}      # column -> (cell, origin row, rows left)
    for r, row in enumerate(rows):
        out: list[_Slot | None] = []
        cells = list(row)
        col = 0
        while cells or any(c >= col for c in carry):
            if col in carry:
                cell, origin_row, left = carry[col]
                out.append(_Slot(cell, False, origin_row))
                if left > 1:
                    carry[col] = (cell, origin_row, left - 1)
                else:
                    del carry[col]
                col += 1
            elif cells:
                cell = cells.pop(0)
                for k in range(cell.colspan):
                    out.append(_Slot(cell, True, r))
                    if cell.rowspan > 1:
                        carry[col + k] = (cell, r, cell.rowspan - 1)
                col += cell.colspan
            else:
                out.append(None)
                col += 1
        grid.append(out)
    return grid


@dataclass
class _Column:
    role: str               # week | dates | blank | total | port
    start: int
    stop: int
    key: str | None = None  # station suffix for ports/states
    name: str | None = None
    header: str = ""


def _columns(header: list[Cell], subarea: str, where: str) -> list[_Column]:
    cols, pos = [], 0
    for cell in header:
        h = _norm_letters(cell.text)
        key = name = None
        if h in ("wk", "id", "week"):
            role = "week"
        elif h.startswith("dates"):
            role = "dates"
        elif h == "" and cols and cols[-1].role == "dates":
            role = "blank"
        elif h in ("total", "totallbs", "pounds"):
            role = "total"
        elif h in COLUMNS and COLUMNS[h][0] in SUBAREA_COLUMNS[subarea]:
            role, (key, name) = "port", COLUMNS[h]
        else:
            raise ValueError(f"{where}: unknown ODFW halibut column {cell.text!r}")
        cols.append(_Column(role, pos, pos + cell.colspan, key, name, cell.text))
        pos += cell.colspan
    roles = [c.role for c in cols]
    keys = [c.key for c in cols if c.role == "port"]
    if ("dates" not in roles or roles.count("total") != 1 or roles[-1] != "total"
            or roles.count("week") > 1 or len(keys) != len(set(keys))):
        raise ValueError(f"{where}: unexpected ODFW halibut header {[c.header for c in cols]}")
    return cols


def _column_at(cols: list[_Column], index: int) -> _Column | None:
    return next((c for c in cols if c.start <= index < c.stop), None)


@dataclass
class _Row:
    kind: str                         # data | total | post_season
    index: int                        # row number in the table (header = 0)
    label: str                        # week label, else dates text (data); label text (total)
    week: str | None = None
    dates: str | None = None
    values: dict = field(default_factory=dict)   # 'total' or port key -> _Slot
    printed_total_mismatch: str | None = None    # set by a "row_total" erratum


def _classify(grid_row: list[_Slot | None], cols: list[_Column], r: int, where: str) -> _Row | None:
    texts: list[str] = []
    seen: set[int] = set()
    by_role: dict[str, _Slot] = {}
    values: dict[str, _Slot] = {}
    for i, slot in enumerate(grid_row):
        if slot is None:
            continue
        if slot.origin and id(slot.cell) not in seen:
            seen.add(id(slot.cell))
            texts.append(slot.cell.text)
        col = _column_at(cols, i)
        if col is None:
            if slot.origin and slot.cell.text and grid_row[i - 1] is not None \
                    and grid_row[i - 1].cell is slot.cell:
                continue                      # a label running past the last header column
            if slot.cell.text:
                raise ValueError(f"{where}: cell {slot.cell.text!r} outside the header columns")
            continue
        by_role.setdefault(col.role, slot)
        if col.role in ("port", "total"):
            key = col.key if col.role == "port" else "total"
            if key in values:
                continue                      # same cell continuing across a colspan
            if _is_number(slot.cell.text) and slot.cell.colspan > col.stop - i:
                raise ValueError(f"{where}: number {slot.cell.text!r} spans several columns")
            values[key] = slot
    if not any(texts):
        return None
    week = by_role["week"].cell.text if "week" in by_role and by_role["week"].origin else ""
    dates = by_role["dates"].cell.text if "dates" in by_role else ""
    if _WEEK.fullmatch(week):
        if _NOT_OPEN.fullmatch(dates) and not any(_is_number(s.cell.text) for s in values.values()):
            return None                       # "(Fishery not open this week)": no dates, no numbers
        return _Row("data", r, week, week, dates, values)
    labels = [t for t in texts if t and not _is_number(t) and t.lower() not in _NULLS]
    numeric = {k: s for k, s in values.items() if s.origin and _is_number(s.cell.text)}
    total_label = next((t for t in labels if _TOTAL_ROW.match(t)), None)
    if total_label:
        return _Row("total", r, total_label, values=numeric)
    if any(_MGMT_ROW.search(t) for t in labels):
        return None
    if labels and _norm_letters(labels[0]) == "postseason":
        return _Row("post_season", r, labels[0], values=numeric)
    if "week" not in by_role and re.match(r"(?:open\b|[a-z]{3,5}\.?\s*\d)", dates, re.I):
        return _Row("data", r, dates, None, dates, values)
    if not numeric:
        return None                           # prose note inside the table
    raise ValueError(f"{where}: unrecognized ODFW halibut row {texts}")


def _tolerance(n: int) -> float:
    return 0.5 * n + 0.5


@dataclass
class Table:
    year: int
    subarea: str
    fishery: str
    label: str
    cols: list
    rows: list
    footnotes: list = field(default_factory=list)
    section: int = 0
    total_mismatch: list = field(default_factory=list)   # (label, printed) from "table_total" errata

    @property
    def where(self) -> str:
        return f"{self.year} {self.subarea} {self.fishery}"


def _apply_errata(table: Table, used: set) -> None:
    for i, e in enumerate(ERRATA):
        if (e.year, e.subarea, e.fishery) != (table.year, table.subarea, table.fishery):
            continue
        tag = f"ERRATA[{i}] ({table.where} {e.row!r})"
        if e.kind not in _ERRATA_KINDS:
            raise ValueError(f"{tag}: unknown kind {e.kind!r}")
        if e.kind == "table_total":
            hits = [r for r in table.rows if r.kind == "total" and r.label == e.row
                    and r.values.get("total") is not None and r.values["total"].cell.text == e.printed]
            if len(hits) != 1:
                raise ValueError(f"{tag}: total row printing {e.printed!r} not found once; recheck")
            table.total_mismatch.append((e.row, e.printed))
            used.add(i)
            continue
        hits = [r for r in table.rows if r.kind == "data" and r.label == e.row]
        if e.kind == "duplicate_row":
            texts = [{k: s.cell.text for k, s in r.values.items()} for r in hits]
            if len(hits) != 2 or texts[0] != texts[1] or hits[1].index != hits[0].index + 1 \
                    or texts[0].get("total") != e.printed:
                raise ValueError(f"{tag}: no identical repeated row printing {e.printed!r}; recheck")
            table.rows.remove(hits[1])
            used.add(i)
            continue
        if len(hits) != 1:
            raise ValueError(f"{tag}: row not found once; recheck")
        row = hits[0]
        if e.column == "dates":
            if e.kind != "replace" or row.dates != e.printed:
                raise ValueError(f"{tag}: dates read {row.dates!r}, not {e.printed!r}; recheck")
            row.dates = e.replacement
        else:
            slot = row.values.get(e.column)
            if slot is None or not slot.origin or slot.cell.text != e.printed:
                got = None if slot is None else slot.cell.text
                raise ValueError(f"{tag}: {e.column} reads {got!r}, not {e.printed!r}; recheck")
            if e.kind == "replace":
                row.values[e.column] = _Slot(Cell(e.replacement, slot.cell.colspan, slot.cell.rowspan,
                                                  e.printed), slot.origin, slot.origin_row)
            elif e.kind == "row_total" and e.column == "total":
                row.printed_total_mismatch = e.printed
            else:
                raise ValueError(f"{tag}: kind {e.kind!r} does not apply to column {e.column!r}")
        used.add(i)


def _num(slot: _Slot | None) -> float | None:
    if slot is None or not slot.origin:
        return None
    return cell_value(slot.cell.text)[0]


def _validate(table: Table, errors: list | None = None) -> None:
    """Check row and table totals; raise on the first mismatch, or append to ``errors``."""
    def fail(message: str):
        if errors is None:
            raise ValueError(message)
        errors.append(message)

    where = table.where
    ports = [c.key for c in table.cols if c.role == "port"]
    data = [r for r in table.rows if r.kind in ("data", "post_season")]
    groups: list[list[_Row]] = []             # rows linked by a cell spanning rows
    for row in data:
        if groups and any(not s.origin and s.origin_row in {g.index for g in groups[-1]}
                          for s in row.values.values()):
            groups[-1].append(row)
        else:
            groups.append([row])
    for group in groups:
        totals = [t for r in group if (t := _num(r.values.get("total"))) is not None]
        parts = [v for r in group for k in ports if (v := _num(r.values.get(k))) is not None]
        if any(r.printed_total_mismatch is not None for r in group):
            continue
        if totals and parts and abs(sum(parts) - sum(totals)) > _tolerance(len(parts)):
            fail(f"{where}: row {group[0].label!r}: ports sum to {sum(parts):g}, "
                 f"printed total {sum(totals):g}")
    segment: list[_Row] = []
    for row in table.rows:
        if row.kind in ("data", "post_season"):
            segment.append(row)
            continue
        rows = segment or data                # a total right after another total covers all rows
        accepted = {printed for label, printed in table.total_mismatch if label == row.label}
        for key, slot in row.values.items():
            if key == "total" and slot.cell.text in accepted:
                continue
            printed = cell_value(slot.cell.text)[0]
            if key == "total":
                only = [t for r in rows if (t := _num(r.values.get("total"))) is not None]
                filled = []
                for r in rows:          # a row total marked misprinted is replaced by its ports
                    t = None if r.printed_total_mismatch is not None else _num(r.values.get("total"))
                    filled += [t] if t is not None else [v for k in ports
                                                         if (v := _num(r.values.get(k))) is not None]
                if not any(abs(sum(xs) - printed) <= _tolerance(len(xs)) for xs in (only, filled)):
                    fail(f"{where}: printed {row.label!r} {printed:g} != sum of row "
                         f"totals {sum(only):g} (or {sum(filled):g} with ports)")
            else:
                xs = [v for r in rows if (v := _num(r.values.get(key))) is not None]
                if abs(sum(xs) - printed) > _tolerance(len(xs)):
                    fail(f"{where}: printed {row.label!r} {key} {printed:g} != "
                         f"column sum {sum(xs):g}")
        segment = []


def _sections(events: list[tuple], year: int):
    """Yield Table objects and ("south_line", subarea, text) items in page order."""
    subarea: str | None = None
    labels: list[tuple[str, str]] = []
    last: Table | None = None
    section = 0
    for event in events:
        if event[0] == "text":
            text = event[1]
            sub = subarea_of(text)
            if sub:
                subarea, labels, last, section = sub, [], None, section + 1
            elif subarea and (fishery := fishery_of(text)):
                labels.append((fishery, text))
            elif text.startswith("*") and last is not None:
                last.footnotes.append(text)
            elif subarea == "southern_oregon_subarea" and _SOUTH_LINE.fullmatch(text):
                yield ("south_line", subarea, text)
            continue
        rows = event[1]
        if subarea is None:
            raise ValueError(f"{year}: ODFW halibut table before any subarea heading")
        if labels:
            fishery, label = labels.pop(0)
        else:            # allowed only as the subarea's single table (checked by the caller)
            fishery, label = "all_fisheries", ""
        where = f"{year} {subarea} {fishery}"
        cols = _columns(rows[0], subarea, where)
        grid = _grid(rows)
        parsed = [row for r in range(1, len(grid)) if (row := _classify(grid[r], cols, r, where))]
        last = Table(year, subarea, fishery, label, cols, parsed, section=section)
        yield last


@dataclass
class SeasonPage:
    year: int
    tables: list
    south_lines: list
    errata_used: list


def parse_season_page(html: str, year: int) -> SeasonPage:
    """Read and validate one 2005+ season page; raise ``ValueError`` on anything unexpected."""
    events = read_page(html)
    text = " ".join(e[1] for e in events if e[0] == "text")
    named = re.search(rf"\b{year}\b[^.]{{0,60}}(?:halibut|estimates)|"
                      rf"(?:halibut|estimates)[^.]{{0,40}}\b{year}\b", text, re.I)
    if not named:
        raise ValueError(f"ODFW halibut page does not name season {year}; wrong page or layout changed")
    tables, south = [], []
    for item in _sections(events, year):
        (tables if isinstance(item, Table) else south).append(item)
    if not tables:
        raise ValueError(f"ODFW halibut {year}: no week-by-port tables found; layout changed")
    for t in tables:
        if not t.label and sum(u.section == t.section for u in tables) > 1:
            raise ValueError(f"ODFW halibut {year} {t.subarea}: a table with no fishery label "
                             f"beside other tables (header {[c.header for c in t.cols]})")
    seen = [(t.subarea, t.fishery) for t in tables]
    dup = sorted({k for k in seen if seen.count(k) > 1})
    if dup:
        raise ValueError(f"ODFW halibut {year}: two tables for {dup}")
    used: set = set()
    for table in tables:
        _apply_errata(table, used)
        _validate(table)
    page = SeasonPage(year, tables, south, sorted(used))
    season_records(page)          # dates, week fit, period order and unique keys checked here too
    return page


# --------------------------------------------------------------------------- records

def _mon_sun(days: list[date]) -> bool:
    monday = days[0] - timedelta(days=days[0].weekday())
    return days[-1] <= monday + timedelta(days=6)


def _table_records(table: Table, year: int) -> list[dict]:
    where = table.where
    ports = [(c.key, c.name) for c in table.cols if c.role == "port"] or [(None, None)]
    data = [r for r in table.rows if r.kind == "data"]
    periods = {r.index: parse_dates(r.dates or "", year) for r in data}
    last_end = None
    for r in data:
        days, start_only = periods[r.index]
        if last_end is not None and days[0] <= last_end:
            raise ValueError(f"{where}: row {r.label!r} ({r.dates!r}) does not follow the row before it")
        last_end = days[-1]
    footnote = " ".join(table.footnotes) or None
    out = []
    for row in data:
        days, start_only = periods[row.index]
        if row.week and row.week.isdigit() and not start_only and not _mon_sun(days):
            raise ValueError(f"{where}: week {row.week} dates {row.dates!r} do not fit one "
                             f"Monday-Sunday week in {year}")
        for key, name in ports:
            slot = row.values.get(key or "total")
            if slot is None:
                if key is None:
                    raise ValueError(f"{where}: row {row.label!r} has no value cell")
                slot = _Slot(Cell(""), True, row.index)          # cell missing from a short row
            if not slot.origin:
                continue                                         # stored with the row it starts in
            covered = [r for r in data if slot.origin_row <= r.index < slot.origin_row + slot.cell.rowspan]
            if len(covered) != slot.cell.rowspan:
                raise ValueError(f"{where}: a cell spans rows that are not week rows ({row.label!r})")
            first, last = periods[covered[0].index][0][0], periods[covered[-1].index][0][-1]
            printed = " | ".join(r.dates or "" for r in covered)
            if start_only:
                basis, agg, stamp = SEASON, "season_total", date(year, 1, 1)
                qualifier = f"start={first.isoformat()}; dates={printed}"
            elif len(covered) == 1 and row.week and row.week.isdigit():
                basis, agg, stamp = STAT_WEEK, "stat_week_total", first
                qualifier = f"stat_week={row.week}; period={first.isoformat()}/{last.isoformat()}; dates={printed}"
            else:
                basis, agg, stamp = PERIOD, "period_total", first
                weeks = "+".join(r.week for r in covered if r.week) or "none"
                qualifier = f"weeks={weeks}; period={first.isoformat()}/{last.isoformat()}; dates={printed}"
                if len(covered) > 1:
                    qualifier += "; one printed value spans these week rows (two-week estimate)"
            if table.label:
                qualifier += f"; table={table.label}"
            value, flag = cell_value(slot.cell.text)
            if slot.cell.erratum is not None:
                flag = "erratum_corrected"
            if flag == "footnote" and footnote:
                qualifier += f"; footnote={footnote}"
            mismatch = [r.printed_total_mismatch for r in covered if r.printed_total_mismatch is not None]
            if mismatch:
                flag = flag or "row_total_mismatch"
                qualifier += f"; printed_row_total={mismatch[0]} (does not equal the row's ports)"
            for label, printed in table.total_mismatch:
                flag = flag or "table_total_mismatch"
                qualifier += f"; printed_table_total={label} {printed} (does not equal the sum of the rows)"
            out.append({
                "year": year, "subarea": table.subarea, "fishery": table.fishery,
                "station": table.subarea + (f"_{key}" if key else ""), "column": name,
                "basis": basis, "aggregation": agg, "stamp": stamp,
                "first": first if not start_only else date(year, 1, 1),
                "last": last if not start_only else date(year, 12, 31),
                "value_lb": value,
                "original": slot.cell.erratum if slot.cell.erratum is not None else slot.cell.text,
                "flag": flag,
                "qualifier": qualifier,
            })
    return out


def season_records(page: SeasonPage) -> list[dict]:
    """One dict per stored value (pounds, before unit conversion), in page order."""
    year = page.year
    out = [rec for table in page.tables for rec in _table_records(table, year)]
    for _, subarea, text in page.south_lines:
        m = _SOUTH_LINE.fullmatch(text)
        qualifier = f"line={text}"
        if m.group(1):
            qualifier = f"through={parse_dates(m.group(1), year)[0][-1].isoformat()}; {qualifier}"
        out.append({
            "year": year, "subarea": subarea, "fishery": "all_fisheries", "station": subarea,
            "column": None, "basis": SEASON, "aggregation": "season_total",
            "stamp": date(year, 1, 1), "first": date(year, 1, 1), "last": date(year, 12, 31),
            "value_lb": float(m.group(2).replace(",", "")), "original": m.group(2), "flag": None,
            "qualifier": qualifier,
        })
    keys = [(r["fishery"], r["station"], r["aggregation"], r["stamp"]) for r in out]
    dup = sorted({k for k in keys if keys.count(k) > 1})
    if dup:
        raise ValueError(f"ODFW halibut {year}: two values for {dup[:3]}")
    return out


def page_text(content: bytes) -> str:
    """Decode a page: UTF-8 when declared (2014+), else cp1252 (2002-2013 declare iso-8859-1)."""
    if b"charset=utf-8" in content[:4000].lower():
        return content.decode("utf-8")
    return content.decode("cp1252")


# --------------------------------------------------------------------------- pipeline

class OdfwHalibut:
    source_id = SOURCE_ID
    title = "ODFW ORBS sport Pacific halibut landings by week and port (Oregon)"
    max_chunk_days = 36600      # one page per season; plan once so the index is fetched once
    update_overlap_days = 90    # pages are revised in and after the season (2016's in Feb 2017)

    def plan(self, start: date, end: date, fetch) -> list:
        """Fetch the index and request each linked season page whose year overlaps the window."""
        index = fetch.get(Request(INDEX_URL, None, dataset="index_page"))
        years = parse_index(page_text(index.content), index.final_url or INDEX_URL)
        ctx = {"start": start.isoformat(), "end": end.isoformat()}
        return [Request(url, None, dataset="season_page", context={**ctx, "year": y})
                for y, url in years.items() if start.year <= y <= end.year]

    def parse(self, payload):
        ctx = payload.request.context
        year = int(ctx["year"])
        start, end = date.fromisoformat(ctx["start"]), date.fromisoformat(ctx["end"])
        html = page_text(payload.content)
        if year in SUMMARY_LAYOUT_YEARS:
            if any(e[0] == "table" for e in read_page(html)):
                raise ValueError(f"ODFW halibut {year}: page now has week tables; layout changed, "
                                 f"take {year} out of SUMMARY_LAYOUT_YEARS and recheck")
            return ParseResult(note=f"{year} page uses the 2002-2004 charter/private summary "
                                    f"layout; archived, not parsed")
        page = parse_season_page(html, year)
        rows, stations = [], {}
        for rec in season_records(page):
            if rec["last"] < start or rec["first"] > end:
                continue
            value, unit = to_canonical(VARIABLE, rec["value_lb"], "lb")
            rows.append(Observation(
                source_id=SOURCE_ID, dataset=rec["fishery"], station_id=rec["station"],
                timestamp_utc=f"{rec['stamp'].isoformat()}T00:00:00Z", time_basis=rec["basis"],
                variable=VARIABLE, aggregation=rec["aggregation"], value=value, unit=unit,
                original_value=rec["original"], original_unit="lb", quality_flag=rec["flag"],
                qualifier=rec["qualifier"], raw_sha256=payload.sha256))
            if rec["station"] not in stations:
                stations[rec["station"]] = Station(
                    SOURCE_ID, rec["station"], station_name(rec["subarea"], rec["column"]), None, None,
                    horizontal_datum=None,
                    extra={"subarea": rec["subarea"], "column": rec["column"],
                           "columbia_river_subarea": rec["subarea"] == "columbia_river_subarea"})
        if not rows:
            return ParseResult(note=f"{year} season page has no rows in {start}..{end}")
        note = f"{year}: applied ERRATA {page.errata_used}" if page.errata_used else None
        return ParseResult(rows, list(stations.values()), note=note)


def station_name(subarea: str, column: str | None) -> str:
    base = SUBAREAS[subarea]
    if column is None:
        return f"{base}, whole subarea"
    if column in ("Oregon", "Washington"):
        return f"{base}, {column} landings"
    return f"{base}, port of {column}"
