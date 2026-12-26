"""ODFW Buoy 10 recreational salmon fishery summaries (Oregon side), one PDF per season.

Index page: https://dfw.state.or.us/fish/OSCRP/CRM/sport_fishery_updates/columbia.asp
PDFs are discovered from the links on that page (``docs/B10_YYYY.pdf``); no
URL is constructed for a year the page does not link. Verified live 2026-12-20:
2023, 2024, 2025 and 2026 are linked, all with a real text layer (no OCR). Re-checked
2026-12-21: no earlier daily Buoy 10 PDF is linked from that page, the ODFW Columbia River
(CRM) index or its reports / Joint Staff / action-notice / fact-sheet pages; earlier years are
season totals in ``odfw_lcr_summary`` (2008-2022). The one earlier Buoy 10 document found,
the 2008 "Lower Columbia River and Buoy 10 Recreational Fisheries" report, is a 116-page
image-only scan (no text layer) and is not parsed (see docs/SOURCE_INVENTORY.md).

Two table layouts were seen, detected from the title line and checked against
the exact header text; anything else raises instead of being guessed:

* ``catch_summary`` ("YYYY Oregon Buoy 10 Catch Summary Report"; 2023, 2025,
  2026): ODFW *estimates* for the fishery — Estimated Boats, Est. Angler Trips,
  Estimated Retained Catch (Chinook, Coho, Steelhead, Total), Retained Catch Per
  Angler, Estimated Released Catch (Chinook, Coho, Steelhead).
* ``sample_summary`` ("YYYY Oregon Buoy 10 Sample Summary Report"; 2024):
  *sample counts* — Boats Sampled, Anglers Sampled, Kept Fish Sampled, Kept Catch
  Per Angler, Released Fish Reported.

The two layouts measure different things and get different variable names
(``est_*`` vs ``sampled_*``/``reported_*``). Neither is the WDFW creel series
(``wdfw_creel``: WDFW sampled anglers and retained fish only). Never pool them.

Rows used: one per day (``D-Mon``). Weekly ``Total`` rows and the season
``Grand Total`` are not stored; they are used to check the parse: every count
column must sum exactly to the printed totals, except estimated boats, which
ODFW rounds per day (allowed difference <= 0.5 per day summed). The per-angler
rate columns are derived (retained / trips) and not stored. The season-only
"Clatsop Spit" shore line and "Combined Grand Total" have no daily detail and
are not stored (the raw PDF is archived); where both are printed they are used as a
cross-check: daily grand total + Clatsop Spit must equal the Combined Grand Total in the
trips, retained and released columns (2023, 2025, 2026 all do, exactly).

Missing is never zero: a day row with no numbers (e.g. "1-Nov" after the
season) stores NULL, flag ``blank``. A day with zero boats/anglers (zero effort,
e.g. closed days) keeps the effort zeros flagged ``zero_effort`` and stores the
catch columns as NULL (flag ``zero_effort``, original "0"): no effort is not
zero catch. ``original_value`` always holds the cell text as printed.

Dates are local (America/Los_Angeles) calendar days: ``time_basis`` local_day.
No coordinates are given. Text extraction uses the optional ``pypdf`` library
(``pip install .[pdf]``), imported only when a PDF is parsed.
"""
from __future__ import annotations

from datetime import date
from html.parser import HTMLParser
import io
import re
from urllib.parse import urljoin

from ..core import LOCAL_DAY, Observation, ParseResult, RawPayload, Request, Station
from ..units import to_canonical

PAGE_URL = "https://dfw.state.or.us/fish/OSCRP/CRM/sport_fishery_updates/columbia.asp"
SOURCE_ID = "odfw_buoy10"
DATASET = "buoy10_summary"
STATION = "buoy10_odfw"
SEASON = ((7, 1), (11, 30))   # months/days a season PDF can cover (Jul 31 - Nov 2 seen)

_PDF_LINK = re.compile(r"(?:^|/)B10_(\d{4})\.pdf$", re.I)

# 13 numeric columns in printed order, per layout. None = derived rate column, not stored.
LAYOUTS = {
    "catch_summary": {
        "aggregation": "daily_estimate",
        "columns": ["est_boats", "est_angler_trips",
                    "est_chinook_retained", "est_coho_retained", "est_steelhead_retained",
                    "est_total_retained", None, None, None, None,
                    "est_chinook_released", "est_coho_released", "est_steelhead_released"],
        "effort": ("est_boats", "est_angler_trips"),
        "rounded": ("est_boats",),
        "required": ["Estimated", "Boats", "Est.Angler", "Trips"],
        "header_re": re.compile(
            r"EstimatedRetainedCatchRetainedCatchPerAnglerEstimatedReleasedCatch?"),
    },
    "sample_summary": {
        "aggregation": "daily_sample_count",
        "columns": ["sampled_boats", "sampled_anglers",
                    "sampled_chinook_kept", "sampled_coho_kept", "sampled_steelhead_kept",
                    "sampled_total_kept", None, None, None, None,
                    "reported_chinook_released", "reported_coho_released",
                    "reported_steelhead_released"],
        "effort": ("sampled_boats", "sampled_anglers"),
        "rounded": (),
        "required": ["Boats", "Sampled", "Anglers"],
        "header_re": re.compile(r"KeptFishSampledKeptCatchPerAnglerReleasedFishReported(Date)?"),
    },
}
VARIABLES = sorted({c for spec in LAYOUTS.values() for c in spec["columns"] if c})

PAGE_BREAK = "<<<PAGE>>>"
_COL_HEADER = "WeekChinookCohoSteelheadTotalChinookCohoSteelheadTotalChinookCohoSteelhead"
_TITLE = re.compile(r"(\d{4})OregonBuoy10(Catch|Sample)SummaryReport")
_MONTHS = {"Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11}
_NUM = r"\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?"
_DAY = re.compile(r"(\d{1,2})[-\u2010\u2011\u2012\u2013](Jul|Aug|Sep|Oct|Nov)((?:\s+\S+)*)")
_TOTAL = re.compile(r"Total((?:\s+\S+)*)")
_OTHER_OK = re.compile(r"Week\d{1,2}|Date|GrandTotal")


class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hrefs: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.hrefs.append(href)


def discover_pdfs(html: str, base_url: str = PAGE_URL) -> dict[int, str]:
    """{season year: absolute PDF URL} for every B10_YYYY.pdf link on the index page.

    Past seasons stay linked all year, so a page with none has changed and raises.
    """
    parser = _Links()
    parser.feed(html)
    found: dict[int, str] = {}
    for href in parser.hrefs:
        m = _PDF_LINK.search(href.strip())
        if m:
            url = urljoin(base_url, href.strip().replace(" ", "%20"))
            year = int(m.group(1))
            if found.get(year, url) != url:
                raise ValueError(f"two different Buoy 10 PDF links for {year}: {found[year]}, {url}")
            found[year] = url
    if not found:
        raise ValueError(f"{SOURCE_ID}: index page {base_url} has no B10_YYYY.pdf link; the page changed")
    return found


def extract_text(pdf_bytes: bytes) -> str:
    """Text layer of every page joined by PAGE_BREAK lines. Raises if there is none (no OCR)."""
    if not pdf_bytes.startswith(b"%PDF-"):
        raise ValueError("ODFW Buoy 10 response is not a PDF")
    try:
        import pypdf
    except ImportError as exc:  # optional dependency
        raise ImportError("odfw_buoy10 needs pypdf: pip install 'columbia-estuary-intelligence[pdf]'") from exc
    reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
    pages = [(page.extract_text() or "") for page in reader.pages]
    if not any(p.strip() for p in pages):
        raise ValueError("ODFW Buoy 10 PDF has no text layer (image-only); OCR is not used")
    return f"\n{PAGE_BREAK}\n".join(pages)


def _numbers(tail: str, where: str) -> list[str]:
    cells = tail.split()
    for c in cells:
        if not re.fullmatch(_NUM, c):
            raise ValueError(f"non-numeric cell {c!r} in {where}")
    return cells


def _num(cell: str) -> float:
    return float(cell.replace(",", ""))


def parse_text(text: str, expected_year: int | None = None) -> dict:
    """Parse extracted PDF text into {"year", "layout", "days": [{"date", "cells"|None}]}.

    Raises ValueError on an unknown title/header, an unexpected line, a row with
    the wrong number of cells, or totals that do not add up.
    """
    titles, others, days = [], [], []
    week: list[list[str]] = []
    weeks_checked = 0
    grand: list[str] | None = None
    has_col_header = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line == PAGE_BREAK:
            continue
        squashed = re.sub(r"\s+", "", line)
        m = _DAY.fullmatch(line)
        if m:
            cells = _numbers(m.group(3), f"day row {line!r}")
            if cells and len(cells) != 13:
                raise ValueError(f"day row has {len(cells)} cells, expected 13: {line!r}")
            days.append({"day": int(m.group(1)), "month": _MONTHS[m.group(2)],
                         "cells": cells or None, "line": line})
            if cells:
                week.append(cells)
            continue
        m = _TOTAL.fullmatch(line)
        if m:
            cells = _numbers(m.group(1), f"total row {line!r}")
            if len(cells) != 13:
                raise ValueError(f"weekly total has {len(cells)} cells: {line!r}")
            others.append(("total", cells, week))
            week = []
            weeks_checked += 1
            continue
        if squashed.startswith(("ClatsopSpit", "CombinedGrandTotal")):
            others.append(("season_extra", re.sub(r"\s+", " ", line), None))
            continue
        if squashed.endswith("GrandTotal") and re.match(r"\d", line):
            line, squashed = line[: line.rindex("Grand")].strip(), squashed[: -len("GrandTotal")]
        if re.fullmatch(rf"(?:(?:{_NUM})\s+){{12}}(?:{_NUM})", line):
            if grand is not None:
                raise ValueError(f"two unlabeled grand-total rows: {grand} / {line!r}")
            grand = line.split()
            continue
        if squashed == _COL_HEADER:
            has_col_header = True
        elif _TITLE.fullmatch(squashed):
            titles.append(_TITLE.fullmatch(squashed))
        elif not _OTHER_OK.fullmatch(squashed):
            others.append(("text", squashed, None))
    if len(titles) != 1:
        raise ValueError(f"expected one 'YYYY Oregon Buoy 10 ... Summary Report' title, found {len(titles)}")
    year, kind = int(titles[0].group(1)), titles[0].group(2)
    if expected_year is not None and year != expected_year:
        raise ValueError(f"PDF title year {year} does not match link year {expected_year}")
    layout = "catch_summary" if kind == "Catch" else "sample_summary"
    spec = LAYOUTS[layout]
    if not has_col_header:
        raise ValueError("species column header row not found; unrecognized ODFW layout")
    texts = [t for k, t, _ in others if k == "text"]
    header_hits = [t for t in texts if spec["header_re"].fullmatch(t)]
    missing = [r for r in spec["required"] if r not in texts]
    if not header_hits or missing:
        raise ValueError(f"{year} {layout} header text not as expected (missing {missing or 'group header'})")
    unknown = [t for t in texts if t not in spec["required"] and not spec["header_re"].fullmatch(t)]
    if unknown:
        raise ValueError(f"unrecognized lines in {year} ODFW Buoy 10 PDF: {unknown[:5]}")
    if layout == "sample_summary" and any(k == "season_extra" for k, _, _ in others):
        raise ValueError("Clatsop Spit / Combined lines not expected in the sample-summary layout")
    if week:
        raise ValueError(f"{len(week)} day rows after the last weekly Total")
    if grand is None:
        raise ValueError("season grand-total row not found")
    if not days:
        raise ValueError("no day rows found")

    columns = spec["columns"]

    def check(rows: list[list[str]], total: list[str], label: str) -> None:
        for i, var in enumerate(columns):
            if var is None:
                continue
            got, want = sum(_num(r[i]) for r in rows), _num(total[i])
            tol = 0.5 * len(rows) if var in spec["rounded"] else 1e-9
            if abs(got - want) > tol:
                raise ValueError(f"{year} {label}: {var} rows sum to {got:g}, printed total {want:g}")

    for d in days:
        c = d["cells"]
        if c and _num(c[2]) + _num(c[3]) + _num(c[4]) != _num(c[5]):
            raise ValueError(f"{year} row species do not add to total: {d['line']!r}")
        d["date"] = date(year, d["month"], d["day"])
    for kind_, cells, rows in others:
        if kind_ == "total":
            check(rows, cells, "weekly total")
    check([d["cells"] for d in days if d["cells"]], grand, "grand total")
    _check_combined(year, layout, grand, [t for k, t, _ in others if k == "season_extra"])
    dates = [d["date"] for d in days]
    if len(set(dates)) != len(dates) or dates != sorted(dates):
        raise ValueError(f"{year} day rows are duplicated or out of order")
    return {"year": year, "layout": layout, "days": days, "weeks": weeks_checked,
            "season_extra": [t for k, t, _ in others if k == "season_extra"]}


# Count columns of the season-only "Clatsop Spit" and "Combined Grand Total" lines (12 cells: no
# boats cell), as indices into the 13-cell grand-total row: trips, retained x4, released x3.
_COMBINED_COLS = (1, 2, 3, 4, 5, 10, 11, 12)


def _check_combined(year: int, layout: str, grand: list[str], extras: list[str]) -> None:
    """Cross-check inside the document: daily grand total + Clatsop Spit = Combined Grand Total.

    Only when both season-only lines are printed (catch_summary years); each line must have
    12 numeric cells or the check raises instead of skipping.
    """
    spit = [t for t in extras if t.startswith("Clatsop Spit")]
    comb = [t for t in extras if t.startswith("Combined Grand Total")]
    if not spit and not comb:
        return
    if len(spit) != 1 or len(comb) != 1:
        raise ValueError(f"{year} {layout}: need exactly one Clatsop Spit and one Combined Grand Total line")
    rows = []
    for label, line in (("Clatsop Spit", spit[0]), ("Combined Grand Total", comb[0])):
        cells = _numbers(line[len(label):], f"{label} line {line!r}")
        if len(cells) != 12:
            raise ValueError(f"{year} {label} line has {len(cells)} cells, expected 12: {line!r}")
        rows.append(cells)
    for i in _COMBINED_COLS:
        got, want = _num(grand[i]) + _num(rows[0][i - 1]), _num(rows[1][i - 1])
        if abs(got - want) > 1e-9:
            raise ValueError(f"{year} Combined Grand Total column {i}: daily grand total + Clatsop Spit "
                             f"= {got:g}, printed {want:g}")


def _season(year: int) -> tuple[date, date]:
    return date(year, *SEASON[0]), date(year, *SEASON[1])


class OdfwBuoy10:
    source_id = SOURCE_ID
    title = "ODFW Buoy 10 recreational fishery daily summaries (Oregon, PDF)"
    max_chunk_days = 366
    update_overlap_days = 21   # in-season PDFs are replaced as the season goes on

    def plan(self, start: date, end: date, fetch) -> list[Request]:
        """Fetch the index page (archived like any response) and request each linked season PDF
        whose Jul-Nov season overlaps [start, end]."""
        page = fetch.get(Request(PAGE_URL, None, dataset="index_page", station_id=None))
        links = discover_pdfs(page.content.decode("utf-8", errors="replace"), page.final_url or PAGE_URL)
        requests_ = []
        for year in sorted(links):
            s, e = _season(year)
            if s <= end and e >= start:
                requests_.append(Request(links[year], None, dataset=DATASET, station_id=STATION,
                                         context={"start": start.isoformat(), "end": end.isoformat(),
                                                  "year": year}))
        return requests_

    def parse(self, payload: RawPayload) -> ParseResult:
        ctx = payload.request.context
        return self.parse_extracted(extract_text(payload.content), ctx, payload.sha256)

    def parse_extracted(self, text: str, ctx: dict, sha256: str | None) -> ParseResult:
        start, end = date.fromisoformat(ctx["start"]), date.fromisoformat(ctx["end"])
        parsed = parse_text(text, ctx.get("year"))
        spec = LAYOUTS[parsed["layout"]]
        rows: list[Observation] = []
        for d in parsed["days"]:
            if not (start <= d["date"] <= end):
                continue
            cells = d["cells"]
            zero_effort = cells is not None and all(
                _num(cells[spec["columns"].index(v)]) == 0 for v in spec["effort"])
            for i, variable in enumerate(spec["columns"]):
                if variable is None:
                    continue
                if cells is None:
                    value, original, flag = None, "", "blank"
                else:
                    original = cells[i]
                    value, flag = _num(original), None
                    if zero_effort:
                        flag = "zero_effort"
                        if variable not in spec["effort"]:
                            value = None
                value, unit = to_canonical(variable, value, "count")
                rows.append(Observation(
                    source_id=SOURCE_ID, dataset=DATASET, station_id=STATION,
                    timestamp_utc=f"{d['date'].isoformat()}T00:00:00Z", time_basis=LOCAL_DAY,
                    variable=variable, aggregation=spec["aggregation"], value=value, unit=unit,
                    original_value=original, original_unit="count", quality_flag=flag,
                    qualifier=f"{parsed['year']} {parsed['layout']}", raw_sha256=sha256))
        station = Station(SOURCE_ID, STATION, "Buoy 10 salmon fishery, ODFW Oregon summary",
                          None, None, horizontal_datum=None, extra={"page": PAGE_URL})
        if not rows:
            return ParseResult(note=f"{parsed['year']} PDF has no day rows in this window")
        note = None
        if parsed["season_extra"]:
            note = "season-only lines not stored: " + " | ".join(parsed["season_extra"])
        return ParseResult(rows, [station], note=note)
