"""ODFW Lower Columbia River recreational fisheries season and catch summaries, 2008-2022.

Index page: https://dfw.state.or.us/fish/OSCRP/CRM/sport_fishery_updates/columbia.asp
One single-page PDF per year, discovered from that page by link text
("YYYY Lower Columbia River Recreational Fisheries Season and Catch Summary");
no URL is constructed. The links point to two folders (``LCR recreational/``
for 2008-2020, ``sport_fishery_updates/docs/`` for 2021-2022) and the 2021 file
name differs from its link text, so selection goes by link text and the year in
the file name must agree with it. Verified 2026-12-20: all 15 years link to a
PDF with a real text layer (no OCR) in the capture made that day.

What a PDF holds (one table, rows in this order):

* mainstem period rows (``Feb``, ``March 1/``, ``April 1-14 & 19``, ``July 1-31`` ...)
  grouped into spring (``ChS Totals``), summer (``ChR Totals``) and fall
  (``ChF Totals`` / ``Fall M.S. Total``) groups, each closed by its printed total;
* season rows for Buoy 10: ``Oregon/OR Buoy 10`` and ``Washington/WN Buoy 10``
  (2008-2009, 2013-2022) plus a ``Buoy 10 Total``; 2010-2012 print only one
  both-states ``Buoy 10`` row;
* cross totals (spring+summer, LCR total, fall + Buoy 10, grand total).

Columns are angler trips ("Salmonid Anglers") and kept/released catch by
species (adult/jack Chinook, steelhead, sockeye, adult/jack coho); from 2014 a
"Days for Chinook" column (days open for Chinook retention); 2017 splits
released steelhead by clip status; 2021-2022 add derived CPUE columns. The
column set changes nine times; each header block is matched exactly against a
known layout (``LAYOUTS``) and anything else raises.

The PDFs never use the word "estimate", but every figure is a fishery-wide
season/period total (e.g. Oregon Buoy 10 2022: 60,041 angler trips; the 2023
ODFW Buoy 10 catch summary prints 56,648 "Est. Angler Trips"), not a sample
count, so variables use the ``est_`` prefix of ``odfw_buoy10`` where the
meaning is the same (``est_angler_trips``, ``est_steelhead_*``, ``est_coho_*``
when the header does not say adult) and new names where it is narrower
(``est_adult_chinook_*``, ``est_jack_*``, ``est_sockeye_*``). Never pool these
season totals with daily ``odfw_buoy10`` rows without summing those first.

Stored (at the resolution printed, never disaggregated):

* Buoy 10 season rows: station ``buoy10_oregon`` / ``buoy10_washington`` when the
  state split is printed, else ``buoy10_both_states`` (2010-2012). The Buoy 10
  Total is not stored when the state rows exist (it is their sum and is checked).
  ``time_basis`` local_season: timestamp is ``YYYY-01-01`` as a season-year label;
  the season dates, where printed on the Buoy 10 total row, go in ``qualifier``.
* mainstem period rows (station ``lcr_mainstem``, both states, not split by state
  in the PDF): ``time_basis`` local_period, timestamp = first printed day of the
  period (1st of the month when only a month is printed), ``qualifier``
  ``<year> <layout>; period=first/last; row=<row label as printed>``. The period
  runs from the first to the last printed day and may include closed days.

Validation (raise ``ValueError`` on failure; nothing is guessed):

* title year = link year; exact header block; every Buoy 10 row has the layout's
  cell count; Oregon + Washington = Buoy 10 Total in every stored column; every
  other total row that has the layout's cell count must equal a sum of the
  printed group totals and the Buoy 10 total (spring, summer, fall, spring+summer,
  LCR, fall+Buoy 10, LCR+Buoy 10); a total row with the wrong cell count (2017's
  grand total has an extra cell) is reported in the note and not used;
* each mainstem group's rows must sum exactly to its printed total (days open
  too, where printed). A group is **skipped, not guessed** (rows not stored,
  reason in the run note) when one of its rows has the wrong number of cells and
  the blank cell cannot be placed (below), or its period labels do not advance.
* a row that is short because a cell is blank (2013 summer: both rows leave
  "Coho Jx. Kept" empty) is placed by position, not by guessing: every printed
  cell must lie inside the x-range of exactly one column, the ranges being those
  of the same column in the rows that have all their cells (``pdf_words``); the
  columns left over are blank (NULL, ``blank``, counted as 0 in the group sum,
  where the printed total has 0). The run note names each row placed this way.
  Without positions (text only), or if any cell straddles two columns, the group
  stays skipped.
* 2009 fall stays skipped. Its three rows are printed "Aug", "Sep", "Aug" (text
  layer and rendered page agree; verified 2026-12-21 on the capture of
  2026-12-20). The numbers are readable and add to the printed ``ChF Totals``,
  but the period of the third row, and so which "Aug" row is August, is printed
  nowhere in the file. Reading it as October would be an inference from row
  order and from other years, so nothing is stored.

"Closed" cells are NULL with ``quality_flag`` ``closed``; "-" cells are NULL with
``not_reported``; a missing "Days for Chinook" cell is NULL with ``blank``. Printed
totals carry 0 where rows say Closed or -, so those count as 0 in the checks
only. A row labelled "(Prelim)" (Washington Buoy 10 2014) is flagged
``preliminary``. CPUE columns are derived and not stored; the 2012 "Coho Jacks"
column does not say kept or released and is not stored. No coordinates.
"""
from __future__ import annotations

import calendar
from datetime import date
from html.parser import HTMLParser
import re
from urllib.parse import unquote, urljoin

from ..pdf_words import Word, page_words, rows as word_rows
from ..core import LOCAL_PERIOD, LOCAL_SEASON, Observation, ParseResult, RawPayload, Request, Station
from ..units import to_canonical
from .odfw_buoy10 import PAGE_URL, extract_text

SOURCE_ID = "odfw_lcr_summary"
DATASET = "lcr_season_summary"
ST_MAIN, ST_OR, ST_WA, ST_BOTH = "lcr_mainstem", "buoy10_oregon", "buoy10_washington", "buoy10_both_states"

_LINK_TEXT = re.compile(
    r"(\d{4}) Lower Columbia River Recreational Fisheries Season and Catch Summary", re.I)
_FILE_YEAR = re.compile(r"(?:^|/)(\d{4})\s*(?:LCR|Lower Columbia River) Recreational Fisheries[^/]*\.pdf$", re.I)

# column codes -> canonical variable (None = printed but not stored)
_VAR = {
    "A": "est_angler_trips",
    "ACK": "est_adult_chinook_retained", "ACR": "est_adult_chinook_released",
    "JCK": "est_jack_chinook_retained", "JCR": "est_jack_chinook_released",
    "SK": "est_steelhead_retained", "SR": "est_steelhead_released",
    "SUR": "est_steelhead_unclipped_released", "SCR": "est_steelhead_clipped_released",
    "SXR": "est_steelhead_unknown_origin_released",
    "OK": "est_sockeye_retained", "OR": "est_sockeye_released",
    "ACoK": "est_adult_coho_retained", "ACoR": "est_adult_coho_released",
    "JCoK": "est_jack_coho_retained", "JCoR": "est_jack_coho_released",
    "CoK": "est_coho_retained", "CoR": "est_coho_released",
    "CPUE": None, "CoJ": None,
}
DAYS_VAR = "days_open_chinook"

_TP = "TimePeriodAreaSpeciesAllowed"
_C16 = ["A", "ACK", "ACR", "JCK", "JCR", "SK", "SR", "OK", "OR", "ACoK", "ACoR", "JCoK", "JCoR"]
# layout id -> (has days column, columns after days, accepted header blocks squashed)
LAYOUTS = {
    "lcr2008": (False, ["A", "ACK", "ACR", "JCK", "SK", "SR", "OK", "OR", "ACoK", "ACoR"], [
        "AdultAdult|AdultAdultJackSockeyeSockeyeCohoCoho|" + _TP +
        "SalmonidAnglersChin.KeptChin.Rel'dChin.KeptSthdKeptSthdRel'dKeptRel'dKeptRel.",
        "Ad.Ad.|AdultAdultJackSockeyeSockeyeCohoCoho|" + _TP +
        "SalmonidAnglersChin.KeptChin.Rel'dChin.KeptSthdKeptSthdRel'dKeptRel'dKeptReleased"]),
    "lcr2010": (False, ["A", "ACK", "ACR", "JCK", "SK", "SR", "OK", "OR", "ACoK", "ACoR", "JCoK"], [
        "AdultAdultJackSockeyeSockeyeAdultAdultCohoJx.|" + _TP +
        "SalmonidAnglersChin.KeptChin.Rel'dChin.KeptSthdKeptSthdRel'dKeptRel'dCohoKeptCohoRel.Kept",
        "AdultAdultJackSockeyeSockeyeAdultAdultCohoJx.|" + _TP +
        "SalmonidAnglersChin.KeptChin.Rel'dChin.KeptSthdKeptSthdRel'dKept3/Rel'dCohoKeptCohoRel.Kept"]),
    "lcr2011": (False, ["A", "ACK", "ACR", "JCK", "SK", "SR", "OK", "OR", "CoK", "CoR"], [
        "AdultAdultJackSockeyeSockeyeCohoCoho|" + _TP +
        "SalmonidAnglersChin.KeptChin.Rel'dChin.KeptSthdKeptSthdRel'dKept3/Rel'dKeptRel."]),
    "lcr2012": (False, ["A", "ACK", "ACR", "JCK", "SK", "SR", "OK", "OR", "ACoK", "ACoR", "CoJ"], [
        "AdultAdult|AdultAdultJackSockeyeSockeyeCohoCohoCoho|" + _TP +
        "SalmonidAnglersChin.KeptChin.Rel'dChin.KeptSthdKeptSthdRel'dKept3/Rel'dKeptRel.Jacks"]),
    "lcr2014": (True, ["A", "ACK", "ACR", "JCK", "SK", "SR", "OK", "OR", "ACoK", "ACoR", "JCoK"], [
        "AdultAdultJackSockeyeSockeyeAdultAdultCohoJx.|" + _TP + "#DaysforChinook"
        "SalmonidAnglersChin.KeptChin.Rel'dChin.KeptSthdKeptSthdRel'dKept3/Rel'dCohoKeptCohoRel.Kept",
        "#DaysopenSalmonidAdultAdultJackSockeyeSockeyeAdultAdultJack|" + _TP + "forChinook"
        "AnglersChin.KeptChin.Rel'dChin.KeptSthdKeptSthdRel'dKept3/Rel'dCohoKeptCohoRel.CohoKept"]),
    "lcr2016": (True, _C16, [
        "AdultAdultJackJackSockeyeSockeyeAdultAdultJackJack|" + _TP + "DaysforChinook"
        "SalmonidAnglersChin.KeptChin.Rel.Chin.KeptChin.Rel.SthdKept4/SthdRel.KeptRel."
        "CohoKeptCohoRel.CohoKeptCohoRel.",
        "AdultAdultJackJackSockeyeSockeyeAdultAdultJackJack|" + _TP + "DaysforChinook"
        "SalmonidAnglersChin.KeptChin.Rel'dChin.KeptChin.Rel.SthdKeptSthdRel'dKeptRel'd"
        "CohoKeptCohoRel'dCohoKeptCohoRel.",
        "AdultAdultJackJackSthdSthdSockeyeSockeyeAdultAdultJackJack|" + _TP + "DaysforChinook"
        "SalmonidAnglersChin.KeptChin.Rel'dChin.KeptChin.Rel.Kept3/Rel'd.Kept4/Rel'd"
        "CohoKeptCohoRel'dCohoKeptCohoRel."]),
    "lcr2017": (False, ["A", "ACK", "ACR", "JCK", "JCR", "SK", "SR", "SUR", "SCR", "SXR",
                        "ACoK", "ACoR", "JCoK", "JCoR", "OK", "OR"], [
        "UnclippedClippedUnKOrigin|AdultAdultJackJackTotalTotalSthdSthdSthdAdultAdultJackJack"
        "SockeyeSockeye|" + _TP + "SalmonidAnglersChin.KeptChin.Rel'dChin.KeptChin.Rel.SthdKept"
        "SthdRel'dRel'dRel'dRel'dCohoKeptCohoRel.CohoKeptCohoRel.KeptRel'd"]),
    "lcr2021": (True, _C16 + ["CPUE"], [
        "AdultAdultJackJackSthdSthdSockeyeSockeyeAdultAdultJackJackAdultChin.|" + _TP +
        "DaysforChinookSalmonidAnglersChin.KeptChin.Rel'dChin.KeptChin.Rel.Kept3/Rel'd.Kept4/"
        "Rel'dCohoKeptCohoRel'dCohoKeptCohoRel.CPUE"]),
    "lcr2022": (True, _C16 + ["CPUE", "CPUE"], [
        "AdultAdultJackJackSthdSthdSockeyeSockeyeAdultAdultJackJackAdultChin.Sockeye|" + _TP +
        "DaysforChinookSalmonidAnglersChin.KeptChin.Rel'dChin.KeptChin.Rel.Kept3/Rel'd.Kept4/"
        "Rel'dCohoKeptCohoRel'dCohoKeptCohoRel.CPUECPUE"]),
}
VARIABLES = sorted({_VAR[c] for _, cols, _ in LAYOUTS.values() for c in cols if _VAR[c]} | {DAYS_VAR})

# Printed cross totals that disagree with the sum of the printed group totals they
# add up, found by reading the PDFs: (year, row label, column) -> (printed, sum of
# printed parts). Only unstored cross-check rows may appear here; stored rows are
# never adjusted.
# 2021/2022: the fall + Buoy 10 total prints "Closed" for steelhead kept and the grand
# total then leaves out the mainstem fall steelhead kept (11 in 2021, 3 in 2022), which
# the printed "LCR Spring Summer and Fall" row includes.
KNOWN_TOTAL_ERRATA: dict[tuple[int, str, str], tuple[int, int]] = {
    (2021, "LCR and B10 Grand Totals", "SK"): (1342, 1353),
    (2022, "LCR and B10 Grand Totals", "SK"): (4147, 4150),
}

_TITLE = re.compile(r"(?:(\d{4})\s+Lower Columbia River .*Summary.*|"
                    r"Lower Columbia River Recreational Fisheries Summary, (\d{4})\.)")
_CELL = re.compile(r"\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?|Closed|-")
_FOOTNOTE = re.compile(r"\d/\s")
_B10_STATE = re.compile(r"(Oregon|OR|Washington|WN|WA) Buoy 10\b")
_B10_TOTAL = re.compile(r"(?:Buoy|Bouy) 10\b(?!.*\b(?:and|MS|Mainstem|LCR)\b)")
_GROUP = re.compile(r"(ChS|ChR|ChF) Totals?\b|Fall M\.S\. Total\b")
_GROUP_ORDER = ["spring", "summer", "fall"]
_MONTHS = {"jan": 1, "feb": 2, "mar": 3, "march": 3, "apr": 4, "april": 4, "may": 5, "jun": 6,
           "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9,
           "september": 9, "oct": 10, "october": 10, "nov": 11, "dec": 12}
_DAYSPEC = re.compile(r"\d{1,2}(?:-\d{1,2})?(?:,\d{1,2}(?:-\d{1,2})?)*,?|&")


class _Anchors(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href, self._text = dict(attrs).get("href"), []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append((self._href.strip(), " ".join("".join(self._text).split())))
            self._href = None


def discover_pdfs(html: str, base_url: str = PAGE_URL) -> dict[int, str]:
    """{year: absolute PDF URL} for every link whose text names a lower-Columbia season summary.

    Past years stay linked, so a page with none has changed and raises.
    """
    parser = _Anchors()
    parser.feed(html)
    found: dict[int, str] = {}
    for href, text in parser.links:
        m = _LINK_TEXT.fullmatch(text)
        if not m:
            continue
        year = int(m.group(1))
        f = _FILE_YEAR.search(unquote(href))
        if not f or int(f.group(1)) != year:
            raise ValueError(f"LCR summary link for {year} points to an unexpected file: {href!r}")
        url = urljoin(base_url, href.replace(" ", "%20"))
        if found.get(year, url) != url:
            raise ValueError(f"two different LCR summary links for {year}: {found[year]}, {url}")
        found[year] = url
    if not found:
        raise ValueError(f"{SOURCE_ID}: index page {base_url} has no 'YYYY Lower Columbia River Recreational "
                         "Fisheries ... Summary' link; the page changed")
    return found


def _num(cell: str) -> float:
    return float(cell.replace(",", ""))


def _sumval(cell: str | None) -> float:
    """Value used in total checks: printed totals carry 0 where rows say Closed or -."""
    return _num(cell) if cell and _CELL.fullmatch(cell) and cell not in ("Closed", "-") else 0.0


def _split(line: str) -> tuple[str, list[str]]:
    """Row label and trailing cells. The '10' of 'Buoy 10' is never taken as a cell."""
    toks = line.split()
    i = len(toks)
    while i > 0 and _CELL.fullmatch(toks[i - 1]) and not (i >= 2 and toks[i - 2] in ("Buoy", "Bouy")):
        i -= 1
    return " ".join(toks[:i]), toks[i:]


def _fit(label: str, cells: list[str], has_days: bool, ncols: int) -> tuple[str, str | None, list[str]] | None:
    """(label, days cell, data cells) if the row fits the layout, else None.

    Extra leading "Closed" cells beyond the layout are the Species Allowed column
    (2017 May/June, 2018 Oct) and go back to the label; any other surplus means the
    row does not fit (e.g. 2012 "LCR Total Feb. 1-Oct. 31", where the 31 is ambiguous)."""
    most = ncols + (1 if has_days else 0)
    extra = cells[: max(0, len(cells) - most)]
    if extra and all(c == "Closed" for c in extra):   # "Closed" printed under Species Allowed
        label, cells = " ".join([label] + extra).strip(), cells[len(extra):]
    if len(cells) == most and has_days:
        return label, cells[0], cells[1:]
    if len(cells) == ncols:
        return label, None, cells
    return None


def pdf_word_rows(pdf_bytes: bytes) -> list[list[Word]]:
    """Positioned words of every page, grouped into visual rows (for placing blank cells)."""
    import io

    import pypdf
    reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
    return [r for page in reader.pages for r in word_rows(page_words(page))]


def _column_ranges(rows: list[list[Word]], most: int) -> list[tuple[float, float]] | None:
    """x-range of each of the ``most`` cell columns, from the rows that print every cell.
    None unless at least two such rows exist and the ranges are apart from each other."""
    full = []
    for row in rows:
        _, cells = _split(" ".join(w.text for w in row))
        if len(cells) == most:
            full.append(row[-most:])
    if len(full) < 2:
        return None
    ranges = [(min(r[j].x0 for r in full), max(r[j].x1 for r in full)) for j in range(most)]
    if any(a[1] >= b[0] for a, b in zip(ranges, ranges[1:])):
        return None
    return ranges


def _place(line: str, cells: list[str], rows: list[list[Word]],
           ranges: list[tuple[float, float]]) -> list[str | None] | None:
    """The row's cells in their columns (None = printed blank), or None if not certain.

    The row is found by its words; each cell must overlap exactly one column range
    and no two cells may share a column."""
    toks = line.split()
    hits = [r for r in rows if [w.text for w in r] == toks]
    if len(hits) != 1 or not cells:
        return None
    out: list[str | None] = [None] * len(ranges)
    for w, cell in zip(hits[0][-len(cells):], cells):
        cols = [j for j, (lo, hi) in enumerate(ranges) if w.x0 <= hi and w.x1 >= lo]
        if w.text != cell or len(cols) != 1 or out[cols[0]] is not None:
            return None
        out[cols[0]] = cell
    return out


def _period(label: str, year: int) -> tuple[date, date]:
    toks = label.split()
    month = _MONTHS.get(toks[0].rstrip(".").lower()) if toks else None
    if month is None:
        raise ValueError(f"{year}: period row does not start with a month: {label!r}")
    days: list[int] = []
    for tok in toks[1:]:
        if not _DAYSPEC.fullmatch(tok):
            break
        days += [int(d) for d in re.findall(r"\d+", tok)]
    last_day = calendar.monthrange(year, month)[1]
    if any(d < 1 or d > last_day for d in days):
        raise ValueError(f"{year}: impossible day in period row {label!r}")
    return (date(year, month, min(days)), date(year, month, max(days))) if days else \
        (date(year, month, 1), date(year, month, last_day))


def parse_text(text: str, expected_year: int | None = None, words=None) -> dict:
    """Parse the extracted text of one PDF. Returns
    {"year", "layout", "periods": [...], "buoy10": [...], "skipped": [...], "checks": [...],
     "placed": [...]}.

    ``words``: the PDF's positioned word rows (``pdf_word_rows``) or a callable returning
    them; used only to place the cells of a period row that prints fewer cells than the
    layout has columns. Without it such a row's group is skipped."""
    lines = [ln.strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln and ln != "<<<PAGE>>>"]
    if not lines:
        raise ValueError("empty PDF text")
    m = _TITLE.fullmatch(lines[0])
    if not m:
        raise ValueError(f"title line not recognized: {lines[0]!r}")
    year = int(m.group(1) or m.group(2))
    if expected_year is not None and year != expected_year:
        raise ValueError(f"PDF title year {year} does not match link year {expected_year}")
    try:
        hi = next(i for i, ln in enumerate(lines) if ln.startswith("Time Period"))
    except StopIteration:
        raise ValueError(f"{year}: header row 'Time Period ...' not found") from None
    header = "|".join(re.sub(r"\s+", "", ln) for ln in lines[1:hi + 1])
    layout = next((k for k, (_, _, hs) in LAYOUTS.items() if header in hs), None)
    if layout is None:
        raise ValueError(f"{year}: header layout not recognized: {header!r}")
    has_days, cols, _ = LAYOUTS[layout]
    ncols = len(cols)
    checked = [i for i, c in enumerate(cols) if _VAR[c]]

    groups: list[dict] = []
    current: list[dict] = []
    bad_rows: list[str] = []
    b10: dict[str, dict] = {}
    cross: list[tuple[str, list[str]]] = []
    skipped: list[str] = []
    placed: list[str] = []
    geometry: dict = {}

    def place(line: str, label: str, cells: list[str]):
        """(label, days, data cells with None for blanks) for a short period row, else None."""
        most = ncols + (1 if has_days else 0)
        if words is None or len(cells) >= ncols:   # one short with a days column = blank days
            return None
        if not geometry:
            geometry["rows"] = words() if callable(words) else words
            geometry["ranges"] = _column_ranges(geometry["rows"], most)
        if geometry["ranges"] is None:
            return None
        got = _place(line, cells, geometry["rows"], geometry["ranges"])
        if got is None:
            return None
        data = got[1:] if has_days else got
        blank = [cols[i] for i, c in enumerate(data) if c is None]
        if has_days and got[0] is None:
            blank.insert(0, "days")
        placed.append(f"{label}: blank {', '.join(blank)}")
        return label, (got[0] if has_days else None), data

    for line in lines[hi + 1:]:
        if _FOOTNOTE.match(line):
            break
        label, cells = _split(line)
        if not cells:
            raise ValueError(f"{year}: table line without numbers: {line!r}")
        fitted = _fit(label, cells, has_days, ncols)
        if _B10_STATE.match(label) or _B10_TOTAL.match(label):
            if len(groups) != 3:
                raise ValueError(f"{year}: Buoy 10 row before the fall group total: {line!r}")
            if fitted is None:
                raise ValueError(f"{year}: Buoy 10 row has {len(cells)} cells, layout {layout} "
                                 f"expects {ncols}{' (+ days)' if has_days else ''}: {line!r}")
            st = _B10_STATE.match(label)
            key = ("or" if st.group(1) in ("Oregon", "OR") else "wa") if st else "total"
            if key in b10:
                raise ValueError(f"{year}: two Buoy 10 {key} rows")
            b10[key] = {"label": fitted[0], "days": fitted[1], "cells": fitted[2]}
            continue
        if len(groups) == 3:   # after the fall group only Buoy 10 rows and cross totals
            if fitted is None:
                skipped.append(f"total row not checked ({len(cells)} cells): {label}")
            else:
                cross.append((fitted[0], fitted[2]))
            continue
        if _GROUP.match(label):
            if fitted is None:
                raise ValueError(f"{year}: group total has {len(cells)} cells: {line!r}")
            groups.append({"name": _GROUP_ORDER[len(groups)], "label": fitted[0], "days": fitted[1],
                           "total": fitted[2], "rows": current, "bad": bad_rows})
            current, bad_rows = [], []
            continue
        if re.search(r"total", label, re.I):
            if fitted is None:
                raise ValueError(f"{year}: total row has {len(cells)} cells: {line!r}")
            cross.append((fitted[0], fitted[2]))
            continue
        if fitted is None:
            fitted = place(line, label, cells)
        if fitted is None:
            bad_rows.append(f"{label} ({len(cells)} cells)")
            continue
        start, end = _period(fitted[0], year)
        current.append({"label": fitted[0], "start": start, "end": end,
                        "days": fitted[1], "cells": fitted[2]})
    if len(groups) != 3:
        raise ValueError(f"{year}: expected spring, summer and fall group totals, found {len(groups)}")
    if current or bad_rows:
        raise ValueError(f"{year}: period rows after the fall group total")
    if "total" not in b10:
        raise ValueError(f"{year}: no Buoy 10 total/combined row")
    if ("or" in b10) != ("wa" in b10):
        raise ValueError(f"{year}: only one of the Oregon/Washington Buoy 10 rows found")

    def vec(cells: list[str]) -> list[float]:
        return [_sumval(cells[i]) for i in checked]

    def add(*vs):
        return [sum(x) for x in zip(*vs)]

    checks: list[str] = []
    if "SUR" in cols:   # 2017: released steelhead by clip status must add to the total released
        parts = [cols.index(c) for c in ("SUR", "SCR", "SXR")]
        for r in [*(r for g in groups for r in g["rows"]), *b10.values()]:
            c = r["cells"]
            if all(c[i] is not None and _CELL.fullmatch(c[i]) and c[i] not in ("Closed", "-") for i in parts + [cols.index("SR")]) \
                    and sum(_num(c[i]) for i in parts) != _num(c[cols.index("SR")]):
                raise ValueError(f"{year}: released steelhead by clip status do not add up: {r['label']!r}")
        checks.append("steelhead released = unclipped + clipped + unknown")
    # Buoy 10: Oregon + Washington = Total
    b10_total = vec(b10["total"]["cells"])
    if "or" in b10:
        if add(vec(b10["or"]["cells"]), vec(b10["wa"]["cells"])) != b10_total:
            raise ValueError(f"{year}: Oregon + Washington Buoy 10 do not add to the Buoy 10 total")
        checks.append("buoy10 OR+WA=total")
    # mainstem groups: rows sum to printed totals, else skip the group (never guess)
    periods: list[dict] = []
    for g in groups:
        rows, reason = g["rows"], None
        if g["bad"]:
            reason = "rows with the wrong number of cells: " + "; ".join(g["bad"])
        elif not rows:
            reason = "no period rows"
        elif any(b["start"] <= a["start"] for a, b in zip(rows, rows[1:])):
            reason = "period labels do not advance: " + ", ".join(r["label"].split()[0] for r in rows)
        if reason:
            skipped.append(f"{g['name']} group not stored ({reason})")
            continue
        if add(*[vec(r["cells"]) for r in rows]) != vec(g["total"]):
            raise ValueError(f"{year}: {g['name']} period rows do not add to {g['label']!r}")
        if g["days"] is not None:
            if sum(_sumval(r["days"]) for r in rows) != _sumval(g["days"]):
                raise ValueError(f"{year}: {g['name']} days open do not add to {g['label']!r}")
        checks.append(f"{g['name']} rows=total")
        periods += [dict(r, group=g["name"]) for r in rows]
    # cross totals: each must equal some sum of printed group totals and Buoy 10
    sp, su, fa = (vec(g["total"]) for g in groups)
    candidates = {"spring": sp, "summer": su, "fall": fa, "spring+summer": add(sp, su),
                  "lcr": add(sp, su, fa), "fall+buoy10": add(fa, b10_total),
                  "lcr+buoy10": add(sp, su, fa, b10_total)}
    for label, cells in cross:
        # a "Closed"/"-" cell in a total row is not a number to check
        cmp = [j for j, i in enumerate(checked) if cells[i] not in ("Closed", "-")]
        got = vec(cells)
        hit = None
        for k, v in candidates.items():
            diff = {cols[checked[j]]: (got[j], v[j]) for j in cmp if got[j] != v[j]}
            known = {c: d for c, d in diff.items()
                     if KNOWN_TOTAL_ERRATA.get((year, label, c)) == (int(d[0]), int(d[1]))}
            if diff.keys() == known.keys():
                hit = k
                checks.append(f"{label} = {k}" + "".join(
                    f" (printed erratum {c}: {int(a)} vs {int(b)})" for c, (a, b) in known.items()))
                break
        if hit is None:
            near = min(candidates, key=lambda k: sum(got[j] != candidates[k][j] for j in cmp))
            bad = [(cols[checked[j]], got[j], candidates[near][j]) for j in cmp
                   if got[j] != candidates[near][j]]
            raise ValueError(f"{year}: total row {label!r} matches no sum of the printed totals "
                             f"(closest {near}, differs in {bad})")
    if "or" not in b10 and not any(c.endswith("buoy10") for c in checks):
        raise ValueError(f"{year}: both-states Buoy 10 row is not confirmed by any printed total")
    starts = [p["start"] for p in periods]
    if len(set(starts)) != len(starts):
        raise ValueError(f"{year}: two stored period rows start on the same day")
    return {"year": year, "layout": layout, "has_days": has_days, "columns": cols,
            "periods": periods, "buoy10": b10, "skipped": skipped, "checks": checks,
            "placed": [p for p in placed if any(p.startswith(r["label"] + ":") for r in periods)]}


def _cell_obs(variable: str, cell: str | None, base: dict, unit: str = "count") -> Observation:
    if cell is None:
        value, original, flag = None, "", "blank"
    elif cell == "Closed":
        value, original, flag = None, cell, "closed"
    elif cell == "-":
        value, original, flag = None, cell, "not_reported"
    else:
        value, original, flag = _num(cell), cell, None
    value, canon = to_canonical(variable, value, unit)
    if base.get("flag") and flag is None:
        flag = base["flag"]
    return Observation(variable=variable, value=value, unit=canon, original_value=original,
                       original_unit=unit, quality_flag=flag,
                       **{k: v for k, v in base.items() if k != "flag"})


class OdfwLcrSummary:
    source_id = SOURCE_ID
    title = "ODFW lower Columbia River recreational season and catch summaries (PDF, 2008-2022)"
    max_chunk_days = 366
    update_overlap_days = 366   # one PDF per finished year; re-read the latest year

    def plan(self, start: date, end: date, fetch) -> list[Request]:
        """Fetch the index page and request each linked summary whose calendar year overlaps the window."""
        page = fetch.get(Request(PAGE_URL, None, dataset="index_page", station_id=None))
        links = discover_pdfs(page.content.decode("utf-8", errors="replace"), page.final_url or PAGE_URL)
        return [Request(links[y], None, dataset=DATASET, station_id=None,
                        context={"start": start.isoformat(), "end": end.isoformat(), "year": y})
                for y in sorted(links) if start.year <= y <= end.year]

    def parse(self, payload: RawPayload) -> ParseResult:
        return self.parse_extracted(extract_text(payload.content), payload.request.context, payload.sha256,
                                    words=lambda: pdf_word_rows(payload.content))

    def parse_extracted(self, text: str, ctx: dict, sha256: str | None, words=None) -> ParseResult:
        start, end = date.fromisoformat(ctx["start"]), date.fromisoformat(ctx["end"])
        p = parse_text(text, ctx.get("year"), words)
        year, layout, cols = p["year"], p["layout"], p["columns"]
        rows: list[Observation] = []
        common = dict(source_id=SOURCE_ID, dataset=DATASET, raw_sha256=sha256)

        def emit(station, stamp, basis, aggregation, qualifier, days, cells, flag=None):
            base = dict(common, station_id=station, timestamp_utc=f"{stamp.isoformat()}T00:00:00Z",
                        time_basis=basis, aggregation=aggregation, qualifier=qualifier, flag=flag)
            if p["has_days"]:
                rows.append(_cell_obs(DAYS_VAR, days, base, "d"))
            for code, cell in zip(cols, cells):
                if _VAR[code]:
                    rows.append(_cell_obs(_VAR[code], cell, base))

        if start <= date(year, 12, 31) and end >= date(year, 1, 1):
            b10 = p["buoy10"]
            season = b10["total"]["label"]
            printed = re.search(r"\(([^)]*\d[^)]*)\)|(\w+\.? \d{1,2}-\w+\.? \d{1,2})", season)
            note = f"; season_printed={(printed.group(1) or printed.group(2)).strip()}" if printed else ""
            keys = [("or", ST_OR), ("wa", ST_WA)] if "or" in b10 else [("total", ST_BOTH)]
            for key, station in keys:
                r = b10[key]
                flag = "preliminary" if re.search(r"prelim", r["label"], re.I) else None
                emit(station, date(year, 1, 1), LOCAL_SEASON, "season_total",
                     f"{year} {layout}; row={r['label']}{note}", r["days"], r["cells"], flag)
        for r in p["periods"]:
            if start <= r["start"] <= end:
                emit(ST_MAIN, r["start"], LOCAL_PERIOD, "period_total",
                     f"{year} {layout}; period={r['start'].isoformat()}/{r['end'].isoformat()}; "
                     f"row={r['label']}",
                     r["days"], r["cells"])
        used = {r.station_id for r in rows}
        stations = [s for s in [
            Station(SOURCE_ID, ST_MAIN, "Lower Columbia River mainstem below Bonneville Dam (both states; "
                    "area per row in qualifier), ODFW LCR summary", None, None, horizontal_datum=None,
                    extra={"page": PAGE_URL}),
            Station(SOURCE_ID, ST_OR, "Buoy 10 fishery, Oregon (ODFW LCR summary)", None, None,
                    horizontal_datum=None, extra={"page": PAGE_URL}),
            Station(SOURCE_ID, ST_WA, "Buoy 10 fishery, Washington (ODFW LCR summary)", None, None,
                    horizontal_datum=None, extra={"page": PAGE_URL}),
            Station(SOURCE_ID, ST_BOTH, "Buoy 10 fishery, both states (ODFW LCR summary, 2010-2012)",
                    None, None, horizontal_datum=None, extra={"page": PAGE_URL}),
        ] if s.station_id in used]
        placed = ["blank cells placed by column position (" + "; ".join(p["placed"]) + ")"] if p["placed"] else []
        note = "; ".join(p["skipped"] + placed + [c for c in p["checks"] if "erratum" in c]) or None
        if not rows:
            return ParseResult(note=f"{year} summary has no rows in this window" + (f"; {note}" if note else ""))
        return ParseResult(rows, stations, note=note)
