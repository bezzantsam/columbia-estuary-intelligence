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


# --------------------------------------------------------------------------- eHydro survey metadata
# Real XML extracted unchanged from CENWP_DIS_CL_12_WST_20261124_CS.ZIP (captured 2026-12-20):
# the survey's FGDC record at the ZIP root, and the TIN folder's ArcGIS metadata.xml.
SURVEY_XML = "ehydro_CL_12_WST_20261124_CS_metadata_20261220.XML"
TIN_XML = "ehydro_CL_12_WST_20261124_CS_tin_metadata_20261220.xml"
JOB = "CL_12_WST_20261124_CS"


def test_parse_ehydro_metadata_reads_datum_fields_as_written():
    m = bc.parse_ehydro_metadata(fixture_bytes(SURVEY_XML))
    assert m["vertical_datum"] == "SD (Columbia River Datum: CRD)"
    assert m["vertical_datum_source"] == "ehydro_attr_elevationDatum"   # no FGDC vertdef in this XML
    assert m["vertical_units"] == "usSurveyFoot"
    assert m["vertical_units_source"] == "ehydro_attr_elevationUOM"
    assert m["vertical_datum_note"] == (
        "Vertical Datum: Soundings are shown in feet and indicate depths below Columbia River Datum. "
        "CRD is 1.49 feet above the North American Vertical Datum of 1988 (NAVD 88 Geoid 09) at "
        "Columbia River Mile 44.6, 1.67 feet above at River Mile 47.3.")
    assert m["horizontal_datum"] == "D_North_American_1983" and m["ellipsoid"] == "GRS_1980"
    assert (m["grid_system"], m["grid_zone"], m["planar_units"]) == \
        ("State Plane Coordinate System 1983", "3601", "Foot_US")
    assert m["map_projection"] is None
    assert m["metadata_standard"] == "FGDC Content Standard for Digital Geospatial Metadata"
    assert m["title"] == JOB
    # dates kept verbatim; the time-period date is the template's stale 2014 value, not the survey
    assert (m["publication_date"], m["time_period_date"], m["survey_date_stamp"], m["metadata_date"]) == \
        ("20261124", "20140515", "2026-11-24", "20261127")
    z = m["attribute_ranges"]["Z_depth"]
    assert z == {"definition": "Depth of sounding point corrected for draft,squat, and chart datum",
                 "min": "20.280000686645508", "max": "73.26000213623047", "unit": "usSurveyFoot"}
    assert set(m["attribute_ranges"]) == {"xLocation", "yLocation", "surveyPointElev", "Z_depth", "Z_use"}


def test_parse_ehydro_metadata_absent_fields_are_none():
    # the real TIN metadata.xml in the same ZIP is ArcGIS geoprocessing history, not FGDC
    m = bc.parse_ehydro_metadata(fixture_bytes(TIN_XML))
    assert all(v is None for v in m.values()), m
    # an elevationDatum attribute whose only value is eHydro's null marker is absent, not a datum
    xml = (b"<metadata><eainfo><detailed><attr><attrlabl>elevationDatum</attrlabl><attrdomv><edom>"
           b"<edomv>{Null Value / Empty Field Entry}</edomv></edom></attrdomv></attr></detailed></eainfo></metadata>")
    assert bc.parse_ehydro_metadata(xml)["vertical_datum"] is None


def test_parse_ehydro_metadata_prefers_fgdc_vertdef_and_rejects_bad_xml():
    xml = (b"<metadata><spref><vertdef><depthsys><depthdn>Mean Lower Low Water</depthdn>"
           b"<depthdu>meters</depthdu></depthsys></vertdef></spref>"
           b"<eainfo><detailed><attr><attrlabl>elevationDatum</attrlabl><attrdomv><edom>"
           b"<edomv>MLLW</edomv></edom></attrdomv></attr></detailed></eainfo></metadata>")
    m = bc.parse_ehydro_metadata(xml)
    assert (m["vertical_datum"], m["vertical_datum_source"]) == ("Mean Lower Low Water", "fgdc_depthsys")
    assert (m["vertical_units"], m["vertical_units_source"]) == ("meters", "fgdc_depthsys")
    with pytest.raises(ValueError):
        bc.parse_ehydro_metadata(b"<metadata><unclosed></metadata>")
    with pytest.raises(ValueError, match="DOCTYPE"):
        bc.parse_ehydro_metadata(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><metadata/>')


def test_select_metadata_member_rule():
    names = [f"{JOB}.gdb/a00000001.gdbtable", f"{JOB}_tin/metadata.xml", f"{JOB}.XYZ", f"{JOB}.XML",
             "ReadMe_Survey_Data_Format.txt"]
    assert bc.select_ehydro_metadata_member(names, JOB) == (f"{JOB}.XML", "job_named_root_xml")
    assert bc.select_ehydro_metadata_member([f"{JOB}_tin/metadata.xml", "other.xml"], JOB) == \
        ("other.xml", "sole_root_xml")
    assert bc.select_ehydro_metadata_member([f"{JOB}_tin/metadata.xml"], JOB) == (None, None)
    assert bc.select_ehydro_metadata_member(["a.xml", "b.xml"], JOB) == (None, None)


def _survey_zip(members: dict[str, bytes]) -> bytes:
    """A ZIP container around real member bytes, laid out as in the captured eHydro listing."""
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


class _StreamSession:
    def __init__(self, body: bytes):
        self.body, self.urls = body, []

    def get(self, url, **kw):
        self.urls.append(url)
        body = self.body

        class Resp:
            status_code = 200
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def iter_content(self, n):
                for i in range(0, len(body), n):
                    yield body[i:i + n]
        return Resp()


def _catalog_one_survey(store, job=JOB):
    store_asset = bc.BathymetryAsset(
        asset_id=f"usace_ehydro:{job}", provider="usace_ehydro", kind="survey", title="WESTPORT BAR",
        survey_date="2026-11-24", survey_date_end="2026-11-24", version=None, district="CENWP",
        channel_area="CENWP_CL_12_WST", survey_type="CS", minlon=None, minlat=None, maxlon=None, maxlat=None,
        download_url=f"https://ehydroprod.blob.core.usgovcloudapi.net/ehydro-surveys/CENWP/CENWP_DIS_{job}.ZIP",
        bytes=None, horizontal_datum="NAD_1983_StatePlane_Oregon_North_FIPS_3601_Feet", vertical_datum=None,
        outline_json=None, source_record_json='{"surveyjobidpk": "%s"}' % job, raw_sha256="x",
        retrieved_at_utc="2026-12-20T17:14:02Z")
    bc.upsert_assets(store, [store_asset])
    store.commit()
    return store_asset


def _row(store, asset_id):
    cur = store.db.execute("SELECT * FROM bathymetry_assets WHERE asset_id=?", (asset_id,))
    return dict(zip([d[0] for d in cur.description], cur.fetchone()))


def test_fetch_asset_reads_datum_from_survey_zip(store, tmp_path):
    import json
    asset = _catalog_one_survey(store)
    xml = fixture_bytes(SURVEY_XML)
    body = _survey_zip({f"{JOB}_tin/metadata.xml": fixture_bytes(TIN_XML), f"{JOB}.XYZ": b"",
                        f"{JOB}.XML": xml})
    session = _StreamSession(body)
    path, sha, n = bc.fetch_asset(store, asset.asset_id, tmp_path / "dl", session=session, chunk=4096)
    assert session.urls == [asset.download_url]
    assert path.name == f"CENWP_DIS_{JOB}.ZIP" and path.read_bytes() == body
    assert sha == hashlib.sha256(body).hexdigest() and n == len(body)

    r = _row(store, asset.asset_id)
    assert r["vertical_datum"] == "SD (Columbia River Datum: CRD)"
    assert r["vertical_units"] == "usSurveyFoot"
    assert r["horizontal_datum"] == "NAD_1983_StatePlane_Oregon_North_FIPS_3601_Feet"   # index value kept
    assert r["source_record_json"] == '{"surveyjobidpk": "%s"}' % JOB                   # provider record untouched
    d = json.loads(r["datum_metadata_json"])
    assert d["member"] == f"{JOB}.XML" and d["selected_by"] == "job_named_root_xml"
    assert d["member_sha256"] == hashlib.sha256(xml).hexdigest() == \
        "88690eea02b1c90144d30b737cca5f94d94f0e89c20f3b4399961bd46a6e7643"
    assert d["member_bytes"] == 27522 and d["zip_sha256"] == sha and "error" not in d
    assert d["extracted"]["vertical_datum_note"].startswith("Vertical Datum: Soundings are shown in feet")
    meta = json.loads((tmp_path / "dl" / f"{path.name}.meta.json").read_text())
    assert meta["vertical_datum"] == "SD (Columbia River Datum: CRD)" and meta["metadata_member"] == f"{JOB}.XML"

    # committed: visible from a second connection
    import sqlite3
    other = sqlite3.connect(store.path)
    assert other.execute("SELECT vertical_units FROM bathymetry_assets").fetchone()[0] == "usSurveyFoot"
    other.close()


def test_catalog_refresh_keeps_datum_read_from_zip(store, tmp_path):
    asset = _catalog_one_survey(store)
    body = _survey_zip({f"{JOB}.XML": fixture_bytes(SURVEY_XML)})
    bc.fetch_asset(store, asset.asset_id, tmp_path / "dl", session=_StreamSession(body))
    _catalog_one_survey(store)            # the index again says vertical_datum None
    r = _row(store, asset.asset_id)
    assert (r["vertical_datum"], r["vertical_units"]) == ("SD (Columbia River Datum: CRD)", "usSurveyFoot")
    assert r["datum_metadata_json"] is not None


def test_fetch_asset_without_metadata_xml_leaves_datum_null(store, tmp_path):
    import json
    asset = _catalog_one_survey(store)
    body = _survey_zip({f"{JOB}_tin/metadata.xml": fixture_bytes(TIN_XML), f"{JOB}.XYZ": b"1 2 3\n"})
    path, _, _ = bc.fetch_asset(store, asset.asset_id, tmp_path / "dl", session=_StreamSession(body))
    assert path.exists()                  # the download is kept
    r = _row(store, asset.asset_id)
    assert r["vertical_datum"] is None and r["vertical_units"] is None
    d = json.loads(r["datum_metadata_json"])
    assert d["error"] == "no metadata XML matched the rule" and d["root_xml_members"] == []

    # a body that is not a ZIP: reason recorded, nothing guessed
    bc.fetch_asset(store, asset.asset_id, tmp_path / "dl2", session=_StreamSession(b"not a zip"))
    d = json.loads(_row(store, asset.asset_id)["datum_metadata_json"])
    assert d["error"].startswith("not a readable ZIP") and _row(store, asset.asset_id)["vertical_datum"] is None


def test_store_from_schema_1_1_gains_datum_columns(tmp_path):
    import sqlite3
    from estuary_intelligence.ingest import core
    from estuary_intelligence.ingest.core import Store
    path = tmp_path / "cei.sqlite"
    Store(path).close()
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE bathymetry_assets (
            asset_id TEXT PRIMARY KEY, provider TEXT NOT NULL, kind TEXT NOT NULL,
            title TEXT, survey_date TEXT, survey_date_end TEXT, version TEXT,
            district TEXT, channel_area TEXT, survey_type TEXT,
            minlon REAL, minlat REAL, maxlon REAL, maxlat REAL,
            download_url TEXT NOT NULL, bytes INTEGER,
            horizontal_datum TEXT, vertical_datum TEXT,
            outline_json TEXT, source_record_json TEXT,
            raw_sha256 TEXT, retrieved_at_utc TEXT NOT NULL);
        INSERT INTO bathymetry_assets (asset_id, provider, kind, download_url, retrieved_at_utc)
            VALUES ('usace_ehydro:OLD', 'usace_ehydro', 'survey', 'https://example.invalid/x.ZIP', 't');
        UPDATE schema_info SET value='1.1' WHERE key='schema_version';""")
    db.commit()
    db.close()
    s = Store(path)
    try:
        assert s.schema_version == core.SCHEMA_VERSION == "1.2"
        cols = {r[1] for r in s.db.execute("PRAGMA table_info(bathymetry_assets)")}
        assert {"vertical_units", "datum_metadata_json"} <= cols
        assert s.db.execute("SELECT asset_id FROM bathymetry_assets").fetchall() == [("usace_ehydro:OLD",)]
        bc.ensure_table(s)                # idempotent on a migrated table
    finally:
        s.close()
