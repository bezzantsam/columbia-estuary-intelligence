"""Run a bounded public-data operations snapshot for Columbia Estuary Intelligence.

This is an observation/catalog pipeline, not an optical analysis or fish forecast.
It never downloads imagery and never makes a turbidity-unit claim.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path

from .insitu import SOURCE_FETCHERS, fetch_noaa
from .public_acquisitions import _catalog_result, _pilot_bounds
from .station_match import TOLERANCE_SECONDS, _read_json, _utc, build_report, parse_acquisitions


def _dump(path: Path, value: dict) -> dict:
    raw = (json.dumps(value, indent=2, allow_nan=False) + "\n").encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return {"filename": path.name, "sha256": sha256(raw).hexdigest()}


def _cape_matches(scenes: list[dict], rows: list[dict]) -> list[dict]:
    observations = [(_utc(row["timestamp_utc"]), row) for row in rows]
    matches = []
    for scene in scenes:
        acquired = _utc(scene["acquired"])
        stamp, row = min(observations, key=lambda item: abs((item[0] - acquired).total_seconds()),
                         default=(None, None))
        offset = (stamp - acquired).total_seconds() if stamp else None
        matches.append({
            "scene_id": scene["id"],
            "acquired_utc": acquired.isoformat(),
            "cape_disappointment_tide": (
                {"status": "matched" if row["value"] is not None else "null_value",
                 "offset_seconds": offset, "observation": row}
                if row is not None and abs(offset) <= 180 else
                {"status": "no_match", "offset_seconds": None, "observation": None}
            ),
        })
    return matches


def run(start: date, end: date, aoi_path: Path, output: Path) -> dict:
    if end < start or (end - start).days > 27:
        raise ValueError("Use an inclusive UTC range of 1–28 days")
    aoi, aoi_input = _read_json(aoi_path)
    bounds = _pilot_bounds(aoi)
    observations: dict[str, list[dict]] = {}
    feed_errors = {}
    for source, fetch in SOURCE_FETCHERS.items():
        try:
            observations[source] = fetch(start, end)
        except Exception as exc:
            observations[source] = []
            feed_errors[source] = type(exc).__name__

    cape_rows: list[dict] = []
    try:
        cape_rows = fetch_noaa(start, end, station="9440581")
    except Exception as exc:
        feed_errors["noaa-cape-disappointment-water"] = type(exc).__name__

    start_utc = datetime.combine(start, time.min, tzinfo=timezone.utc)
    end_exclusive = datetime.combine(end + timedelta(days=1), time.min, tzinfo=timezone.utc)
    catalogs = {}
    scenes_by_id = {}
    for kind in ("sentinel2", "landsat"):
        receipt, scenes = _catalog_result(kind, bounds, start_utc, end_exclusive)
        catalogs[kind] = receipt
        for scene in scenes:
            prior = scenes_by_id.get(scene["id"])
            if prior is not None and prior != scene:
                raise ValueError(f"Conflicting catalog records for {scene['id']}")
            scenes_by_id[scene["id"]] = scene
    scenes = sorted(scenes_by_id.values(), key=lambda item: (item["acquired"], item["id"]))
    acquisitions = parse_acquisitions(scenes, start, end) if scenes else []
    station = build_report(start, acquisitions, observations, end_day=end)
    station.pop("observations")
    station["station_input"] = {"kind": "live", "feeds_failed": sorted(feed_errors)}
    station["acquisition_input"] = {"kind": "public-metadata", "scene_count": len(scenes)}
    catalog_complete = all(item["status"] == "ok" for item in catalogs.values())
    status = "ok" if catalog_complete and not feed_errors else "partial"
    result = {
        "schema_version": 1,
        "status": status,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "window": {"start_utc": start_utc.isoformat(), "end_utc_exclusive": end_exclusive.isoformat()},
        "aoi": {"input": aoi_input, "bbox_wgs84": bounds},
        "catalogs": catalogs,
        "catalog_complete": catalog_complete,
        "scenes": scenes,
        "station_join": station,
        "cape_disappointment_local_tide": {
            "station": "NOAA CO-OPS 9440581",
            "rows": len(cape_rows),
            "matches": _cape_matches(scenes, cape_rows),
            "coverage_start_utc": cape_rows[0]["timestamp_utc"] if cape_rows else None,
            "coverage_end_utc": cape_rows[-1]["timestamp_utc"] if cape_rows else None,
        },
        "feed_errors": feed_errors,
        "optical_processing": {
            "status": "not_run",
            "reason": "This run records public metadata and station observations only; no imagery is downloaded.",
            "planet_data_used": False,
        },
        "interpretation": (
            "Observation and catalog status only. Scene metadata is not a measured plume, "
            "calibrated turbidity, water-quality result, or fish forecast."
        ),
    }
    result["output"] = _dump(output, result)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat, required=True, help="First UTC date, inclusive")
    parser.add_argument("--end", type=date.fromisoformat, required=True, help="Last UTC date, inclusive")
    parser.add_argument("--aoi", type=Path, default=Path("config/aoi.geojson"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    result = run(args.start, args.end, args.aoi, args.output)
    print(json.dumps({
        "status": result["status"],
        "window": result["window"],
        "scene_count": len(result["scenes"]),
        "catalog_complete": result["catalog_complete"],
        "feed_errors": result["feed_errors"],
        "output": str(args.output),
    }, allow_nan=False))
    return 0 if result["catalog_complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
