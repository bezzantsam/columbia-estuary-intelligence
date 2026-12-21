"""NOAA OISST v2.1 daily sea-surface temperature off the Columbia mouth, via NOAA ERDDAP.

Dataset: ``ncdcOisst21Agg_LonPM180`` on https://coastwatch.pfeg.noaa.gov/erddap/
0.25 degree grid, daily, 1981-09-01 onward; the newest days lag two to three weeks
behind real time (the dataset's ``time_coverage_end`` is read before each run and
the request is clipped to it). Cells are 0.25 degree averages, not point readings.
Land or ice cells are returned as NaN and stored as null values.

The same server also publishes the preliminary near-real-time version,
``ncdcOisst21NrtAgg_LonPM180`` (2020-05-04 onward, about one day behind real
time). It is stored under the same source_id but the separate dataset key
``oisst_v21_daily_preliminary`` so preliminary and final values never overwrite
each other; the final product supersedes it about two to three weeks later.
Every plan() asks for both products.
"""
from __future__ import annotations

import csv
from datetime import date, datetime, timezone
import io
from urllib.parse import quote

from ..core import UTC_DAY, Observation, ParseResult, RawPayload, Request, Station, iso_utc, parse_number
from ..units import to_canonical

SERVER = "https://coastwatch.pfeg.noaa.gov/erddap"
DATASET = "ncdcOisst21Agg_LonPM180"
PRELIM_DATASET = "ncdcOisst21NrtAgg_LonPM180"
FINAL_KEY = "oisst_v21_daily"
PRELIM_KEY = "oisst_v21_daily_preliminary"
# stored dataset key -> ERDDAP dataset id
PRODUCTS = {FINAL_KEY: DATASET, PRELIM_KEY: PRELIM_DATASET}
SOURCE_ID = "erddap_oisst"
# Ocean cells immediately west of the river mouth (cell centres).
LAT_RANGE = (46.125, 46.375)
LON_RANGE = (-124.625, -124.125)


class ErddapOisst:
    source_id = SOURCE_ID
    title = "NOAA OISST v2.1 daily sea-surface temperature (ERDDAP)"
    max_chunk_days = 92       # NOAA ERDDAP returned repeated 503s for year-long requests
    min_request_interval = 5.0
    update_overlap_days = 14   # preliminary days are replaced by final values
    update_dataset = FINAL_KEY  # update windows start from the final product's newest day

    def __init__(self, coverage_end: date | None = None, prelim_coverage_end: date | None = None,
                 prelim_coverage_start: date | None = None):
        self._coverage = {FINAL_KEY: coverage_end, PRELIM_KEY: prelim_coverage_end}
        self._prelim_start = prelim_coverage_start

    def _read_coverage(self, fetch, key: str) -> date:
        if self._coverage[key] is None:
            info = fetch.get(Request(f"{SERVER}/info/{PRODUCTS[key]}/index.csv", None, "info"))
            for row in csv.reader(io.StringIO(info.content.decode("utf-8", "replace"))):
                if len(row) >= 5 and row[1] == "NC_GLOBAL" and row[2] == "time_coverage_end":
                    self._coverage[key] = date.fromisoformat(row[4][:10])
                elif (key == PRELIM_KEY and len(row) >= 5 and row[1] == "NC_GLOBAL"
                      and row[2] == "time_coverage_start"):
                    self._prelim_start = date.fromisoformat(row[4][:10])
            if self._coverage[key] is None:
                raise ValueError("ERDDAP info lacks time_coverage_end")
        return self._coverage[key]

    def coverage_end(self, fetch) -> date:
        """Coverage end of the final product."""
        return self._read_coverage(fetch, FINAL_KEY)

    def prelim_coverage_end(self, fetch) -> date:
        return self._read_coverage(fetch, PRELIM_KEY)

    def plan(self, start: date, end: date, fetch=None) -> list[Request]:
        """One request per product (final, then preliminary), each clipped to its own coverage."""
        requests = []
        for key in (FINAL_KEY, PRELIM_KEY):
            last = self._read_coverage(fetch, key)
            lo = start
            if key == PRELIM_KEY and self._prelim_start is not None:
                lo = max(start, self._prelim_start)
            hi = min(end, last)
            if hi < lo:
                continue
            query = (f"sst[({lo.isoformat()}T12:00:00Z):({hi.isoformat()}T12:00:00Z)][(0.0)]"
                     f"[({LAT_RANGE[0]}):({LAT_RANGE[1]})][({LON_RANGE[0]}):({LON_RANGE[1]})]")
            requests.append(Request(f"{SERVER}/griddap/{PRODUCTS[key]}.csv?{quote(query, safe='(),:.-')}", None,
                                    key, station_id=None, context={"coverage_end": last.isoformat()}))
        return requests

    def parse(self, payload: RawPayload) -> ParseResult:
        reader = csv.reader(io.StringIO(payload.content.decode("utf-8")))
        header, units = next(reader), next(reader)
        if header[:5] != ["time", "zlev", "latitude", "longitude", "sst"] or units[4] != "degree_C":
            raise ValueError(f"unexpected ERDDAP columns {header} / units {units}")
        key = payload.request.dataset
        if key not in PRODUCTS:
            raise ValueError(f"unexpected OISST dataset key {key!r}")
        rows, stations = [], {}
        for rec in reader:
            if not rec:
                continue
            stamp = datetime.fromisoformat(rec[0].replace("Z", "+00:00")).astimezone(timezone.utc)
            lat, lon = float(rec[2]), float(rec[3])
            cell = f"oisst_{lat:.3f}_{lon:.3f}"
            stations.setdefault(cell, Station(SOURCE_ID, cell, f"OISST 0.25deg cell centre {lat}, {lon}",
                                              lat, lon, extra={"grid": "0.25 degree", "dataset": DATASET}))
            value, unit = to_canonical("sea_surface_temperature", parse_number(rec[4]), "degC")
            day = stamp.replace(hour=0, minute=0, second=0)
            rows.append(Observation(
                source_id=SOURCE_ID, dataset=key, station_id=cell,
                timestamp_utc=iso_utc(day), time_basis=UTC_DAY, variable="sea_surface_temperature",
                aggregation="daily_mean_gridded", value=value, unit=unit, original_value=rec[4],
                original_unit="degree_C", latitude=lat, longitude=lon, depth_m=0.0,
                raw_sha256=payload.sha256))
        return ParseResult(rows, list(stations.values()))
