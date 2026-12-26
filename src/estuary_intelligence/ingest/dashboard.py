"""Build a self-contained HTML dashboard from the standardized store.

    python -m estuary_intelligence.ingest dashboard            # outputs/dashboard/index.html

The page embeds its data (no server, no network requests) so it can be opened
straight from disk. Everything shown is read from ``observations_screened``:
only rows whose plausibility screen passes are plotted, values are daily means
by UTC day unless the chart says otherwise, and gaps are left as gaps — a day
with no observations is never filled in.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any

TEMPLATE = Path(__file__).with_name("dashboard_template.html")
DATA_MARKER = "/*__CEI_DATA__*/null"

# (label, source_id, station_id, variable, aggregation, dataset or None)
Series = tuple[str, str, str, str, str, "str | None"]

DAILY_CHARTS: list[dict[str, Any]] = [
    {"id": "flow", "title": "River flow", "unit": "m³/s",
     "note": "USGS daily means. Port Westward is tidal, so its tidally filtered flow is shown.",
     "series": [
         ("Port Westward", "usgs_waterdata", "USGS-14246900", "discharge_tidally_filtered", "daily_mean", "daily"),
         ("Vancouver", "usgs_waterdata", "USGS-14144700", "discharge", "daily_mean", "daily"),
         ("The Dalles", "usgs_waterdata", "USGS-14105700", "discharge", "daily_mean", "daily"),
     ]},
    {"id": "temp", "title": "Water temperature", "unit": "°C",
     "note": "River to ocean: Longview tide gauge, Mott Basin sensor, and the two buoys off the mouth.",
     "series": [
         ("Longview (river)", "noaa_coops", "9440422", "water_temperature", "instantaneous", "water_temperature"),
         ("Mott Basin (estuary)", "cmop_saturn", "saturn04", "water_temperature", "instantaneous", "saturn04_30_B_CT"),
         ("Clatsop Spit buoy", "ndbc", "46243", "sea_surface_temperature", "instantaneous", "stdmet"),
         ("Bar buoy, 20 nm out", "ndbc", "46029", "sea_surface_temperature", "instantaneous", "stdmet"),
     ]},
    {"id": "salinity", "title": "Estuary salinity", "unit": "PSU",
     "note": "CMOP SATURN sensors. SATURN-03 and -07 stopped reporting in November 2025.",
     "series": [
         ("Mott Basin, 0.3 m", "cmop_saturn", "saturn04", "salinity", "instantaneous", "saturn04_30_B_CT"),
         ("SATURN-03, 2.4 m", "cmop_saturn", "saturn03", "salinity", "instantaneous", "saturn03_240_A_CT"),
         ("SATURN-03, 13 m", "cmop_saturn", "saturn03", "salinity", "instantaneous", "saturn03_1300_R_CT"),
         ("SATURN-07, 1 m", "cmop_saturn", "saturn07", "salinity", "instantaneous", "saturn07_100_F_CT"),
     ]},
    {"id": "oxygen", "title": "Dissolved oxygen", "unit": "mg/L",
     "note": "CMOP SATURN sensors. Readings that fail the plausibility screen are left out.",
     "series": [
         ("Mott Basin, 0.3 m", "cmop_saturn", "saturn04", "dissolved_oxygen", "instantaneous", "saturn04_30_F_Oxygen"),
         ("SATURN-03, 2.4 m", "cmop_saturn", "saturn03", "dissolved_oxygen", "instantaneous", "saturn03_240_A_Oxygen"),
         ("SATURN-03, 13 m", "cmop_saturn", "saturn03", "dissolved_oxygen", "instantaneous", "saturn03_1300_R_Oxygen"),
         ("SATURN-07, 1 m", "cmop_saturn", "saturn07", "dissolved_oxygen", "instantaneous", "saturn07_100_F_Oxygen"),
     ]},
    {"id": "offshore_oxygen", "title": "Offshore oxygen by depth", "unit": "mg/L",
     "note": "SATURN-02 buoy off the mouth. It reports for part of each year only; low oxygen near the bottom shows here first.",
     "series": [
         ("1 m", "cmop_saturn", "saturn02", "dissolved_oxygen", "instantaneous", "saturn02_100_P_Oxygen"),
         ("11 m", "cmop_saturn", "saturn02", "dissolved_oxygen", "instantaneous", "saturn02_1100_P_Oxygen"),
         ("21 m", "cmop_saturn", "saturn02", "dissolved_oxygen", "instantaneous", "saturn02_2100_P_Oxygen"),
         ("35 m", "cmop_saturn", "saturn02", "dissolved_oxygen", "instantaneous", "saturn02_3500_P_Oxygen"),
     ]},
    {"id": "sst", "title": "Ocean surface temperature from satellite", "unit": "°C",
     "note": "NOAA OISST grid cell just off the mouth. The preliminary product fills the weeks the final one has not reached.",
     "series": [
         ("Final", "erddap_oisst", "oisst_46.125_-124.125", "sea_surface_temperature", "daily_mean_gridded", "oisst_v21_daily"),
         ("Preliminary", "erddap_oisst", "oisst_46.125_-124.125", "sea_surface_temperature", "daily_mean_gridded", "oisst_v21_daily_preliminary"),
     ]},
    {"id": "chlorophyll", "title": "Chlorophyll fluorescence", "unit": "µg/L",
     "note": "CMOP sensor estimates, not lab chlorophyll.",
     "series": [
         ("Mott Basin, 0.3 m", "cmop_saturn", "saturn04", "chlorophyll_fluorescence", "instantaneous", "saturn04_30_F_Fluorometer"),
         ("SATURN-03, 2.4 m", "cmop_saturn", "saturn03", "chlorophyll_fluorescence", "instantaneous", "saturn03_240_A_Fluorometer"),
     ]},
    {"id": "estuary_turbidity", "title": "Estuary turbidity", "unit": "NTU",
     "note": "CMOP sensors. NTU is a different scale from the river sensor's FNU.",
     "series": [
         ("Mott Basin, 0.3 m", "cmop_saturn", "saturn04", "turbidity_ntu", "instantaneous", "saturn04_30_F_Turbidity"),
         ("SATURN-03, 2.4 m", "cmop_saturn", "saturn03", "turbidity_ntu", "instantaneous", "saturn03_240_A_Turbidity"),
         ("SATURN-03, 13 m", "cmop_saturn", "saturn03", "turbidity_ntu", "instantaneous", "saturn03_1300_R_Turbidity"),
     ]},
    {"id": "waves", "title": "Wave height", "unit": "m",
     "note": "Significant wave height at the two NDBC buoys.",
     "series": [
         ("Bar buoy, 20 nm out", "ndbc", "46029", "wave_height_significant", "instantaneous", "stdmet"),
         ("Clatsop Spit buoy", "ndbc", "46243", "wave_height_significant", "instantaneous", "stdmet"),
     ]},
    {"id": "wind", "title": "Wind speed", "unit": "m/s",
     "note": "Astoria tide station and the bar buoy.",
     "series": [
         ("Astoria", "noaa_coops", "9439040", "wind_speed", "instantaneous", "wind"),
         ("Bar buoy, 20 nm out", "ndbc", "46029", "wind_speed", "instantaneous", "stdmet"),
     ]},
    {"id": "turbidity", "title": "River turbidity", "unit": "FNU",
     "note": "USGS sensor at Port Westward.",
     "series": [
         ("Port Westward", "usgs_waterdata", "USGS-14246900", "turbidity", "instantaneous", "continuous"),
     ]},
]

# Latest-value tiles: (label, unit, decimals, series)
TILES: list[tuple[str, str, int, Series]] = [
    ("River flow, Port Westward", "m³/s", 0,
     ("", "usgs_waterdata", "USGS-14246900", "discharge_tidally_filtered", "daily_mean", "daily")),
    ("Water level, Astoria", "m above MLLW", 2,
     ("", "noaa_coops", "9439040", "water_level", "instantaneous", "water_level")),
    ("Salinity, Mott Basin", "PSU", 1,
     ("", "cmop_saturn", "saturn04", "salinity", "instantaneous", "saturn04_30_B_CT")),
    ("Water temperature, Mott Basin", "°C", 1,
     ("", "cmop_saturn", "saturn04", "water_temperature", "instantaneous", "saturn04_30_B_CT")),
    ("Dissolved oxygen, Mott Basin", "mg/L", 1,
     ("", "cmop_saturn", "saturn04", "dissolved_oxygen", "instantaneous", "saturn04_30_F_Oxygen")),
    ("Wave height, bar buoy", "m", 1,
     ("", "ndbc", "46029", "wave_height_significant", "instantaneous", "stdmet")),
]

# How many days behind "today" a source may be before it is called behind.
# None = seasonal or survey data with no fixed cadence; shown as such, not judged.
EXPECTED_LAG_DAYS: dict[str, "int | None"] = {
    "cmop_saturn": 3, "ndbc": 3, "noaa_coops": 3, "noaa_currents": 3, "usgs_waterdata": 3,
    "ncei_ghcnd": 21, "erddap_oisst": 35,
    "nwfsc_trawl": None, "odfw_buoy10": None, "wdfw_creel": None, "wdfw_ocean_creel": None,
}

FISHERY_CHARTS: list[dict[str, Any]] = [
    {"id": "buoy10", "title": "Buoy 10 salmon kept per day", "unit": "fish",
     "note": "ODFW fishery estimates for the Oregon side, most recent season with estimates.",
     "source_id": "odfw_buoy10", "station_id": "buoy10_odfw",
     "series": [("Chinook kept", "est_chinook_retained"), ("Coho kept", "est_coho_retained")]},
    {"id": "ocean", "title": "Ocean salmon landed per week, Columbia River area", "unit": "fish",
     "note": "WDFW weekly quota reports, Leadbetter Point to Cape Falcon, most recent season.",
     "source_id": "wdfw_ocean_creel", "station_id": "ocean_ma1_columbia",
     "series": [("Chinook landed", "chinook_landed"), ("Coho landed", "coho_landed")]},
]


# Quality flags by which a provider itself calls a reading bad (docs/DATA_DICTIONARY.md 2.5).
# CMOP: 4 = "bad_data_that_are_potentially_useful", 5 = "bad_data". Only flags whose documented
# meaning is "bad" belong here. These say something else, so their readings stay in:
#   USGS Provisional / Approved and the ESTIMATED qualifier: how the value was reviewed or made.
#   NDBC realtime_unqc / ndbc_archive_qc: whether NDBC has checked the file yet.
#   CO-OPS p / v (preliminary, verified), and its 0/1 data flags, which mark a tolerance test
#   that tripped or an inferred value, not a reading NOAA rejected.
BAD_FLAGS: dict[str, tuple[str, ...]] = {"cmop_saturn": ("4", "5")}


def _series_filter(s: Series) -> tuple[str, list[Any]]:
    """WHERE clause (and its arguments) picking one series' non-null readings."""
    _, source, station, variable, aggregation, dataset = s
    sql = "source_id = ? AND station_id = ? AND variable = ? AND aggregation = ? AND value IS NOT NULL"
    args: list[Any] = [source, station, variable, aggregation]
    if dataset is not None:
        sql += " AND dataset = ?"
        args.append(dataset)
    return sql, args


def _usable(s: Series) -> tuple[str, list[Any]]:
    """SQL test (and its arguments) for a reading fit to show: passes our screen, not marked bad."""
    bad = BAD_FLAGS.get(s[1], ())
    return (f"(screen_flag = 'pass' AND COALESCE(quality_flag, '') NOT IN ({', '.join('?' * len(bad))}))",
            list(bad))


@dataclass
class Day:
    """One UTC day of one series: how many readings arrived, how many are usable, and their mean."""
    readings: int = 0
    usable: int = 0
    mean: float | None = None


def _days(db: sqlite3.Connection, s: Series, start: str = "", stop: str = "9999") -> dict[str, Day]:
    """Every UTC day in [start, stop) that has a reading, usable or not."""
    where, args = _series_filter(s)
    usable, bad = _usable(s)
    days: dict[str, Day] = {}
    # Grouping by the test itself works the (long) screen out once per row, not once per column.
    for day, ok, count, mean in db.execute(
            f"SELECT substr(timestamp_utc, 1, 10) AS d, {usable} AS ok, COUNT(*), AVG(value) "
            f"FROM observations_screened WHERE {where} AND timestamp_utc >= ? AND timestamp_utc < ? "
            "GROUP BY d, ok", [*bad, *args, start, stop]):
        entry = days.setdefault(day, Day())
        entry.readings += count
        if ok:
            entry.usable, entry.mean = count, mean
    return days


def _shift(day: str, by: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=by)).isoformat()


def _fit_to_show(days: dict[str, Day], day: str) -> bool:
    """False for a day when most readings are bad, so its few "good" ones cannot be trusted either.

    At least half of the day's own readings must be usable, and at least half of those from the
    day before to the day after. The second test is for a sensor that has been broken for days
    and drifts back into the possible range for some hours: SATURN-07 read below 0 mg/L of
    oxygen for weeks, and on 2025-08-21 60% of its readings crept just above, a false crash to
    0.7 mg/L. A real event does not trip either test, because its readings are possible values.
    """
    around = [days[d] for d in (_shift(day, -1), day, _shift(day, 1)) if d in days]
    return all(2 * sum(d.usable for d in group) >= sum(d.readings for d in group)
               for group in ([days[day]], around))


def _daily(days: dict[str, Day]) -> list[list[Any]]:
    """Daily means of usable readings for the days fit to show: [[YYYY-MM-DD, value], ...]."""
    return [[day, round(days[day].mean, 3)] for day in sorted(days)
            if days[day].usable and _fit_to_show(days, day)]


def _latest(db: sqlite3.Connection, s: Series) -> "tuple[str, float] | None":
    """Newest usable reading that is not on a day the charts leave blank."""
    where, args = _series_filter(s)
    usable, bad = _usable(s)
    before = "9999"
    while True:
        row = db.execute(
            f"SELECT timestamp_utc, value FROM observations_screened WHERE {where} AND {usable} "
            "AND timestamp_utc < ? ORDER BY timestamp_utc DESC LIMIT 1", [*args, *bad, before]).fetchone()
        if row is None:
            return None
        day = row[0][:10]
        if _fit_to_show(_days(db, s, _shift(day, -1), _shift(day, 2)), day):
            return row[0], row[1]
        before = day


def _health(db: sqlite3.Connection, now: datetime, titles: dict[str, str]) -> list[dict[str, Any]]:
    stats = {r[0]: r[1:] for r in db.execute(
        "SELECT source_id, COUNT(*), MIN(timestamp_utc), MAX(timestamp_utc) "
        "FROM observations GROUP BY source_id")}
    runs: dict[str, tuple[str, str, str | None]] = {}
    for source, started, status, error in db.execute(
            "SELECT source_id, started_at_utc, status, error FROM ingest_runs ORDER BY started_at_utc"):
        runs[source] = (started, status, error)
    out = []
    for source in sorted(set(stats) | (set(runs) & set(titles))):
        rows, first, latest = stats.get(source, (0, None, None))
        started, status, error = runs.get(source, (None, None, None))
        lag = EXPECTED_LAG_DAYS.get(source)
        # Predictions run into the future; lag is only meaningful for the past.
        behind = None
        if latest:
            latest_dt = datetime.fromisoformat(latest.replace("Z", "+00:00"))
            behind = max(0, (now - latest_dt).days)
        if status == "failed":
            state = "failed"
        elif not rows:
            state = "empty"
        elif lag is None:
            state = "seasonal"
        else:
            state = "current" if behind is not None and behind <= lag else "behind"
        out.append({"source_id": source, "title": titles.get(source, source), "rows": rows,
                    "first": first, "latest": latest, "days_behind": behind,
                    "last_run": started, "last_run_status": status,
                    "last_error": (error or "")[:200] or None, "state": state})
    return out


def _tide(db: sqlite3.Connection, now: datetime) -> dict[str, Any]:
    """Astoria observed and predicted water level, 3 days back to 2 days ahead, 6-minute."""
    start = (now - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    end = (now + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    series = []
    for label, variable, dataset in (("Observed", "water_level", "water_level"),
                                     ("Predicted", "water_level_predicted", "predictions")):
        rows = db.execute(
            "SELECT timestamp_utc, value FROM observations_screened WHERE source_id = 'noaa_coops' "
            "AND dataset = ? AND station_id = '9439040' AND variable = ? AND screen_flag = 'pass' "
            "AND timestamp_utc BETWEEN ? AND ? ORDER BY timestamp_utc", (dataset, variable, start, end)).fetchall()
        series.append({"name": label, "points": [[t, round(v, 3)] for t, v in rows]})
    return {"id": "tide", "title": "Water level at Astoria", "unit": "m above MLLW",
            "note": "Six-minute readings against NOAA's prediction. Times are Pacific.",
            "now": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "series": series}


def _fishery(db: sqlite3.Connection, spec: dict[str, Any]) -> dict[str, Any]:
    """Counts for the most recent calendar year that has rows for the first series."""
    first_var = spec["series"][0][1]
    row = db.execute(
        "SELECT MAX(substr(timestamp_utc, 1, 4)) FROM observations WHERE source_id = ? "
        "AND station_id = ? AND variable = ?", (spec["source_id"], spec["station_id"], first_var)).fetchone()
    year = row[0] if row else None
    series = []
    for label, variable in spec["series"]:
        rows = db.execute(
            "SELECT substr(timestamp_utc, 1, 10), value FROM observations WHERE source_id = ? "
            "AND station_id = ? AND variable = ? AND substr(timestamp_utc, 1, 4) = ? "
            "AND value IS NOT NULL ORDER BY 1",
            (spec["source_id"], spec["station_id"], variable, year)).fetchall() if year else []
        series.append({"name": label, "points": [[d, v] for d, v in rows]})
    return {"id": spec["id"], "title": spec["title"], "unit": spec["unit"], "note": spec["note"],
            "season": year, "series": series}


def build_payload(db: sqlite3.Connection, now: "datetime | None" = None,
                  titles: "dict[str, str] | None" = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    if titles is None:
        from .sources import REGISTRY
        titles = {sid: cls.title for sid, cls in REGISTRY.items()}
    charts = []
    for spec in DAILY_CHARTS:
        series = [{"name": s[0], "points": _daily(_days(db, s))} for s in spec["series"]]
        charts.append({"id": spec["id"], "title": spec["title"], "unit": spec["unit"],
                       "note": spec["note"], "series": series})
    tiles = []
    for label, unit, decimals, s in TILES:
        latest = _latest(db, s)
        tiles.append({"label": label, "unit": unit, "decimals": decimals,
                      "daily": s[4] == "daily_mean",
                      "at": latest[0] if latest else None, "value": latest[1] if latest else None})
    health = _health(db, now, titles)
    flagged = db.execute(
        "SELECT COUNT(*) FROM observations_screened WHERE screen_flag = 'out_of_plausible_range'").fetchone()[0]
    return {
        "generated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "total_rows": sum(h["rows"] for h in health),
        "flagged_rows": flagged,
        "health": health, "tiles": tiles, "charts": charts,
        "tide": _tide(db, now),
        "fishery": [_fishery(db, spec) for spec in FISHERY_CHARTS],
    }


def render(payload: dict[str, Any]) -> str:
    template = TEMPLATE.read_text(encoding="utf-8")
    if DATA_MARKER not in template:
        raise RuntimeError("dashboard template is missing its data marker")
    # "</" must not appear inside a <script> block.
    blob = json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")
    return template.replace(DATA_MARKER, blob)


def build_dashboard(db_path: Path, output: Path, now: "datetime | None" = None) -> dict[str, Any]:
    if not db_path.exists():
        raise FileNotFoundError(f"no store at {db_path}; run a backfill first")
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=300)
    try:
        payload = build_payload(db, now)
    finally:
        db.close()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render(payload), encoding="utf-8")
    return payload
