"""ODFW "Preliminary Oregon Ocean Recreational Salmon Estimates: Leadbetter Pt., WA and Cape Falcon,
OR (Columbia River Catch Area)": the in-season Columbia River ocean-area update (PDF).

Index page: https://dfw.state.or.us/MRP/salmon/catchindex.asp ("Sport ocean salmon season updates
including quota status"). It links, next to the by-port weekly reports (``odfw_ocean_salmon``),
one PDF per season for this catch area, ``docs/YYYY_NOF_Sport_Update.pdf`` ("NOF" = North of Falcon;
the page's headline link, caption "Updated through September 13, 2026 (pdf) - last updated
September 15, 2026"). The file is one fixed URL per season that ODFW overwrites as the season goes
on (live 2026-12-21: HTTP 200, 177,473 bytes, ``Last-Modified`` 2026-09-22 19:08 GMT, three pages).
The link is read from the index each run; no URL is built. Only the current season is linked.

What the PDF holds (2026 layout, the only one seen):

* page 1: title "Preliminary 2026 Oregon Ocean Recreational Salmon Estimates: Leadbetter Pt., WA and
  Cape Falcon, OR (Columbia River Catch Area)", the season text, "Preliminary Total Landings
  through 9/13/2026" (Oregon / Washington / Total, Chinook and Coho landed, percent of guideline
  and quota) and the table **"Preliminary Oregon Effort and Catch (Leadbetter Point, WA to Cape
  Falcon, OR) through 9/13/2026"**: one row per week (Mon-Sun, "June 15-21") with No. Angler
  Trips, No. Fish Harvested (Coho, Chinook), No. Fish Released (Coho, Chinook) and Retained Catch
  per Angler, then a Total row;
* page 2: **"Preliminary WA & OR Effort & Catch ... through 9/13/2026"**, the same weeks for both
  states together (Angler Trips, Coho, Chinook, Retained Catch per Angler, Total row), then
  Washington's area table "Supplemental Information Provided by Washington Dept. of Fish and
  Wildlife" (Neah Bay ... Columbia River; not read: ``wdfw_ocean_creel`` ingests WDFW's own page);
* page 3: dated in-season management actions (prose; not read).

What is stored, per week, only where the table prints a figure:

* Oregon table, station ``ocean_catch_area_columbia_oregon``: ``est_angler_trips``,
  ``est_coho_retained``, ``est_chinook_retained`` ("No. Fish Harvested"), ``est_coho_released``,
  ``est_chinook_released`` ("No. Fish Released"). Released fish are not in the by-port weekly
  reports, which is the reason for this source;
* WA & OR table, station ``ocean_catch_area_columbia_wa_or``: ``est_angler_trips``,
  ``est_coho_retained``, ``est_chinook_retained``. The PDF does not say how the Washington share
  of these totals was obtained; the values are kept as printed under ODFW's "Estimates" title.

Not stored: Retained Catch per Angler (derived by ODFW; compared with (coho + chinook retained) /
trips, and a week where the printed value differs is reported in the run note, not skipped: in the
2026 file the WA & OR row of June 15-21 prints 0.76, which is the Oregon-only figure (the table's own
333 trips, 26 coho and 240 Chinook give 0.80)), the Total rows
and the "Preliminary Total Landings" block (used only as checks), quota percentages, page 3 and
Washington's area table. Nothing is added to ``odfw_ocean_salmon`` or ``wdfw_ocean_creel`` rows;
Astoria port landings (``ocean_port_astoria``) are a different cut of the same fishery.

Reading the table: the text layer has one text item per cell and no table structure, and blank cells
leave no item, so cells are placed by their horizontal position. Cells are centred; the centre of a
number is its x plus half its width (digit 4.4 pt, comma and point 2.2 pt in this font), and column
centres are calibrated on the Total row, which prints every cell. A cell whose centre is not within
2.5 pt of a column centre, a header whose Coho/Chinook order is not the expected one, a row label
that is not a Monday-Sunday week of the report year, a column that does not add up to its printed
Total, or a table that disagrees with the "Preliminary Total Landings" block makes the whole file
SKIPPED: archived, no rows stored, a note in the run report.

Cells: a number is stored. A blank cell becomes NULL with ``quality_flag`` ``missing`` (never
zero; in 2026 only the week of Aug 24-30, where ODFW's own per-angler figure treats it as 0); a
printed 0 stays 0. A week printed with only "NA" (season not open yet, closed, or in the future,
"Sept. 14-20" ... "Sept. 28-Oct. 4" in the 2026 file) has no figures and gives no rows.
Red/blue shading (closed / partial week) is not in the text layer and is not read.

Time: ``timestamp_utc`` is the first local calendar date of the printed week (``T00:00:00Z`` marks a
date, not a UTC instant), ``time_basis`` ``local_stat_week``, ``aggregation`` ``stat_week_total``;
``qualifier`` is ``period=YYYY-MM-DD/YYYY-MM-DD; table=oregon|wa_or; through=YYYY-MM-DD;
preliminary``. The PDF prints no week numbers. Re-running after ODFW revises the file replaces the
rows of the same week (same key); the earlier PDF stays in the raw archive. No coordinates.

Text extraction uses the optional ``pypdf`` library (``pip install .[pdf]``), imported only when a PDF
is parsed.
"""
from __future__ import annotations

from datetime import date, timedelta
import io
import re
from urllib.parse import urljoin, urlparse

from ..core import LOCAL_STAT_WEEK, Observation, ParseResult, RawPayload, Request, Station
from ..units import to_canonical
from .odfw_buoy10 import _Links

INDEX_URL = "https://dfw.state.or.us/MRP/salmon/catchindex.asp"
SOURCE_ID = "odfw_ocean_sport"
DATASET = "ocean_salmon_columbia_catch_area_weekly"
STATION_OR = "ocean_catch_area_columbia_oregon"
STATION_WA_OR = "ocean_catch_area_columbia_wa_or"
AREA = "Leadbetter Pt., WA to Cape Falcon, OR (Columbia River ocean catch area)"

# table key -> (columns left to right as printed, species header order, station)
TABLES = {
    "oregon": (("est_angler_trips", "est_coho_retained", "est_chinook_retained",
                "est_coho_released", "est_chinook_released", "_cpue"),
               ["Coho", "Chinook", "Coho", "Chinook"], STATION_OR),
    "wa_or": (("est_angler_trips", "est_coho_retained", "est_chinook_retained", "_cpue"),
              ["Coho", "Chinook"], STATION_WA_OR),
}
VARIABLES = sorted({c for cols, _, _ in TABLES.values() for c in cols if not c.startswith("_")})

_PDF_LINK = re.compile(r"/(\d{4})_NOF_Sport_Update\.pdf$", re.I)
# Any season update, North or South of Falcon, however the file is named.
_SEASON_UPDATE = re.compile(r"[/_](NOF|SOF)_[^/]*\.pdf$", re.I)
_TITLE = re.compile(r"Preliminary (\d{4}) Oregon Ocean Recreational Salmon Estimates: "
                    r"Leadbetter Pt\., WA and Cape Falcon, OR \(Columbia River Catch Area\)")
_TABLE_HEAD = {
    "oregon": re.compile(r"^Preliminary Oregon Effort and Catch \(Leadbetter Point, WA to Cape "
                         r"Falcon, OR\) through (\d{1,2}/\d{1,2}/\d{4})$"),
    "wa_or": re.compile(r"^Preliminary WA & OR Effort & Catch \(Leadbetter Point, WA to Cape "
                        r"Falcon, OR\) through (\d{1,2}/\d{1,2}/\d{4})$"),
}
_LANDINGS_HEAD = re.compile(r"^Preliminary Total Landings through (\d{1,2}/\d{1,2}/\d{4})$")
_PERIOD = re.compile(r"^([A-Za-z]{3,9})\.? ?(\d{1,2}) ?- ?(?:([A-Za-z]{3,9})\.? ?)?(\d{1,2})$")
_MONTHS = ("january february march april may june july august september october "
           "november december").split()
_MONTH_ABBREV = {"sept": 9}
_COUNT = re.compile(r"\d{1,3}(?:,\d{3})+|\d+")
_DECIMAL = re.compile(r"\d+\.\d{2}")
LABEL_X = 140.0       # items left of this are the row label, right of it table cells
DIGIT, SEP, TOL = 4.4, 2.2, 2.5
ROW_TOL = 2.5         # same text line if baselines are this close (rows are 12 pt apart)


def discover_reports(html: str, base_url: str = INDEX_URL) -> dict[int, str]:
    """{year: absolute URL} of the ``YYYY_NOF_Sport_Update.pdf`` links on the index page.

    Empty when the page has only the South of Falcon update: in some springs ODFW sets up the new
    season's page before there is a North of Falcon report (Internet Archive captures of April 2013
    and April 2015). A page with neither has changed and raises. So does a North of Falcon file under
    another name; ODFW renamed the southern one in 2024 (``SOF_2024_Sport_Estimation.pdf``).
    """
    parser = _Links()
    parser.feed(html)
    found: dict[int, str] = {}
    other: dict[str, str] = {}      # url -> "NOF" or "SOF"
    for href in parser.hrefs:
        url = urljoin(base_url, href.strip().replace(" ", "%20"))
        m = _PDF_LINK.search(urlparse(url).path)
        if not m:
            update = _SEASON_UPDATE.search(urlparse(url).path)
            if update:
                other[url] = update.group(1).upper()
            continue
        year = int(m.group(1))
        if found.get(year, url) != url:
            raise ValueError(f"two different ODFW Columbia catch-area PDF links for {year}: "
                             f"{found[year]}, {url}")
        found[year] = url
    renamed = [url for url, area in other.items() if area == "NOF"]
    if renamed:
        raise ValueError(f"{SOURCE_ID}: index page {base_url} links a North of Falcon file under a name this "
                         f"source does not know ({', '.join(renamed)}); the page changed")
    if not found and not other:
        raise ValueError(f"{SOURCE_ID}: index page {base_url} has no North or South of Falcon season update "
                         "link; the page changed")
    return found


def extract_words(pdf_bytes: bytes) -> list[list[tuple[float, float, str]]]:
    """Per page, every text item as (x, y, text) in page space. Raises if there is no text layer."""
    if not pdf_bytes.startswith(b"%PDF-"):
        raise ValueError("ODFW Columbia catch-area response is not a PDF")
    try:
        import pypdf
    except ImportError as exc:  # optional dependency
        raise ImportError("odfw_ocean_sport needs pypdf: pip install 'columbia-estuary-intelligence[pdf]'") from exc
    pages = []
    for page in pypdf.PdfReader(io.BytesIO(pdf_bytes)).pages:
        items: list[tuple[float, float, str]] = []

        def visit(text, cm, tm, _font_dict, _font_size, items=items):
            if text.strip():
                x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
                y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
                items.append((x, y, " ".join(text.split())))

        page.extract_text(visitor_text=visit)
        pages.append(items)
    if not any(pages):
        raise ValueError("ODFW Columbia catch-area PDF has no text layer (image-only); OCR is not used")
    return pages


def _lines(items: list[tuple[float, float, str]]) -> list[list[tuple[float, float, str]]]:
    """Group items into text lines (top to bottom), each sorted left to right."""
    lines: list[list] = []
    for item in sorted(items, key=lambda i: -i[1]):
        if lines and abs(lines[-1][0][1] - item[1]) <= ROW_TOL:
            lines[-1].append(item)
        else:
            lines.append([item])
    return [sorted(line, key=lambda i: i[0]) for line in lines]


def _text(line) -> str:
    return " ".join(t for _, _, t in line)


def _width(token: str) -> float:
    return sum(DIGIT if c.isdigit() else SEP for c in token)


def _center(x: float, token: str) -> float:
    return x + _width(token) / 2


def _num(token: str) -> float:
    return float(token.replace(",", ""))


def parse_period(label: str, year: int) -> tuple[date, date]:
    """'June 15-21', 'Jun. 29-Jul. 5', 'Aug. 31 - Sept. 6' -> (first, last) dates in ``year``."""
    m = _PERIOD.match(label)
    if m is None:
        raise ValueError(f"unrecognized week label {label!r}")

    def month(name: str) -> int:
        n = name.lower()
        if n in _MONTH_ABBREV:
            return _MONTH_ABBREV[n]
        hits = [i for i, full in enumerate(_MONTHS, 1) if full.startswith(n) and len(n) >= 3]
        if len(hits) != 1:
            raise ValueError(f"unrecognized month in week label {label!r}")
        return hits[0]

    first = date(year, month(m.group(1)), int(m.group(2)))
    last = date(year, month(m.group(3) or m.group(1)), int(m.group(4)))
    return first, last


def _us_date(text: str) -> date:
    m, d, y = (int(p) for p in text.split("/"))
    return date(y, m, d)


def _parse_table(lines, start: int, key: str, year: int, through: date, warnings: list[str]) -> list[dict]:
    """Rows of the table whose heading is ``lines[start]``: [{start, end, label, cells}]."""
    columns, species, _ = TABLES[key]
    header, body, total = [], [], None
    for line in lines[start + 1:]:
        label = " ".join(t for x, _, t in line if x < LABEL_X)
        cells = [(x, t) for x, _, t in line if x >= LABEL_X]
        if label == "Total":
            total = cells
            break
        if _PERIOD.match(label):
            body.append((label, cells))
        elif body:
            raise ValueError(f"unexpected line between {key} table rows: {_text(line)!r}")
        else:
            header.append(line)
    if total is None or not body:
        raise ValueError(f"{key} table has no week rows or no Total row")
    head_text = " ".join(_text(h) for h in header)
    expected = ["Week or Period", "Angler", "Trips", "Retained", "Catch per"] + \
               (["Fish Harvested"] + (["Fish Released"] if key == "oregon" else []))
    for need in expected:
        if need not in head_text:
            raise ValueError(f"{key} table header lacks {need!r}")
    if key == "wa_or" and "Fish Released" in head_text:
        raise ValueError("WA & OR table now has released-fish columns")
    seen = [w for h in header for _, _, t in h for w in t.split() if w in ("Coho", "Chinook")]
    if seen != species:
        raise ValueError(f"{key} table species columns are {seen}, expected {species}")

    if len(total) != len(columns):
        raise ValueError(f"{key} Total row has {len(total)} cells, expected {len(columns)}")
    centers = [_center(x, t) for x, t in total]
    if centers != sorted(centers):
        raise ValueError(f"{key} Total row cells are out of order")
    total_vals = {}
    for col, (x, t) in zip(columns, total):
        pattern = _DECIMAL if col == "_cpue" else _COUNT
        if not pattern.fullmatch(t):
            raise ValueError(f"unexpected {key} Total cell {t!r} in column {col}")
        total_vals[col] = t

    rows = []
    last_end = None
    for label, cells in body:
        start_d, end_d = parse_period(label, year)
        if start_d.weekday() != 0 or end_d != start_d + timedelta(days=6):
            raise ValueError(f"{key} row {label!r} is not a Monday-Sunday week of {year}")
        if last_end is not None and start_d != last_end + timedelta(days=1):
            raise ValueError(f"{key} rows are not consecutive weeks at {label!r}")
        last_end = end_d
        got: dict[str, str] = {}
        for x, t in cells:
            if t == "NA":
                got.setdefault("_na", t)
                continue
            c = _center(x, t)
            near = [col for col, tc in zip(columns, centers) if abs(c - tc) <= TOL]
            if len(near) != 1:
                raise ValueError(f"{key} {label!r}: cell {t!r} at x={x:.1f} fits no column")
            col = near[0]
            pattern = _DECIMAL if col == "_cpue" else _COUNT
            if not pattern.fullmatch(t) or col in got:
                raise ValueError(f"{key} {label!r}: bad or repeated cell {t!r} in column {col}")
            got[col] = t
        rows.append({"start": start_d, "end": end_d, "label": label, "cells": got})
    if rows[0]["start"].year != year:
        raise ValueError(f"{key} first week {rows[0]['label']!r} is not in {year}")

    for col in (c for c in columns if not c.startswith("_")):       # columns add up to the Total
        want = _num(total_vals[col])
        have = sum(_num(r["cells"][col]) for r in rows if col in r["cells"])
        if have != want:
            raise ValueError(f"{key} {col}: weeks add up to {have:g}, printed Total {want:g}")
    for r in rows:                                                  # per-angler figure vs counts
        c = r["cells"]
        figures = [k for k in c if not k.startswith("_")]
        if "_cpue" in c:
            if "est_angler_trips" not in c or _num(c["est_angler_trips"]) == 0:
                raise ValueError(f"{key} {r['label']!r}: catch per angler without angler trips")
            kept = sum(_num(c.get(k, "0")) for k in ("est_coho_retained", "est_chinook_retained"))
            if abs(kept / _num(c["est_angler_trips"]) - float(c["_cpue"])) > 0.0051:
                warnings.append(f"{key} {r['label']}: printed retained catch per angler {c['_cpue']} "
                                f"differs from (coho + chinook retained) / trips = "
                                f"{kept / _num(c['est_angler_trips']):.2f}; the per-angler column is "
                                f"not stored")
        elif figures:
            raise ValueError(f"{key} {r['label']!r}: figures but no catch per angler")
        r["has_figures"] = bool(figures)
    return rows


def parse_pages(pages: list[list[tuple[float, float, str]]], expected_year: int | None = None) -> dict:
    """Parse the extracted PDF items. Returns {"year", "through", "tables": {key: rows}}.

    Raises ValueError on anything not exactly as documented.
    """
    all_lines = [_lines(p) for p in pages]
    flat_text = " ".join(_text(line) for lines in all_lines for line in lines)
    titles = _TITLE.findall(re.sub(r"\s+", " ", flat_text))
    if not titles or len(set(titles)) != 1:
        raise ValueError("title is not the known 'Preliminary YYYY Oregon Ocean Recreational Salmon "
                         "Estimates ... (Columbia River Catch Area)'")
    year = int(titles[0])
    if expected_year is not None and year != expected_year:
        raise ValueError(f"PDF title year {year} does not match link year {expected_year}")

    dates, found = set(), {}
    landings = None
    for lines in all_lines:
        for i, line in enumerate(lines):
            text = _text(line)
            for key, pattern in _TABLE_HEAD.items():
                m = pattern.match(text)
                if m:
                    if key in found:
                        raise ValueError(f"two {key} tables in the PDF")
                    found[key] = (lines, i, _us_date(m.group(1)))
                    dates.add(_us_date(m.group(1)))
            m = _LANDINGS_HEAD.match(text)
            if m:
                if landings is not None:
                    raise ValueError("two 'Preliminary Total Landings' blocks")
                landings = (_us_date(m.group(1)), lines[i + 1:i + 6])
    if set(found) != set(TABLES) or landings is None:
        raise ValueError(f"expected the Oregon and WA & OR tables and the landings block, found "
                         f"{sorted(found)}{'' if landings else ' and no landings block'}")
    dates.add(landings[0])
    if len(dates) != 1:
        raise ValueError(f"'through' dates differ: {sorted(d.isoformat() for d in dates)}")
    through = dates.pop()
    if through.year != year or not date(year, 1, 1) <= through <= date(year, 12, 31):
        raise ValueError(f"'through' date {through} is not in {year}")

    warnings: list[str] = []
    tables = {key: _parse_table(lines, i, key, year, through, warnings)
              for key, (lines, i, _) in found.items()}

    # "Preliminary Total Landings" block vs the two Total rows (Oregon and Total Landings lines)
    block = {}
    for line in landings[1]:
        label = " ".join(t for x, _, t in line if x < 200 and not _COUNT.fullmatch(t))
        nums = [t for _, _, t in line if _COUNT.fullmatch(t)]
        if label in ("Oregon", "Washington", "Total Landings") and len(nums) == 2:
            block[label] = nums
    heads = [t for line in landings[1][:1] for _, _, t in line]
    if heads != ["Chinook Landed", "Coho Landed"] or set(block) != {"Oregon", "Washington", "Total Landings"}:
        raise ValueError("'Preliminary Total Landings' block is not the known layout")
    for label, key in (("Oregon", "oregon"), ("Total Landings", "wa_or")):
        chinook, coho = (_num(n) for n in block[label])
        rows = tables[key]
        have_ch = sum(_num(r["cells"].get("est_chinook_retained", "0")) for r in rows)
        have_co = sum(_num(r["cells"].get("est_coho_retained", "0")) for r in rows)
        if (have_ch, have_co) != (chinook, coho):
            raise ValueError(f"{key} table retained Chinook/coho {have_ch:g}/{have_co:g} differ from "
                             f"the landings block {chinook:g}/{coho:g}")
    return {"year": year, "through": through, "tables": tables, "warnings": warnings}


def _stations() -> list[Station]:
    return [
        Station(SOURCE_ID, STATION_OR,
                f"Oregon-landed ocean recreational salmon, {AREA} (ODFW preliminary weekly estimates)",
                None, None, horizontal_datum=None,
                extra={"area": AREA, "landings": "Oregon", "index_page": INDEX_URL}),
        Station(SOURCE_ID, STATION_WA_OR,
                f"Washington and Oregon landings combined, {AREA} (ODFW preliminary weekly table)",
                None, None, horizontal_datum=None,
                extra={"area": AREA, "landings": "Washington and Oregon", "index_page": INDEX_URL}),
    ]


class OdfwOceanSport:
    source_id = SOURCE_ID
    title = "ODFW Columbia River ocean catch area (Leadbetter Pt. to Cape Falcon) recreational salmon, weekly (PDF)"
    max_chunk_days = 36600      # plan once, so the index page is fetched once per run
    update_overlap_days = 35    # preliminary figures are revised while the season runs
    min_request_interval = 2.0

    def plan(self, start: date, end: date, fetch) -> list[Request]:
        page = fetch.get(Request(INDEX_URL, None, dataset="index_page", station_id=None))
        links = discover_reports(page.content.decode("utf-8", errors="replace"), page.final_url or INDEX_URL)
        return [Request(url, None, dataset=DATASET, station_id=None, allow_status=(404,),
                        context={"start": start.isoformat(), "end": end.isoformat(), "year": year})
                for year, url in sorted(links.items()) if start.year <= year <= end.year]

    def parse(self, payload: RawPayload) -> ParseResult:
        ctx = payload.request.context
        label = f"{ctx.get('year')} Columbia catch-area update"
        if payload.status == 404:
            return ParseResult(note=f"SKIPPED {label}: linked on the index page but not published "
                                    f"(HTTP 404): {payload.request.url}")
        try:
            pages = extract_words(payload.content)
        except ValueError as exc:
            return ParseResult(note=f"SKIPPED {label}: {exc}")
        return self.parse_extracted(pages, ctx, payload.sha256)

    def parse_extracted(self, pages, ctx: dict, sha256: str | None) -> ParseResult:
        start, end = date.fromisoformat(ctx["start"]), date.fromisoformat(ctx["end"])
        label = f"{ctx.get('year')} Columbia catch-area update"
        try:
            parsed = parse_pages(pages, ctx.get("year"))
        except ValueError as exc:
            return ParseResult(note=f"SKIPPED {label}: not parsed, no rows stored: {exc}")
        rows: list[Observation] = []
        for key, weeks in parsed["tables"].items():
            columns, _, station = TABLES[key]
            for wk in weeks:
                if not wk["has_figures"] or not (start <= wk["start"] <= end):
                    continue
                qualifier = (f"period={wk['start'].isoformat()}/{wk['end'].isoformat()}; table={key}; "
                             f"through={parsed['through'].isoformat()}; preliminary")
                for variable in (c for c in columns if not c.startswith("_")):
                    cell = wk["cells"].get(variable)
                    value, flag = (None, "missing") if cell is None else (_num(cell), None)
                    value, unit = to_canonical(variable, value, "count")
                    rows.append(Observation(
                        source_id=SOURCE_ID, dataset=DATASET, station_id=station,
                        timestamp_utc=f"{wk['start'].isoformat()}T00:00:00Z",
                        time_basis=LOCAL_STAT_WEEK, variable=variable, aggregation="stat_week_total",
                        value=value, unit=unit, original_value=cell if cell is not None else "",
                        original_unit="count", quality_flag=flag, qualifier=qualifier,
                        raw_sha256=sha256))
        note = "; ".join(parsed["warnings"]) or None
        if not rows:
            return ParseResult(note=f"{label} has no weeks with figures in this window")
        return ParseResult(rows, _stations(), note=note)
