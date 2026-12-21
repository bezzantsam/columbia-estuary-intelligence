"""Vertical-datum passage parser and its storage, on real eHydro survey abstracts.

Each ``ehydro_*_metadata_2026122x.XML`` fixture is a survey's FGDC record, unchanged, captured on
a GitHub runner (see fixtures/README.md). Between them they hold every distinct "Vertical Datum:"
wording found in 202 abstracts sampled across the estuary box on 2026-12-21, plus two surveys
from outside the box (Coos Bay, Grays Harbor) whose wording must stay unparsed.
"""
from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import zipfile

import pytest

from estuary_intelligence.ingest import bathymetry_catalog as bc
from estuary_intelligence.ingest import core
from estuary_intelligence.ingest import vertical_datum as vd
from estuary_intelligence.ingest.cli import main
from estuary_intelligence.ingest.core import Store

from .conftest import fixture_bytes


def fx(job: str, day: str = "20261221", ext: str = "XML") -> str:
    return f"ehydro_{job}_metadata_{day}.{ext}"


MCR = fx("CL_00_MCR_20261031_CS")                    # MLLW, one river mile
MLN = fx("CL_06_MLN_20261116_CS")                    # CRD, first value has no unit word
PIL = fx("CL_07_PIL_20261110_CS")                    # CRD, one river mile
BKW = fx("CL_08_BKW_20261109_CS")                    # CRD, "above" then "below", ends ".."
SKM = fx("CL_09_SKM_20261118_CS")                    # CRD, three river miles
WST = fx("CL_12_WST_20261124_CS", "20261220")        # CRD, two river miles
ELO = fx("CM_13_ELO_20201229_CS")                    # CRD, two river miles, ends ".."
CC1 = fx("CM_14_CC1_20170210_CS", ext="xml")         # depths below MLLW, offset sentence about CRD
SKC = fx("CM_15_SKC_20261110_BD_AA1")                # CRD, three river miles, ends ".."
CB7 = fx("CB_07_CB7_20261124_CS")                    # Coos Bay: offsets at named places, not river miles
GH4 = fx("GH_04_CHR_20261124_BD_E_5_2_1030")         # Grays Harbor (CENWS): no sounding sentence


def parsed(name: str) -> dict:
    ex = bc.parse_ehydro_metadata(fixture_bytes(name))
    return vd.parse_vertical_datum_note(ex["vertical_datum_note"], ex["vertical_datum"])


def points(p: dict) -> list[tuple]:
    return [(o["value_text"], o["unit"], o["direction"], o["river_mile_text"]) for o in p["offsets"]]


@pytest.mark.parametrize("name, datum, pts", [
    (MCR, "MLLW", [("0.23", "feet", "below", "2.0")]),
    (PIL, "CRD", [("1.05", "feet", "above", "27.1")]),
    (WST, "CRD", [("1.49", "feet", "above", "44.6"), ("1.67", "feet", "above", "47.3")]),
    (ELO, "CRD", [("1.34", "feet", "above", "32.9"), ("1.40", "feet", "above", "36.6")]),
    (SKM, "CRD", [("1.34", "feet", "above", "32.9"), ("1.37", "feet", "above", "34.6"),
                  ("1.40", "feet", "above", "36.6")]),
    (SKC, "CRD", [("1.34", "feet", "above", "32.9"), ("1.37", "feet", "above", "34.6"),
                  ("1.40", "feet", "above", "36.6")]),
])
def test_exact_wordings(name, datum, pts):
    p = parsed(name)
    assert (p["datum_name"], p["offset_subject"], p["parse_status"], p["issues"]) == (datum, datum, "exact", [])
    assert points(p) == pts
    assert p["sounding_units_text"] == "feet" and p["geoid"] == "Geoid 09"
    assert [o["value"] for o in p["offsets"]] == [float(v) for v, *_ in pts]      # value keeps no sign
    assert [o["river_mile"] for o in p["offsets"]] == [float(rm) for *_, rm in pts]


def test_reference_and_datum_text_are_kept_as_written():
    assert parsed(MCR)["reference_text"] == "the North American Vertical Datum (NAVD 88 Geoid 09)"
    assert parsed(PIL)["reference_text"] == "the North American Vertical Datum of 1988 (NAVD 88 Geoid 09)"
    assert parsed(MCR)["datum_text"] == "Mean Lower Low Water"
    assert parsed(PIL)["datum_text"] == "Columbia River Datum"
    assert parsed(PIL)["offsets"][0]["text"] == ("CRD is 1.05 feet above the North American Vertical Datum of "
                                                 "1988 (NAVD 88 Geoid 09) at Columbia River Mile 27.1")


def test_value_without_a_unit_word_is_not_exact():
    p = parsed(MLN)      # "CRD is 0.82 above ... River Mile 23.3, 0.91 feet above at Columbia River Mile 24.6."
    assert (p["datum_name"], p["parse_status"], p["issues"]) == ("CRD", "stated_with_issues", ["unit_missing"])
    assert points(p) == [("0.82", None, "above", "23.3"), ("0.91", "feet", "above", "24.6")]


def test_above_then_below_is_recorded_as_stated_and_flagged():
    p = parsed(BKW)      # "... 1.15 feet above ... River Mile 28.9, 1.30 feet below at River Mile 32.2.."
    assert (p["parse_status"], p["issues"]) == ("stated_with_issues", ["direction_mixed"])
    assert points(p) == [("1.15", "feet", "above", "28.9"), ("1.30", "feet", "below", "32.2")]


def test_offset_about_a_different_datum_than_the_soundings_is_flagged():
    p = parsed(CC1)      # "depths below Mean Lower Low Water. CRD is 1.40 feet above ..."
    assert (p["datum_name"], p["offset_subject"]) == ("MLLW", "CRD")
    assert (p["parse_status"], p["issues"]) == ("stated_with_issues", ["offset_subject_differs_from_sounding_datum"])
    assert points(p) == [("1.40", "feet", "above", "36.6")]


def test_real_wordings_from_other_harbours_stay_unparsed():
    coos = parsed(CB7)   # "... MLLW is 1.07 feet below ... (NAVD 88) at Coos Bay City, 1.11 feet at ..."
    assert (coos["parse_status"], coos["offsets"], coos["offset_subject"]) == ("offset_unparsed", [], None)
    assert (coos["datum_name"], coos["datum_text"]) == ("MLLW", "Mean Lower Low Water 1983-2001")
    grays = parsed(GH4)  # "Vertical Datum: Mean Lower Low Water (MLLW) 1983-2001."
    assert (grays["parse_status"], grays["datum_name"], grays["offsets"]) == ("unparsed", "unknown", [])
    # the text itself is untouched in what parse_ehydro_metadata returns
    note = bc.parse_ehydro_metadata(fixture_bytes(GH4))["vertical_datum_note"]
    assert note == "Vertical Datum: Mean Lower Low Water (MLLW) 1983-2001."
    name, status, blob = vd.datum_columns(json.dumps({"extracted": bc.parse_ehydro_metadata(fixture_bytes(GH4))}))
    assert (name, status, json.loads(blob)["datum_name_source"]) == ("MLLW", "unparsed", "elevationDatum")


def test_no_note_no_offset_and_trailing_text():
    assert vd.parse_vertical_datum_note(None)["parse_status"] == "no_note"
    assert vd.parse_vertical_datum_note("  ")["parse_status"] == "no_note"
    real = bc.parse_ehydro_metadata(fixture_bytes(PIL))["vertical_datum_note"]
    first = real.split(". ")[0] + "."
    only = vd.parse_vertical_datum_note(first)
    assert (only["parse_status"], only["datum_name"], only["offsets"]) == ("no_offset_stated", "CRD", [])
    # anything after the stated points that the grammar does not cover: nothing is extracted
    more = vd.parse_vertical_datum_note(real + " Subtract 0.2 feet in winter.")
    assert (more["parse_status"], more["offsets"]) == ("offset_unparsed", [])
    # elevationDatum naming another datum than the passage
    diff = vd.parse_vertical_datum_note(real, "MLLW")
    assert (diff["parse_status"], diff["issues"]) == ("stated_with_issues", ["attribute_datum_differs"])
    assert vd.parse_vertical_datum_note(real, "SD (Columbia River Datum: CRD)")["parse_status"] == "exact"


def test_classify_datum():
    assert vd.classify_datum("SD (Columbia River Datum: CRD)") == "CRD"
    assert vd.classify_datum("Mean Lower Low Water 1983-2001") == "MLLW"
    assert vd.classify_datum("NAVD88") == "other"
    assert vd.classify_datum("MLLW or CRD") == "other"
    assert vd.classify_datum(None) == vd.classify_datum(" ") == "unknown"


# --------------------------------------------------------------------------- storage

def _zip(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


class RangeSession:
    """Serves HEAD and Range GET from in-memory bodies keyed by URL; refuses anything else."""

    def __init__(self, bodies: dict[str, bytes], honour_range: bool = True):
        self.bodies, self.honour_range, self.calls = bodies, honour_range, []

    def head(self, url, timeout=None, headers=None):
        self.calls.append(("HEAD", url, None))
        body = self.bodies.get(url)

        class R:
            status_code = 200 if body is not None else 404
            headers = {"Content-Length": str(len(body))} if body is not None else {}
        return R()

    def get(self, url, timeout=None, headers=None, **kw):
        assert not kw.get("stream"), "a full download was requested"
        rng = (headers or {}).get("Range")
        assert rng, "GET without a Range header"
        self.calls.append(("GET", url, rng))
        first, last = (int(v) for v in rng.split("=")[1].split("-"))
        body = self.bodies[url]

        class R:
            status_code = 206 if self.honour_range else 200
            content = body[first:last + 1] if self.honour_range else body
        return R()


def _asset(job: str, date: str, url: str | None = None) -> bc.BathymetryAsset:
    return bc.BathymetryAsset(
        asset_id=f"usace_ehydro:{job}", provider="usace_ehydro", kind="survey", title=job,
        survey_date=date, survey_date_end=date, version=None, district="CENWP", channel_area=job[:9],
        survey_type="CS", minlon=None, minlat=None, maxlon=None, maxlat=None,
        download_url=url or f"https://ehydro.invalid/{job}.ZIP", bytes=None, horizontal_datum=None,
        vertical_datum=None, outline_json=None, source_record_json=None, raw_sha256="x",
        retrieved_at_utc="2026-12-21T00:00:00Z")


# Stands in for the soundings file: bytes that do not compress, so each test ZIP is far larger
# than the 64 KB tail and a reader that fetched the whole ZIP would be caught.
_BULK = b"".join(hashlib.sha256(str(i).encode()).digest() for i in range(10000))      # 320,000 bytes

SURVEYS = {  # job -> (fixture, survey date)
    "CL_00_MCR_20261031_CS": (MCR, "2026-10-31"), "CL_06_MLN_20261116_CS": (MLN, "2026-11-16"),
    "CL_09_SKM_20261118_CS": (SKM, "2026-11-18"), "CL_08_BKW_20261109_CS": (BKW, "2026-11-09"),
    "CB_07_CB7_20261124_CS": (CB7, "2026-11-24"),
}


def _catalog(store) -> RangeSession:
    assets, bodies = [], {}
    for job, (fixture, date) in SURVEYS.items():
        a = _asset(job, date)
        assets.append(a)
        bodies[a.download_url] = _zip({f"{job}_tin/metadata.xml": b"<x/>", f"{job}.XYZ": _BULK,
                                       f"{job}.XML": fixture_bytes(fixture)})
    assets.append(_asset("CL_07_PIL_20100101", "2010-01-01"))       # never read in these tests
    bc.upsert_assets(store, assets)
    store.commit()
    return RangeSession(bodies)


def _row(store, job):
    cur = store.db.execute("SELECT * FROM bathymetry_assets WHERE asset_id=?", (f"usace_ehydro:{job}",))
    return dict(zip([d[0] for d in cur.description], cur.fetchone()))


def test_refresh_datums_reads_only_the_metadata_member_by_range(store, tmp_path):
    session = _catalog(store)
    out = bc.refresh_ehydro_datums(store, session=session, limit=None, since="2026-01-01", pause=0,
                                   xml_dir=tmp_path / "xml")
    assert (out["selected"], out["read"], out["errors"]) == (5, 5, 0)
    big = len(session.bodies["https://ehydro.invalid/CL_00_MCR_20261031_CS.ZIP"])
    assert big > 320_000 and out["range_bytes"] < 5 * 80_000            # directory + member, never the whole ZIP
    assert all(kind in ("HEAD", "GET") for kind, _, _ in session.calls)

    r = _row(store, "CL_00_MCR_20261031_CS")
    assert (r["datum_name"], r["datum_parse_status"]) == ("MLLW", "exact")
    assert (r["vertical_datum"], r["vertical_units"]) == ("MLLW", "usSurveyFoot")
    meta = json.loads(r["datum_metadata_json"])
    assert meta["read_via"] == "http_range" and meta["zip_bytes"] == big and "zip_sha256" not in meta
    assert meta["member"] == "CL_00_MCR_20261031_CS.XML"
    assert meta["member_sha256"] == hashlib.sha256(fixture_bytes(MCR)).hexdigest() == \
        "59d90d44057716a1a272a4bf0d9ca4bf73c0e12f6f5bb99df93208d1fc49f2e7"
    assert (tmp_path / "xml" / "CL_00_MCR_20261031_CS.xml").read_bytes() == fixture_bytes(MCR)
    assert json.loads(r["datum_parsed_json"])["offsets"][0]["river_mile"] == 2.0

    assert _row(store, "CL_06_MLN_20261116_CS")["datum_parse_status"] == "stated_with_issues"
    assert _row(store, "CB_07_CB7_20261124_CS")["datum_parse_status"] == "offset_unparsed"
    assert _row(store, "CL_07_PIL_20100101")["datum_parse_status"] is None            # before `since`

    summary = bc.datum_summary(store)
    assert summary["surveys"] == 6
    assert summary["by_datum_name"] == {"CRD": 3, "MLLW": 2, "not_read": 1}
    assert summary["by_parse_status"] == {"exact": 2, "stated_with_issues": 2, "offset_unparsed": 1, "not_read": 1}
    assert summary["issues"] == {"unit_missing": 1, "direction_mixed": 1}

    # a second call has nothing left to do in that window and makes no request
    n = len(session.calls)
    again = bc.refresh_ehydro_datums(store, session=session, limit=None, since="2026-01-01", pause=0)
    assert again["selected"] == 0 and len(session.calls) == n
    # a catalog refresh (index says nothing about datum) keeps what was read
    bc.upsert_assets(store, [_asset("CL_00_MCR_20261031_CS", "2026-10-31")])
    assert _row(store, "CL_00_MCR_20261031_CS")["datum_parse_status"] == "exact"


def test_exact_offset_view_lists_only_exact_passages_with_the_stated_sign(store):
    session = _catalog(store)
    bc.refresh_ehydro_datums(store, session=session, limit=None, since="2026-01-01", pause=0)
    got = store.db.execute(
        "SELECT asset_id, datum_name, river_mile, offset_stated, offset_unit, direction, "
        "datum_height_above_navd88_ft FROM bathymetry_navd88_offsets_exact ORDER BY asset_id, river_mile").fetchall()
    assert got == [
        ("usace_ehydro:CL_00_MCR_20261031_CS", "MLLW", 2.0, 0.23, "feet", "below", -0.23),
        ("usace_ehydro:CL_09_SKM_20261118_CS", "CRD", 32.9, 1.34, "feet", "above", 1.34),
        ("usace_ehydro:CL_09_SKM_20261118_CS", "CRD", 34.6, 1.37, "feet", "above", 1.37),
        ("usace_ehydro:CL_09_SKM_20261118_CS", "CRD", 36.6, 1.4, "feet", "above", 1.4),
    ]       # MLN (no unit), BKW (above/below) and Coos Bay (unparsed) are absent


def test_server_without_range_support_is_an_error_not_a_download(store):
    session = _catalog(store)
    session.honour_range = False
    out = bc.refresh_ehydro_datums(store, session=session, limit=2, pause=0)
    assert (out["selected"], out["read"], out["errors"]) == (2, 0, 2)
    assert "HTTP 200 for bytes" in out["error_examples"][0]["error"]
    assert bc.datum_summary(store)["by_parse_status"] == {"not_read": 6}     # left unread for a later call
    # a ZIP address that 404s
    bc.upsert_assets(store, [_asset("GONE_20270101", "2027-01-01", "https://ehydro.invalid/missing.ZIP")])
    out = bc.refresh_ehydro_datums(store, session=session, limit=1, pause=0)
    assert out["errors"] == 1 and "HTTP 404 from HEAD" in out["error_examples"][0]["error"]
    assert _row(store, "GONE_20270101")["datum_metadata_json"] is None       # transient: asked again next time


def test_zip_without_metadata_xml_is_recorded_once_and_counted_apart(store):
    session = RangeSession({"https://ehydro.invalid/NOXML_20270102.ZIP": _zip({"NOXML_20270102.XYZ": _BULK})})
    bc.upsert_assets(store, [_asset("NOXML_20270102", "2027-01-02")])
    out = bc.refresh_ehydro_datums(store, session=session, limit=None, pause=0)
    assert (out["read"], out["errors"]) == (0, 1)
    r = _row(store, "NOXML_20270102")
    assert json.loads(r["datum_metadata_json"])["error"] == "no metadata XML matched the rule"
    assert (r["datum_name"], r["datum_parse_status"], r["vertical_datum"]) == (None, None, None)
    assert bc.datum_summary(store)["by_parse_status"] == {"no_usable_xml": 1}
    assert bc.refresh_ehydro_datums(store, session=session, limit=None, pause=0)["selected"] == 0


def test_fetch_asset_also_fills_the_structured_fields(store, tmp_path):
    a = _asset("CL_12_WST_20261124_CS", "2026-11-24")
    bc.upsert_assets(store, [a])
    store.commit()
    body = _zip({"CL_12_WST_20261124_CS.XML": fixture_bytes(WST)})

    class Stream:
        def get(self, url, **kw):
            class R:
                status_code = 200
                def __enter__(self): return self
                def __exit__(self, *x): return False
                def iter_content(self, n): yield body
            return R()
    bc.fetch_asset(store, a.asset_id, tmp_path / "dl", session=Stream())
    r = _row(store, "CL_12_WST_20261124_CS")
    assert (r["datum_name"], r["datum_parse_status"]) == ("CRD", "exact")
    assert [(o["value"], o["river_mile"]) for o in json.loads(r["datum_parsed_json"])["offsets"]] == \
        [(1.49, 44.6), (1.67, 47.3)]


def test_cli_bathymetry_datum_summary_only(tmp_path, capsys):
    s = Store(tmp_path / "processed" / "cei.sqlite")
    _catalog(s)
    s.close()
    assert main(["--data-dir", str(tmp_path), "bathymetry-datum", "--summary-only"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["summary"]["by_parse_status"] == {"not_read": 6} and out["summary"]["exact_offset_rows"] == 0


def test_store_from_schema_1_2_gains_structured_datum_fields(tmp_path):
    """A 1.2 store with one survey already read, one read with an error and one unread."""
    path = tmp_path / "cei.sqlite"
    Store(path).close()
    read = {"member": "CL_12_WST_20261124_CS.XML", "extracted": bc.parse_ehydro_metadata(fixture_bytes(WST))}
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
            raw_sha256 TEXT, retrieved_at_utc TEXT NOT NULL,
            vertical_units TEXT, datum_metadata_json TEXT);
        UPDATE schema_info SET value='1.2' WHERE key='schema_version';""")
    ins = ("INSERT INTO bathymetry_assets (asset_id, provider, kind, download_url, retrieved_at_utc, "
           "vertical_datum, vertical_units, datum_metadata_json) VALUES (?, 'usace_ehydro', 'survey', 'u', 't', ?, ?, ?)")
    db.execute(ins, ("usace_ehydro:READ", "SD (Columbia River Datum: CRD)", "usSurveyFoot", json.dumps(read)))
    db.execute(ins, ("usace_ehydro:ERR", None, None, json.dumps({"error": "no metadata XML matched the rule"})))
    db.execute(ins, ("usace_ehydro:UNREAD", None, None, None))
    db.commit()
    db.close()

    s = Store(path)
    try:
        assert s.schema_version == core.SCHEMA_VERSION == "1.3"
        got = {r[0]: r[1:] for r in s.db.execute(
            "SELECT asset_id, datum_name, datum_parse_status, vertical_datum, vertical_units, "
            "datum_metadata_json FROM bathymetry_assets")}
        assert got["usace_ehydro:READ"][:4] == ("CRD", "exact", "SD (Columbia River Datum: CRD)", "usSurveyFoot")
        assert json.loads(got["usace_ehydro:READ"][4]) == read            # stored record untouched
        assert got["usace_ehydro:ERR"][:2] == (None, None) and got["usace_ehydro:UNREAD"][:2] == (None, None)
        offsets = json.loads(s.db.execute("SELECT datum_parsed_json FROM bathymetry_assets "
                                          "WHERE asset_id='usace_ehydro:READ'").fetchone()[0])["offsets"]
        assert [(o["value"], o["unit"], o["direction"], o["river_mile"]) for o in offsets] == \
            [(1.49, "feet", "above", 44.6), (1.67, "feet", "above", 47.3)]
        bc.ensure_table(s)                                                # idempotent; builds the view
        assert s.db.execute("SELECT COUNT(*) FROM bathymetry_navd88_offsets_exact").fetchone()[0] == 2
    finally:
        s.close()
    Store(path).close()                                                   # reopening changes nothing
    s = Store(path)
    assert s.db.execute("SELECT COUNT(*) FROM bathymetry_assets WHERE datum_parse_status='exact'").fetchone()[0] == 1
    s.close()


def test_new_store_without_bathymetry_table_migrates_cleanly(tmp_path):
    path = tmp_path / "cei.sqlite"
    Store(path).close()
    db = sqlite3.connect(path)
    db.execute("UPDATE schema_info SET value='1.2' WHERE key='schema_version'")
    db.commit()
    db.close()
    s = Store(path)
    assert s.schema_version == "1.3"
    s.close()
