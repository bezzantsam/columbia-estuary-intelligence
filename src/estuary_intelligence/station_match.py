"""Audit a UTC date range of public station data and match acquisition times."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path

from requests import RequestException

from .insitu import SOURCE_FETCHERS

CADENCE_MINUTES = {
    "noaa-water": 6,
    "noaa-wind": 60,
    "usgs-turbidity": 5,
    "usgs-discharge": 5,
    # The continuous product has shown hourly samples, with incomplete coverage.
    "usgs-tidal-flow": None,
}
TOLERANCE_SECONDS = {
    "noaa-water": 180,
    "noaa-wind": 1800,
    "usgs-turbidity": 150,
    "usgs-discharge": 150,
    "usgs-tidal-flow": 1800,
}


def _utc(value: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError("Expected a timezone-qualified ISO 8601 timestamp")
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError(f"Timestamp must include a timezone: {value}")
    return stamp.astimezone(timezone.utc)


def parse_acquisitions(document: dict | list, day: date, end_day: date | None = None) -> list[tuple[str, datetime]]:
    """Read id/acquired rows, a catalog export, or public STAC search metadata."""
    stac = isinstance(document, dict) and document.get("type") == "FeatureCollection"
    scenes = document
    if isinstance(document, dict):
        scenes = document.get("features" if stac else "scenes")
    if not isinstance(scenes, list) or not scenes:
        raise ValueError("Expected a nonempty array of acquisitions")
    acquisitions = {}
    for scene in scenes:
        scene_id = scene.get("id") if isinstance(scene, dict) else None
        if not isinstance(scene_id, str) or not scene_id.strip() or scene_id in acquisitions:
            raise ValueError("Acquisitions require unique nonempty id fields")
        timestamp = scene.get("acquired")
        if stac:
            properties = scene.get("properties")
            timestamp = properties.get("datetime") if isinstance(properties, dict) else None
        acquired = _utc(timestamp)
        if not day <= acquired.date() <= (end_day or day):
            raise ValueError(f"Acquisition {scene_id} is outside the requested UTC dates")
        acquisitions[scene_id] = acquired
    return list(acquisitions.items())


def _grid_coverage(source: str, times: set[datetime], start: datetime, end: datetime) -> dict:
    minutes = CADENCE_MINUTES[source]
    if minutes is None:
        return dict.fromkeys(("reference_interval_seconds", "expected_slots", "missing_slots",
                              "off_grid_slots", "missing_runs"))
    cadence = timedelta(minutes=minutes)
    anchor = datetime.combine(start.date(), time.min, tzinfo=timezone.utc)
    if times and source.startswith("usgs-"):
        anchor = min(times)
    slot = start + (anchor - start) % cadence
    expected = set()
    while slot < end:
        expected.add(slot)
        slot += cadence
    missing = sorted(expected - times)
    runs = []
    for stamp in missing:
        if not runs or stamp - runs[-1][1] != cadence:
            runs.append([stamp, stamp, 1])
        else:
            runs[-1][1] = stamp
            runs[-1][2] += 1
    return {
        "reference_interval_seconds": cadence.total_seconds(),
        "expected_slots": len(expected),
        "missing_slots": len(missing),
        "off_grid_slots": len(times - expected),
        "missing_runs": [{"first_missing_utc": first.isoformat(), "last_missing_utc": last.isoformat(),
                          "missing_slots": count} for first, last, count in runs],
    }


def _coverage(source: str, samples: list[tuple[datetime, dict]], start: datetime, end: datetime) -> dict:
    samples = sorted(samples, key=lambda sample: sample[0])
    rows = [row for _, row in samples]
    unique_times = sorted({stamp for stamp, _ in samples})
    intervals = Counter((later - earlier).total_seconds()
                        for earlier, later in zip(unique_times, unique_times[1:]))
    quality = Counter(json.dumps({key: row.get(key) for key in ("quality", "quality_level", "qualifier")})
                      for row in rows)
    value_fields = ("value", "wind_direction_degrees", "wind_gust") if source == "noaa-wind" else ("value",)
    row_dates = Counter(stamp.date() for stamp, _ in samples)
    last_date = (end - timedelta(microseconds=1)).date()
    dates = (start.date() + timedelta(days=index) for index in range((last_date - start.date()).days + 1))
    series = {}
    for stamp, row in samples:
        series_id = row.get("timeseries_id")
        span = series.setdefault(series_id, {"timeseries_id": series_id, "rows": 0,
                                            "first_timestamp_utc": stamp.isoformat()})
        span["rows"] += 1
        span["last_timestamp_utc"] = stamp.isoformat()
    return {
        "rows": len(rows),
        "first_timestamp_utc": unique_times[0].isoformat() if unique_times else None,
        "last_timestamp_utc": unique_times[-1].isoformat() if unique_times else None,
        "observed_interval_counts": dict(sorted(intervals.items())),
        **_grid_coverage(source, set(unique_times), start, end),
        "rows_by_utc_day": {day.isoformat(): row_dates[day] for day in dates},
        "duplicate_timestamps": len(rows) - len(unique_times),
        "null_counts": {key: sum(row.get(key) is None for row in rows) for key in value_fields},
        "units": sorted({row.get("units") for row in rows}, key=str),
        "datums": sorted({row.get("datum") for row in rows}, key=str),
        "timeseries_ids": sorted(series, key=str),
        "series_coverage": list(series.values()),
        "quality_counts": [{**json.loads(flags), "count": count} for flags, count in sorted(quality.items())],
    }


def _match(acquired: datetime, samples: list[tuple[datetime, dict]], tolerance: int) -> dict:
    nearest = min(samples, key=lambda sample: (abs(sample[0] - acquired), sample[0]), default=None)
    if nearest is not None:
        stamp, row = nearest
        offset = (stamp - acquired).total_seconds()
        if abs(offset) <= tolerance:
            status = "null_value" if row["value"] is None else "matched"
            return {"status": status, "offset_seconds": offset, "observation": row}
    return {"status": "no_match", "offset_seconds": None, "observation": None}


def build_report(day: date, acquisitions: list[tuple[str, datetime]], observations: dict[str, list[dict]],
                 *, end_day: date | None = None, observation_window: tuple[datetime, datetime] | None = None) -> dict:
    """Summarize and match saved observations without calling a provider."""
    start = datetime.combine(day, time.min, tzinfo=timezone.utc)
    end = datetime.combine(end_day or day, time.min, tzinfo=timezone.utc) + timedelta(days=1)
    observed_start, observed_end = observation_window or (start, end)
    if not start <= observed_start < observed_end <= end:
        raise ValueError("Observation window must overlap and be clipped to the requested UTC dates")
    matches = [{"id": scene_id, "acquired_utc": acquired.isoformat(), "stations": {}}
               for scene_id, acquired in acquisitions]
    coverage = {}
    match_summary = {}
    for source, tolerance in TOLERANCE_SECONDS.items():
        samples = [(_utc(row["timestamp_utc"]), row) for row in observations[source]]
        samples = [(stamp, row) for stamp, row in samples if observed_start <= stamp < observed_end]
        summary = coverage[source] = _coverage(source, samples, observed_start, observed_end)
        summary["outside_window_rows"] = len(observations[source]) - len(samples)
        ambiguous = summary["duplicate_timestamps"] or len(summary["timeseries_ids"]) > 1
        statuses = Counter()
        offsets = []
        for (_, acquired), match in zip(acquisitions, matches):
            if not observed_start <= acquired < observed_end:
                result = {"status": "outside_observation_window", "offset_seconds": None, "observation": None}
            elif ambiguous:
                result = {"status": "ambiguous_series", "offset_seconds": None, "observation": None}
            else:
                result = _match(acquired, samples, tolerance)
            match["stations"][source] = result
            statuses[result["status"]] += 1
            if result["offset_seconds"] is not None:
                offsets.append(result["offset_seconds"])
        match_summary[source] = {
            "status_counts": dict(statuses),
            "min_offset_seconds": min(offsets, default=None),
            "max_offset_seconds": max(offsets, default=None),
            "max_absolute_offset_seconds": max(map(abs, offsets), default=None),
        }
    return {
        "start_utc": start.isoformat(),
        "end_utc_exclusive": end.isoformat(),
        "observation_window": {"start_utc": observed_start.isoformat(), "end_utc_exclusive": observed_end.isoformat()},
        "complete_observation_window": (observed_start, observed_end) == (start, end),
        "tolerance_seconds": TOLERANCE_SECONDS,
        "coverage": coverage,
        "observations": observations,
        "matches": matches,
        "match_summary": match_summary,
    }


def _fetch_observations(start: date, end: date, parser: argparse.ArgumentParser) -> dict:
    observations = {}
    failures = []
    for source, fetch in SOURCE_FETCHERS.items():
        try:
            observations[source] = fetch(start, end)
        except (RequestException, ValueError) as exc:
            response = getattr(exc, "response", None)
            detail = f"HTTP {response.status_code}" if response is not None else type(exc).__name__
            failures.append(f"{source} ({detail})")
    if failures:
        parser.exit(1, f"Station retrieval failed for {', '.join(failures)}.\n")
    return observations


def _read_json(path: Path) -> tuple[dict | list, dict]:
    contents = path.read_bytes()
    return json.loads(contents), {"filename": path.name, "sha256": sha256(contents).hexdigest()}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", "--start", dest="start", type=date.fromisoformat, required=True,
                        help="First UTC date (YYYY-MM-DD)")
    parser.add_argument("--end", type=date.fromisoformat, help="Last UTC date, inclusive (defaults to start)")
    parser.add_argument("--acquisitions", type=Path, required=True, help="JSON acquisition times")
    parser.add_argument("--acquisition-kind", choices=("synthetic", "local-catalog", "public-metadata"),
                        help="Provenance label for the acquisition input")
    parser.add_argument("--observations-from", type=Path, help="Replay observations from a saved JSON report")
    parser.add_argument("--output", type=Path, required=True, help="JSON report path")
    args = parser.parse_args(argv)
    end = args.end or args.start
    if not (0 <= (end - args.start).days < 28):
        parser.error("Request between 1 and 28 UTC dates, inclusive")

    station_input = {"kind": "live"}
    window = None
    try:
        document, acquisition_input = _read_json(args.acquisitions)
        acquisitions = parse_acquisitions(document, args.start, end)
        if args.observations_from:
            snapshot, station_input = _read_json(args.observations_from)
            station_input["kind"] = "replay"
            if not isinstance(snapshot, dict):
                raise ValueError("Expected a saved station report object")
            source_window = snapshot.get("observation_window", snapshot)
            if not isinstance(source_window, dict):
                raise ValueError("Expected an observation window object")
            first = _utc(source_window["start_utc"])
            after_last = _utc(source_window["end_utc_exclusive"])
            if first >= after_last:
                raise ValueError("Saved station report must describe a positive UTC time range")
            requested_start = datetime.combine(args.start, time.min, tzinfo=timezone.utc)
            requested_end = datetime.combine(end + timedelta(days=1), time.min, tzinfo=timezone.utc)
            window = (max(first, requested_start), min(after_last, requested_end))
            observations = snapshot["observations"]
        else:
            observations = _fetch_observations(args.start, end, parser)
        report = build_report(args.start, acquisitions, observations, end_day=end, observation_window=window)
    except (ValueError, OSError, KeyError) as exc:
        parser.error(str(exc))
    report["station_input"] = station_input
    report["acquisition_input"] = {**acquisition_input, "kind": args.acquisition_kind}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"Saved station coverage and {len(acquisitions)} acquisition matches to {args.output}")


if __name__ == "__main__":
    main()
