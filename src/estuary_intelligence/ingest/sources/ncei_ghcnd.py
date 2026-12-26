"""NOAA NCEI GHCN-Daily weather at Astoria Regional Airport (USW00094224).

API: https://www.ncei.noaa.gov/access/services/data/v1  (dataset=daily-summaries, JSON, metric)
GHCN-Daily values cover the station's local standard-time day (not the UTC day).
``<ELEMENT>_ATTRIBUTES`` = "measurement flag,quality flag,source flag[,obs time]";
a non-blank quality flag means the value failed an NCEI check and is kept but flagged.

A day with no value for an element comes without that element's two fields (55 of the 1,146 daily
records archived up to 2026-12-25 have no AWND), so an absent element is a gap here, not an error. An
element absent from every record of a response is named in the note. It is an error if the response
also has a field this pipeline does not know, because that is what a renamed element looks like.
"""
from __future__ import annotations

from datetime import date
import json

from ..core import (LOCAL_STANDARD_DAY, REREAD_DAYS, Observation, ParseResult, RawPayload, Request, Station,
                    parse_number, require_fields)
from ..units import to_canonical

URL = "https://www.ncei.noaa.gov/access/services/data/v1"
SOURCE_ID = "ncei_ghcnd"
STATIONS = ["USW00094224"]
# GHCN element -> (variable, aggregation, unit in metric output)
ELEMENTS = {
    "TMAX": ("air_temperature_max", "daily_max", "degC"),
    "TMIN": ("air_temperature_min", "daily_min", "degC"),
    "PRCP": ("precipitation", "daily_total", "mm"),
    "AWND": ("wind_speed", "daily_mean", "m/s"),
    "WSF2": ("wind_speed", "daily_fastest_2min", "m/s"),
    "WDF2": ("wind_direction", "daily_fastest_2min", "deg_true"),
}
# On every record, whatever was measured that day.
STATION_FIELDS = ("STATION", "NAME", "LATITUDE", "LONGITUDE", "ELEVATION", "DATE")
KNOWN_FIELDS = {*STATION_FIELDS, *ELEMENTS, *(f"{element}_ATTRIBUTES" for element in ELEMENTS)}


class NceiGhcnd:
    source_id = SOURCE_ID
    title = "NOAA NCEI GHCN-Daily weather, Astoria airport"
    max_chunk_days = 366
    update_overlap_days = 10   # NCEI back-fills recent days
    reread_days = REREAD_DAYS

    def __init__(self, stations: list[str] | None = None):
        self.stations = stations or STATIONS

    def plan(self, start: date, end: date, fetch=None) -> list[Request]:
        return [Request(URL, {"dataset": "daily-summaries", "stations": s,
                              "startDate": start.isoformat(), "endDate": end.isoformat(),
                              "dataTypes": ",".join(ELEMENTS), "format": "json", "units": "metric",
                              "includeAttributes": "true", "includeStationName": "true",
                              "includeStationLocation": "1"},
                        dataset="daily-summaries", station_id=s) for s in self.stations]

    def parse(self, payload: RawPayload) -> ParseResult:
        req = payload.request
        doc = json.loads(payload.content or b"[]")
        if not isinstance(doc, list):
            raise ValueError(f"NCEI returned a non-list document: {str(doc)[:200]}")
        if not doc:
            return ParseResult(note="provider returned no records for this window")
        names = set().union(*doc)
        never = [element for element in ELEMENTS if element not in names]
        unknown = sorted(names - KNOWN_FIELDS)
        if never and unknown:
            raise ValueError(f"{SOURCE_ID} {req.dataset}: the provider's format changed, no record has "
                             f"{', '.join(map(repr, never))} and there are unknown fields "
                             f"{', '.join(map(repr, unknown))}")
        rows, station = [], None
        for rec in doc:
            # The attributes carry the quality flag: a value without them would lose its flag.
            require_fields(rec, (*STATION_FIELDS,
                                 *(f"{element}_ATTRIBUTES" for element in ELEMENTS if element in rec)),
                           SOURCE_ID, req.dataset)
            if rec["STATION"] != req.station_id:
                raise ValueError("NCEI response contains an unexpected station")
            lat, lon = parse_number(rec["LATITUDE"]), parse_number(rec["LONGITUDE"])
            if station is None:
                station = Station(SOURCE_ID, req.station_id, rec["NAME"], lat, lon,
                                  extra={"elevation_m": parse_number(rec["ELEVATION"])})
            day = date.fromisoformat(rec["DATE"][:10])
            for element, (variable, aggregation, unit) in ELEMENTS.items():
                if element not in rec:
                    continue
                raw = rec[element]
                value, canon = to_canonical(variable, parse_number(raw), unit)
                attributes = rec[f"{element}_ATTRIBUTES"]
                attrs = (attributes or "").split(",")
                qflag = attrs[1].strip() if len(attrs) > 1 else ""
                rows.append(Observation(
                    source_id=SOURCE_ID, dataset="daily-summaries", station_id=req.station_id,
                    timestamp_utc=f"{day.isoformat()}T00:00:00Z", time_basis=LOCAL_STANDARD_DAY,
                    variable=variable, aggregation=aggregation, value=value, unit=canon,
                    original_value=str(raw).strip(), original_unit=unit, latitude=lat, longitude=lon,
                    quality_flag=qflag or None, qualifier=attributes,
                    raw_sha256=payload.sha256))
        note = f"no {', '.join(never)} in any of the {len(doc)} daily records" if never else None
        return ParseResult(rows, [station] if station else [], note=note)
