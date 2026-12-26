"""NOAA CO-OPS tidal current predictions in the lower Columbia (flood / ebb / slack events).

API: https://api.tidesandcurrents.noaa.gov/api/prod/datagetter  product=currents_predictions
Stations: the 19 CO-OPS current-prediction stations (bin 1) listed by
https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations.json?type=currentpredictions
inside 45.9-46.5 N, 124.3-122.8 W (checked 2026-12-20); names and coordinates below are
copied from that response.

These are **predictions** (harmonic, astronomical), not measurements: there is no active
observed-current station in the estuary. The default response gives one row per event
(maximum flood, maximum ebb, slack). ``Velocity_Major`` is cm/s along the principal axis,
positive on flood and negative on ebb; it is stored in m/s with its sign. The provider limits
one request to 31 days. Predictions exist for past and future dates (e.g. 2000 verified).
The answer leaves out an event in the last minute (23:59) of the last day asked for (seen on
2026-12-26). The daily update reads that day again, so only a long backfill can miss one, where
two of its chunks meet.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import json

from ..core import (INSTANT, Observation, ParseResult, RawPayload, Request, Station, iso_utc, parse_number,
                    require_fields)
from ..units import to_canonical

URL = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"
SOURCE_ID = "noaa_currents"
STATIONS = {
    "PCT1106": ("Sand Island Tower, 1nm SE of (midchannel)", 46.25283, -123.99083),
    "PCT1111": ("Sand Island Tower, 0.9nm SE of (north channel)", 46.25783, -123.9945),
    "PCT1116": ("Baker Bay entrance, E of Sand Island Tower", 46.262, -123.998),
    "PCT1121": ("Clatsop Spit, NNE of", 46.24617, -123.99417),
    "PCT1126": ("Sand Island, SSE of", 46.2555, -123.968),
    "PCT1146": ("Youngs Bay Bridge", 46.17783, -123.86833),
    "PCT1151": ("Hammond, northeast of ship channel", 46.21117, -123.9345),
    "PCT1156": ("McGowan, SSW of", 46.2395, -123.91533),
    "PCT1161": ("Point Ellice, east of", 46.24167, -123.84833),
    "PCT1166": ("Point Adams, NNE OF", 46.22783, -123.9675),
    "PCT1171": ("Chinook Point, WSW of", 46.24217, -123.96417),
    "PCT1176": ("Tongue Point, northwest of", 46.21917, -123.76667),
    "PCT1186": ("Woody Island Channel", 46.2395, -123.67333),
    "PCT1191": ("Woody Island Channel (off Seal Island)", 46.2175, -123.62917),
    "PCT1201": ("Quinn Island, Prairie Channel", 46.23717, -123.50333),
    "PCT1206": ("Clifton Channel", 46.21783, -123.46533),
    "PCT1216": ("Hunting Island, south of", 46.20717, -123.40417),
    "PCT1231": ("Cathlamet Channel, SE of Nassa Point", 46.15617, -123.315),
    "PCT1251": ("Walker Island, south of", 46.14117, -123.04583),
}
EVENT_FIELDS = ("Type", "Time", "Velocity_Major", "Depth", "Bin", "meanFloodDir", "meanEbbDir")
EVENT_AGGREGATION = {"flood": "event_max_flood", "ebb": "event_max_ebb", "slack": "event_slack"}


class NoaaCurrents:
    source_id = SOURCE_ID
    title = "NOAA CO-OPS tidal current predictions (flood/ebb/slack events)"
    max_chunk_days = 31
    update_overlap_days = 1     # no weekly re-read: predictions are computed, none arrive late
    # 19 stations x one request per month: CO-OPS answered a fast multi-year
    # backfill with HTTP 403 "Forbidden" partway through (2026-12-20), so pace.
    min_request_interval = 2.0

    def __init__(self, stations: dict | None = None):
        self.stations = stations or STATIONS

    def plan(self, start: date, end: date, fetch=None) -> list[Request]:
        return [Request(URL, {"station": sid, "product": "currents_predictions",
                              "begin_date": start.strftime("%Y%m%d"), "end_date": end.strftime("%Y%m%d"),
                              "time_zone": "gmt", "units": "metric", "format": "json",
                              "application": "ColumbiaEstuaryIntelligence"},
                        dataset="currents_predictions", station_id=sid) for sid in self.stations]

    def parse(self, payload: RawPayload) -> ParseResult:
        req = payload.request
        doc = json.loads(payload.content)
        if "error" in doc:
            message = str(doc["error"].get("message", doc["error"]))
            if "No data was found" in message or "No Predictions data was found" in message:
                return ParseResult(note=f"provider reported no data: {message.strip()[:120]}")
            raise ValueError(f"CO-OPS currents error for {req.station_id}: {message.strip()}")
        block = doc.get("current_predictions") or {}
        events = block.get("cp")
        if not isinstance(events, list) or "cm/s" not in str(block.get("units", "")):
            raise ValueError(f"unexpected currents_predictions payload: {str(doc)[:200]}")
        name, lat, lon = self.stations[req.station_id]
        rows = []
        for ev in events:
            require_fields(ev, EVENT_FIELDS, SOURCE_ID, req.dataset)
            kind = str(ev["Type"]).lower()
            if kind not in EVENT_AGGREGATION:
                raise ValueError(f"unknown current event type {ev['Type']!r}")
            stamp = datetime.strptime(ev["Time"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
            raw = ev["Velocity_Major"]
            value, unit = to_canonical("current_velocity_major_predicted",
                                       parse_number(raw), "cm/s")
            rows.append(Observation(
                source_id=SOURCE_ID, dataset="currents_predictions", station_id=req.station_id,
                timestamp_utc=iso_utc(stamp), time_basis=INSTANT,
                variable="current_velocity_major_predicted", aggregation=EVENT_AGGREGATION[kind],
                value=value, unit=unit, original_value=None if raw is None else str(raw),
                original_unit="cm/s", latitude=lat, longitude=lon,
                depth_m=parse_number(ev["Depth"]),
                qualifier=json.dumps({"bin": ev["Bin"], "mean_flood_dir_deg": ev["meanFloodDir"],
                                      "mean_ebb_dir_deg": ev["meanEbbDir"]}, sort_keys=True),
                raw_sha256=payload.sha256))
        return ParseResult(rows, [Station(SOURCE_ID, req.station_id, name, lat, lon,
                                          extra={"coordinates_from": "CO-OPS mdapi currentpredictions"})])
