"""USGS Water Data OGC API: Columbia River discharge, stage, turbidity, temperature.

API: https://api.waterdata.usgs.gov/ogcapi/v1/  (collections ``continuous`` and ``daily``)
Series were chosen from the live ``time-series-metadata`` collection (December 2026):

* USGS-14246900 Columbia R. at Port Westward near Quincy, OR (tidal; nearest discharge gage to the estuary)
* USGS-14144700 Columbia R. at Vancouver, WA (tidal)
* USGS-14105700 Columbia R. at The Dalles, OR (free-flowing reference; daily record from 1878)

An optional ``USGS_API_KEY`` environment variable is sent if present (rate limits only).
"""
from __future__ import annotations

from datetime import date, datetime, time, timezone
import json
import os
from urllib.parse import urljoin, urlsplit

from ..core import (INSTANT, LOCAL_STANDARD_DAY, REREAD_DAYS, Observation, ParseResult, RawPayload, Request,
                    Station, iso_utc, parse_number, redact_url, require_fields)
from ..units import to_canonical

BASE = "https://api.waterdata.usgs.gov/ogcapi/v1/collections/"
SOURCE_ID = "usgs_waterdata"

PARAMETERS = {
    "00060": "discharge",
    "72137": "discharge_tidally_filtered",
    "63680": "turbidity",
    "00065": "gage_height",
    "00010": "water_temperature",
}
STATISTICS = {"00011": "instantaneous", "00003": "daily_mean", "00001": "daily_max",
              "00002": "daily_min", "00008": "daily_median"}

# Present on every record of all 1.57 million archived up to 2026-12-25; ``qualifier`` is usually null.
RECORD_FIELDS = ("monitoring_location_id", "parameter_code", "statistic_id", "time", "value", "unit_of_measure",
                 "approval_status", "qualifier")

# (collection, site, parameter, statistic or None)
SERIES = [
    ("continuous", "USGS-14246900", "00060", None),
    ("continuous", "USGS-14246900", "72137", None),
    ("continuous", "USGS-14246900", "63680", None),
    ("continuous", "USGS-14246900", "00065", None),
    ("continuous", "USGS-14144700", "00060", None),
    ("continuous", "USGS-14105700", "00060", None),
    ("continuous", "USGS-14105700", "00010", None),
    ("daily", "USGS-14246900", "00060", "00003"),
    ("daily", "USGS-14246900", "72137", "00003"),
    ("daily", "USGS-14144700", "00060", "00003"),
    ("daily", "USGS-14105700", "00060", "00003"),
]


class UsgsWaterData:
    source_id = SOURCE_ID
    title = "USGS Columbia River discharge, stage, turbidity and water temperature"
    max_chunk_days = 30          # 5-minute series: ~8,640 rows per series per window
    update_overlap_days = 7      # provisional values are revised; re-read a week
    reread_days = REREAD_DAYS
    page_size = 10000
    min_request_interval = 4.0   # keyless callers hit HTTP 429 at full speed (Dec 2026)

    def __init__(self, series: list | None = None):
        self.series = series or SERIES

    def plan(self, start: date, end: date, fetch=None) -> list[Request]:
        out = []
        for collection, site, param, stat in self.series:
            if collection == "continuous":
                t0 = datetime.combine(start, time.min, tzinfo=timezone.utc)
                t1 = datetime.combine(end, time(23, 59, 59), tzinfo=timezone.utc)
                span = f"{iso_utc(t0)}/{iso_utc(t1)}"
            else:
                span = f"{start.isoformat()}/{end.isoformat()}"
            params = {"monitoring_location_id": site, "parameter_code": param, "time": span,
                      "f": "json", "limit": self.page_size}
            if stat:
                params["statistic_id"] = stat
            key = os.environ.get("USGS_API_KEY")
            if key:
                params["api_key"] = key
            out.append(Request(BASE + collection + "/items", params, dataset=collection,
                               station_id=site, context={"parameter": param}))
        return out

    def parse(self, payload: RawPayload) -> ParseResult:
        req = payload.request
        doc = json.loads(payload.content)
        features = doc.get("features")
        if not isinstance(features, list):
            raise ValueError("USGS response lacks GeoJSON features")
        require_fields(doc, ("links",), SOURCE_ID, req.dataset)   # without them later pages are lost
        param = req.context["parameter"]
        variable = PARAMETERS[param]
        rows, stations = [], {}
        for feat in features:
            require_fields(feat, ("properties", "geometry"), SOURCE_ID, req.dataset)
            p = feat["properties"]
            require_fields(p, RECORD_FIELDS, SOURCE_ID, req.dataset)
            if p["monitoring_location_id"] != req.station_id or p["parameter_code"] != param:
                raise ValueError("USGS response contains an unexpected site or parameter")
            lon, lat = _coords(feat)
            if req.station_id not in stations:
                stations[req.station_id] = Station(SOURCE_ID, req.station_id, None, lat, lon)
            raw, unit = p["value"], p["unit_of_measure"]
            value, canon = to_canonical(variable, parse_number(raw), unit)
            if req.dataset == "continuous":
                stamp = datetime.fromisoformat(p["time"].replace("Z", "+00:00"))
                if stamp.tzinfo is None:
                    raise ValueError("USGS continuous timestamp lacks a timezone")
                ts, basis = iso_utc(stamp), INSTANT
            else:
                ts, basis = f"{date.fromisoformat(p['time'][:10]).isoformat()}T00:00:00Z", LOCAL_STANDARD_DAY
            qualifier = p["qualifier"]
            rows.append(Observation(
                source_id=SOURCE_ID, dataset=req.dataset, station_id=req.station_id,
                timestamp_utc=ts, time_basis=basis, variable=variable,
                aggregation=STATISTICS.get(p["statistic_id"], str(p["statistic_id"])),
                value=value, unit=canon, original_value=None if raw is None else str(raw),
                original_unit=unit, latitude=lat, longitude=lon,
                quality_flag=p["approval_status"],
                qualifier=json.dumps(qualifier) if isinstance(qualifier, list) else qualifier,
                raw_sha256=payload.sha256))
        return ParseResult(rows, list(stations.values()), next_request=_next(req, doc, features))


def _coords(feature: dict) -> tuple[float | None, float | None]:
    geom = feature["geometry"] or {}
    c = geom.get("coordinates") if geom.get("type") == "Point" else None
    return (float(c[0]), float(c[1])) if c and len(c) >= 2 else (None, None)


def _next(req: Request, doc: dict, features: list) -> Request | None:
    hrefs = [l.get("href") for l in doc["links"] if l.get("rel") == "next"]
    if not hrefs:
        return None
    if not features:
        raise ValueError("USGS returned a next link with an empty page")
    url = urljoin(BASE, hrefs[0])
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname != "api.waterdata.usgs.gov":
        raise ValueError(f"refusing USGS pagination URL on another host: {redact_url(url)}")
    return Request(url, None, dataset=req.dataset, station_id=req.station_id, context=req.context)
