"""NOAA NWFSC West Coast Groundfish Bottom Trawl Survey near the Columbia River mouth.

API (FRAM Data Warehouse, public, no key): https://www.webapps.nwfsc.noaa.gov/trips/api/v1/source
  /trawl.operation_haul_fact/selection.json?filters=date_dim$year=YYYY   -> JSON list, one object per haul
  /trawl.catch_fact/selection.csv?filters=field_identified_taxonomy_dim$scientific_name=<name>,date_dim$year=YYYY
                                                                           -> CSV, one row per haul with that taxon
``filters`` is comma-separated ``field=value``. Verified live 2026-12-20 for 2022 and 2023
(660 / 686 hauls coastwide; 228 / 233 Dungeness rows). ``/{table}/variables`` was checked and
returns the whole table as data, not a field list, so field meanings below come from the
field names and values seen, not from provider documentation.

What is kept:

* Hauls: only project ``Groundfish Slope and Shelf Combination Survey`` (the WCGBTS, 2003+;
  the same table also carries the older AFSC/RACE and NWFSC slope surveys, which are skipped)
  whose haul position (``latitude_dd``/``longitude_dd``) falls inside ``BOX``. Each haul gives
  near-bottom temperature, salinity and dissolved oxygen measured at the gear
  (``*_at_gear_*_der``, derived by NWFSC from the net-mounted sensors). Oxygen arrives in ml/L
  and is converted to mg/L; ``original_value`` keeps ml/L.
* Catch: Dungeness crab rows (``SPECIES``) for hauls in the box, joined to the haul on
  ``trawl_id`` for position, date and depth. The catch table has no coordinates of its own.

Time: ``datetime_utc_iso`` is always midnight (a date only). The tow start/end clock times
(``sampling_start_hhmmss``/``sampling_end_hhmmss``) carry no time zone; their order within a day
(daylight tows from ~06:00 to ~19:00) matches Pacific local time, and the date matches that local
day. So rows use ``time_basis = local_day`` with ``timestamp_utc = <date>T00:00:00Z`` and the raw
clock times go in ``qualifier``; no UTC instant is inferred.

Zero catches: catch_fact lists only hauls where the taxon was caught. A haul in the box with no
Dungeness row is very likely a zero catch, but the API does not say so and this pipeline does
not write zeros it was not given. Derive zeros downstream from the ``haul`` rows if wanted.

``quality_flag`` = haul ``performance`` (Satisfactory / Unsatisfactory); nothing is dropped on it.
"""
from __future__ import annotations

import csv
from datetime import date
import io
import json

from ..core import LOCAL_DAY, Observation, ParseResult, RawPayload, Request, Station, parse_number
from ..units import to_canonical

BASE = "https://www.webapps.nwfsc.noaa.gov/trips/api/v1/source"
HAUL_URL = f"{BASE}/trawl.operation_haul_fact/selection.json"
CATCH_URL = f"{BASE}/trawl.catch_fact/selection.csv"
SOURCE_ID = "nwfsc_trawl"
PROJECT = "Groundfish Slope and Shelf Combination Survey"

# Columbia River mouth and adjacent shelf: lat 45.8-46.8 N, lon 125.0-123.8 W (WGS84 decimal degrees).
BOX = {"lat_min": 45.8, "lat_max": 46.8, "lon_min": -125.0, "lon_max": -123.8}

# scientific name -> variable prefix (each prefix needs _count/_weight/_cpue in units.py)
SPECIES = {"Cancer magister": "dungeness_crab"}

# haul field -> (variable, provider unit)
HAUL_FIELDS = {
    "temperature_at_gear_c_der": ("bottom_temperature", "degC"),
    "salinity_at_gear_psu_der": ("bottom_salinity", "PSU"),
    "o2_at_gear_ml_per_l_der": ("bottom_dissolved_oxygen", "ml/L"),
}
HAUL_REQUIRED = {"trawl_id", "datetime_utc_iso", "latitude_dd", "longitude_dd", "depth_hi_prec_m",
                 "project", "performance", *HAUL_FIELDS,
                 # kept in the qualifier or the station's extra fields; present, though often null,
                 # on every one of the 22,838 haul records archived up to 2026-12-25
                 "sampling_start_hhmmss", "sampling_end_hhmmss", "station_invalid", "vessel", "tow", "pass",
                 "leg", "area_swept_ha_der", "gear_start_latitude_dd", "gear_start_longitude_dd",
                 "gear_end_latitude_dd", "gear_end_longitude_dd"}
# catch column -> (variable suffix, aggregation, provider unit)
CATCH_FIELDS = {
    "total_catch_numbers": ("count", "haul_total", "count"),
    "total_catch_wt_kg": ("weight", "haul_total", "kg"),
    "cpue_kg_per_ha_der": ("cpue", "haul_derived", "kg/ha"),
}
CATCH_REQUIRED = {"trawl_id", "scientific_name", "performance", "partition", *CATCH_FIELDS}


def in_box(lat: float | None, lon: float | None) -> bool:
    return (lat is not None and lon is not None
            and BOX["lat_min"] <= lat <= BOX["lat_max"] and BOX["lon_min"] <= lon <= BOX["lon_max"])


class NwfscTrawl:
    source_id = SOURCE_ID
    title = "NOAA NWFSC West Coast Groundfish Bottom Trawl Survey (Columbia mouth box)"
    max_chunk_days = 366
    update_overlap_days = 366   # survey data for a year are published after the season

    def __init__(self, species: dict[str, str] | None = None):
        self.species = species or SPECIES
        self._hauls: dict[str, dict] = {}   # trawl_id -> in-box haul, filled by haul parses
        self._years: set[int] = set()       # years whose haul response has been parsed

    def plan(self, start: date, end: date, fetch=None) -> list[Request]:
        out = []
        window = {"start": start.isoformat(), "end": end.isoformat()}
        for year in range(start.year, end.year + 1):
            ctx = {**window, "year": year}
            # Hauls first: catch rows get their position and date from them.
            out.append(Request(HAUL_URL, {"filters": f"date_dim$year={year}"}, dataset="haul",
                               context=ctx))
            for name in self.species:
                out.append(Request(
                    CATCH_URL,
                    {"filters": f"field_identified_taxonomy_dim$scientific_name={name},date_dim$year={year}"},
                    dataset="catch", context={**ctx, "species": name}))
        return out

    def parse(self, payload: RawPayload) -> ParseResult:
        if payload.request.dataset == "haul":
            return self._parse_hauls(payload)
        return self._parse_catch(payload)

    # -- hauls -------------------------------------------------------------
    def _parse_hauls(self, payload: RawPayload) -> ParseResult:
        ctx = payload.request.context
        doc = json.loads(payload.content or b"[]")
        if not isinstance(doc, list):
            raise ValueError(f"NWFSC haul response is not a list: {str(doc)[:200]}")
        self._years.add(int(ctx["year"]))
        if not doc:
            return ParseResult(note=f"provider returned no hauls for {ctx['year']}")
        rows, stations, other_project = [], [], 0
        for rec in doc:
            missing = HAUL_REQUIRED - set(rec)
            if missing:
                raise ValueError(f"NWFSC haul record lacks fields {sorted(missing)}")
            if rec["project"] != PROJECT:
                other_project += 1
                continue
            lat, lon = parse_number(rec["latitude_dd"]), parse_number(rec["longitude_dd"])
            if not in_box(lat, lon):
                continue
            day = rec["datetime_utc_iso"][:10]
            date.fromisoformat(day)  # raises on an unexpected format
            if not ctx["start"] <= day <= ctx["end"]:
                continue
            tid = str(rec["trawl_id"])
            depth = parse_number(rec["depth_hi_prec_m"])
            qualifier = (f"sampling_start_hhmmss={rec['sampling_start_hhmmss']};"
                         f"sampling_end_hhmmss={rec['sampling_end_hhmmss']};"
                         f"station_invalid={rec['station_invalid']}")
            haul = {"day": day, "lat": lat, "lon": lon, "depth": depth,
                    "performance": rec["performance"], "qualifier": qualifier}
            self._hauls[tid] = haul
            stations.append(Station(
                SOURCE_ID, tid, f"{rec['vessel']} {day} tow {rec['tow']}", lat, lon,
                extra={"project": rec["project"], "vessel": rec["vessel"], "date": day,
                       "pass": rec["pass"], "leg": rec["leg"], "depth_m": depth,
                       "performance": rec["performance"],
                       "area_swept_ha": parse_number(rec["area_swept_ha_der"]),
                       "gear_start": [rec["gear_start_latitude_dd"], rec["gear_start_longitude_dd"]],
                       "gear_end": [rec["gear_end_latitude_dd"], rec["gear_end_longitude_dd"]]}))
            for field, (variable, unit) in HAUL_FIELDS.items():
                raw = rec[field]
                value, canon = to_canonical(variable, parse_number(raw), unit)
                rows.append(self._obs("haul", tid, haul, variable, "haul_derived", value, canon,
                                      raw, unit, payload.sha256))
        note = f"{len(stations)} hauls in box of {len(doc)} coastwide"
        if other_project:
            note += f"; {other_project} hauls from other survey projects skipped"
        return ParseResult(rows, stations, note=note)

    # -- catch -------------------------------------------------------------
    def _parse_catch(self, payload: RawPayload) -> ParseResult:
        ctx = payload.request.context
        if int(ctx["year"]) not in self._years:
            raise RuntimeError("catch parsed before the hauls of the same year; plan order broken")
        text = (payload.content or b"").decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
        if reader.fieldnames is None:
            return ParseResult(note=f"provider returned an empty catch file for {ctx['year']}")
        missing = CATCH_REQUIRED - set(reader.fieldnames)
        if missing:
            raise ValueError(f"NWFSC catch CSV lacks columns {sorted(missing)}")
        prefix = self.species[ctx["species"]]
        rows, total, kept = [], 0, 0
        for rec in reader:
            total += 1
            if rec["scientific_name"] != ctx["species"]:
                raise ValueError(f"unexpected taxon {rec['scientific_name']!r} in {ctx['species']} catch")
            if rec["partition"] not in (None, "", "NA"):
                raise ValueError(f"partitioned catch row for trawl {rec['trawl_id']}; not handled")
            haul = self._hauls.get(str(rec["trawl_id"]))
            if haul is None or not ctx["start"] <= haul["day"] <= ctx["end"]:
                continue   # haul outside the box, outside the window, or another project
            kept += 1
            for field, (suffix, aggregation, unit) in CATCH_FIELDS.items():
                raw = rec[field]
                value, canon = to_canonical(f"{prefix}_{suffix}", parse_number(raw, missing=("NA",)), unit)
                rows.append(self._obs("catch", str(rec["trawl_id"]), haul, f"{prefix}_{suffix}",
                                      aggregation, value, canon, raw, unit, payload.sha256,
                                      performance=rec["performance"]))
        return ParseResult(rows, note=f"{kept} of {total} {ctx['species']} catch rows in box")

    @staticmethod
    def _obs(dataset, tid, haul, variable, aggregation, value, unit, raw, raw_unit, sha,
             performance=None) -> Observation:
        return Observation(
            source_id=SOURCE_ID, dataset=dataset, station_id=tid,
            timestamp_utc=f"{haul['day']}T00:00:00Z", time_basis=LOCAL_DAY, variable=variable,
            aggregation=aggregation, value=value, unit=unit,
            original_value=None if raw in (None, "") else str(raw), original_unit=raw_unit,
            latitude=haul["lat"], longitude=haul["lon"], depth_m=haul["depth"],
            quality_flag=performance or haul["performance"], qualifier=haul["qualifier"],
            raw_sha256=sha)
