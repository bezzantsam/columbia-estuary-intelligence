"""WDFW Washington State Sport Catch Report (catch record card and creel estimates), PDF.

Publication page: https://wdfw.wa.gov/publications/02326 ("2020 Washington State
Sport Catch Report", published July 2022, 79 pages, Kraig and Scalici). The PDF
is discovered from the page's own links (``/sites/default/files/publications/
02326/...pdf``); no PDF URL is built. Only publication pages listed in
``PUBLICATIONS`` are used: other years' reports have their own publication
numbers, which have not been verified, so none are guessed. Captured
2026-12-20 on a GitHub runner (this repository's build machine cannot reach
wdfw.wa.gov); the PDF has a real text layer (no OCR is used).

What is parsed (Columbia River estuary and adjacent ocean), each table found by
its title text, not its number:

* ``Sport Salmon Catch, Area 1 - Ilwaco: Ocean`` and ``... Area 1 - Ilwaco:
  River (Buoy 10)`` (2020: Tables 6, 7) -> dataset ``salmon_area1_weekly``:
  estimated Chinook/Coho/Pink/Sockeye/Chum, total salmon and angler trips per
  statistical week ("Week Ending" a Sunday) or printed multi-week period
  ("Sep 28-Oct 31"). Salmon-per-trip is derived and only checked.
* ``Freshwater Salmon Sport Catch by Area and Month`` (2020: Table 23), only the
  catch-record-card blocks ``519`` (Buoy 10 line to Rocky Pt.-Tongue Pt. line,
  "Area 1A") and ``521`` (Columbia below Bonneville) -> ``freshwater_salmon_monthly``.
  The months are WDFW *statistical* months: in 2020 the Buoy 10 block's Aug /
  Sep / Oct Chinook (4,196 / 352 / 3) equal Table 7's weeks ending Aug 16-30 /
  Sep 6-27 / the Sep 28-Oct 31 period, and the report's Methods say salmon use
  statistical weeks or months.
* ``Sport Sturgeon Catch, by Area and Month`` (2020: Table 27) -> ``sturgeon_monthly``:
  every catch-area row (Columbia R 02 Tongue Pt.-Longview ... R 16, Cowlitz).
  Calendar months (Methods: "Calendar months are used for steelhead, sturgeon").
* ``Steelhead Sport Catch, by Area and Month`` (2020: Table 31), the
  ``Columbia R. Mainstem`` block (sections R 01 Buoy 10 to Tongue Pt. through
  R 14), summer (S) and winter (W) run rows -> ``steelhead_monthly``. Calendar months.

How cells are read: pypdf's plain text drops blank cells, so a row like
``4,196 352 3 4,551`` cannot be placed in months. ``pdf_words.page_words`` gives
each word's x position from the text layer; numbers are right-aligned under
their column headers, so each number goes to the header whose right edge is
within ``ALIGN_TOL`` points of its own (else the parse raises).

Checks (any failure raises; nothing is guessed):
* weekly rows: species add to Total Salmon; every column adds to the printed
  Total row; salmon-per-trip matches total/trips to 0.01; Week Ending is a Sunday;
  the Year column equals the title year.
* monthly rows: months add to the row Total; species/area rows add to the
  printed Total (salmon block Total, sturgeon ``Total``, steelhead ``Mainstem
  Totals`` per run) month by month; sturgeon Statewide = Total + Unknown Area.

Storage rules: blank cells are NULL with flag ``blank`` (never zero), including
species columns that are blank all season; ``original_value`` is the cell text
as printed. Printed totals (row Total columns, Total rows) are used only for the
checks, not stored. ``Unknown Area`` sturgeon and non-Columbia rows are not
stored. All figures are WDFW harvest *estimates* (kept fish): creel-survey
estimates for Area 1 and the Columbia below Bonneville (salmon) and up to McNary
Dam (sturgeon); catch record card estimates elsewhere. Monthly salmon, sturgeon
and steelhead belong to the April-March license year in the title (2020-2021).

Dates are local calendar dates written as ``YYYY-MM-DDT00:00:00Z`` labels (see
``time_basis``). No coordinates are printed; stations are WDFW catch areas.
Needs the optional ``pypdf`` dependency (``pip install .[pdf]``).
"""
from __future__ import annotations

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
# report year -> publication page (verified 2026-12-20); add others only after checking them
PUBLICATIONS = {2020: "https://wdfw.wa.gov/publications/02326"}
ALIGN_TOL = 6.0   # points between a number's right edge and its header's right edge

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
SALMON_SPECIES = {**WEEKLY_SPECIES, "Jackchin": "est_chinook_jack_retained",
                  "Jackcoho": "est_coho_jack_retained"}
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
_SALMON_MONTHLY = re.compile(r"Table (\d+)\. (\d{4})-(\d{4}) Freshwater Salmon Sport Catch,? by Area and Month")
_STURGEON = re.compile(r"Table (\d+)\. (\d{4})-(\d{4}) Sport Sturgeon Catch,? by Area and Month")
_STEELHEAD = re.compile(r"Table (\d+)\. (\d{4})-(\d{4}) Steelhead Sport Catch,? by Area and Month")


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
        elif any(_SALMON_MONTHLY.search(t) for t in texts) and _find_code_rows(rows(words), SALMON_BLOCKS):
            keep[n] = words
        elif any(_STURGEON.search(t) for t in texts):
            keep[n] = words
        elif any(_STEELHEAD.search(t) for t in texts) and any(t.startswith("Columbia R. Mainstem") for t in texts):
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


def _check_sum(parts: list[str | None], total: str | None, where: str) -> None:
    got = sum(_num(p) for p in parts if p is not None)
    want = _num(total) if total is not None else 0.0
    if abs(got - want) > 1e-9:
        raise ValueError(f"{where}: cells sum to {got:g}, printed total {want:g}")


def _find_code_rows(rws: list[list[Word]], codes) -> list[tuple[int, str]]:
    hits = []
    for i, r in enumerate(rws):
        for w in r:
            if w.text in codes and 200 <= w.x0 <= 320:   # CRC code column, left of the species/run column
                hits.append((i, w.text))
    return hits


def _month_columns(rws: list[list[Word]], start: int, where: str) -> tuple[int, dict[str, float], float]:
    """Index of the month header row at/after ``start``, {month or Total: right edge}, Species-col x."""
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
            return i, cols, 0.0
    raise ValueError(f"{where}: month header row (Apr ... Mar) not found")


def _month_date(month: str, years: tuple[int, int]) -> date:
    m = _MONTH_NO[month]
    return date(years[0] if m >= 4 else years[1], m, 1)


# ---------------------------------------------------------------- weekly Area 1 tables

def parse_weekly(pages: dict[int, list[Word]], key: str) -> dict:
    """Parse the Area 1 Ocean ('ocean') or Buoy 10 ('buoy10') weekly table."""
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
    # header: species row and the lower row with 'Ending', 'Salmon' (Total Salmon), 'Trips', 'Trip'
    sp = [i for i, r in enumerate(body) if all(s in [w.text for w in r] for s in WEEKLY_SPECIES)]
    low = [i for i, r in enumerate(body) if {"Ending", "Trips", "Trip"} <= {w.text for w in r}]
    if len(sp) != 1 or len(low) != 1:
        raise ValueError(f"{where}: header rows not as expected")
    year_hdr = [w for r in body[:low[0] + 1] for w in r if w.text == "Year"]
    if len(year_hdr) != 1:
        raise ValueError(f"{where}: Year header not found")
    year_x0 = year_hdr[0].x0
    cols = {w.text: w.x1 for w in body[sp[0]] if w.text in WEEKLY_SPECIES}
    lw = {w.text: w for w in body[low[0]]}
    salmon = [w for w in body[low[0]] if w.text == "Salmon" and w.x1 < lw["Trips"].x0]
    if len(salmon) != 1:
        raise ValueError(f"{where}: Total Salmon header not found")
    cols.update({"total": salmon[0].x1, "trips": lw["Trips"].x1, "rate": lw["Trip"].x1})
    data, total_row = [], None
    for r in body[max(sp[0], low[0]) + 1:]:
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
        if int(rest[0].text) != year:
            raise ValueError(f"{where}: row year {rest[0].text} differs from title year {year}")
        cells = _assign(rest[1:], cols, f"{where} row {label!r}")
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
    if total_row is None or not data:
        raise ValueError(f"{where}: Total row or week rows missing")
    for d in data:
        c = d["cells"]
        if c:
            _check_sum([c.get(s) for s in WEEKLY_SPECIES], c.get("total"), f"{where} row {d['label']!r} species")
            if c.get("rate") is not None:
                if not c.get("trips") or abs(round(_num(c["total"]) / _num(c["trips"]), 2) - _num(c["rate"])) > 0.011:
                    raise ValueError(f"{where} row {d['label']!r}: salmon per trip does not match")
    for col in list(WEEKLY_SPECIES) + ["total", "trips"]:
        _check_sum([d["cells"].get(col) for d in data], total_row.get(col), f"{where} column {col}")
    _check_sum([total_row.get(s) for s in WEEKLY_SPECIES], total_row.get("total"), f"{where} Total row")
    periods = [(d["first"], d["last"]) for d in data]
    if periods != sorted(periods) or any(a[1] >= b[0] for a, b in zip(periods, periods[1:])):
        raise ValueError(f"{where}: weeks overlap or are out of order")
    return {"table": table_no, "year": year, "station": station, "rows": data, "page": page}


# ---------------------------------------------------------------- monthly tables

def _title_page(pages, pattern, need) -> list[tuple[int, list[list[Word]], int, re.Match]]:
    out = []
    for n, words in pages.items():
        rws = rows(words)
        for i, r in enumerate(rws):
            m = pattern.match(_norm(row_text(r)))
            if m and need(rws):
                out.append((n, rws, i, m))
    return out


def _years(m: re.Match, where: str) -> tuple[int, int]:
    y1, y2 = int(m.group(2)), int(m.group(3))
    if y2 != y1 + 1:
        raise ValueError(f"{where}: license year {y1}-{y2} is not consecutive")
    return y1, y2


def parse_salmon_monthly(pages: dict[int, list[Word]]) -> dict:
    """Table 23 blocks 519 (Buoy 10) and 521 (Columbia below Bonneville)."""
    hits = _title_page(pages, _SALMON_MONTHLY, lambda rws: _find_code_rows(rws, SALMON_BLOCKS))
    if len(hits) != 1:
        raise ValueError(f"expected one freshwater salmon table page with CRC 519/521, found {len(hits)}")
    page, rws, ti, m = hits[0]
    years = _years(m, "salmon monthly")
    table_no = int(m.group(1))
    where = f"Table {table_no} (page {page})"
    hi, cols, _ = _month_columns(rws, ti + 1, where)
    species_hdr = [w for j in range(ti + 1, hi + 1) for w in rws[j] if w.text == "Species"]
    if len(species_hdr) != 1:
        raise ValueError(f"{where}: Species header not found")
    sx = species_hdr[0].x0
    code_rows = _find_code_rows(rws, SALMON_BLOCKS)
    if sorted(c for _, c in code_rows) != sorted(SALMON_BLOCKS):
        raise ValueError(f"{where}: expected one row each for CRC {sorted(SALMON_BLOCKS)}, got {code_rows}")
    blocks = {}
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
            _check_sum([cells.get(mo) for mo in MONTHS], cells.get("Total"), f"{where} CRC {code} {name} row")
        for mo in MONTHS + ["Total"]:
            _check_sum([c.get(mo) for _, c in species_rows], total.get(mo), f"{where} CRC {code} {mo} column")
        if len({n for n, _ in species_rows}) != len(species_rows):
            raise ValueError(f"{where}: repeated species in CRC {code}")
        blocks[code] = species_rows
    return {"table": table_no, "years": years, "blocks": blocks, "page": page}


def parse_sturgeon(pages: dict[int, list[Word]]) -> dict:
    hits = _title_page(pages, _STURGEON, lambda rws: True)
    if len(hits) != 1:
        raise ValueError(f"expected one sport sturgeon catch table, found {len(hits)}")
    page, rws, ti, m = hits[0]
    years = _years(m, "sturgeon")
    table_no = int(m.group(1))
    where = f"Table {table_no} (page {page})"
    hi, cols, _ = _month_columns(rws, ti + 1, where)
    species_hdr = [w for j in range(ti + 1, hi + 1) for w in rws[j] if w.text == "Species"]
    if len(species_hdr) != 1:
        raise ValueError(f"{where}: Species header not found")
    sx = species_hdr[0].x0
    areas, special = [], {}
    for r in rws[hi + 1:]:
        if _TITLE_ANY.match(row_text(r)):
            break
        sw = [w for w in r if sx - 8 <= w.x0 <= sx + 12 and w.text in STURGEON_SPECIES]
        label = _norm(" ".join(w.text for w in r if w.x1 < sx - 3))
        if not sw:
            if any(_is_num(w.text) for w in r if w.x0 > sx) or label not in (
                    "COLUMBIA RIVER SYSTEMS", "UNKNOWN AREA", "STATEWIDE TOTALS"):
                raise ValueError(f"{where}: unexpected row {row_text(r)!r}")
            continue
        species = sw[0].text
        cells = _assign([w for w in r if w.x0 > sw[0].x1], cols, f"{where} {label!r}")
        _check_sum([cells.get(mo) for mo in MONTHS], cells.get("Total"), f"{where} row {label!r}")
        if label in ("Total", "Unknown Area Totals", "Statewide Totals"):
            if (label, species) in special:
                raise ValueError(f"{where}: two {label} {species} rows")
            special[(label, species)] = cells
        else:
            if special:
                raise ValueError(f"{where}: area row {label!r} after the totals")
            areas.append((label, species, cells))
    if not areas:
        raise ValueError(f"{where}: no area rows")
    for species in {s for _, s, _ in areas}:
        tot = special.get(("Total", species))
        if tot is None:
            raise ValueError(f"{where}: no Total {species} row")
        for mo in MONTHS + ["Total"]:
            _check_sum([c.get(mo) for _, s, c in areas if s == species], tot.get(mo), f"{where} {species} {mo}")
        state = special.get(("Statewide Totals", species))
        if state is not None:
            unk = special.get(("Unknown Area Totals", species), {})
            for mo in MONTHS + ["Total"]:
                _check_sum([tot.get(mo), unk.get(mo)], state.get(mo), f"{where} statewide {species} {mo}")
    return {"table": table_no, "years": years, "areas": areas, "page": page}


def parse_steelhead(pages: dict[int, list[Word]]) -> dict:
    hits = _title_page(pages, _STEELHEAD,
                       lambda rws: any(_norm(row_text(r)).startswith("Columbia R. Mainstem") for r in rws))
    if len(hits) != 1:
        raise ValueError(f"expected one steelhead table page with the Columbia R. Mainstem block, found {len(hits)}")
    page, rws, ti, m = hits[0]
    years = _years(m, "steelhead")
    table_no = int(m.group(1))
    where = f"Table {table_no} (page {page})"
    hi, cols, _ = _month_columns(rws, ti + 1, where)
    hdr = {w.text: w for j in range(ti + 1, hi + 1) for w in rws[j] if w.text in ("Area", "Code", "Run")}
    if set(hdr) != {"Area", "Code", "Run"}:
        raise ValueError(f"{where}: Area/Code/Run headers not found")
    area_x0, code_x, run_x = hdr["Area"].x0 - 50, hdr["Code"], hdr["Run"]
    entries, totals, current = [], {}, None
    in_block = done = False
    for r in rws[hi + 1:]:
        if done:
            break
        code = [w for w in r if code_x.x0 - 4 <= w.x0 and w.x1 <= code_x.x1 + 4 and re.fullmatch(r"\d{3}", w.text)]
        run = [w for w in r if run_x.x0 - 4 <= w.x0 and w.x1 <= run_x.x1 + 4 and w.text in STEELHEAD_RUNS]
        area_words = [w for w in r if area_x0 <= w.x0 < code_x.x0 - 4]
        text = _norm(row_text(r))
        if not in_block:
            if not text.startswith("Columbia R. Mainstem"):
                continue
            in_block = True
        nums = [w for w in r if run and w.x0 > run[0].x1]
        if not run:
            if any(_is_num(w.text) for w in r if w.x0 > run_x.x1):
                raise ValueError(f"{where}: numbers without a run in {text!r}")
            if current is not None and area_words:
                current["name"].extend(w.text for w in area_words)
            continue
        cells = _assign(nums, cols, f"{where} {text[:40]!r}")
        _check_sum([cells.get(mo) for mo in MONTHS], cells.get("Total"), f"{where} row {text[:40]!r}")
        area_text = _norm(" ".join(w.text for w in area_words))
        if code:
            sec = re.search(r"Columbia R (\d{2}):", area_text)
            if not sec:
                raise ValueError(f"{where}: CRC {code[0].text} row is not a Columbia R section: {text!r}")
            current = {"code": code[0].text, "section": sec.group(1),
                       "name": area_text[sec.start():].split(), "runs": {}}
            entries.append(current)
        elif area_text.startswith("Columbia R. Mainstem") or (totals and not area_text):
            current = None
            totals[run[0].text] = cells
            if set(totals) == set(STEELHEAD_RUNS):
                done = True
            continue
        elif current is None:
            raise ValueError(f"{where}: run row with no section: {text!r}")
        if run[0].text in current["runs"]:
            raise ValueError(f"{where}: repeated run {run[0].text} in CRC {current['code']}")
        current["runs"][run[0].text] = cells
    if not entries or not totals:
        raise ValueError(f"{where}: Columbia R. Mainstem rows or Totals not found")
    for run, tot in totals.items():
        for mo in MONTHS + ["Total"]:
            _check_sum([e["runs"][run].get(mo) for e in entries if run in e["runs"]], tot.get(mo),
                       f"{where} Mainstem {run} {mo}")
    for run in STEELHEAD_RUNS:
        if run not in totals and any(run in e["runs"] for e in entries):
            raise ValueError(f"{where}: no Mainstem Totals row for run {run}")
    for e in entries:
        e["name"] = " ".join(e["name"])
    return {"table": table_no, "years": years, "sections": entries, "page": page}


# ---------------------------------------------------------------- the source

def _section_station(section: str) -> str:
    return "columbia_r_01_buoy10" if section == "01" else f"columbia_r_{section}"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


class WdfwCrc:
    source_id = SOURCE_ID
    title = "WDFW Washington State Sport Catch Report: Columbia estuary / Area 1 tables (PDF)"
    max_chunk_days = 36600   # one plan per run: each report PDF is requested once
    update_overlap_days = 400

    def plan(self, start: date, end: date, fetch) -> list[Request]:
        """Fetch each listed publication page whose April-March license year overlaps the
        window (archived like any response), discover its PDF link and request it."""
        out = []
        for year, page_url in sorted(PUBLICATIONS.items()):
            if date(year, 1, 1) > end or date(year + 1, 3, 31) < start:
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
        obs: list[Observation] = []
        stations: dict[str, Station] = {}

        def station(sid: str, name: str, **extra) -> None:
            stations.setdefault(sid, Station(SOURCE_ID, sid, name, None, None, horizontal_datum=None,
                                             extra={"publication": ctx.get("page_url"), **extra}))

        def add(dataset, sid, day, basis, variable, aggregation, cell, qualifier):
            if not (start <= day <= end):
                return
            value = _num(cell) if cell is not None else None
            value, unit = to_canonical(variable, value, "count")
            obs.append(Observation(
                source_id=SOURCE_ID, dataset=dataset, station_id=sid,
                timestamp_utc=f"{day.isoformat()}T00:00:00Z", time_basis=basis, variable=variable,
                aggregation=aggregation, value=value, unit=unit,
                original_value=cell if cell is not None else "", original_unit="count",
                quality_flag=None if cell is not None else "blank", qualifier=qualifier, raw_sha256=sha256))

        for key, t in weekly.items():
            if t["year"] != year:
                raise ValueError(f"Table {t['table']} year {t['year']} is not the report year {year}")
            station(t["station"], WEEKLY_TABLES[key][2])
            for d in t["rows"]:
                period = f"period={d['first'].isoformat()}/{d['last'].isoformat()}"
                if d["kind"] == "week":
                    basis, agg, q = LOCAL_STAT_WEEK, "stat_week_estimate", f"{period}; week_ending={d['last']}"
                else:
                    basis, agg, q = LOCAL_PERIOD, "period_estimate", period
                q = f"{q}; report={year}; table={t['table']}"
                for col, var in [*WEEKLY_SPECIES.items(), ("total", "est_salmon_retained"),
                                 ("trips", "est_angler_trips")]:
                    add("salmon_area1_weekly", t["station"], d["first"], basis, var, agg, d["cells"].get(col), q)

        t = parse_salmon_monthly(pages)
        ly = f"{t['years'][0]}-{t['years'][1]}"
        if t["years"][0] != year:
            raise ValueError(f"salmon table license year {ly} does not start in report year {year}")
        for code, species_rows in t["blocks"].items():
            sid, name = SALMON_BLOCKS[code]
            station(sid, name)
            for sp, cells in species_rows:
                for mo in MONTHS:
                    add("freshwater_salmon_monthly", sid, _month_date(mo, t["years"]), LOCAL_STAT_MONTH,
                        SALMON_SPECIES[sp], "stat_month_estimate", cells.get(mo),
                        f"stat_month={mo}; license_year={ly}; crc={code}; report={year}; table={t['table']}")

        t = parse_sturgeon(pages)
        ly = f"{t['years'][0]}-{t['years'][1]}"
        if t["years"][0] != year:
            raise ValueError(f"sturgeon table license year {ly} does not start in report year {year}")
        for label, sp, cells in t["areas"]:
            sec = re.match(r"Columbia R (\d{2}): ", label)
            sid = _section_station(sec.group(1)) if sec else _slug(label)
            station(sid, label)
            for mo in MONTHS:
                add("sturgeon_monthly", sid, _month_date(mo, t["years"]), LOCAL_MONTH,
                    STURGEON_SPECIES[sp], "calendar_month_estimate", cells.get(mo),
                    f"license_year={ly}; report={year}; table={t['table']}")

        t = parse_steelhead(pages)
        ly = f"{t['years'][0]}-{t['years'][1]}"
        if t["years"][0] != year:
            raise ValueError(f"steelhead table license year {ly} does not start in report year {year}")
        for e in t["sections"]:
            sid = _section_station(e["section"])
            station(sid, e["name"])
            for run, cells in e["runs"].items():
                for mo in MONTHS:
                    add("steelhead_monthly", sid, _month_date(mo, t["years"]), LOCAL_MONTH,
                        STEELHEAD_RUNS[run], "calendar_month_estimate", cells.get(mo),
                        f"license_year={ly}; crc={e['code']}; report={year}; table={t['table']}")

        if not obs:
            return ParseResult(note=f"{year} report has no rows in this window")
        return ParseResult(obs, list(stations.values()))
