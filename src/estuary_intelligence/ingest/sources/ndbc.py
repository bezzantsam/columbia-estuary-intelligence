"""NOAA NDBC buoys off the Columbia River mouth: sea temperature, wind, waves, pressure.

Files (standard meteorological, whitespace text, UTC):
* past years:      https://www.ndbc.noaa.gov/data/historical/stdmet/{station}h{year}.txt.gz
* current year:    https://www.ndbc.noaa.gov/data/stdmet/{Mon}/{station}{code}{year}.txt.gz, or
                   .../{Mon}/{station}.txt for the newest archived month
                   (last year's stay up until its annual file is out, 6-11 February in 2023-2026)
* last ~45 days:   https://www.ndbc.noaa.gov/data/realtime2/{station}.txt     (not yet quality-controlled)

Stations (coordinates from https://www.ndbc.noaa.gov/activestations.xml):
* 46029 Columbia River Bar, 20 NM west of the mouth (NDBC)
* 46243 Clatsop Spit, OR (CDIP 162, Scripps; IOOS partner)

A 404 for an archive file means NDBC has not published it; the run records a
note and moves on. Overlapping files are deduplicated by the store key, with
the most recently ingested file winning, so archive values replace realtime ones
when a backfill is re-run after NDBC publishes the archive.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import gzip

from ..core import (INSTANT, REREAD_DAYS, Observation, ParseResult, RawPayload, Request, Station, iso_utc,
                    parse_number, utc_now)
from ..units import to_canonical

SOURCE_ID = "ndbc"
STATIONS = {
    "46029": ("COLUMBIA RIVER BAR - 20NM West of Columbia River Mouth", 46.148, -124.508),
    "46243": ("Clatsop Spit, OR (162)", 46.215, -124.129),
}
# NDBC column -> (variable, provider unit, missing sentinels)
COLUMNS = {
    "WDIR": ("wind_direction", "degT", ("999", "999.0")),
    "WD": ("wind_direction", "degT", ("999", "999.0")),
    "WSPD": ("wind_speed", "m/s", ("99", "99.0", "99.00")),
    "GST": ("wind_gust", "m/s", ("99", "99.0", "99.00")),
    "WVHT": ("wave_height_significant", "m", ("99", "99.0", "99.00")),
    "DPD": ("wave_period_dominant", "s", ("99", "99.0", "99.00")),
    "APD": ("wave_period_average", "s", ("99", "99.0", "99.00")),
    "MWD": ("wave_direction_mean", "degT", ("999", "999.0")),
    "PRES": ("air_pressure", "hPa", ("9999", "9999.0")),
    "BAR": ("air_pressure", "hPa", ("9999", "9999.0")),
    "ATMP": ("air_temperature", "degC", ("999", "999.0")),
    "WTMP": ("sea_surface_temperature", "degC", ("999", "999.0")),
    "DEWP": ("dewpoint_temperature", "degC", ("999", "999.0")),
}
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
REALTIME_DAYS = 45


MONTH_CODES = "123456789abc"


class Ndbc:
    source_id = SOURCE_ID
    title = "NOAA NDBC buoy sea-surface temperature, wind, waves and pressure"
    max_chunk_days = 366
    update_overlap_days = 2
    reread_days = REREAD_DAYS  # also swaps realtime values for the checked monthly ones

    def __init__(self, stations: dict | None = None, today: date | None = None):
        self.stations = stations or STATIONS
        self._today = today

    def plan(self, start: date, end: date, fetch=None) -> list[Request]:
        today = self._today or utc_now().date()
        out = []
        for station in self.stations:
            ctx = {"start": start.isoformat(), "end": end.isoformat()}
            # Realtime first: archive files requested after it replace its
            # unchecked values wherever both cover the same timestamp.
            if end >= today - timedelta(days=REALTIME_DAYS):
                out.append(Request(f"https://www.ndbc.noaa.gov/data/realtime2/{station}.txt",
                                   None, "realtime2", station, ctx, allow_status=(404,)))
            for year in range(start.year, end.year + 1):
                annual = year < today.year
                # Until last year's annual file is out (February; March leaves room for a late one) its
                # monthly files are the only checked values. Without them the realtime file requested
                # above would replace the checked values already stored for the end of the year.
                monthly = not annual or (year == today.year - 1 and today.month <= 3)
                first = start.month if year == start.year else 1
                last = end.month if year == end.year else 12
                if not annual:
                    last = min(last, today.month - 1)       # completed months only
                for m in range(first, last + 1) if monthly else ():
                    # NDBC keeps the newest archived month as {station}.txt and renames
                    # older months to {station}{code}{year}.txt.gz, code = 1-9 for
                    # Jan-Sep and a/b/c for Oct/Nov/Dec (directory listings checked
                    # 2026-12-21). Ask for both; whichever is absent answers 404.
                    base = f"https://www.ndbc.noaa.gov/data/stdmet/{MONTHS[m - 1]}/{station}"
                    for url in (f"{base}{MONTH_CODES[m - 1]}{year}.txt.gz", f"{base}.txt"):
                        out.append(Request(url, None, "stdmet_monthly", station, ctx, allow_status=(404,)))
                if annual:
                    out.append(Request(f"https://www.ndbc.noaa.gov/data/historical/stdmet/{station}h{year}.txt.gz",
                                       None, "stdmet_annual", station, ctx, allow_status=(404,)))
        return out

    def parse(self, payload: RawPayload) -> ParseResult:
        req = payload.request
        if payload.status == 404:
            return ParseResult(note=f"not published by NDBC (HTTP 404): {req.url}")
        content = payload.content
        if content[:2] == b"\x1f\x8b":
            content = gzip.decompress(content)
        text = content.decode("latin-1")
        lo = date.fromisoformat(req.context["start"])
        hi = date.fromisoformat(req.context["end"])
        name, lat, lon = self.stations[req.station_id]
        quality = "realtime_unqc" if req.dataset == "realtime2" else "ndbc_archive_qc"
        # One stored dataset for all file kinds, so archive rows replace realtime rows.
        rows = parse_stdmet(text, req.station_id, "stdmet", lat, lon, quality, payload.sha256, lo, hi)
        return ParseResult(rows, [Station(SOURCE_ID, req.station_id, name, lat, lon,
                                          extra={"coordinates_from": "ndbc activestations.xml"})])


def parse_stdmet(text: str, station: str, dataset: str, lat: float, lon: float,
                 quality: str, sha: str | None, lo: date, hi: date) -> list[Observation]:
    """Parse NDBC standard meteorological text (all header vintages since 1970s)."""
    lines = [l for l in text.splitlines() if l.strip()]
    if not lines:
        return []
    header = lines[0].lstrip("#").split()
    body = [l for l in lines[1:] if not l.startswith("#")]
    idx = {name: i for i, name in enumerate(header)}
    year_col = next((c for c in ("YY", "YYYY") if c in idx), None)
    if year_col is None or "MM" not in idx or "DD" not in idx or "hh" not in idx:
        raise ValueError(f"unrecognized NDBC header: {header}")
    # Every header vintage carries all of these (a buoy without the sensor prints missing markers),
    # so a variable with no column means a column was renamed, not that there is nothing to report.
    found = {COLUMNS[col][0] for col in header if col in COLUMNS}
    lost = [col for col, (variable, _, _) in COLUMNS.items() if variable not in found]
    if lost:
        raise ValueError(f"{SOURCE_ID} {dataset}: the provider's format changed, the header lacks "
                         f"{', '.join(map(repr, lost))}: {header}")
    rows = []
    for line in body:
        f = line.split()
        if len(f) < len(header):
            continue
        year = int(f[idx[year_col]])
        if year < 100:
            year += 1900
        minute = int(f[idx["mm"]]) if "mm" in idx else 0
        stamp = datetime(year, int(f[idx["MM"]]), int(f[idx["DD"]]), int(f[idx["hh"]]), minute,
                         tzinfo=timezone.utc)
        if not lo <= stamp.date() <= hi:
            continue
        for col, (variable, unit, missing) in COLUMNS.items():
            if col not in idx:           # the other spelling of WD/WDIR or BAR/PRES
                continue
            raw = f[idx[col]]
            value, canon = to_canonical(variable, parse_number(raw, missing), unit)
            rows.append(Observation(
                source_id=SOURCE_ID, dataset=dataset, station_id=station,
                timestamp_utc=iso_utc(stamp), time_basis=INSTANT, variable=variable,
                aggregation="instantaneous", value=value, unit=canon, original_value=raw,
                original_unit=unit, latitude=lat, longitude=lon,
                depth_m=None, quality_flag=quality, raw_sha256=sha))
    # A column that is missing on every row means the buoy has no such sensor
    # (e.g. CDIP wave buoy 46243 reports no wind); that is not a data gap, so
    # those all-null series are dropped. Partial gaps stay as null values.
    measured = {r.variable for r in rows if r.value is not None}
    return [r for r in rows if r.variable in measured]
