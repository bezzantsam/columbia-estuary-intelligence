"""Bathymetry catalog tests on trimmed real responses captured 2026-12-20 UTC:
eHydro SurveyJob pages (first page with exceededTransferLimit, final page without),
the NOAA OCM CUDEM columbia_river index page, the S3 listing and a VRT excerpt."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from estuary_intelligence.ingest import bathymetry_catalog as bc
from estuary_intelligence.ingest.cli import main
from estuary_intelligence.ingest.core import Fetcher, RawArchive, SourceUnavailable

from .conftest import FakeResponse, FakeSession, fixture_bytes

PAGE1 = "ehydro_surveyjob_page1_20261220.json"
LAST = "ehydro_surveyjob_lastpage_20261220.json"
INDEX = "cudem_columbia_index_20261220.html"
S3 = "cudem_columbia_s3_listing_20261220.xml"
VRT = "cudem_ninth_mosaic_excerpt_20261220.vrt"


def ehydro_session():
    # Page 1 holds 2 features, so the next request must ask for resultOffset=2.
    return FakeSession([
        ("resultOffset=0", FakeResponse(fixture_bytes(PAGE1))),
        ("resultOffset=2", FakeResponse(fixture_bytes(LAST))),
    ])


def cudem_session():
    return FakeSession([
        ("index.html", FakeResponse(fixture_bytes(INDEX), ctype="text/html; charset=UTF-8")),
        ("list-type=2", FakeResponse(fixture_bytes(S3), ctype="application/xml")),
        (".vrt", FakeResponse(fixture_bytes(VRT), ctype="binary/octet-stream")),
    ])


def fetcher(session, root=None, provider="x"):
    archive = RawArchive(root, f"{bc.SOURCE_ID}/{provider}") if root else None
    return Fetcher(archive, session=session, sleep=lambda s: None)


def rows(store, sql, *args):
    return store.db.execute(sql, args).fetchall()


def test_ehydro_paging_follows_exceeded_transfer_limit(store, tmp_path):
    session = ehydro_session()
    report = bc.refresh_ehydro(store, fetcher(session, tmp_path, "usace_ehydro"), page_size=2)
    assert report.status == "succeeded" and report.requests == 2 and report.assets == 4
    assert "resultOffset=0" in session.calls[0] and "resultOffset=2" in session.calls[1]
    # documented ArcGIS envelope filter parameters, sent verbatim
    for p in ("geometryType=esriGeometryEnvelope", "inSR=4326", "outSR=4326",
              "spatialRel=esriSpatialRelIntersects", "geometry=-124.3%2C46.0%2C-123.2%2C46.4"):
        assert p in session.calls[0]
    # raw pages archived and logged
    assert len(list((tmp_path / bc.SOURCE_ID).rglob("*.json"))) == 4  # 2 bodies + 2 sidecars
    assert rows(store, "SELECT COUNT(*) FROM raw_files WHERE source_id=?", bc.SOURCE_ID)[0][0] == 2
    run = rows(store, "SELECT status, requests, observations FROM ingest_runs")[0]
    assert run == ("succeeded", 2, 4)


def test_ehydro_record_fields_and_bbox(store):
    bc.refresh_ehydro(store, fetcher(ehydro_session()), page_size=2)
    r = store.db.execute("SELECT * FROM bathymetry_assets WHERE asset_id=?",
                         ("usace_ehydro:CL_07_PIL_20240917_CS",)).fetchone()
    rec = dict(zip([d[0] for d in store.db.execute("SELECT * FROM bathymetry_assets").description], r))
    assert rec["kind"] == "survey" and rec["provider"] == "usace_ehydro"
    assert rec["title"] == "PILLAR ROCK RANGES"
    assert rec["survey_date"] == "2024-09-17" and rec["survey_date_end"] == "2024-09-17"
    assert rec["district"] == "CENWP" and rec["channel_area"] == "CENWP_CL_07_PIL" and rec["survey_type"] == "CS"
    assert rec["download_url"] == ("https://ehydroprod.blob.core.usgovcloudapi.net/ehydro-surveys/"
                                   "CENWP/CENWP_DIS_CL_07_PIL_20240917_CS.ZIP")
    assert rec["horizontal_datum"] == "NAD_1983_StatePlane_Oregon_North_FIPS_3601_Feet"
    assert rec["vertical_datum"] is None and rec["bytes"] is None
    assert (rec["minlon"], rec["minlat"], rec["maxlon"], rec["maxlat"]) == pytest.approx(
        (-123.635935, 46.25414, -123.552643, 46.260818))
    assert '"surveyjobidpk": "CL_07_PIL_20240917_CS"' in rec["source_record_json"]
    newest = rows(store, "SELECT MAX(survey_date) FROM bathymetry_assets")[0][0]
    assert newest == "2026-11-24"


def test_ehydro_error_body_raises(store):
    session = FakeSession([("", FakeResponse(b'{"error":{"code":400,"message":"Invalid query"}}'))])
    with pytest.raises(SourceUnavailable):
        bc.refresh_ehydro(store, fetcher(session))
    assert rows(store, "SELECT status FROM ingest_runs")[0][0] == "failed"
    assert rows(store, "SELECT COUNT(*) FROM bathymetry_assets")[0][0] == 0


def test_cudem_tiles_bounds_bytes_and_datums(store, tmp_path):
    report = bc.refresh_cudem(store, fetcher(cudem_session(), tmp_path, "ncei_cudem"))
    assert report.status == "succeeded" and report.requests == 3 and report.assets == 17
    assert any("absent from VRT" in n for n in report.notes)   # excerpt holds 3 Columbia tiles
    t = store.db.execute(
        "SELECT kind, version, minlon, minlat, maxlon, maxlat, bytes, horizontal_datum, vertical_datum,"
        " download_url FROM bathymetry_assets WHERE asset_id='ncei_cudem19:ncei19_n46x25_w124x00_2024v1'"
    ).fetchone()
    assert t[:2] == ("dem_tile", "2024v1")
    assert t[2:6] == pytest.approx((-124.000185, 45.999815, -123.749815, 46.250185))
    assert t[6] == 223995588
    assert t[7:9] == ("NAD83", "NAVD88 height")
    assert t[9] == ("https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com/dem/NCEI_ninth_Topobathy_2014_8483/"
                    "columbia_river/ncei19_n46x25_w124x00_2024v1.tif")
    # a tile not in the VRT excerpt keeps null bounds and datums (never guessed from its name)
    u = store.db.execute("SELECT minlon, maxlat, horizontal_datum, bytes FROM bathymetry_assets"
                         " WHERE asset_id='ncei_cudem19:ncei19_n45x75_w122x00_2024v1'").fetchone()
    assert u == (None, None, None, 214862830)
    archived = tmp_path / bc.SOURCE_ID
    assert {p.suffix for p in archived.rglob("*") if p.is_file() and not p.name.endswith(".meta.json")} \
        == {".html", ".xml", ".txt"}


def test_parse_index_ignores_non_tile_links():
    names = bc.parse_cudem_index(fixture_bytes(INDEX))
    assert len(names) == 17 and names[0] == "ncei19_n45x75_w122x00_2024v1.tif"
    assert all(n.endswith(".tif") for n in names)


def test_upsert_is_idempotent(store):
    for _ in range(2):
        bc.refresh_ehydro(store, fetcher(ehydro_session()), page_size=2)
        bc.refresh_cudem(store, fetcher(cudem_session()))
    assert rows(store, "SELECT kind, COUNT(*) FROM bathymetry_assets GROUP BY kind ORDER BY kind") == \
        [("dem_tile", 17), ("survey", 4)]


def test_assets_covering(store):
    bc.refresh_ehydro(store, fetcher(ehydro_session()), page_size=2)
    bc.refresh_cudem(store, fetcher(cudem_session()))
    inside = bc.assets_covering(store, 46.2578, -123.6318)
    assert [a["asset_id"] for a in inside] == ["usace_ehydro:CL_07_PIL_20240917_CS"]
    # inside the survey bbox but outside its outline
    assert bc.assets_covering(store, 46.2545, -123.6318) == []
    assert len(bc.assets_covering(store, 46.2545, -123.6318, exact=False)) == 1
    tiles = bc.assets_covering(store, 46.24, -123.95, kind="dem_tile")
    assert [a["asset_id"] for a in tiles] == ["ncei_cudem19:ncei19_n46x25_w124x00_2024v1"]
    assert bc.assets_covering(store, 10.0, 10.0) == []


def test_cli_refresh_and_fetch_asset(tmp_path, monkeypatch, capsys):
    sessions = iter([ehydro_session(), cudem_session()])
    real_init = Fetcher.__init__

    def fake_init(self, archive, session=None, **kw):
        real_init(self, archive, session=next(sessions), sleep=lambda s: None)
    monkeypatch.setattr(Fetcher, "__init__", fake_init)
    assert main(["--data-dir", str(tmp_path), "bathymetry-catalog"]) == 0
    out = capsys.readouterr().out
    assert '"provider": "usace_ehydro"' in out and '"provider": "ncei_cudem"' in out

    body = b"PK\x03\x04 fake zip bytes for streaming test"

    class StreamResp:
        status_code = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def iter_content(self, n): yield body[:10]; yield body[10:]

    class StreamSession:
        def get(self, url, **kw):
            assert url.endswith("CENWP_DIS_CL_07_PIL_20240917_CS.ZIP") and kw.get("stream")
            return StreamResp()

    from estuary_intelligence.ingest.core import Store
    s = Store(tmp_path / "processed" / "cei.sqlite")
    try:
        path, sha, n = bc.fetch_asset(s, "usace_ehydro:CL_07_PIL_20240917_CS", tmp_path / "dl",
                                      session=StreamSession())
    finally:
        s.close()
    assert path.read_bytes() == body and n == len(body)
    assert sha == hashlib.sha256(body).hexdigest()
    assert Path(str(path) + ".meta.json").exists()
