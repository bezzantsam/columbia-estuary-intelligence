"""Build a self-contained HTML dashboard from the standardized store.

    python -m estuary_intelligence.ingest dashboard            # outputs/dashboard/index.html

The page embeds its data (no server, no network requests) so it can be opened
straight from disk. Sensor values are read from ``observations_screened`` and
shown only if they pass the plausibility screen and the provider did not mark
them bad (``BAD_FLAGS``). They are daily means by UTC day unless the chart says
otherwise. Gaps are left as gaps: a day with no observations, or with mostly bad
ones (``_fit_to_show``), is never filled in.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any

from .core import KEY_COLUMNS, REREAD_DAYS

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
     "note": "CMOP SATURN sensors. The SATURN-07 values on Sep 8, 9 and 10, 2025 sit between two stretches "
             "when the sensor had failed and are doubtful, although the provider rates them \"probably good\".",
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

# How many days behind "today" each station of a source may be before it is called late.
# A word instead of a number means the source is not judged by age, and is shown as that word:
#   seasonal  counts made only while a fishery is open, or a yearly survey
#   reports   agency reports that come out long after the season they cover
# Every registered source needs an entry (a test checks); one without is shown as "unknown".
EXPECTED_LAG_DAYS: dict[str, "int | str"] = {
    "cmop_saturn": 3, "ndbc": 3, "noaa_coops": 3, "noaa_currents": 3, "usgs_waterdata": 3,
    "ncei_ghcnd": 21, "erddap_oisst": 35,
    "nwfsc_trawl": "seasonal", "odfw_buoy10": "seasonal", "odfw_halibut": "seasonal",
    "odfw_ocean_salmon": "seasonal", "odfw_ocean_sport": "seasonal",
    "wdfw_creel": "seasonal", "wdfw_ocean_creel": "seasonal",
    "odfw_lcr_summary": "reports",   # one PDF a year, 2008-2022; odfw_buoy10 covers later years
    "wdfw_crc": "reports",           # yearly report, published about two years later
}

# Past its allowed lag by up to this many days a station is "late"; beyond that it has stopped.
STOPPED_AFTER_DAYS = 30

# Our own variable names for forecasts end like this (docs/DATA_DICTIONARY.md 3).
PREDICTED = "_predicted"

# Plain names, as in the charts, for stations whose stored name is missing or hard to read.
STATION_NAMES: dict[tuple[str, str], str] = {
    ("cmop_saturn", "saturn02"): "SATURN-02 (offshore buoy)",
    ("cmop_saturn", "saturn03"): "SATURN-03",
    ("ncei_ghcnd", "USW00094224"): "Astoria airport",
    ("ndbc", "46029"): "Bar buoy",
    ("ndbc", "46243"): "Clatsop Spit buoy",
    ("noaa_coops", "9439040"): "Astoria",
    ("noaa_coops", "9440422"): "Longview",
    ("usgs_waterdata", "USGS-14105700"): "The Dalles",
    ("usgs_waterdata", "USGS-14144700"): "Vancouver",
    ("usgs_waterdata", "USGS-14246900"): "Port Westward",
}

FISHERY_CHARTS: list[dict[str, Any]] = [
    {"id": "buoy10", "title": "Buoy 10 salmon kept per day", "unit": "fish",
     "note": "ODFW fishery estimates for the Oregon side, most recent season with estimates. "
             "Days without a count are left blank, not shown as zero.",
     "source_id": "odfw_buoy10", "station_id": "buoy10_odfw",
     "series": [("Chinook kept", "est_chinook_retained"), ("Coho kept", "est_coho_retained")]},
    {"id": "ocean", "title": "Ocean salmon landed per week, Columbia River area", "unit": "fish",
     "note": "WDFW weekly quota reports, Leadbetter Point to Cape Falcon, most recent season. "
             "Weeks without a count are left blank, not shown as zero.",
     "source_id": "wdfw_ocean_creel", "station_id": "ocean_ma1_columbia",
     "series": [("Chinook landed", "chinook_landed"), ("Coho landed", "coho_landed")]},
]


# Quality flags by which a provider itself calls a reading bad (docs/DATA_DICTIONARY.md 2.5).
# CMOP: 4 = "bad_data_that_are_potentially_useful", 5 = "bad_data". Only flags whose documented
# meaning is "bad" belong here. These say something else, so their readings stay in:
#   USGS Provisional / Approved and the ESTIMATED qualifier: how the value was reviewed or made.
#   NDBC realtime_unqc / ndbc_archive_qc: whether NDBC has checked the file yet.
#   CO-OPS p / v (preliminary, verified), and its data flags, which mark a tolerance limit that
#   was exceeded or an inferred value, not a reading NOAA rejected
#   (https://api.tidesandcurrents.noaa.gov/api/prod/responseHelp.html, read 2026-12-26).
BAD_FLAGS: dict[str, tuple[str, ...]] = {"cmop_saturn": ("4", "5")}

# Two numbers one instrument reports for the same measurement, in the same dataset. A bad flag on the
# second counts for the first as well: CMOP flagged some SATURN-07 readings only on the saturation.
PAIRED = {"dissolved_oxygen": "dissolved_oxygen_saturation"}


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
    marks = ", ".join("?" * len(bad))
    test, args = f"screen_flag = 'pass' AND COALESCE(quality_flag, '') NOT IN ({marks})", list(bad)
    if bad and s[3] in PAIRED:
        same = " AND ".join(f"pair.{c} = observations_screened.{c}" for c in KEY_COLUMNS if c != "variable")
        test += (f" AND NOT EXISTS (SELECT 1 FROM observations AS pair WHERE {same} AND pair.variable = ? "
                 f"AND pair.quality_flag IN ({marks}))")
        args += [PAIRED[s[3]], *bad]
    return f"({test})", args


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
    0.7 mg/L.

    Low values alone do not blank a day: a low-oxygen event whose readings are possible values and
    not flagged stays. Two things can still hide a real one. A good day can be lost when the only
    days beside it are mostly bad, and oxygen so close to zero that sensor noise takes most readings
    below 0 fails the plausible range (units.py), so the day goes blank.
    """
    around = [days[d] for d in (_shift(day, -1), day, _shift(day, 1)) if d in days]
    return all(2 * sum(d.usable for d in group) >= sum(d.readings for d in group)
               for group in ([days[day]], around))


def _daily(days: dict[str, Day]) -> list[list[Any]]:
    """Daily means of usable readings for the days fit to show: [[YYYY-MM-DD, value], ...]."""
    return [[day, round(days[day].mean, 3)] for day in sorted(days)
            if days[day].usable and _fit_to_show(days, day)]


def _left_out(days_by_series: list[dict[str, Day]]) -> str:
    """One plain sentence on what a daily chart does not show."""
    bad = sum(d.readings - d.usable for days in days_by_series for d in days.values())
    blank = sum(len(days) - len(_daily(days)) for days in days_by_series)
    if not bad:
        return "No readings were left out."
    text = (f"Left out of the full record: {bad:,} bad reading{'' if bad == 1 else 's'} (outside the plausible range, "
            "or marked bad by the provider)")
    if blank:
        text += (f" and {blank:,} whole day{'' if blank == 1 else 's'} with mostly bad readings on or around "
                 f"{'it' if blank == 1 else 'them'}")
    return text + "."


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


@dataclass
class Stored:
    """What the store holds for one series (one dataset, station, variable and aggregation)."""
    dataset: str
    station: str
    variable: str
    aggregation: str
    rows: int
    first: str
    last: str


def _age_days(at: str, now: datetime) -> int:
    return max(0, (now - datetime.fromisoformat(at.replace("Z", "+00:00"))).days)


def _plain_date(at: str) -> str:
    d = date.fromisoformat(at[:10])
    return f"{d:%b} {d.day}, {d.year}"


def _newest_reading(db: sqlite3.Connection, source: str, s: Stored, now: datetime) -> tuple[str, float | None] | None:
    """Time and depth of the newest value in one series, ignoring empty rows and times later than now."""
    return db.execute(
        "SELECT timestamp_utc, depth_m FROM observations WHERE source_id = ? AND dataset = ? AND station_id = ? "
        "AND variable = ? AND aggregation = ? AND value IS NOT NULL AND timestamp_utc <= ? "
        "ORDER BY timestamp_utc DESC LIMIT 1",
        (source, s.dataset, s.station, s.variable, s.aggregation, now.strftime("%Y-%m-%dT%H:%M:%SZ"))).fetchone()


def _newest(db: sqlite3.Connection, source: str, series: list[Stored], now: datetime) -> str | None:
    """Newest time any of these series has a value."""
    newest = None
    for s in sorted(series, key=lambda s: s.last, reverse=True):
        if newest is not None and s.last <= newest:
            break   # nothing after this one can be newer
        row = _newest_reading(db, source, s, now)
        if row and (newest is None or row[0] > newest):
            newest = row[0]
    return newest


def _listed(names: list[str], last_word: str) -> str:
    """"a, b and c", or with "or" as the last word."""
    return f" {last_word} ".join(filter(None, [", ".join(names[:-1]), names[-1]]))


def _silent_sensors(db: sqlite3.Connection, source: str, name: str, series: list[Stored], lag: int,
                    now: datetime) -> list[str]:
    """Plain notes on what a station has stopped measuring, for a station that has not stopped itself.

    A sensor here is one variable at one depth, in whichever datasets it arrives: USGS sends the same
    flow as single readings and as daily means.
    """
    newest: dict[tuple[float | None, str], str] = {}
    for s in series:
        row = _newest_reading(db, source, s, now)
        if row and s.variable not in PAIRED.values():
            newest[row[1], s.variable] = max(row[0], newest.get((row[1], s.variable), ""))
    quiet: dict[tuple[str, str], list[str]] = {}
    for (depth, variable), at in sorted(newest.items(), key=lambda item: item[0][1]):
        if _age_days(at, now) > lag + STOPPED_AFTER_DAYS:
            where = name if depth is None else f"{name}, {depth:g} m"
            quiet.setdefault((at[:10], where), []).append(variable.removesuffix("_ntu").replace("_", " "))
    if sum(map(len, quiet.values())) == len(newest):
        return []   # all of them: the station itself has stopped, and is named for that
    return [f"{where}: no {_listed(what, 'or')} since {_plain_date(day)}."
            for (day, where), what in sorted(quiet.items(), reverse=True)]


def _judge_stations(seen: list[tuple[str, str | None]], lag: int, now: datetime) -> tuple[str, list[str]]:
    """State and plain notes for a source, from (name, time of newest reading) of each station.

    "current" needs every station to be current, so a dead station cannot hide behind a live one.
    """
    quiet: dict[tuple[bool, str], list[str]] = {}
    for name, at in sorted(seen, key=lambda item: item[0]):
        age = _age_days(at, now) if at else None
        if age is None or age > lag:
            stopped = age is None or age > lag + STOPPED_AFTER_DAYS
            quiet.setdefault((stopped, at[:10] if at else ""), []).append(name)
    if not quiet:
        return "current", []
    working = len(seen) - sum(len(names) for names in quiet.values())
    if working:
        state = "partial"
    else:
        state = "stopped" if all(stopped for stopped, _ in quiet) else "behind"
    notes = [f"{working} of {len(seen)} stations up to date."] if len(seen) > 1 else []
    for (stopped, day), names in sorted(quiet.items(), key=lambda item: item[0][1], reverse=True):
        who = f"All {len(names)} stations" if len(names) == len(seen) > 1 else _listed(names, "and")
        if not day:
            notes.append(f"{who}: no readings stored.")
        elif stopped:
            notes.append(f"{who} stopped reporting {_plain_date(day)}.")
        else:
            notes.append(f"{who}: no data since {_plain_date(day)}.")
    return state, notes


def _freshness(db: sqlite3.Connection, source: str, stored: list[Stored], stations: dict[str, str | None],
               now: datetime) -> tuple[str, str | None, list[str]]:
    """(state, newest data time, plain notes) for one source, judged by what was observed.

    ``stations`` are the names in the ``stations`` table, by station id.
    """
    if not stored:
        return "empty", None, []
    observed = [s for s in stored if not s.variable.endswith(PREDICTED)]
    # A source that only publishes predictions is judged by how far ahead they reach.
    newest = _newest(db, source, observed, now) if observed else max(s.last for s in stored)
    lag = EXPECTED_LAG_DAYS.get(source)
    if lag is None:
        return "unknown", newest, ["No reporting schedule is set for this source, so its age is not judged."]
    if isinstance(lag, str):
        return lag, newest, []
    if not observed:
        note = "Predictions, not measurements."
        if _age_days(newest, now) <= lag:
            return "predictions", newest, [note]
        return "behind", newest, [note, f"They end {_plain_date(newest)}."]
    # A station that is listed but never sent a row counts too, or nobody would miss it.
    by_station: dict[str, list[Stored]] = {station: [] for station in set(stations) - {s.station for s in stored}}
    for s in observed:
        by_station.setdefault(s.station, []).append(s)
    named = [(STATION_NAMES.get((source, station)) or stations.get(station) or station, group)
             for station, group in sorted(by_station.items())]
    state, notes = _judge_stations([(name, _newest(db, source, group, now)) for name, group in named], lag, now)
    for name, group in named:
        notes += _silent_sensors(db, source, name, group, lag, now)
    return state, newest, notes


@dataclass
class Run:
    """One row of ``ingest_runs``: the window it read (first and last day) and how it ended."""
    mode: str
    first_day: str
    last_day: str
    started: str
    status: str
    error: str | None

    def days_back(self) -> int:
        return (date.fromisoformat(self.started[:10]) - date.fromisoformat(self.first_day)).days


def _last_runs(runs: list[Run]) -> tuple[Run | None, Run | None]:
    """(newest run that ended, failed weekly re-read not made good since), from runs in order of start.

    ``update`` reads the newest days first and, once a week, the last 60 days again as a second run. If
    only the second fails, the new data is in. The table does not name it, but its window does: the
    same last day as the usual run that just succeeded (or the next, if midnight UTC came in between),
    and a first day that is earlier and ``REREAD_DAYS`` back. It stays open until a later run up to
    that run's own day, or the day before, has read ``REREAD_DAYS`` back, which is also how the store
    decides that a re-read was done. The failed run itself can count one day more, if it was planned
    before midnight UTC and started after it.
    """
    last = reread = None
    for run in runs:
        if run.status == "running":
            # Still going, or killed half way: no result, so keep showing how the last one ended.
            last = last or run
        elif (run.status == "failed" and last and last.status == "succeeded" and run.mode == last.mode == "update"
              and run.last_day in (last.last_day, _shift(last.last_day, 1))
              and run.first_day < last.first_day and run.days_back() >= REREAD_DAYS):
            reread = run
        else:
            last = run
            if (reread and run.status == "succeeded" and run.days_back() >= REREAD_DAYS
                    and run.last_day >= _shift(run.started[:10], -1)):
                reread = None
    return last, reread


def _health(db: sqlite3.Connection, now: datetime, titles: dict[str, str]) -> list[dict[str, Any]]:
    stored: dict[str, list[Stored]] = {}
    for source, *rest in db.execute(
            "SELECT source_id, dataset, station_id, variable, aggregation, COUNT(*), MIN(timestamp_utc), "
            "MAX(timestamp_utc) FROM observations GROUP BY source_id, dataset, station_id, variable, aggregation"):
        stored.setdefault(source, []).append(Stored(*rest))
    stations: dict[str, dict[str, str | None]] = {}
    for source, station, name in db.execute("SELECT source_id, station_id, name FROM stations"):
        stations.setdefault(source, {})[station] = name
    runs: dict[str, list[Run]] = {}
    for source, *rest in db.execute("SELECT source_id, mode, window_start, window_end, started_at_utc, status, error "
                                    "FROM ingest_runs ORDER BY started_at_utc, rowid"):
        runs.setdefault(source, []).append(Run(*rest))
    out = []
    for source in sorted(set(stored) | (set(runs) & set(titles))):
        series = stored.get(source, [])
        run, reread = _last_runs(runs.get(source, []))
        state, latest, notes = _freshness(db, source, series, stations.get(source, {}), now)
        if run and run.status == "failed":
            state = "failed"
            notes = [f"The last update failed on {_plain_date(run.started)}, so newer data may be missing.", *notes]
        elif reread:
            state = "reread" if state == "current" else state   # a late or quiet station is the bigger problem
            failed_on = _plain_date(reread.started)
            notes.insert(0, f"The usual update worked, but the weekly re-read of older days failed on {failed_on}, "
                            "so older gaps may stay open.")
        out.append({"source_id": source, "title": titles.get(source, source), "rows": sum(s.rows for s in series),
                    "first": min((s.first for s in series), default=None), "latest": latest,
                    "days_behind": _age_days(latest, now) if latest else None,
                    "last_run": run and run.started, "last_run_status": run and run.status,
                    "last_error": (run and run.error or "")[:200] or None, "state": state, "notes": notes})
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
            "note": "Six-minute readings against NOAA's prediction. Times are Pacific. "
                    "Readings outside the plausible range are left out.",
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
        days = [_days(db, s) for s in spec["series"]]
        series = [{"name": s[0], "points": _daily(d)} for s, d in zip(spec["series"], days)]
        charts.append({"id": spec["id"], "title": spec["title"], "unit": spec["unit"],
                       "note": f"{spec['note']} {_left_out(days)}", "series": series})
    tiles = []
    for label, unit, decimals, s in TILES:
        latest = _latest(db, s)
        daily = s[4] == "daily_mean"
        # A daily mean is stamped with the start of its day but is only complete at the end of it.
        age = _age_days(latest[0], now - timedelta(days=daily)) if latest else 0
        tiles.append({"label": label, "unit": unit, "decimals": decimals,
                      "daily": daily,
                      "at": latest[0] if latest else None, "value": latest[1] if latest else None,
                      "late_days": age if age > EXPECTED_LAG_DAYS[s[1]] else None})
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
