"""WDFW Washington State Sport Catch Report (catch record card and creel estimates), PDF.

One report per year, each on its own publication page (``PUBLICATIONS``: reports 2018-2021,
e.g. https://wdfw.wa.gov/publications/02326 "2020 Washington State Sport Catch Report",
July 2022, 79 pages). The PDF is discovered from the page's own link (``/sites/default/files/
publications/<id>/...pdf``); no PDF URL is built and no publication id is guessed. A report
year is listed only after its tables parsed with values checked by hand against the page;
docs/SOURCE_INVENTORY.md lists the other years found and why they are not parsed. Captured
2026-12-20 and 2026-12-21 on a GitHub runner; the PDFs have a real text layer (no OCR is used).

What is parsed (Columbia River estuary and adjacent ocean), each table found by
its title text, not its number:

* ``Sport Salmon Catch, Area 1 - Ilwaco: Ocean`` and ``... Area 1 - Ilwaco:
  River (Buoy 10)`` (Tables 6, 7) -> dataset ``salmon_area1_weekly``:
  estimated Chinook/Coho/Pink/Sockeye/Chum, total salmon and angler trips per
  statistical week ("Week Ending" a Sunday) or printed multi-week period
  ("Sep 28-Oct 31"). Salmon-per-trip is derived and only checked.
* ``Freshwater Salmon Sport Catch by Area and Month`` (Table 23), only the
  catch-record-card blocks ``519`` (Buoy 10 line to Rocky Pt.-Tongue Pt. line,
  "Area 1A") and ``521`` (Columbia below Bonneville) -> ``freshwater_salmon_monthly``.
  The months are WDFW *statistical* months: in 2020 the Buoy 10 block's Aug /
  Sep / Oct Chinook (4,196 / 352 / 3) equal Table 7's weeks ending Aug 16-30 /
  Sep 6-27 / the Sep 28-Oct 31 period, and the report's Methods say salmon use
  statistical weeks or months.
* ``Sport Sturgeon Catch, by Area and Month`` (Table 27) -> ``sturgeon_monthly``:
  every catch-area row (Columbia R 01 ... R 16, Cowlitz, and whatever else the year prints).
  Calendar months (Methods: "Calendar months are used for steelhead, sturgeon").
* ``Steelhead Sport Catch, by Area and Month`` (Table 31), the
  ``Columbia R. Mainstem`` block (sections R 01 Buoy 10 to Tongue Pt. through
  R 14), summer (S) and winter (W) run rows -> ``steelhead_monthly``. Calendar months.
  The block may run over a page break (2018).
* ``Annual Sport Salmon Catch 1971-2020`` (Table 4), from the ``ANNUAL_REPORT`` (2020) report
  only -> ``salmon_annual_by_area``: all-species salmon catch per year for each printed column
  (Total, Freshwater, Unknown, Area 1 ... Area 13). Its stations (``annual_salmon_*``), dataset,
  aggregation ``annual_estimate`` and ``table=4`` in the qualifier keep it apart from the
  weekly and monthly tables. Year basis (the table's own note, required to be on the page):
  calendar years to 1998, Jan 1999-Mar 2000 for 1999, April-March license years from 2000.

How cells are read: pypdf's plain text drops blank cells, so a row like
``4,196 352 3 4,551`` cannot be placed in months. ``pdf_words.page_words`` gives
each word's x position from the text layer; numbers are right-aligned under
their column headers, so each number goes to the header whose right edge is
within ``ALIGN_TOL`` points of its own (else the parse raises). Table 4's headers are centred,
so its 21 column edges come from the numbers and every header must sit over its column.

Checks (any failure raises; nothing is guessed):
* weekly rows: species add to Total Salmon; every column adds to the printed
  Total row; salmon-per-trip is within what the rounded total and trips allow; Week Ending is
  a Sunday; the Year column equals the title year.
* monthly rows: months add to the row Total; species/area rows add to the
  printed Total (salmon block Total, sturgeon ``Total``, steelhead ``Mainstem
  Totals`` per run) month by month; sturgeon Statewide = Total + Unknown Area.
* The 2020 report adds exactly. The 2018, 2019 and 2021 reports round each estimate
  separately, so some printed totals differ from their printed parts by 1 or 2: each such
  difference is listed in ``KNOWN_ROUNDING`` after being read on the page, anything unlisted
  raises, and a listed one that is no longer found raises too. Cells are stored as printed; the
  values of a row whose own total differs get quality_flag ``row_total_mismatch``.
* annual table: year rows are consecutive and each row's printed areas add exactly to its
  printed Total, else that year is skipped.

Skipped, never guessed: a row that cannot be read with certainty is not stored and is counted
in the parse note - rows listed in ``ERRATA`` (2021 Table 6 "August 22" prints Year 2022) and
annual-table years that do not add up (none in the 2020 report).

Storage rules: blank cells are NULL with flag ``blank`` (never zero), including
species columns that are blank all season; "Closed" cells are NULL with flag
``fishery_closed``; ``original_value`` is the cell text as printed. Printed totals (row Total
columns, Total rows) are used only for the checks, not stored - except the annual table's
``Total`` column, which is a printed column of that table. ``Unknown Area`` sturgeon and
non-Columbia rows are not stored. All figures are WDFW harvest *estimates* (kept fish): creel-
survey estimates for Area 1 and the Columbia below Bonneville (salmon) and up to McNary
Dam (sturgeon); catch record card estimates elsewhere. They are reported catch by management
area, not a statement about where fish are. Monthly salmon, sturgeon and steelhead belong to
the April-March license year in the title.

Dates are local calendar dates written as ``YYYY-MM-DDT00:00:00Z`` labels (see
``time_basis``). No coordinates are printed; stations are WDFW catch areas.
Needs the optional ``pypdf`` dependency (``pip install .[pdf]``).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from html.parser import HTMLParser
import io
import re
from urllib.parse import urljoin

from ..core import (LOCAL_MONTH, LOCAL_PERIOD, LOCAL_STAT_MONTH, LOCAL_STAT_WEEK, Observation,
                    ParseResult, RawPayload, Request, Station)
from ..pdf_words import Word, page_words, row_text, rows
from ..units import to_canonical

SOURCE_ID = "wdfw_crc"
DATASET = "sport_catch_report_pdf"
# report year -> publication page. Only years whose tables parse with hand-checked values are
# listed (page titles read 2026-12-20 / 2026-12-21). The 2013-2017 reports exist (see
# docs/SOURCE_INVENTORY.md) but are not parsed: 2016 and 2017 print the steelhead table without
# CRC codes and with a "Mark Type" column; 2013-2015 have not been examined.
PUBLICATIONS = {2018: "https://wdfw.wa.gov/publications/02158",
                2019: "https://wdfw.wa.gov/publications/02257",
                2020: "https://wdfw.wa.gov/publications/02326",
                2021: "https://wdfw.wa.gov/publications/02469"}
ANNUAL_REPORT = 2020        # the one report whose "Annual Sport Salmon Catch" table is stored
ANNUAL_FIRST_YEAR = 1971
ANNUAL_DATASET = "salmon_annual_by_area"
ALIGN_TOL = 6.0   # points between a number's right edge and its header's right edge
ROUND_MAX = 2.0   # largest printed-total difference accepted as rounding (see _check_sum)
ROW_MISMATCH = "row_total_mismatch"   # quality_flag: the row's printed cells differ from its printed total by rounding

MONTHS = ["Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar"]
_MONTH_NO = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}
_FULL_MONTH = {"January": 1, "February": 2, "March": 3, "April": 4, "May": 5, "June": 6, "July": 7,
               "August": 8, "September": 9, "October": 10, "November": 11, "December": 12,
               **_MONTH_NO, "Sept": 9}
_NUM = re.compile(r"\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?")

WEEKLY_SPECIES = {"Chinook": "est_chinook_retained", "Coho": "est_coho_retained",
                  "Pink": "est_pink_retained", "Sockeye": "est_sockeye_retained",
                  "Chum": "est_chum_retained"}
SALMON_SPECIES = {**WEEKLY_SPECIES, "Jackchin": "est_jack_chinook_retained",
                  "Jackcoho": "est_jack_coho_retained"}
STURGEON_SPECIES = {"White": "est_white_sturgeon_retained", "Green": "est_green_sturgeon_retained"}
STEELHEAD_RUNS = {"S": "est_summer_steelhead_retained", "W": "est_winter_steelhead_retained"}
VARIABLES = sorted(set(SALMON_SPECIES.values()) | set(STURGEON_SPECIES.values())
                   | set(STEELHEAD_RUNS.values()) | {"est_salmon_retained", "est_angler_trips"})

SALMON_BLOCKS = {"519": ("columbia_r_01_buoy10", "Buoy 10 line to Rocky Pt.-Tongue Pt. line "
                         "(WDFW salmon CRC 519, Area 1A; steelhead/sturgeon section Columbia R 01)"),
                 "521": ("columbia_below_bonneville", "Columbia River below Bonneville Dam, "
                         "above Rocky Pt.-Tongue Pt. (WDFW salmon CRC 521)")}
WEEKLY_TABLES = {
    "ocean": (re.compile(r"Table (\d+)\. (\d{4}) Sport Salmon Catch, Area 1 - Ilwaco: Ocean"),
              "marine_area_1_ocean",
              "WDFW Marine Area 1 (Ilwaco): ocean west of the Buoy 10 line, north to Leadbetter Point"),
    "buoy10": (re.compile(r"Table (\d+)\. (\d{4}) Sport Salmon Catch, Area 1 - Ilwaco: River \(Buoy 10\)"),
               "columbia_r_01_buoy10", SALMON_BLOCKS["519"][1]),
}
_TITLE_ANY = re.compile(r"^Table \d+\.")
# full title lines only ("(continued)" allowed): the contents pages repeat the titles with dot leaders
_CONT = r"(?: \(continued\))?"
_SALMON_MONTHLY = re.compile(r"Table (\d+)\. (\d{4})-(\d{4}) Freshwater Salmon Sport Catch,? by Area and Month" + _CONT)
_STURGEON = re.compile(r"Table (\d+)\. (\d{4})-(\d{4}) Sport Sturgeon Catch,? by Area and Month" + _CONT)
_STEELHEAD = re.compile(r"Table (\d+)\. (\d{4})-(\d{4}) Steelhead Sport Catch,? by Area and Month" + _CONT)
_ANNUAL = re.compile(r"Table (\d+)\. Annual Sport Salmon Catch (\d{4})-(\d{4})")
_SECTION = re.compile(r"Columbia R (\d{2}):")


@dataclass(frozen=True)
class Erratum:
    """A printed row that cannot be read with certainty: it is skipped (not stored) and counted
    in the parse note. ``printed`` is the cell text that must still be found in ``column`` of
    that row, so a corrected reissue of the PDF makes parsing raise instead of passing silently."""
    report: int      # report year
    table: str       # "ocean" / "buoy10" (weekly tables)
    row: str         # row label as printed
    column: str      # "Year" or a column key
    printed: str
    why: str


# Differences between a printed total and the sum of its printed parts, per report, found by
# hand on the PDFs captured 2026-12-21. The reports round each estimate separately, so a total
# can differ from its rounded parts by a fish or two; the 2020 report has none. Anything not
# listed here raises, and so does a listed difference that is no longer found.
KNOWN_ROUNDING: dict[int, frozenset[str]] = {
    2018: frozenset({
        "Table 6 column Coho: cells sum to 13484, printed total 13485",
        "Table 6 column total: cells sum to 15062, printed total 15063",
        "Table 6 column trips: cells sum to 22497, printed total 22496",
        "Table 27 row 'Columbia R 08: McNary Dam - Hwy 395 Bridge in Pasco': cells sum to 60, printed total 59",
        "Table 27 row 'Columbia R 09: Old Hanford townsite to Priest Rapids Dam': cells sum to 84, printed total 83",
        "Table 27 row 'Total': cells sum to 2687, printed total 2685",
        "Table 27 row 'Statewide Totals': cells sum to 2687, printed total 2685",
    }),
    2019: frozenset({
        "Table 6 column Coho: cells sum to 36906, printed total 36904",
        "Table 6 column total: cells sum to 39692, printed total 39690",
        "Table 27 row 'Columbia R 08: McNary Dam - Hwy 395 Bridge in Pasco': cells sum to 125, printed total 126",
        "Table 27 row 'Columbia R 09: Old Hanford townsite to Priest Rapids Dam': cells sum to 46, printed total 45",
    }),
    2021: frozenset({
        "Table 6 row 'July 25' species: cells sum to 1919, printed total 1920",
        "Table 6 row 'August 1' species: cells sum to 2538, printed total 2537",
        "Table 6 row 'August 29' species: cells sum to 4665, printed total 4664",
        "Table 6 column Chinook: cells sum to 4642, printed total 4641",
        "Table 6 column Coho: cells sum to 26023, printed total 26022",
        "Table 6 column total: cells sum to 30674, printed total 30673",
        "Table 6 column trips: cells sum to 30219, printed total 30217",
    }),
}

ERRATA: list[Erratum] = [
    Erratum(2021, "ocean", "August 22", "Year", "2022",
            "the Year cell of this row prints 2022 in the 2021 table (the rows above and below print 2021)"),
]


class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hrefs: list[str] = []
        self.text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a" and dict(attrs).get("href"):
            self.hrefs.append(dict(attrs)["href"].strip())

    def handle_data(self, data):
        self.text.append(data)


def discover_pdf(html: str, page_url: str, report_year: int) -> str:
    """The one PDF this publication page links under its own files folder."""
    pub = page_url.rstrip("/").rsplit("/", 1)[-1]
    parser = _Links()
    parser.feed(html)
    title = re.sub(r"\s+", " ", " ".join(parser.text))
    if f"{report_year} Washington State Sport Catch Report" not in title:
        raise ValueError(f"{page_url} is not the {report_year} Washington State Sport Catch Report")
    urls = {urljoin(page_url, h) for h in parser.hrefs
            if h.lower().endswith(".pdf") and f"/publications/{pub}/" in h}
    if len(urls) != 1:
        raise ValueError(f"expected one report PDF link on {page_url}, found {sorted(urls)}")
    return urls.pop()


def extract_pages(pdf_bytes: bytes) -> dict[int, list[Word]]:
    """{1-based page number: positioned words} for every page; raises if there is no text layer."""
    if not pdf_bytes.startswith(b"%PDF-"):
        raise ValueError("WDFW sport catch report response is not a PDF")
    try:
        import pypdf
    except ImportError as exc:  # optional dependency
        raise ImportError("wdfw_crc needs pypdf: pip install 'columbia-estuary-intelligence[pdf]'") from exc
    reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
    pages = {i + 1: page_words(p) for i, p in enumerate(reader.pages)}
    if not any(pages.values()):
        raise ValueError("WDFW sport catch report PDF has no text layer (image-only); OCR is not used")
    return pages


def relevant_pages(pages: dict[int, list[Word]]) -> dict[int, list[Word]]:
    """Only the pages holding a parsed table (used to make test fixtures; parsing does not need it)."""
    keep = {}
    for n, words in pages.items():
        texts = [_norm(row_text(r)) for r in rows(words)]
        if any(p.search(t) for t in texts for p in
               [WEEKLY_TABLES["ocean"][0], WEEKLY_TABLES["buoy10"][0]]):
            keep[n] = words
        elif any(_SALMON_MONTHLY.fullmatch(t) for t in texts) and _salmon_code_rows(rows(words)):
            keep[n] = words
        elif any(_STURGEON.fullmatch(t) for t in texts):
            keep[n] = words
        elif any(_STEELHEAD.fullmatch(t) for t in texts) and _steelhead_block_page(rows(words)):
            keep[n] = words
        elif _annual_page(rows(words)):
            keep[n] = words
    return keep


# ---------------------------------------------------------------- helpers

def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _num(cell: str) -> float:
    return float(cell.replace(",", ""))


def _is_num(text: str) -> bool:
    return _NUM.fullmatch(text) is not None


def _assign(nums: list[Word], columns: dict[str, float], where: str) -> dict[str, str]:
    """Map right-aligned numeric words to the column whose header right edge matches."""
    out: dict[str, str] = {}
    for w in nums:
        if not _is_num(w.text):
            raise ValueError(f"non-numeric cell {w.text!r} in {where}")
        name, edge = min(columns.items(), key=lambda kv: abs(kv[1] - w.x1))
        if abs(edge - w.x1) > ALIGN_TOL:
            raise ValueError(f"cell {w.text!r} at x={w.x1:.1f} is under no column in {where}")
        if name in out:
            raise ValueError(f"two cells under column {name!r} in {where}")
        out[name] = w.text
    return out


class _Rounding:
    """The rounding differences listed for one report (``KNOWN_ROUNDING``) and the ones met."""

    def __init__(self, year: int):
        self.known = KNOWN_ROUNDING.get(year, frozenset())
        self.seen: list[str] = []


def _check_sum(parts: list[str | None], total: str | None, where: str, log: _Rounding | None = None) -> bool:
    """True if the printed parts add exactly to the printed total. Otherwise raises, unless the
    difference is one listed in ``KNOWN_ROUNDING`` for this report and no larger than rounding
    allows (half a fish per printed part, at most ``ROUND_MAX``): then it is recorded in ``log``
    and False is returned."""
    used = [_num(p) for p in parts if p is not None]
    got = sum(used)
    want = _num(total) if total is not None else 0.0
    diff = abs(got - want)
    if diff <= 1e-9:
        return True
    msg = f"{where}: cells sum to {got:g}, printed total {want:g}"
    key = re.sub(r" \(pages? [^)]*\)", "", msg)   # page numbers differ in page-excerpt PDFs
    if (log is None or key not in log.known or total is None
            or diff > min(0.5 * len(used), ROUND_MAX) + 1e-9):
        raise ValueError(msg)
    log.seen.append(key)
    return False


def _month_columns(rws: list[list[Word]], start: int, where: str) -> tuple[int, dict[str, float]]:
    """Index of the month header row at/after ``start`` and {month or Total: header right edge}."""
    for i in range(start, min(start + 8, len(rws))):
        texts = [w.text for w in rws[i]]
        hdr = ["Apr" if t == "April" else t for t in texts]
        if all(m in hdr for m in MONTHS):
            cols = {("Apr" if w.text == "April" else w.text): w.x1 for w in rws[i] if
                    ("Apr" if w.text == "April" else w.text) in MONTHS}
            total = [w for j in range(start, i + 1) for w in rws[j] if w.text == "Total" and w.x0 > cols["Mar"]]
            if len(total) != 1:
                raise ValueError(f"{where}: Total column header not found")
            cols["Total"] = total[0].x1
            if [m for m in sorted(cols, key=cols.get)] != MONTHS + ["Total"]:
                raise ValueError(f"{where}: month headers out of order")
            return i, cols
    raise ValueError(f"{where}: month header row (Apr ... Mar) not found")


def _month_date(month: str, years: tuple[int, int]) -> date:
    m = _MONTH_NO[month]
    return date(years[0] if m >= 4 else years[1], m, 1)


# ---------------------------------------------------------------- weekly Area 1 tables

def parse_weekly(pages: dict[int, list[Word]], key: str) -> dict:
    """Parse the Area 1 Ocean ('ocean') or Buoy 10 ('buoy10') weekly table.

    Rows listed in ``ERRATA`` are returned under ``skipped`` (not ``rows``); their printed cells
    still take part in the column checks.
    """
    title_re, station, _name = WEEKLY_TABLES[key]
    found = []
    for n, words in pages.items():
        rws = rows(words)
        for i, r in enumerate(rws):
            m = title_re.fullmatch(_norm(row_text(r)))
            if m:
                found.append((n, rws, i, m))
    if len(found) != 1:
        raise ValueError(f"expected one '{title_re.pattern}' table, found {len(found)}")
    page, rws, ti, m = found[0]
    table_no, year = int(m.group(1)), int(m.group(2))
    end = next((j for j in range(ti + 1, len(rws)) if _TITLE_ANY.match(row_text(rws[j]))), len(rws))
    body = rws[ti + 1:end]
    where = f"Table {table_no} (page {page})"
    # header: the species row, and the row with 'Trips' and 'Trip' whose 'Salmon' closes "Total
    # Salmon". "Week Ending" is printed on those rows or split over them, depending on the year.
    sp = [i for i, r in enumerate(body) if all(s in [w.text for w in r] for s in WEEKLY_SPECIES)]
    low = [i for i, r in enumerate(body) if {"Trips", "Trip"} <= {w.text for w in r}]
    if len(sp) != 1 or len(low) != 1 or abs(sp[0] - low[0]) != 1:
        raise ValueError(f"{where}: header rows not as expected")
    head_end = max(sp[0], low[0])
    head = [w for r in body[:head_end + 1] for w in r]
    year_hdr = [w for w in head if w.text == "Year"]
    if len(year_hdr) != 1 or sorted(w.text for w in head if w.x1 < year_hdr[0].x0) != ["Ending", "Week"]:
        raise ValueError(f"{where}: Week Ending / Year headers not found")
    year_x0 = year_hdr[0].x0
    cols = {w.text: w.x1 for w in body[sp[0]] if w.text in WEEKLY_SPECIES}
    lw = {w.text: w for w in body[low[0]]}
    salmon = [w for w in body[low[0]] if w.text == "Salmon" and w.x1 < lw["Trips"].x0]
    if len(salmon) != 1:
        raise ValueError(f"{where}: Total Salmon header not found")
    cols.update({"total": salmon[0].x1, "trips": lw["Trips"].x1, "rate": lw["Trip"].x1})
    data, skipped, total_row = [], [], None
    errata = {e.row: e for e in ERRATA if (e.report, e.table) == (year, key)}
    for r in body[head_end + 1:]:
        label_words = [w for w in r if w.x1 < year_x0 - 2]
        label = " ".join(w.text for w in label_words)
        rest = [w for w in r if w.x1 >= year_x0 - 2]
        if label == "Total":
            if total_row is not None:
                raise ValueError(f"{where}: two Total rows")
            total_row = _assign(rest, cols, f"{where} Total row")
            continue
        if not rest or not re.fullmatch(r"\d{4}", rest[0].text) or abs(rest[0].x0 - year_x0) > 6:
            raise ValueError(f"{where}: unexpected row {row_text(r)!r}")
        cells = _assign(rest[1:], cols, f"{where} row {label!r}")
        err = errata.pop(label, None)
        if err is not None:
            printed = rest[0].text if err.column == "Year" else cells.get(err.column)
            if printed != err.printed:
                raise ValueError(f"{where} row {label!r}: listed misprint {err.printed!r} in {err.column} "
                                 f"not found (printed {printed!r}); recheck the erratum")
            skipped.append({"label": label, "cells": cells, "why": err.why})
            continue
        if int(rest[0].text) != year:
            raise ValueError(f"{where}: row year {rest[0].text} differs from title year {year}")
        mw = re.fullmatch(r"([A-Z][a-z]+) (\d{1,2})", label)
        mp = re.fullmatch(r"([A-Z][a-z]+) (\d{1,2}) ?- ?([A-Z][a-z]+) (\d{1,2})", label.replace("-", " - "))
        if mw and mw.group(1) in _FULL_MONTH:
            week_end = date(year, _FULL_MONTH[mw.group(1)], int(mw.group(2)))
            if week_end.weekday() != 6:
                raise ValueError(f"{where}: week ending {week_end} is not a Sunday")
            first, last, kind = week_end - timedelta(days=6), week_end, "week"
        elif mp and mp.group(1) in _FULL_MONTH and mp.group(3) in _FULL_MONTH:
            first = date(year, _FULL_MONTH[mp.group(1)], int(mp.group(2)))
            last = date(year, _FULL_MONTH[mp.group(3)], int(mp.group(4)))
            if last <= first:
                raise ValueError(f"{where}: bad period {label!r}")
            kind = "period"
        else:
            raise ValueError(f"{where}: unrecognized week label {label!r}")
        data.append({"label": label, "first": first, "last": last, "kind": kind, "cells": cells})
    if errata:
        raise ValueError(f"{where}: rows listed in ERRATA not found: {sorted(errata)}")
    if total_row is None or not data:
        raise ValueError(f"{where}: Total row or week rows missing")
    rounding = _Rounding(year)
    for d in data + skipped + [{"label": "Total", "cells": total_row}]:
        c = d["cells"]
        d["mismatch"] = False
        if c:
            d["mismatch"] = not _check_sum([c.get(s) for s in WEEKLY_SPECIES], c.get("total"),
                                           f"{where} row {d['label']!r} species", rounding)
            if c.get("rate") is not None:
                # the printed rate comes from unrounded estimates: it must lie within what the
                # rounded total and trips allow
                if not c.get("trips") or _num(c["trips"]) < 1:
                    raise ValueError(f"{where} row {d['label']!r}: salmon per trip without trips")
                t, n, rate = _num(c["total"]), _num(c["trips"]), _num(c["rate"])
                if not (max(t - 0.5, 0) / (n + 0.5) - 0.0051 <= rate <= (t + 0.5) / (n - 0.5) + 0.0051):
                    raise ValueError(f"{where} row {d['label']!r}: salmon per trip does not match")
    for col in list(WEEKLY_SPECIES) + ["total", "trips"]:
        _check_sum([d["cells"].get(col) for d in data + skipped], total_row.get(col),
                   f"{where} column {col}", rounding)
    periods = [(d["first"], d["last"]) for d in data]
    if periods != sorted(periods) or any(a[1] >= b[0] for a, b in zip(periods, periods[1:])):
        raise ValueError(f"{where}: weeks overlap or are out of order")
    return {"table": table_no, "year": year, "station": station, "rows": data, "page": page,
            "skipped": skipped, "rounding": rounding.seen}


# ---------------------------------------------------------------- monthly tables

def _title_page(pages, pattern, need) -> list[tuple[int, list[list[Word]], int, re.Match]]:
    """(page, rows, index of the first title row, match) for every page that has a full title
    line of the table and passes ``need``; pages in order."""
    out = []
    for n in sorted(pages):
        rws = rows(pages[n])
        for i, r in enumerate(rws):
            m = pattern.fullmatch(_norm(row_text(r)))
            if m:
                if need(rws):
                    out.append((n, rws, i, m))
                break
    return out


def _years(m: re.Match, where: str) -> tuple[int, int]:
    y1, y2 = int(m.group(2)), int(m.group(3))
    if y2 != y1 + 1:
        raise ValueError(f"{where}: license year {y1}-{y2} is not consecutive")
    return y1, y2


def _salmon_code_rows(rws: list[list[Word]]) -> list[tuple[int, str]]:
    """Rows that open a CRC 519 / 521 block: the code word directly followed by a species name
    (a bare 519 or 521 elsewhere on these pages is a catch number)."""
    hits = []
    for i, r in enumerate(rws):
        for a, b in zip(r, r[1:]):
            if a.text in SALMON_BLOCKS and b.text in SALMON_SPECIES and b.x0 - a.x1 < 40:
                hits.append((i, a.text))
    return hits


def parse_salmon_monthly(pages: dict[int, list[Word]]) -> dict:
    """Freshwater salmon by area and month: blocks 519 (Buoy 10) and 521 (Columbia below Bonneville)."""
    hits = _title_page(pages, _SALMON_MONTHLY, _salmon_code_rows)
    if len(hits) != 1:
        raise ValueError(f"expected one freshwater salmon table page with CRC 519/521, found {len(hits)}")
    page, rws, ti, m = hits[0]
    years = _years(m, "salmon monthly")
    table_no = int(m.group(1))
    where = f"Table {table_no} (page {page})"
    hi, cols = _month_columns(rws, ti + 1, where)
    species_hdr = [w for j in range(ti + 1, hi + 1) for w in rws[j] if w.text == "Species"]
    if len(species_hdr) != 1:
        raise ValueError(f"{where}: Species header not found")
    sx = species_hdr[0].x0
    code_rows = _salmon_code_rows(rws)
    if sorted(c for _, c in code_rows) != sorted(SALMON_BLOCKS):
        raise ValueError(f"{where}: expected one row each for CRC {sorted(SALMON_BLOCKS)}, got {code_rows}")
    blocks = {}
    rounding = _Rounding(years[0])
    mismatch: set[tuple[str, str]] = set()
    for start, code in code_rows:
        species_rows, total = [], None
        for r in rws[start:]:
            sw = [w for w in r if abs(w.x0 - sx) <= 4]
            nums = [w for w in r if sw and w.x0 > sw[0].x1]
            if not sw:
                if any(_is_num(w.text) and w.x0 > sx for w in r):
                    raise ValueError(f"{where}: numbers without a species in {row_text(r)!r}")
                continue
            name = sw[0].text
            cells = _assign(nums, cols, f"{where} CRC {code} {name}")
            if name == "Total":
                total = cells
                break
            if name not in SALMON_SPECIES:
                raise ValueError(f"{where}: unknown species {name!r} in CRC {code}")
            species_rows.append((name, cells))
        if total is None:
            raise ValueError(f"{where}: CRC {code} block has no Total row")
        for name, cells in species_rows + [("Total", total)]:
            if not _check_sum([cells.get(mo) for mo in MONTHS], cells.get("Total"),
                              f"{where} CRC {code} {name} row", rounding):
                mismatch.add((code, name))
        for mo in MONTHS + ["Total"]:
            _check_sum([c.get(mo) for _, c in species_rows], total.get(mo),
                       f"{where} CRC {code} {mo} column", rounding)
        if len({n for n, _ in species_rows}) != len(species_rows):
            raise ValueError(f"{where}: repeated species in CRC {code}")
        blocks[code] = species_rows
    return {"table": table_no, "years": years, "blocks": blocks, "page": page,
            "rounding": rounding.seen, "mismatch": mismatch}


_STURGEON_HEADINGS = ("COLUMBIA RIVER SYSTEMS", "UNKNOWN", "UNKNOWN AREA", "STATEWIDE TOTALS")


def parse_sturgeon(pages: dict[int, list[Word]]) -> dict:
    hits = _title_page(pages, _STURGEON, lambda rws: True)
    if len(hits) != 1:
        raise ValueError(f"expected one sport sturgeon catch table, found {len(hits)}")
    page, rws, ti, m = hits[0]
    years = _years(m, "sturgeon")
    table_no = int(m.group(1))
    where = f"Table {table_no} (page {page})"
    hi, cols = _month_columns(rws, ti + 1, where)
    species_hdr = [w for j in range(ti + 1, hi + 1) for w in rws[j] if w.text == "Species"]
    if len(species_hdr) != 1:
        raise ValueError(f"{where}: Species header not found")
    sx = species_hdr[0].x0
    areas, special = [], {}
    rounding = _Rounding(years[0])
    mismatch: set[tuple[str, str]] = set()
    i = hi + 1
    while i < len(rws):
        r = rws[i]
        text = _norm(row_text(r))
        if text.startswith("Note:"):
            break
        tm = _TITLE_ANY.match(text)
        if tm:
            cm = _STURGEON.fullmatch(text)
            if not cm:
                break
            if cm.groups() != m.groups():
                raise ValueError(f"{where}: continued title {text!r} differs from the first")
            # some years repeat the title and column headers before the Unknown / Statewide rows
            i, cols = _month_columns(rws, i + 1, where)
            i += 1
            continue
        sw = [w for w in r if sx - 8 <= w.x0 <= sx + 12 and w.text in STURGEON_SPECIES]
        label = _norm(" ".join(w.text for w in r if w.x1 < sx - 3))
        if not sw:
            if any(_is_num(w.text) for w in r) or text not in _STURGEON_HEADINGS:
                raise ValueError(f"{where}: unexpected row {row_text(r)!r}")
            i += 1
            continue
        species = sw[0].text
        cells = _assign([w for w in r if w.x0 > sw[0].x1], cols, f"{where} {label!r}")
        if not _check_sum([cells.get(mo) for mo in MONTHS], cells.get("Total"), f"{where} row {label!r}", rounding):
            mismatch.add((label, species))
        if label in ("Total", "Unknown Area Totals", "Statewide Totals"):
            if (label, species) in special:
                raise ValueError(f"{where}: two {label} {species} rows")
            special[(label, species)] = cells
        else:
            if special:
                raise ValueError(f"{where}: area row {label!r} after the totals")
            areas.append((label, species, cells))
        i += 1
    if not areas:
        raise ValueError(f"{where}: no area rows")
    if len({(a, s) for a, s, _ in areas}) != len(areas):
        raise ValueError(f"{where}: repeated area row")
    for species in {s for _, s, _ in areas}:
        tot = special.get(("Total", species))
        if tot is None:
            raise ValueError(f"{where}: no Total {species} row")
        for mo in MONTHS + ["Total"]:
            _check_sum([c.get(mo) for _, s, c in areas if s == species], tot.get(mo),
                       f"{where} {species} {mo}", rounding)
        state = special.get(("Statewide Totals", species))
        if state is not None:
            unk = special.get(("Unknown Area Totals", species), {})
            for mo in MONTHS + ["Total"]:
                _check_sum([tot.get(mo), unk.get(mo)], state.get(mo), f"{where} statewide {species} {mo}", rounding)
    return {"table": table_no, "years": years, "areas": areas, "page": page,
            "rounding": rounding.seen, "mismatch": mismatch}


def _steelhead_block_page(rws: list[list[Word]]) -> bool:
    return any(_SECTION.search(_norm(row_text(r))) for r in rws)


def parse_steelhead(pages: dict[int, list[Word]]) -> dict:
    """The ``Columbia R. Mainstem`` block of the steelhead table (sections ``Columbia R NN:``
    with a CRC code, then ``Columbia R. Mainstem Totals``); it may run over a page break."""
    hits = _title_page(pages, _STEELHEAD, _steelhead_block_page)
    if not hits:
        raise ValueError("steelhead table page with the Columbia R. Mainstem block not found")
    if [h[0] for h in hits] != list(range(hits[0][0], hits[0][0] + len(hits))) or len(hits) > 2:
        raise ValueError(f"steelhead Columbia R. Mainstem block on unexpected pages {[h[0] for h in hits]}")
    if len({h[3].groups() for h in hits}) != 1:
        raise ValueError("steelhead table titles differ between pages")
    m = hits[0][3]
    years = _years(m, "steelhead")
    table_no = int(m.group(1))
    entries, totals, current = [], {}, None
    rounding = _Rounding(years[0])
    in_block = done = False
    for page, rws, ti, _m in hits:
        if done:
            raise ValueError(f"Table {table_no}: Columbia R sections on page {page} after the Mainstem Totals")
        where = f"Table {table_no} (page {page})"
        hi, cols = _month_columns(rws, ti + 1, where)
        hdr = {w.text: w for j in range(ti + 1, hi + 1) for w in rws[j] if w.text in ("Code", "Run", "Race")}
        if set(hdr) not in ({"Code", "Run"}, {"Code", "Race"}):   # 2021 heads the S/W column "Race"
            raise ValueError(f"{where}: Code and Run headers not found")
        code_x, run_x = hdr["Code"], hdr.get("Run") or hdr["Race"]
        starts = [a.x0 for r in rws[hi + 1:] for a, b, c in zip(r, r[1:], r[2:])
                  if a.text == "Columbia" and b.text == "R" and re.fullmatch(r"\d{2}:", c.text)]
        if not starts or max(starts) - min(starts) > 2:
            raise ValueError(f"{where}: Columbia R section names are not in one column")
        area_x0 = min(starts) - 2
        current = None
        for r in rws[hi + 1:]:
            code = [w for w in r if code_x.x0 - 4 <= w.x0 and w.x1 <= code_x.x1 + 4 and re.fullmatch(r"\d{3}", w.text)]
            run = [w for w in r if run_x.x0 - 4 <= w.x0 and w.x1 <= run_x.x1 + 4 and w.text in STEELHEAD_RUNS]
            area_words = [w for w in r if area_x0 <= w.x0 < code_x.x0 - 4]
            area_text = _norm(" ".join(w.text for w in area_words))
            text = _norm(row_text(r))
            sec = _SECTION.match(area_text)
            if totals:   # after the first Mainstem Totals row: its other run, the wrapped word "Totals", then the end
                if run and not code and not area_text:
                    pass
                elif not run and area_text == "Totals":
                    continue
                else:
                    done = True
                    break
            elif not in_block:
                if not (sec and code and run):
                    continue
                in_block = True
            if not run:
                if any(_is_num(w.text) for w in r if w.x0 > run_x.x1):
                    raise ValueError(f"{where}: numbers without a run in {text!r}")
                if current is not None and area_words:
                    current["name"].extend(w.text for w in area_words)
                continue
            cells = _assign([w for w in r if w.x0 > run[0].x1], cols, f"{where} {text[:40]!r}")
            exact = _check_sum([cells.get(mo) for mo in MONTHS], cells.get("Total"),
                               f"{where} row {text[:40]!r}", rounding)
            if code:
                if not sec:
                    raise ValueError(f"{where}: CRC {code[0].text} row is not a Columbia R section: {text!r}")
                current = {"code": code[0].text, "section": sec.group(1), "name": area_text.split(),
                           "runs": {}, "mismatch": set()}
                entries.append(current)
            elif area_text.startswith("Columbia R. Mainstem") or totals:
                current = None
                if run[0].text in totals:
                    raise ValueError(f"{where}: two Mainstem Totals rows for run {run[0].text}")
                totals[run[0].text] = cells
                continue
            elif current is None or area_text:
                raise ValueError(f"{where}: run row with no section: {text!r}")
            if run[0].text in current["runs"]:
                raise ValueError(f"{where}: repeated run {run[0].text} in CRC {current['code']}")
            current["runs"][run[0].text] = cells
            if not exact:
                current["mismatch"].add(run[0].text)
    where = f"Table {table_no} (pages {[h[0] for h in hits]})"
    if not entries or not totals:
        raise ValueError(f"{where}: Columbia R. Mainstem rows or Totals not found")
    if len({e["code"] for e in entries}) != len(entries):
        raise ValueError(f"{where}: repeated CRC code in the Columbia R. Mainstem block")
    for run, tot in totals.items():
        for mo in MONTHS + ["Total"]:
            _check_sum([e["runs"][run].get(mo) for e in entries if run in e["runs"]], tot.get(mo),
                       f"{where} Mainstem {run} {mo}", rounding)
    for run in STEELHEAD_RUNS:
        if run not in totals and any(run in e["runs"] for e in entries):
            raise ValueError(f"{where}: no Mainstem Totals row for run {run}")
    for e in entries:
        e["name"] = " ".join(e["name"])
    return {"table": table_no, "years": years, "sections": entries, "page": hits[0][0],
            "pages": [h[0] for h in hits], "rounding": rounding.seen}


# ---------------------------------------------------------------- annual salmon by area (Table 4)

ANNUAL_COLUMNS = ["Total", "Freshwater", "Unknown", "Area 1", "Area 1A", "Area 2", "Area 2-1", "Area 2-2",
                  "Area 3", "Area 4", "Area 5", "Area 6", "Area 7", "Area 8", "Area 8-1", "Area 8-2",
                  "Area 9", "Area 10", "Area 11", "Area 12", "Area 13"]
_ANNUAL_HEAD = {"Fresh-": "Freshwater", "Un-": "Unknown"}   # printed "Fresh-/water", "Un-/known" over two lines
_ANNUAL_NOTES = ("Prior to 1999, sport salmon estimates were based on calendar years",
                 "In 1999, the sport estimates cover January 1, 1999 - March 31, 2000",
                 "Starting in 2000, sport salmon estimates are based on the fishing license year")


def _annual_page(rws: list[list[Word]]) -> bool:
    """A page whose only table title is "Annual Sport Salmon Catch <first>-<last>" (the report
    prints the table a second time underneath the next table; that copy is not read)."""
    titles = [_norm(row_text(r)) for r in rws if _TITLE_ANY.match(row_text(r))]
    return len(titles) == 1 and _ANNUAL.fullmatch(titles[0]) is not None


def _annual_period(year: int) -> tuple[date, date, str]:
    """Period a Table 4 row covers, from the table's own note (checked to be on the page)."""
    if year < 1999:
        return date(year, 1, 1), date(year, 12, 31), "calendar_year"
    if year == 1999:
        return date(1999, 1, 1), date(2000, 3, 31), "jan_1999_to_mar_2000"
    return date(year, 4, 1), date(year + 1, 3, 31), "license_year"


def parse_annual(pages: dict[int, list[Word]]) -> dict:
    """"Annual Sport Salmon Catch" by year and area (2020 report: Table 4, 1971-2020).

    Returns ``rows`` [(year, {column: cell text})] and ``skipped`` [(year, reason)]: a year row
    whose printed areas do not add to its printed Total is skipped, not stored.
    """
    hits = [(n, rows(pages[n])) for n in sorted(pages) if _annual_page(rows(pages[n]))]
    if len(hits) != 1:
        raise ValueError(f"expected one Annual Sport Salmon Catch page, found {len(hits)}")
    page, rws = hits[0]
    ti = next(i for i, r in enumerate(rws) if _TITLE_ANY.match(row_text(r)))
    m = _ANNUAL.fullmatch(_norm(row_text(rws[ti])))
    table_no, y_first, y_last = int(m.group(1)), int(m.group(2)), int(m.group(3))
    where = f"Table {table_no} (page {page})"
    year_rows = [(i, r) for i, r in enumerate(rws) if i > ti and re.fullmatch(r"(19|20)\d{2}", r[0].text)]
    if not year_rows or [int(r[0].text) for _, r in year_rows] != list(range(y_first, y_last + 1)):
        raise ValueError(f"{where}: year rows are not {y_first}..{y_last} in order")
    if [i for i, _ in year_rows] != list(range(year_rows[0][0], year_rows[-1][0] + 1)):
        raise ValueError(f"{where}: other rows between the year rows")
    tail = _norm(" ".join(row_text(r) for r in rws[year_rows[-1][0] + 1:]))
    for sentence in _ANNUAL_NOTES:
        if sentence not in tail:
            raise ValueError(f"{where}: note on the year basis not found ({sentence[:40]!r}...)")
    year_x1 = max(r[0].x1 for _, r in year_rows)
    # numbers are right-aligned in 21 columns; the headers are centred, so the column edges come
    # from the numbers and each header must sit inside its column
    edges: list[list[float]] = []
    for x1 in sorted(w.x1 for _, r in year_rows for w in r[1:]):
        if edges and x1 - edges[-1][-1] <= 8:
            edges[-1].append(x1)
        else:
            edges.append([x1])
    if len(edges) != len(ANNUAL_COLUMNS) or any(e[-1] - e[0] > ALIGN_TOL for e in edges):
        raise ValueError(f"{where}: expected {len(ANNUAL_COLUMNS)} right-aligned columns, found {len(edges)}")
    right = [e[-1] for e in edges]
    head = sorted((w for r in rws[ti + 1:year_rows[0][0]] for w in r if w.x0 > year_x1), key=lambda w: w.x0)
    names: dict[int, list[Word]] = {}
    for w in head:
        mid = (w.x0 + w.x1) / 2
        k = next((k for k, edge in enumerate(right) if mid <= edge + 1), None)
        if k is None or (k and mid <= right[k - 1]):
            raise ValueError(f"{where}: header word {w.text!r} is over no column")
        names.setdefault(k, []).append(w)
    labels = []
    for k in range(len(right)):
        ws = sorted(names.get(k, []), key=lambda w: -w.y)   # top line first
        text = [w.text for w in ws]
        if text and text[0] in _ANNUAL_HEAD and "".join(text).replace("-", "").lower() == _ANNUAL_HEAD[text[0]].lower():
            labels.append(_ANNUAL_HEAD[text[0]])
        else:
            labels.append(" ".join(text))
    if labels != ANNUAL_COLUMNS:
        raise ValueError(f"{where}: column headers are {labels}, expected {ANNUAL_COLUMNS}")
    cols = dict(zip(ANNUAL_COLUMNS, right))
    data, skipped = [], []
    for _, r in year_rows:
        year = int(r[0].text)
        cells: dict[str, str] = {}
        for w in r[1:]:
            if not (_is_num(w.text) or w.text == "Closed"):
                raise ValueError(f"{where} {year}: unexpected cell {w.text!r}")
            name, edge = min(cols.items(), key=lambda kv: abs(kv[1] - w.x1))
            if abs(edge - w.x1) > ALIGN_TOL or name in cells:
                raise ValueError(f"{where} {year}: cell {w.text!r} at x={w.x1:.1f} is under no single column")
            cells[name] = w.text
        total = cells.get("Total")
        parts = [_num(v) for k, v in cells.items() if k != "Total" and v != "Closed"]
        if total is None or total == "Closed":
            skipped.append((year, "no printed Total"))
        elif abs(sum(parts) - _num(total)) > 1e-9:
            skipped.append((year, f"printed areas add to {sum(parts):,.0f}, printed Total {total}"))
        else:
            data.append((year, cells))
    return {"table": table_no, "years": (y_first, y_last), "rows": data, "skipped": skipped, "page": page}


# ---------------------------------------------------------------- the source

SPLIT_SECTIONS = {"09"}   # section 09 is printed as up to three reaches (steelhead CRC 534, 535, 536)


def _section_station(section: str, name: str) -> str:
    """Station id of a ``Columbia R NN: ...`` row, shared by the sturgeon and steelhead tables.
    A section printed as several reaches gets one id per printed reach name."""
    if section == "01":
        return "columbia_r_01_buoy10"
    return _slug(name) if section in SPLIT_SECTIONS else f"columbia_r_{section}"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _annual_station(column: str) -> str:
    return "annual_salmon_" + _slug(column)


class WdfwCrc:
    source_id = SOURCE_ID
    title = "WDFW Washington State Sport Catch Report: Columbia estuary / Area 1 tables (PDF)"
    max_chunk_days = 36600   # one plan per run: each report PDF is requested once
    update_overlap_days = 400

    def plan(self, start: date, end: date, fetch) -> list[Request]:
        """Fetch each listed publication page whose rows can fall in the window (archived like
        any response), discover its PDF link and request it. A report's rows lie in its
        April-March license year (``parse_pages`` raises on a weekly row before April 1); the
        ``ANNUAL_REPORT`` one also has every year of its annual table."""
        out = []
        for year, page_url in sorted(PUBLICATIONS.items()):
            first = date(ANNUAL_FIRST_YEAR, 1, 1) if year == ANNUAL_REPORT else date(year, 4, 1)
            if first > end or date(year + 1, 3, 31) < start:
                continue
            page = fetch.get(Request(page_url, None, dataset="publication_page"))
            pdf = discover_pdf(page.content.decode("utf-8", errors="replace"), page.final_url or page_url, year)
            out.append(Request(pdf, None, dataset=DATASET, station_id=None,
                               context={"start": start.isoformat(), "end": end.isoformat(),
                                        "report_year": year, "page_url": page_url}))
        return out

    def parse(self, payload: RawPayload) -> ParseResult:
        return self.parse_pages(extract_pages(payload.content), payload.request.context, payload.sha256)

    def parse_pages(self, pages: dict[int, list[Word]], ctx: dict, sha256: str | None) -> ParseResult:
        start, end = date.fromisoformat(ctx["start"]), date.fromisoformat(ctx["end"])
        weekly = {key: parse_weekly(pages, key) for key in WEEKLY_TABLES}
        year = weekly["ocean"]["year"]   # report year as printed in the table titles
        if ctx.get("report_year") is not None and year != ctx["report_year"]:
            raise ValueError(f"PDF is the {year} report, expected {ctx['report_year']}")
        if year not in PUBLICATIONS:
            raise ValueError(f"the {year} report's layout has not been checked; it is not parsed")
        obs: list[Observation] = []
        stations: dict[str, Station] = {}
        skipped: list[str] = []
        rounding: list[str] = []

        def station(sid: str, name: str, **extra) -> None:
            stations.setdefault(sid, Station(SOURCE_ID, sid, name, None, None, horizontal_datum=None,
                                             extra={"publication": ctx.get("page_url"), **extra}))

        def add(dataset, sid, day, basis, variable, aggregation, cell, qualifier, flag=None):
            if not (start <= day <= end):
                return
            null = None if cell is not None else "blank"
            if cell == "Closed":
                cell_value, null = None, "fishery_closed"
            else:
                cell_value = _num(cell) if cell is not None else None
            value, unit = to_canonical(variable, cell_value, "count")
            obs.append(Observation(
                source_id=SOURCE_ID, dataset=dataset, station_id=sid,
                timestamp_utc=f"{day.isoformat()}T00:00:00Z", time_basis=basis, variable=variable,
                aggregation=aggregation, value=value, unit=unit,
                original_value=cell if cell is not None else "", original_unit="count",
                quality_flag=null or flag, qualifier=qualifier, raw_sha256=sha256))

        for key, t in weekly.items():
            if t["year"] != year:
                raise ValueError(f"Table {t['table']} year {t['year']} is not the report year {year}")
            rounding += t["rounding"]
            skipped += [f"Table {t['table']} row {d['label']!r}: {d['why']}" for d in t["skipped"]]
            station(t["station"], WEEKLY_TABLES[key][2])
            for d in t["rows"]:
                if not (date(year, 4, 1) <= d["first"] and d["last"] <= date(year + 1, 3, 31)):
                    raise ValueError(f"Table {t['table']} row {d['label']!r} is outside the {year} license year")
                period = f"period={d['first'].isoformat()}/{d['last'].isoformat()}"
                if d["kind"] == "week":
                    basis, agg, q = LOCAL_STAT_WEEK, "stat_week_estimate", f"{period}; week_ending={d['last']}"
                else:
                    basis, agg, q = LOCAL_PERIOD, "period_estimate", period
                q = f"{q}; report={year}; table={t['table']}"
                for col, var in [*WEEKLY_SPECIES.items(), ("total", "est_salmon_retained"),
                                 ("trips", "est_angler_trips")]:
                    mis = d["mismatch"] and col != "trips"
                    add("salmon_area1_weekly", t["station"], d["first"], basis, var, agg, d["cells"].get(col),
                        q + (f"; printed_row_total={d['cells'].get('total')}" if mis else ""),
                        ROW_MISMATCH if mis else None)

        t = parse_salmon_monthly(pages)
        rounding += t["rounding"]
        ly = f"{t['years'][0]}-{t['years'][1]}"
        if t["years"][0] != year:
            raise ValueError(f"salmon table license year {ly} does not start in report year {year}")
        for code, species_rows in t["blocks"].items():
            sid, name = SALMON_BLOCKS[code]
            station(sid, name)
            for sp, cells in species_rows:
                mis = (code, sp) in t["mismatch"]
                for mo in MONTHS:
                    add("freshwater_salmon_monthly", sid, _month_date(mo, t["years"]), LOCAL_STAT_MONTH,
                        SALMON_SPECIES[sp], "stat_month_estimate", cells.get(mo),
                        f"stat_month={mo}; license_year={ly}; crc={code}; report={year}; table={t['table']}"
                        + (f"; printed_row_total={cells.get('Total')}" if mis else ""),
                        ROW_MISMATCH if mis else None)

        t = parse_sturgeon(pages)
        rounding += t["rounding"]
        ly = f"{t['years'][0]}-{t['years'][1]}"
        if t["years"][0] != year:
            raise ValueError(f"sturgeon table license year {ly} does not start in report year {year}")
        for label, sp, cells in t["areas"]:
            sec = _SECTION.match(label)
            sid = _section_station(sec.group(1), label) if sec else _slug(label)
            station(sid, label)
            mis = (label, sp) in t["mismatch"]
            for mo in MONTHS:
                add("sturgeon_monthly", sid, _month_date(mo, t["years"]), LOCAL_MONTH,
                    STURGEON_SPECIES[sp], "calendar_month_estimate", cells.get(mo),
                    f"license_year={ly}; report={year}; table={t['table']}"
                    + (f"; printed_row_total={cells.get('Total')}" if mis else ""),
                    ROW_MISMATCH if mis else None)

        t = parse_steelhead(pages)
        rounding += t["rounding"]
        ly = f"{t['years'][0]}-{t['years'][1]}"
        if t["years"][0] != year:
            raise ValueError(f"steelhead table license year {ly} does not start in report year {year}")
        for e in t["sections"]:
            sid = _section_station(e["section"], e["name"])
            station(sid, e["name"])
            for run, cells in e["runs"].items():
                mis = run in e["mismatch"]
                for mo in MONTHS:
                    add("steelhead_monthly", sid, _month_date(mo, t["years"]), LOCAL_MONTH,
                        STEELHEAD_RUNS[run], "calendar_month_estimate", cells.get(mo),
                        f"license_year={ly}; crc={e['code']}; report={year}; table={t['table']}"
                        + (f"; printed_row_total={cells.get('Total')}" if mis else ""),
                        ROW_MISMATCH if mis else None)

        if year == ANNUAL_REPORT:
            t = parse_annual(pages)
            if t["years"] != (ANNUAL_FIRST_YEAR, year):
                raise ValueError(f"annual salmon table covers {t['years']}, expected {ANNUAL_FIRST_YEAR}-{year}")
            skipped += [f"Table {t['table']} year {y}: {why}" for y, why in t["skipped"]]
            title = f"Annual Sport Salmon Catch {t['years'][0]}-{t['years'][1]}"
            for column in ANNUAL_COLUMNS:
                station(_annual_station(column), f"{column} (column of Table {t['table']}, {title})",
                        table=t["table"], column=column)
            for y, cells in t["rows"]:
                first, last, basis = _annual_period(y)
                for column in ANNUAL_COLUMNS:
                    add(ANNUAL_DATASET, _annual_station(column), first, LOCAL_PERIOD, "est_salmon_retained",
                        "annual_estimate", cells.get(column),
                        f"period={first.isoformat()}/{last.isoformat()}; year={y}; year_basis={basis}; "
                        f"column={column}; report={year}; table={t['table']}")

        missing = sorted(KNOWN_ROUNDING.get(year, frozenset()) - set(rounding))
        if missing:
            raise ValueError(f"{year} report: listed rounding differences not found (recheck "
                             f"KNOWN_ROUNDING): {missing}")
        notes = []
        if skipped:
            notes.append(f"{len(skipped)} printed row(s) skipped, not stored: " + " | ".join(skipped))
        if rounding:
            notes.append(f"{len(rounding)} printed total(s) differ from their printed parts by rounding "
                         f"(at most {ROUND_MAX:g}, all listed in KNOWN_ROUNDING); rows whose own total "
                         f"differs are flagged {ROW_MISMATCH}")
        if not obs:
            notes.insert(0, f"{year} report has no rows in this window")
        used = {o.station_id for o in obs}
        return ParseResult(obs, [st for sid, st in stations.items() if sid in used] if obs else [],
                           note="; ".join(notes) or None)
