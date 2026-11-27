"""Audit one UTC day of public station data and match supplied acquisition times."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
import json
from pathlib import Path

from requests import RequestException

from .insitu import SOURCE_FETCHERS

CADENCE_MINUTES = {
    "noaa-water": 6,
    "noaa-wind": 60,
    "usgs-turbidity": 5,
    "usgs-discharge": 5,
    "usgs-tidal-flow": 1440,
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


def parse_acquisitions(document: dict | list, day: date) -> list[tuple[str, datetime]]:
    """Accept an array of id/acquired objects or an existing catalog's scenes array."""
    scenes = document.get("scenes") if isinstance(document, dict) else document
    if not isinstance(scenes, list) or not scenes:
        raise ValueError("Expected a nonempty array of acquisitions")
    acquisitions = {}
    for scene in scenes:
        scene_id = scene.get("id") if isinstance(scene, dict) else None
        if not isinstance(scene_id, str) or not scene_id.strip() or scene_id in acquisitions:
            raise ValueError("Acquisitions require unique nonempty id fields")
        acquired = _utc(scene.get("acquired"))
        if acquired.date() != day:
            raise ValueError(f"Acquisition {scene_id} is outside {day} UTC")
        acquisitions[scene_id] = acquired
    return list(acquisitions.items())


def _coverage(source: str, rows: list[dict], times: list[datetime], start: datetime) -> dict:
    unique_times = sorted(set(times))
    cadence = timedelta(minutes=CADENCE_MINUTES[source])
    phase = timedelta()
    if unique_times and source.startswith("usgs-"):
        phase = (unique_times[0] - start) % cadence
    expected = {start + phase + index * cadence for index in range(timedelta(days=1) // cadence)}
    intervals = Counter((later - earlier).total_seconds()
                        for earlier, later in zip(unique_times, unique_times[1:]))
    quality = Counter(json.dumps({key: row.get(key) for key in ("quality", "quality_level", "qualifier")})
                      for row in rows)
    value_fields = ("value", "wind_direction_degrees", "wind_gust") if source == "noaa-wind" else ("value",)
    return {
        "rows": len(rows),
        "first_timestamp_utc": unique_times[0].isoformat() if unique_times else None,
        "last_timestamp_utc": unique_times[-1].isoformat() if unique_times else None,
        "reference_interval_seconds": cadence.total_seconds(),
        "observed_interval_counts": dict(sorted(intervals.items())),
        "expected_slots": len(expected),
        "missing_slots": len(expected.difference(unique_times)),
        "off_grid_slots": len(set(unique_times).difference(expected)),
        "duplicate_timestamps": len(rows) - len(unique_times),
        "null_counts": {key: sum(row.get(key) is None for row in rows) for key in value_fields},
        "units": sorted({row.get("units") for row in rows}, key=str),
        "datums": sorted({row.get("datum") for row in rows}, key=str),
        "timeseries_ids": sorted({row.get("timeseries_id") for row in rows}, key=str),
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


def build_report(day: date, acquisitions: list[tuple[str, datetime]], observations: dict[str, list[dict]]) -> dict:
    """Summarize and match saved observations without calling a provider."""
    start = datetime.combine(day, time.min, tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    matches = [{"id": scene_id, "acquired_utc": acquired.isoformat(), "stations": {}}
               for scene_id, acquired in acquisitions]
    coverage = {}
    for source, tolerance in TOLERANCE_SECONDS.items():
        samples = [(_utc(row["timestamp_utc"]), row) for row in observations[source]]
        samples = [(stamp, row) for stamp, row in samples if start <= stamp < end]
        times = [stamp for stamp, _ in samples]
        rows = [row for _, row in samples]
        summary = coverage[source] = _coverage(source, rows, times, start)
        summary["outside_window_rows"] = len(observations[source]) - len(rows)
        ambiguous = summary["duplicate_timestamps"] or len(summary["timeseries_ids"]) > 1
        for (_, acquired), match in zip(acquisitions, matches):
            match["stations"][source] = (
                {"status": "ambiguous_series", "offset_seconds": None, "observation": None}
                if ambiguous else _match(acquired, samples, tolerance)
            )
    return {
        "start_utc": start.isoformat(),
        "end_utc_exclusive": end.isoformat(),
        "tolerance_seconds": TOLERANCE_SECONDS,
        "coverage": coverage,
        "observations": observations,
        "matches": matches,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat, required=True, help="UTC date (YYYY-MM-DD)")
    parser.add_argument("--acquisitions", type=Path, required=True, help="JSON acquisition times")
    parser.add_argument("--output", type=Path, required=True, help="JSON report path")
    args = parser.parse_args(argv)
    try:
        acquisitions = parse_acquisitions(json.loads(args.acquisitions.read_text(encoding="utf-8")), args.day)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))

    observations = {}
    failures = []
    for source, fetch in SOURCE_FETCHERS.items():
        try:
            observations[source] = fetch(args.day, args.day)
        except (RequestException, ValueError) as exc:
            response = getattr(exc, "response", None)
            detail = f"HTTP {response.status_code}" if response is not None else type(exc).__name__
            failures.append(f"{source} ({detail})")
    if failures:
        parser.exit(1, f"Station retrieval failed for {', '.join(failures)}.\n")

    report = build_report(args.day, acquisitions, observations)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"Saved station coverage and {len(acquisitions)} acquisition matches to {args.output}")


if __name__ == "__main__":
    main()
