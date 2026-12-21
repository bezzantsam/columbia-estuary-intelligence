"""WDFW Buoy 10 recreational salmon creel (dockside catch sampling) reports.

Page: https://wdfw.wa.gov/fishing/reports/creel/buoy10  (HTML, no API, no query parameters)

Verified live 2026-12-19: one page carries every season, 2014 to the current
year, each as an ``<h2>YYYY</h2>`` accordion heading followed by one
``<table>``: Date | Boats | Anglers | Chinook kept | Coho kept | Comments (the
last column is titled "Retention allowed" in 2026). Header wording varies by
year ("Number of Boats", "Numberof Boats", "ChinookKept"...), so columns are
matched by name and anything unexpected raises instead of being guessed.

What the numbers are: boats and anglers *interviewed* by WDFW samplers that day
and the Chinook / coho those anglers kept. They are sample counts, not
fishery-wide catch estimates, and the page reports no released fish.

Rules applied (never treat missing as zero):

* blank, "—", "No Sample", "CLOSED", "Retention closed" cells -> value None.
* A row whose comment says "No sample"/"Not sampled"/"No sampling", or that the
  fishery was "Closed", has every value set to None even where WDFW typed 0
  (those zeros are placeholders, not observed zero catch). ``original_value``
  still holds the cell text and ``quality_flag`` says why.
* A row of literal zeros with no explanatory comment is kept as 0 but flagged
  ``zero_effort`` so users can decide.
* "2*" / "*1" counts keep the number and are flagged ``asterisk_footnote``; the
  footnote under that year's table (e.g. "*Illegal Chinook retention reported
  to enforcement.") goes into ``qualifier``.
* Some days are split into rows for "Private boats", "Charters" and "Jetty"
  (sometimes via ``rowspan``). Those rows get station ids ``buoy10_private``,
  ``buoy10_charter``, ``buoy10_jetty``; nothing is summed.

The sample date is a local (America/Los_Angeles, daylight time observed)
calendar day, so ``time_basis`` is ``local_day``. The page gives no
coordinates, so latitude/longitude stay None.
"""
from __future__ import annotations

from datetime import date
from html.parser import HTMLParser
import re

from ..core import LOCAL_DAY, Observation, ParseResult, RawPayload, Request, Station
from ..units import to_canonical

URL = "https://wdfw.wa.gov/fishing/reports/creel/buoy10"
SOURCE_ID = "wdfw_creel"
DATASET = "buoy10_creel"
STATION = "buoy10"

# normalized-header test -> variable (None = the date / comment columns)
COLUMNS = [
    ("date", lambda h: h == "date"),
    ("boats_sampled", lambda h: h.endswith("boats")),
    ("anglers_sampled", lambda h: h.endswith("anglers")),
    ("chinook_kept", lambda h: h == "chinookkept"),
    ("coho_kept", lambda h: h == "cohokept"),
    ("comment", lambda h: h in ("comments", "comment", "retentionallowed")),
]
VARIABLES = [name for name, _ in COLUMNS[1:5]]

MONTHS = {"jul": 7, "july": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "jun": 6}
_NO_SAMPLE = re.compile(r"\b(no|not)\s+sampl", re.I)
_CLOSED_DAY = re.compile(r"^\s*closed\b", re.I)
_STRATUM = re.compile(r"^\s*(private|charter|jetty)", re.I)
_MISSING_CELLS = {"", "—", "-", "no sample", "not sampled"}
_CLOSED_CELLS = {"closed", "retention closed"}


class _PageParser(HTMLParser):
    """Collect year headings, the tables after them, and text between tables."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.sections: list[dict] = []   # {"year", "rows": [[(text, rowspan, is_th)]], "after": str}
        self._in_h2 = False
        self._h2_text = ""
        self._table_depth = 0
        self._row: list | None = None
        self._cell: list | None = None
        self._cell_meta = (1, False)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "h2":
            self._in_h2, self._h2_text = True, ""
        elif tag == "table":
            self._table_depth += 1
            if self._table_depth > 1:
                raise ValueError("nested table in WDFW creel page")
            if not self.sections or self.sections[-1]["rows"] is not None:
                raise ValueError("WDFW creel table without a preceding year heading")
            self.sections[-1]["rows"] = []
        elif tag == "tr" and self._table_depth:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            if a.get("colspan") not in (None, "1"):
                raise ValueError("unexpected colspan in WDFW creel table")
            self._cell, self._cell_meta = [], (int(a.get("rowspan") or 1), tag == "th")
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_endtag(self, tag):
        if tag == "h2" and self._in_h2:
            self._in_h2 = False
            text = self._h2_text.strip()
            if re.fullmatch(r"\d{4}", text):
                self.sections.append({"year": int(text), "rows": None, "after": ""})
        elif tag in ("td", "th") and self._cell is not None:
            self._row.append(("".join(self._cell),) + self._cell_meta)
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.sections[-1]["rows"].append(self._row)
            self._row = None
        elif tag == "table" and self._table_depth:
            self._table_depth -= 1
        elif tag in ("p", "div") and self.sections and not self._table_depth:
            self.sections[-1]["after"] += "\n"

    def handle_data(self, data):
        if self._in_h2:
            self._h2_text += data
        elif self._cell is not None:
            self._cell.append(data)
        elif self.sections and self.sections[-1]["rows"] is not None and not self._table_depth:
            self.sections[-1]["after"] += data


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def _norm_header(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


def _expand_rowspans(rows: list[list]) -> list[list[str]]:
    """Return rows as lists of cell text with rowspan cells copied down."""
    out, carry = [], {}   # column index -> (text, remaining rows)
    for row in rows:
        cells, col = [], 0
        pending = list(row)
        while pending or col in carry:
            if col in carry:
                text, left = carry[col]
                cells.append(text)
                if left <= 1:
                    del carry[col]
                else:
                    carry[col] = (text, left - 1)
            else:
                text, span, _ = pending.pop(0)
                cells.append(text)
                if span > 1:
                    carry[col] = (text, span - 1)
            col += 1
        out.append(cells)
    return out


def _parse_day(text: str, year: int) -> date:
    t = _clean(text).lower().replace(".", " ")
    m = re.fullmatch(r"(\d{1,2})\s*-\s*([a-z]{3,5})", t) or None
    if m:
        day, mon = int(m.group(1)), m.group(2)
    else:
        m = re.fullmatch(r"([a-z]{3,5})\s*(\d{1,2})\s*", t)
        if not m:
            raise ValueError(f"unrecognized WDFW creel date {text!r}")
        mon, day = m.group(1), int(m.group(2))
    if mon not in MONTHS:
        raise ValueError(f"unrecognized month in WDFW creel date {text!r}")
    return date(year, MONTHS[mon], day)


def _cell_value(text: str) -> tuple[float | None, str | None]:
    """(value, quality_flag) for one count cell, before row-level rules."""
    t = _clean(text)
    low = t.lower()
    if low in _MISSING_CELLS:
        return None, "not_sampled" if "sampl" in low else "missing"
    if low in _CLOSED_CELLS:
        return None, "retention_closed"
    m = re.fullmatch(r"\*+\s*(\d+)|(\d+)\s*\*+", t)
    if m:
        return float(m.group(1) or m.group(2)), "asterisk_footnote"
    if re.fullmatch(r"\d+", t):
        return float(t), None
    raise ValueError(f"unexpected WDFW creel count cell {text!r}")


def parse_page(html: str) -> list[dict]:
    """Parse the whole page into one dict per table row (all years)."""
    parser = _PageParser()
    parser.feed(html)
    parser.close()
    sections = [s for s in parser.sections if s["rows"] is not None]
    if not sections:
        raise ValueError("no year-headed creel tables found on WDFW Buoy 10 page")
    if any(s["rows"] is None for s in parser.sections):
        raise ValueError("a year heading on the WDFW Buoy 10 page has no table")
    records = []
    for sec in sections:
        rows = sec["rows"]
        if not rows or not all(is_th for _, _, is_th in rows[0]):
            raise ValueError(f"{sec['year']} creel table has no header row")
        headers = [_norm_header(t) for t, _, _ in rows[0]]
        if len(headers) != len(COLUMNS) or not all(test(h) for h, (_, test) in zip(headers, COLUMNS)):
            raise ValueError(f"unexpected {sec['year']} creel table columns: {headers}")
        footnotes = [ln.strip() for ln in _clean_lines(sec["after"]) if ln.strip().startswith("*")]
        for cells in _expand_rowspans(rows[1:]):
            if len(cells) != len(COLUMNS):
                raise ValueError(f"{sec['year']} creel row has {len(cells)} cells: {cells}")
            records.append({"year": sec["year"], "date": _parse_day(cells[0], sec["year"]),
                            "cells": dict(zip([n for n, _ in COLUMNS], cells)),
                            "footnote": " ".join(footnotes) or None})
    return records


def _clean_lines(text: str) -> list[str]:
    return [_clean(ln) for ln in text.split("\n") if _clean(ln)]


class WdfwCreel:
    source_id = SOURCE_ID
    title = "WDFW Buoy 10 recreational salmon creel sampling (daily)"
    max_chunk_days = 366
    update_overlap_days = 14   # WDFW edits recent rows during the season

    def plan(self, start: date, end: date, fetch=None) -> list[Request]:
        # One page holds every year; there is no year or paging parameter.
        return [Request(URL, None, dataset=DATASET, station_id=STATION,
                        context={"start": start.isoformat(), "end": end.isoformat()})]

    def parse(self, payload: RawPayload) -> ParseResult:
        ctx = payload.request.context
        start, end = date.fromisoformat(ctx["start"]), date.fromisoformat(ctx["end"])
        records = parse_page(payload.content.decode("utf-8", errors="strict"))
        rows: list[Observation] = []
        seen: set[tuple[str, date]] = set()
        stations: dict[str, Station] = {}
        for rec in records:
            if not (start <= rec["date"] <= end):
                continue
            cells = rec["cells"]
            comment = _clean(cells["comment"])
            m = _STRATUM.match(comment)
            station_id = f"{STATION}_{m.group(1).lower()}" if m else STATION
            if (station_id, rec["date"]) in seen:
                raise ValueError(f"two creel rows for {station_id} on {rec['date']}")
            seen.add((station_id, rec["date"]))
            stations.setdefault(station_id, Station(
                SOURCE_ID, station_id,
                "Buoy 10 salmon fishery, WDFW creel" + (f" ({m.group(1).lower()})" if m else ""),
                None, None, horizontal_datum=None, extra={"page": URL}))
            row_flag = None
            if _NO_SAMPLE.search(comment):
                row_flag = "not_sampled"
            elif _CLOSED_DAY.match(comment):
                row_flag = "fishery_closed"
            values = {v: _cell_value(cells[v]) for v in VARIABLES}
            if row_flag is None and all(val == 0 and flag is None for val, flag in values.values()):
                row_flag = "zero_effort"
            for variable in VARIABLES:
                value, flag = values[variable]
                if row_flag in ("not_sampled", "fishery_closed"):
                    value, flag = None, row_flag
                elif row_flag == "zero_effort":
                    flag = row_flag
                qualifier = comment or None
                if flag == "asterisk_footnote" and rec["footnote"]:
                    qualifier = "; ".join(x for x in (comment, rec["footnote"]) if x)
                value, unit = to_canonical(variable, value, "count")
                rows.append(Observation(
                    source_id=SOURCE_ID, dataset=DATASET, station_id=station_id,
                    timestamp_utc=f"{rec['date'].isoformat()}T00:00:00Z", time_basis=LOCAL_DAY,
                    variable=variable, aggregation="daily_count", value=value, unit=unit,
                    original_value=_clean(cells[variable]), original_unit="count",
                    quality_flag=flag, qualifier=qualifier, raw_sha256=payload.sha256))
        if not rows:
            return ParseResult(note="page has no creel rows in this window (outside the Aug-Oct season?)")
        return ParseResult(rows, list(stations.values()))
