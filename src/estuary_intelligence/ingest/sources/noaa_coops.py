"""NOAA CO-OPS (Tides & Currents) station data for the lower Columbia.

API: https://api.tidesandcurrents.noaa.gov/api/prod/  (datagetter, JSON)
Station metadata: https://api.tidesandcurrents.noaa.gov/mdapi/prod/
Times requested as GMT (UTC); units metric. 6-minute products are limited by
the provider to 31 days per request, so windows are 30 days.

Products verified live (December 2026) at Astoria 9439040: water_level,
predictions, air_temperature, wind. Water temperature, conductivity, salinity
and air pressure returned "No data was found" at Astoria, Cape Disappointment,
Skamokawa and Wauna; water temperature is reported at Longview 9440422.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json

from ..core import (INSTANT, REREAD_DAYS, Observation, ParseResult, RawPayload, Request, Station, iso_utc,
                    parse_number, require_fields)
from ..units import to_canonical

URL = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"
SOURCE_ID = "noaa_coops"

# (station, product) -> list of (variable, record field)
SERIES = {
    ("9439040", "water_level"): [("water_level", "v")],
    ("9439040", "predictions"): [("water_level_predicted", "v")],
    ("9439040", "air_temperature"): [("air_temperature", "v")],
    ("9439040", "wind"): [("wind_speed", "s"), ("wind_direction", "d"), ("wind_gust", "g")],
    ("9440422", "water_temperature"): [("water_temperature", "v")],
}
PROVIDER_UNITS = {"water_level": "m", "water_level_predicted": "m", "air_temperature": "degC",
                  "water_temperature": "degC", "wind_speed": "m/s", "wind_gust": "m/s",
                  "wind_direction": "deg_true"}
# Flags beside the value: ``f`` on every observed product, ``q`` (preliminary/verified) on water level
# only, none on predictions.
FLAG_FIELDS = {"water_level": ("q", "f"), "predictions": ()}
DATUM = "MLLW"


PREDICTION_DAYS_AHEAD = 3

class NoaaCoops:
    source_id = SOURCE_ID
    title = "NOAA CO-OPS water level, tide predictions and meteorology"
    max_chunk_days = 30
    update_overlap_days = 3
    reread_days = REREAD_DAYS

    def __init__(self, series: dict | None = None):
        self.series = series or SERIES
        self._coords: dict[str, tuple] = {}  # predictions responses carry no metadata

    def plan(self, start: date, end: date, fetch=None) -> list[Request]:
        out = []
        for (station, product) in self.series:
            params = {"station": station, "product": product,
                      "begin_date": start.strftime("%Y%m%d"), "end_date": end.strftime("%Y%m%d"),
                      "time_zone": "gmt", "units": "metric", "format": "json",
                      "application": "ColumbiaEstuaryIntelligence"}
            if product in ("water_level", "predictions"):
                params["datum"] = DATUM
            if product == "predictions":
                params["interval"] = "6"
                # Tide predictions exist ahead of time: fetch a few days past the window.
                ahead = end + timedelta(days=PREDICTION_DAYS_AHEAD)
                params["end_date"] = ahead.strftime("%Y%m%d")
            out.append(Request(URL, params, dataset=product, station_id=station))
        return out

    def parse(self, payload: RawPayload) -> ParseResult:
        req = payload.request
        doc = json.loads(payload.content)
        if "error" in doc:
            message = str(doc["error"].get("message", doc["error"]))
            if "No data was found" in message:
                return ParseResult(note=f"provider reported no data: {message[:120]}")
            raise ValueError(f"CO-OPS error for {req.station_id}/{req.dataset}: {message}")
        records = doc.get("predictions") if req.dataset == "predictions" else doc.get("data")
        if not isinstance(records, list):
            raise ValueError("CO-OPS response has no data array")
        stations = []
        if req.dataset == "predictions":
            lat, lon = self._coords.get(req.station_id, (None, None))
        else:
            require_fields(doc, ("metadata",), SOURCE_ID, req.dataset)
            meta = doc["metadata"]
            require_fields(meta, ("name", "lat", "lon"), SOURCE_ID, req.dataset)
            lat, lon = parse_number(meta["lat"]), parse_number(meta["lon"])
            self._coords[req.station_id] = (lat, lon)
            stations.append(Station(SOURCE_ID, req.station_id, meta["name"], lat, lon))
        fields = self.series[(req.station_id, req.dataset)]
        expected = ("t", *(key for _, key in fields), *FLAG_FIELDS.get(req.dataset, ("f",)))
        rows = []
        for rec in records:
            require_fields(rec, expected, SOURCE_ID, req.dataset)
            stamp = datetime.strptime(rec["t"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
            for variable, key in fields:
                raw = rec[key]
                value, unit = to_canonical(variable, parse_number(raw), PROVIDER_UNITS[variable])
                rows.append(Observation(
                    source_id=SOURCE_ID, dataset=req.dataset, station_id=req.station_id,
                    timestamp_utc=iso_utc(stamp), time_basis=INSTANT, variable=variable,
                    aggregation="instantaneous", value=value, unit=unit,
                    original_value=None if raw is None else str(raw),
                    original_unit=PROVIDER_UNITS[variable], latitude=lat, longitude=lon,
                    vertical_datum=DATUM if variable.startswith("water_level") else None,
                    quality_flag=rec.get("q"), qualifier=rec.get("f"),
                    raw_sha256=payload.sha256))
        return ParseResult(rows, stations)
