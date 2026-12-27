"""CMOP SATURN estuary observation network (temperature, salinity, dissolved oxygen), via ERDDAP.

Server: https://critfcweb.ohsu.edu/erddap (OHSU / CRITFC). Fixed stations of the
Center for Coastal Margin Observation & Prediction (CMOP), assembled by NANOOS.
Each ERDDAP dataset is one instrument at one station and nominal depth, e.g.
``saturn04_30_B_CT`` = SATURN-04 (Mott Basin), 30 cm, conductivity-temperature.

Verified 2026-12-19 from each dataset's ``/info/<id>/index.csv`` and live tabledap CSV:

* Columns used: ``time`` (UTC), ``latitude``/``longitude`` (nominal station
  position, degrees, EPSG:4326), ``depth2`` (nominal depth, **cm**, positive down;
  stored as ``depth_m`` = depth2 / 100). The reference differs by mounting (``depth2``
  ``comment`` attribute, read 2026-12-21): the floating sensors (saturn04 30 cm, saturn02,
  saturn07, saturn09) say "measured relative to the water surface"; the fixed ones
  (saturn03 240/1300 cm, saturn04 620 cm) say "nominal depth ... relative to mean sea
  level", tied by the provider to NGVD29 through Tongue Point. So a fixed sensor's
  distance below the actual surface changes with the tide.
* CT datasets: ``temperature`` (degree_C), ``salinity`` (practical salinity,
  units "1"; stored as PSU, numerically identical).
* Oxygen datasets: ``oxygen`` (concentration, **ml/l**; stored as mg/L using
  1 ml/L O2 = 1.42905 mg/L, i.e. 31.9988 g/mol / 22.3916 L/mol ideal-gas molar
  volume at STP; original ml/l value kept) and ``oxygensat`` (percent saturation).
* Turbidity datasets: ``turbidity`` (units "1"; the column ``comment`` says "reported as a
  dimensionless value in Nephelometric Turbidity Units (NTU)"; stored as ``turbidity_ntu``,
  NTU, deliberately separate from the USGS ``turbidity`` in FNU). Fluorometer datasets:
  ``chlorophyll`` ("Chlorophyll fluorescence", ``microg/l``; stored as
  ``chlorophyll_fluorescence``, ug/L: a sensor estimate, not a lab chlorophyll-a). The
  provider's ``raw_*`` columns (pre-QC) are not requested. Column units verified live
  2026-12-21 against each ``/info/<id>/index.csv`` and the CSV unit row.
* Each value has a ``<var>_qc`` byte flag, kept raw in ``quality_flag``. ERDDAP
  metadata: flag_values 0..9 = no_qc_performed, good_data, probably_good_data,
  value_changed (sic "value_chaged"), bad_data_that_are_potentially_useful,
  bad_data, not_used, not_used, interpolated_value, missing_value. Nothing is
  filtered on the flag; consumers choose.
* Cadence: CT about every 2 min (some 15 s), oxygen about every 5-30 min. Records
  are gappy (seasonal buoys, outages); windows with no rows come back as HTTP 404
  "Your query produced no matching results", recorded as a note.
* License (NC_GLOBAL ``license``): "This data may be redistributed and used without
  restriction. Data provided as is with no expressed or implied assurance of
  quality assurance or quality control".

Time coverage seen 2026-12-19 (``time_coverage_start`` / ``_end``): saturn04 live to
present (CT 2020-10-01-, Oxygen 2009-09-24-; on 2026-12-21 the newest 30 cm rows were
2026-12-19T23:56Z); the saturn04 6.2 m pair, added 2026-12-21, runs CT 2023-09-01 to
2026-11-03 and Oxygen 2023-06-30 to 2026-10-27 (not reporting in December 2026); saturn03 2016/2020 to 2025-11-14;
saturn02 2016/2017 to 2025-10-23; saturn07 2022-01-01 to 2025-11; saturn09
2020-12-10 to 2023-12-05. Coverage starts are used only to skip windows that
precede a dataset entirely; ends are not assumed (stations may return).
"""
from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
import io
from urllib.parse import quote

from ..core import (INSTANT, REREAD_DAYS, Observation, ParseResult, RawPayload, Request, Station, iso_utc,
                    parse_number)
from ..units import to_canonical

SERVER = "https://critfcweb.ohsu.edu/erddap"
SOURCE_ID = "cmop_saturn"
NO_MATCH = b"Your query produced no matching results"

# station -> (ERDDAP ``platform`` long_name, nominal lat, lon from geospatial attributes)
STATIONS = {
    "saturn02": ("Offshore Buoy (SATURN-02)", 46.17345, -124.12717),
    "saturn03": ("Saturn Estuary Station 03", 46.19973, -123.94001),
    "saturn04": ("Mott Basin (SATURN-04)", 46.20361, -123.75857),
    "saturn07": ("SATURN-07", 46.286, -124.01513),
    "saturn09": ("SATURN-09", 46.1765, -123.86927),
}

# dataset id -> (station, kind, verified time_coverage_start)
# Ids are exactly the ERDDAP ``datasetID`` values listed by ``allDatasets`` on 2026-12-21;
# the sensor letter (A/B/F/P/R) is the provider's, kept so no id is guessed.
DATASETS = {
    "saturn04_30_B_CT": ("saturn04", "CT", date(2020, 10, 1)),
    "saturn04_30_F_Oxygen": ("saturn04", "Oxygen", date(2009, 9, 24)),
    "saturn04_620_A_CT": ("saturn04", "CT", date(2023, 9, 1)),         # added 2026-12-21
    "saturn04_620_A_Oxygen": ("saturn04", "Oxygen", date(2023, 6, 30)),  # added 2026-12-21
    "saturn03_240_A_CT": ("saturn03", "CT", date(2020, 10, 1)),
    "saturn03_240_A_Oxygen": ("saturn03", "Oxygen", date(2016, 1, 1)),
    "saturn03_1300_R_CT": ("saturn03", "CT", date(2020, 10, 1)),
    "saturn03_1300_R_Oxygen": ("saturn03", "Oxygen", date(2016, 1, 1)),
    "saturn02_100_P_CT": ("saturn02", "CT", date(2016, 5, 27)),
    "saturn02_100_P_Oxygen": ("saturn02", "Oxygen", date(2017, 5, 30)),
    "saturn07_100_F_CT": ("saturn07", "CT", date(2022, 1, 1)),
    "saturn07_100_F_Oxygen": ("saturn07", "Oxygen", date(2022, 1, 1)),
    "saturn09_50_F_CT": ("saturn09", "CT", date(2020, 12, 10)),
    "saturn09_50_F_Oxygen": ("saturn09", "Oxygen", date(2020, 12, 10)),
    # added 2026-12-21: more depths of the same CT / Oxygen instruments (all end 2025-10-23
    # for saturn02, 2025-11-14 for saturn03)
    "saturn02_600_P_CT": ("saturn02", "CT", date(2016, 5, 27)),
    "saturn02_1100_P_CT": ("saturn02", "CT", date(2016, 5, 27)),
    "saturn02_1600_P_CT": ("saturn02", "CT", date(2016, 5, 27)),
    "saturn02_2100_P_CT": ("saturn02", "CT", date(2016, 5, 27)),
    "saturn02_3500_P_CT": ("saturn02", "CT", date(2016, 5, 27)),
    "saturn02_600_P_Oxygen": ("saturn02", "Oxygen", date(2017, 5, 30)),
    "saturn02_1100_P_Oxygen": ("saturn02", "Oxygen", date(2017, 5, 30)),
    "saturn02_1600_P_Oxygen": ("saturn02", "Oxygen", date(2017, 5, 30)),
    "saturn02_2100_P_Oxygen": ("saturn02", "Oxygen", date(2017, 5, 30)),
    "saturn02_3500_P_Oxygen": ("saturn02", "Oxygen", date(2017, 5, 30)),
    "saturn03_820_A_CT": ("saturn03", "CT", date(2020, 10, 1)),
    "saturn03_820_A_Oxygen": ("saturn03", "Oxygen", date(2016, 1, 1)),
    # added 2026-12-21: turbidity (NTU) and chlorophyll fluorometer (ug/l) datasets with
    # rows in 2024 or later
    "saturn04_30_F_Turbidity": ("saturn04", "Turbidity", date(2020, 10, 1)),
    "saturn04_620_A_Turbidity": ("saturn04", "Turbidity", date(2023, 9, 1)),
    "saturn03_240_A_Turbidity": ("saturn03", "Turbidity", date(2010, 7, 7)),
    "saturn03_820_A_Turbidity": ("saturn03", "Turbidity", date(2010, 7, 7)),
    "saturn03_1300_R_Turbidity": ("saturn03", "Turbidity", date(2010, 7, 7)),
    "saturn07_100_F_Turbidity": ("saturn07", "Turbidity", date(2022, 1, 1)),
    "saturn04_30_F_Fluorometer": ("saturn04", "Fluorometer", date(2009, 9, 24)),
    "saturn04_620_A_Fluorometer": ("saturn04", "Fluorometer", date(2023, 6, 30)),
    "saturn03_240_A_Fluorometer": ("saturn03", "Fluorometer", date(2020, 10, 1)),
    "saturn03_820_A_Fluorometer": ("saturn03", "Fluorometer", date(2020, 10, 1)),
    "saturn03_1300_R_Fluorometer": ("saturn03", "Fluorometer", date(2020, 10, 1)),
    "saturn07_100_F_Fluorometer": ("saturn07", "Fluorometer", date(2021, 10, 1)),
}

_BASE = ["time", "latitude", "longitude", "depth2"]
_BASE_UNITS = ["UTC", "degrees_north", "degrees_east", "cm"]
# kind -> [(erddap column, erddap unit, our variable, unit name given to to_canonical)]
# The ERDDAP unit "1" is dimensionless and means different things per column, so the
# conversion unit is stated per measure (salinity "1" = PSS-78; turbidity "1" = NTU, per the
# column's ``comment``; reported as "Nephelometric Turbidity Units (NTU)").
_MEASURES = {
    "CT": [("temperature", "degree_C", "water_temperature", "degC"),
           ("salinity", "1", "salinity", "PSU")],
    "Oxygen": [("oxygen", "ml/l", "dissolved_oxygen", "ml/L"),
               ("oxygensat", "percent", "dissolved_oxygen_saturation", "%")],
    "Turbidity": [("turbidity", "1", "turbidity_ntu", "NTU")],
    "Fluorometer": [("chlorophyll", "microg/l", "chlorophyll_fluorescence", "ug/L")],
}


def columns(kind: str) -> list[str]:
    cols = list(_BASE)
    for name, _, _, _ in _MEASURES[kind]:
        cols += [name, f"{name}_qc"]
    return cols


class CmopSaturn:
    source_id = SOURCE_ID
    title = "CMOP SATURN estuary stations: temperature, salinity, dissolved oxygen, turbidity, chlorophyll fluorescence (OHSU/CRITFC ERDDAP)"
    max_chunk_days = 31
    update_overlap_days = 3   # QC can revise recent values
    reread_days = REREAD_DAYS  # stations go silent for days and deliver late

    def __init__(self, datasets: list[str] | None = None):
        unknown = set(datasets or []) - set(DATASETS)
        if unknown:
            raise KeyError(f"unverified CMOP dataset ids: {sorted(unknown)}")
        self.datasets = list(datasets) if datasets else list(DATASETS)

    def plan(self, start: date, end: date, fetch=None) -> list[Request]:
        requests = []
        stop = end + timedelta(days=1)
        for ds in self.datasets:
            station, kind, first = DATASETS[ds]
            if end < first:
                continue
            query = (f"{','.join(columns(kind))}&time>={start.isoformat()}T00:00:00Z"
                     f"&time<{stop.isoformat()}T00:00:00Z")
            url = f"{SERVER}/tabledap/{ds}.csv?{quote(query, safe='&=,:-_.')}"
            requests.append(Request(url, None, ds, station_id=station, context={"kind": kind},
                                    allow_status=(404,)))
        return requests

    def parse(self, payload: RawPayload) -> ParseResult:
        req = payload.request
        if payload.status == 404:
            if NO_MATCH in payload.content:
                return ParseResult(note="provider reported no data for this window (HTTP 404 no matching results)")
            raise ValueError(f"unexpected HTTP 404 from {req.url}: {payload.content[:300]!r}")
        station, kind, _ = DATASETS[req.dataset]
        reader = csv.reader(io.StringIO(payload.content.decode("utf-8")))
        header, units = next(reader), next(reader)
        expected = columns(kind)
        expected_units = list(_BASE_UNITS)
        for _, unit, _, _ in _MEASURES[kind]:
            expected_units += [unit, ""]
        if header != expected or units != expected_units:
            raise ValueError(f"unexpected ERDDAP columns {header} / units {units} for {req.dataset}")
        name, nom_lat, nom_lon = STATIONS[station]
        rows: list[Observation] = []
        seen_pos = None
        for rec in reader:
            if not rec:
                continue
            stamp = datetime.fromisoformat(rec[0].replace("Z", "+00:00")).astimezone(timezone.utc)
            lat, lon = parse_number(rec[1]), parse_number(rec[2])
            depth_cm = parse_number(rec[3])
            depth_m = None if depth_cm is None else depth_cm / 100.0
            seen_pos = seen_pos or (lat, lon)
            for i, (col, unit, variable, conv_unit) in enumerate(_MEASURES[kind]):
                raw, qc = rec[4 + 2 * i], rec[5 + 2 * i]
                value, canon = to_canonical(variable, parse_number(raw), conv_unit)
                rows.append(Observation(
                    source_id=SOURCE_ID, dataset=req.dataset, station_id=station,
                    timestamp_utc=iso_utc(stamp), time_basis=INSTANT, variable=variable,
                    aggregation="instantaneous", value=value, unit=canon, original_value=raw,
                    original_unit=unit, latitude=lat, longitude=lon, depth_m=depth_m,
                    quality_flag=qc.strip() or None, raw_sha256=payload.sha256))
        lat, lon = seen_pos or (nom_lat, nom_lon)
        stations = [Station(SOURCE_ID, station, name, lat, lon,
                            extra={"network": "CMOP SATURN", "erddap": SERVER})]
        return ParseResult(rows, stations)
