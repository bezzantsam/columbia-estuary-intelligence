"""FR-11: what every source's unchanged parser produces is stored alike in SQLite and in PostgreSQL.

Offline. Each source runs once into each store, on recorded provider responses (excerpts and whole
files, ``tests/ingest/fixtures/README.md``), and what the two stores then hold is compared. All 16
sources have such a recording. Answers marked "not recorded" below only end a run: they hold no reading.
"""
from __future__ import annotations

from datetime import date
import json

import pytest

from estuary_intelligence.ingest.core import OBSERVATION_COLUMNS, Fetcher, RawArchive, Store, run_source
from estuary_intelligence.ingest.sources import (
    REGISTRY, cmop_saturn, erddap_oisst, ndbc, noaa_coops, noaa_currents, odfw_buoy10, odfw_halibut,
    odfw_ocean_salmon, odfw_ocean_sport, usgs_waterdata, wdfw_crc)
from estuary_intelligence.pg.store import iso_z

from ingest.conftest import FakeResponse, FakeSession, fixture_bytes

NOT_FOUND = FakeResponse(b"not recorded", status=404, ctype="text/html")
NO_MORE_PAGES = FakeResponse(b'{"type": "FeatureCollection", "features": [], "links": []}')      # not recorded


def _json(name: str) -> FakeResponse:
    return FakeResponse(fixture_bytes(name))


def _text(name: str, ctype: str = "text/csv", status: int = 200) -> FakeResponse:
    return FakeResponse(fixture_bytes(name), status=status, ctype=ctype)


def _html(name: str, url: str = "") -> FakeResponse:
    return FakeResponse(fixture_bytes(name), ctype="text/html", url=url)


def _pdf(name: str, url: str = "") -> FakeResponse:
    return FakeResponse(fixture_bytes(name), ctype="application/pdf", url=url)


# source -> (its arguments, first day, last day, [(part of the address, recorded answer)]); the first match answers.
RUNS = {
    "noaa_coops": (
        [{("9439040", "water_level"): noaa_coops.SERIES["9439040", "water_level"],
          ("9439040", "wind"): noaa_coops.SERIES["9439040", "wind"],
          ("9439040", "predictions"): noaa_coops.SERIES["9439040", "predictions"]}],
        date(2026, 11, 1), date(2026, 11, 1),
        [("product=water_level", _json("coops_water_level_9439040_20261101.json")),
         ("product=wind", _json("coops_wind_9439040_20261101.json")),
         ("product=predictions", _json("coops_predictions_9439040_20261101.json"))]),
    "noaa_currents": (
        [{"PCT1106": noaa_currents.STATIONS["PCT1106"]}], date(2026, 12, 1), date(2026, 12, 1),
        [("station=PCT1106", _json("coops_currents_predictions_PCT1106_20261201.json"))]),
    "usgs_waterdata": (
        [[("continuous", "USGS-14246900", "00060", None), ("daily", "USGS-14105700", "00060", "00003")]],
        date(2026, 11, 1), date(2026, 11, 2),
        [("cursor=", NO_MORE_PAGES),
         ("continuous/items", _json("usgs_continuous_14246900_00060_page1.json")),
         ("daily/items", _json("usgs_daily_14105700_00060.json"))]),
    "ndbc": (
        [{s: ndbc.STATIONS[s] for s in ("46029", "46243")}, date(2026, 12, 20)], date(2026, 11, 1), date(2026, 12, 20),
        [("realtime2/46243.txt", _text("ndbc_realtime2_46243_excerpt.txt", "text/plain")),
         ("stdmet/Nov/46029.txt", _text("ndbc_monthly_46029_nov2026_excerpt.txt", "text/plain")),
         ("", NOT_FOUND)]),
    "ncei_ghcnd": (
        [], date(2026, 11, 1), date(2026, 11, 2), [("daily-summaries", _json("ncei_ghcnd_USW00094224_20261101.json"))]),
    "erddap_oisst": (
        [], date(2026, 11, 1), date(2026, 11, 1),
        [(f"info/{erddap_oisst.PRODUCTS[erddap_oisst.FINAL_KEY]}/", _text("erddap_oisst_info_excerpt.csv")),
         (f"info/{erddap_oisst.PRODUCTS[erddap_oisst.PRELIM_KEY]}/", _text("erddap_oisst_nrt_info_excerpt.csv")),
         (f"griddap/{erddap_oisst.PRODUCTS[erddap_oisst.FINAL_KEY]}.csv", _text("erddap_oisst_20261101.csv")),
         (f"griddap/{erddap_oisst.PRODUCTS[erddap_oisst.PRELIM_KEY]}.csv", _text("erddap_oisst_nrt_20261101.csv"))]),
    "cmop_saturn": (
        [["saturn04_30_B_CT", "saturn09_50_F_CT"]], date(2025, 7, 1), date(2025, 7, 1),
        [("saturn04_30_B_CT", _text("cmop_saturn04_30_B_CT_20250701.csv")),
         ("saturn09_50_F_CT", _text("cmop_nodata_404_saturn09_50_F_CT.txt", "text/plain", 404))]),
    "wdfw_creel": (
        [], date(2015, 8, 1), date(2015, 8, 31), [("buoy10", _html("wdfw_buoy10_excerpt_20261219.html"))]),
    "wdfw_ocean_creel": (
        [], date(2024, 1, 1), date(2026, 12, 31),
        [("archives", _html("wdfw_ocean_archives_excerpt_20261220.html")),
         ("creel/ocean", _html("wdfw_ocean_current_excerpt_20261220.html"))]),
    "nwfsc_trawl": (
        [], date(2022, 1, 1), date(2022, 12, 31),
        [("operation_haul_fact", _json("nwfsc_haul_2022_excerpt.json")),
         ("catch_fact", _text("nwfsc_catch_cancer_magister_2022_excerpt.csv"))]),
    "odfw_buoy10": (
        [], date(2023, 7, 1), date(2023, 12, 31),
        [("columbia.asp", _html("odfw_columbia_index_excerpt_20261220.html", odfw_buoy10.PAGE_URL)),
         ("B10_2023.pdf", _pdf("odfw_B10_2023_20261220.pdf"))]),
    "odfw_lcr_summary": (
        [], date(2022, 1, 1), date(2022, 12, 31),
        [("columbia.asp", _html("odfw_columbia_index_lcr_excerpt_20261220.html", odfw_buoy10.PAGE_URL)),
         ("2022%20Lower%20Columbia", _pdf("odfw_lcr_2022_20261220.pdf"))]),
    "wdfw_crc": (
        [], date(2020, 4, 1), date(2021, 3, 31),
        [("wdfw02326.pdf", _pdf("wdfw_crc_2020_pages_24_26_38_56_62_20261221.pdf",
                                "https://wdfw.wa.gov/sites/default/files/publications/02326/wdfw02326.pdf")),
         ("publications/02326", _html("wdfw_publication_02326_excerpt_20261220.html", wdfw_crc.PUBLICATIONS[2020]))]),
    "odfw_halibut": (
        [], date(2025, 1, 1), date(2025, 12, 31),
        [("halcatch2025", _html("odfw_halcatch_2025_excerpt_20261220.html")),
         ("estimates.asp", _html("odfw_halibut_index_excerpt_20261220.html", odfw_halibut.INDEX_URL))]),
    "odfw_ocean_salmon": (
        [], date(2026, 8, 10), date(2026, 8, 16),
        [("catchindex.asp", _html("odfw_ocean_salmon_catchindex_excerpt_20261221.html", odfw_ocean_salmon.INDEX_URL)),
         ("Wk_33_2026_Sport", _pdf("odfw_ocean_salmon_Wk_33_2026_20261221.pdf")),
         ("_2026_Sport", NOT_FOUND)]),
    "odfw_ocean_sport": (
        [], date(2026, 6, 1), date(2026, 9, 30),
        [("catchindex.asp", _html("odfw_ocean_nof_catchindex_excerpt_20261221.html", odfw_ocean_sport.INDEX_URL)),
         ("2026_NOF_Sport_Update.pdf", _pdf("odfw_ocean_nof_sport_update_2026_20261221.pdf"))]),
}
FROM_PDF = {"odfw_buoy10", "odfw_lcr_summary", "wdfw_crc", "odfw_ocean_salmon", "odfw_ocean_sport"}

# Where each store keeps the same thing. PostgreSQL also has a placeholder for a station without details; SQLite has no row.
SQLITE = {"observations": "observations", "stations": "stations", "extra": "extra_json", "raw_files": "raw_files",
          "params": "request_params_json", "runs": "ingest_runs"}
POSTGRES = {"observations": "cei.observation", "stations": "cei.station WHERE metadata_status = 'provider'", "extra": "extra",
            "raw_files": "cei.raw_file", "params": "request_params", "runs": "cei.ingest_run"}


def _held(conn, names: dict[str, str]) -> dict[str, list[tuple]]:
    """What a store holds, without what differs from run to run: run ids and the times of the run."""
    def rows(columns: str, table: str, change=lambda column, value: value) -> list[tuple]:
        cursor = conn.execute(f"SELECT {columns} FROM {names[table]}")
        found = [tuple(change(d[0], v) for d, v in zip(cursor.description, row)) for row in cursor]
        return sorted(found, key=lambda row: json.dumps(row, sort_keys=True))

    def as_text(column, value):
        return iso_z(value) if column == "timestamp_utc" and not isinstance(value, str) else value

    def from_json(column, value):
        if column not in (names["extra"], names["params"]):
            return value
        return (json.loads(value) if isinstance(value, str) else value) or {}

    return {
        "observations": rows(", ".join(OBSERVATION_COLUMNS), "observations", as_text),
        "stations": rows(f"source_id, station_id, name, latitude, longitude, horizontal_datum, {names['extra']}",
                         "stations", from_json),
        "raw_files": rows("sha256, source_id, dataset, station_id, request_url, http_status, archive_path, bytes,"
                          f" observations, note, {names['params']}", "raw_files", from_json),
        "runs": rows("source_id, mode, window_start, window_end, status, requests, observations, error, schema_version",
                     "runs", lambda column, value: str(value) if column.startswith("window") else value),
    }


def test_every_source_has_a_recorded_run():
    """A new source comes with a recording and a line in RUNS."""
    assert set(RUNS) == set(REGISTRY) and len(RUNS) == 16


@pytest.mark.parametrize("source_id", RUNS)
def test_both_stores_hold_the_same_after_a_run_of_the_source(source_id, pg_store, tmp_path):
    if source_id in FROM_PDF:
        pytest.importorskip("pypdf", reason="the parser of this source reads PDF files: pip install -e '.[pdf]'")
    arguments, first, last, answers = RUNS[source_id]

    def run(store):
        fetcher = Fetcher(RawArchive(tmp_path / "raw", source_id), session=FakeSession(answers), sleep=lambda seconds: None)
        return run_source(REGISTRY[source_id](*arguments), first, last, store, fetcher)

    lite = Store(tmp_path / "cei.sqlite")
    try:
        expected_report, expected = run(lite), _held(lite.db, SQLITE)
    finally:
        lite.close()
    report, held = run(pg_store), _held(pg_store.db, POSTGRES)

    assert report == expected_report and report.status == "succeeded"
    assert len(expected["observations"]) == report.observations > 0 and expected["raw_files"]
    assert all(str(tmp_path) in json.dumps(row) for row in expected["raw_files"])       # each has its archive path
    for what in expected:
        assert held[what] == expected[what], what
