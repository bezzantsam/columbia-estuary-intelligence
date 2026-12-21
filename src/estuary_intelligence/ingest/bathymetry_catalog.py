"""Bathymetry catalog: which surveys and DEM tiles cover a point, without the rasters.

Two providers, both checked live on 2026-12-20 UTC:

* USACE eHydro hydrographic surveys -- ArcGIS FeatureServer layer ``SurveyJob``.
  One row per survey: dates, channel area, district, the source projection and
  the ZIP of survey files (``sourcedatalocation``). Queried by envelope and paged
  with ``resultOffset``/``resultRecordCount`` until ``exceededTransferLimit``
  is no longer true. Polygons are requested lightly generalised
  (``maxAllowableOffset`` = 0.0001 deg, ~10 m) to keep the payload small, so
  stored bboxes and outlines can differ from the full-resolution survey outline
  by about that much.
* NOAA NCEI CUDEM 1/9 arc-second topobathy tiles, ``columbia_river`` folder.
  Tile list from the NOAA OCM folder index page, exact byte sizes from the
  public S3 bucket listing, and tile bounds plus horizontal/vertical datum from
  NOAA's published mosaic VRT (``..._EPSG-4269.vrt``: GeoTransform + each
  tile's DstRect). Bounds are never guessed from the tile name; a tile missing
  from the VRT keeps null bounds.

Every response body goes through :class:`Fetcher` into the raw archive and the
``raw_files`` log, like the observation pipelines. Rows are upserted by
``asset_id``; assets that disappear upstream are kept (``retrieved_at_utc``
shows when each was last seen). Nothing here downloads survey ZIPs or rasters
except :func:`fetch_asset`, which streams one file on explicit request.

The eHydro index does not state a survey's vertical datum. When :func:`fetch_asset`
downloads an eHydro survey ZIP it opens the ZIP, reads the survey's FGDC metadata
XML (see :data:`EHYDRO_METADATA_RULE`) with :func:`parse_ehydro_metadata`, and
writes ``vertical_datum``, ``vertical_units`` and ``datum_metadata_json`` on that
row. :func:`refresh_ehydro_datums` reads the same XML without the ZIP around it: it asks the
server for the ZIP's directory and that one member by HTTP Range (about 70 KB per survey instead
of 2-100 MB). Either way the abstract's "Vertical Datum:" passage is also stored as structured
fields (``datum_name``, ``datum_parse_status``, ``datum_parsed_json``; see
:mod:`.vertical_datum`). Catalog refreshes keep all six values once they have been read.

Stated datum offsets are stored beside the survey; no depth is ever converted. Depths in these
files are survey soundings, not navigation advice.
"""
from __future__ import annotations

from dataclasses import astuple, dataclass, field, fields
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET
import zipfile

from .core import (BATHYMETRY_COLUMNS_1_2, BATHYMETRY_COLUMNS_1_3, USER_AGENT, Fetcher, RawPayload, Request,
                   SourceUnavailable, Store, add_missing_columns, iso_utc, utc_now)
from .vertical_datum import datum_columns

SOURCE_ID = "bathymetry_catalog"

# Estuary box: 46.0-46.4 N, 124.3-123.2 W (bar and mouth to above Cathlamet).
ESTUARY_BBOX = (-124.30, 46.00, -123.20, 46.40)

EHYDRO_QUERY_URL = ("https://services7.arcgis.com/n1YM8pTrFmm7L4hs/arcgis/rest/services/"
                    "eHydro_Survey_Data/FeatureServer/0/query")
EHYDRO_PAGE_SIZE = 1000          # layer maxRecordCount is 2000
EHYDRO_MAX_PAGES = 50

CUDEM_INDEX_URL = ("https://coast.noaa.gov/htdata/raster2/elevation/"
                   "NCEI_ninth_Topobathy_2014_8483/columbia_river/index.html")
CUDEM_BUCKET_URL = "https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com/"
CUDEM_PREFIX = "dem/NCEI_ninth_Topobathy_2014_8483/columbia_river/"
CUDEM_VRT_URL = CUDEM_BUCKET_URL + "dem/NCEI_ninth_Topobathy_2014_8483/NCEI_ninth_Topobathy_2014_m8483_EPSG-4269.vrt"
CUDEM_TILE_RE = re.compile(r"ncei19_[ns]\d+x\d+_[ew]\d+x\d+_\d{4}v\d+\.tif")

_DDL = """
CREATE TABLE IF NOT EXISTS bathymetry_assets (
    asset_id TEXT PRIMARY KEY, provider TEXT NOT NULL, kind TEXT NOT NULL,
    title TEXT, survey_date TEXT, survey_date_end TEXT, version TEXT,
    district TEXT, channel_area TEXT, survey_type TEXT,
    minlon REAL, minlat REAL, maxlon REAL, maxlat REAL,
    download_url TEXT NOT NULL, bytes INTEGER,
    horizontal_datum TEXT, vertical_datum TEXT,
    outline_json TEXT, source_record_json TEXT,
    raw_sha256 TEXT, retrieved_at_utc TEXT NOT NULL,
    vertical_units TEXT, datum_metadata_json TEXT,
    datum_name TEXT, datum_parse_status TEXT, datum_parsed_json TEXT
);
CREATE INDEX IF NOT EXISTS bathy_bbox ON bathymetry_assets (minlon, maxlon, minlat, maxlat);
"""

# One row per river mile at which a survey's own abstract states the sounding datum's height
# against NAVD 88, and only for passages read exactly (``datum_parse_status`` = 'exact', unit in
# feet). ``datum_height_above_navd88_ft`` is the stated value, negative where the provider wrote
# "below". It is the datum's height at ``river_mile``, as stated; it is not interpolated to the
# survey's position and no sounding is converted.
_OFFSET_VIEW = """CREATE VIEW bathymetry_navd88_offsets_exact AS
SELECT a.asset_id, a.channel_area, a.survey_date, a.datum_name,
       json_extract(o.value, '$.river_mile') AS river_mile,
       json_extract(o.value, '$.value') AS offset_stated,
       json_extract(o.value, '$.unit') AS offset_unit,
       json_extract(o.value, '$.direction') AS direction,
       CASE json_extract(o.value, '$.direction') WHEN 'above' THEN 1.0 ELSE -1.0 END
           * json_extract(o.value, '$.value') AS datum_height_above_navd88_ft,
       json_extract(a.datum_parsed_json, '$.reference_text') AS reference_text
FROM bathymetry_assets a, json_each(a.datum_parsed_json, '$.offsets') o
WHERE a.datum_parse_status = 'exact'
  AND json_extract(o.value, '$.unit') IN ('feet', 'foot', 'ft', 'ft.')
  AND json_extract(o.value, '$.direction') IN ('above', 'below')"""


@dataclass
class BathymetryAsset:
    """One row of ``bathymetry_assets``. Field meanings are in docs/DATA_DICTIONARY.md."""
    asset_id: str
    provider: str
    kind: str                       # 'survey' | 'dem_tile'
    title: str | None
    survey_date: str | None         # ISO date (UTC) the survey started
    survey_date_end: str | None
    version: str | None             # e.g. CUDEM '2024v1'
    district: str | None            # USACE district code, e.g. CENWP
    channel_area: str | None        # eHydro channelareaidfk
    survey_type: str | None         # eHydro code (CS condition, PA pre-dredge, AD after-dredge, ...)
    minlon: float | None
    minlat: float | None
    maxlon: float | None
    maxlat: float | None
    download_url: str
    bytes: int | None
    horizontal_datum: str | None    # as the provider states it (eHydro: source projection of the files)
    vertical_datum: str | None
    outline_json: str | None        # Esri rings (lon/lat), generalised; null for DEM tiles
    source_record_json: str | None  # the provider's original record, unchanged
    raw_sha256: str | None
    retrieved_at_utc: str
    vertical_units: str | None = None       # eHydro: read from the survey ZIP's XML by fetch_asset
    datum_metadata_json: str | None = None  # eHydro: which XML was read, its sha256, what it said
    datum_name: str | None = None           # eHydro: MLLW / CRD / other / unknown, from the abstract
    datum_parse_status: str | None = None   # eHydro: vertical_datum.PARSE_STATUSES; NULL = XML not read
    datum_parsed_json: str | None = None    # eHydro: stated NAVD 88 offsets, as parsed


ASSET_COLUMNS = [f.name for f in fields(BathymetryAsset)]
# Read from the survey's own files on fetch; a catalog refresh must not wipe them.
DATUM_COLUMNS = ("vertical_datum", "vertical_units", "datum_metadata_json",
                 "datum_name", "datum_parse_status", "datum_parsed_json")


def ensure_table(store: Store) -> None:
    store.db.executescript(_DDL)
    add_missing_columns(store.db, "bathymetry_assets", BATHYMETRY_COLUMNS_1_2)  # table made before 1.2
    add_missing_columns(store.db, "bathymetry_assets", BATHYMETRY_COLUMNS_1_3)  # table made before 1.3
    have = store.db.execute("SELECT sql FROM sqlite_master WHERE type='view' "
                            "AND name='bathymetry_navd88_offsets_exact'").fetchone()
    if have is None or have[0] != _OFFSET_VIEW:      # rebuilt only when missing or its definition changed
        store.db.executescript("DROP VIEW IF EXISTS bathymetry_navd88_offsets_exact;\n" + _OFFSET_VIEW + ";")


def upsert_assets(store: Store, assets: list[BathymetryAsset]) -> int:
    """Insert or update by ``asset_id``.

    Every column takes the new value, except that once ``datum_metadata_json`` is set (the
    datum was read from the survey's own XML), the :data:`DATUM_COLUMNS` keep their stored values.
    """
    ensure_table(store)
    keep = "bathymetry_assets.datum_metadata_json IS NOT NULL"
    sets = []
    for col in ASSET_COLUMNS:
        if col == "asset_id":
            continue
        if col in DATUM_COLUMNS:
            sets.append(f"{col}=CASE WHEN {keep} THEN bathymetry_assets.{col} ELSE excluded.{col} END")
        else:
            sets.append(f"{col}=excluded.{col}")
    sql = (f"INSERT INTO bathymetry_assets ({', '.join(ASSET_COLUMNS)}) "
           f"VALUES ({', '.join('?' * len(ASSET_COLUMNS))}) "
           f"ON CONFLICT(asset_id) DO UPDATE SET {', '.join(sets)}")
    store.db.executemany(sql, [astuple(a) for a in assets])
    return len(assets)


@dataclass
class CatalogReport:
    provider: str
    status: str = "running"
    requests: int = 0
    assets: int = 0
    notes: list[str] = field(default_factory=list)
    error: str | None = None


# --------------------------------------------------------------------------- eHydro

def ehydro_request(bbox: tuple[float, float, float, float], offset: int,
                   page_size: int = EHYDRO_PAGE_SIZE) -> Request:
    xmin, ymin, xmax, ymax = bbox
    params = {
        "where": "1=1", "outFields": "*", "returnGeometry": "true",
        "geometry": f"{xmin},{ymin},{xmax},{ymax}", "geometryType": "esriGeometryEnvelope",
        "inSR": "4326", "outSR": "4326", "spatialRel": "esriSpatialRelIntersects",
        "geometryPrecision": "6", "maxAllowableOffset": "0.0001",
        "orderByFields": "OBJECTID", "resultOffset": str(offset),
        "resultRecordCount": str(page_size), "f": "json",
    }
    return Request(EHYDRO_QUERY_URL, params, dataset="usace_ehydro_surveyjob",
                   context={"offset": offset, "bbox": bbox, "page_size": page_size})


def _epoch_ms_date(value: Any) -> str | None:
    if value is None:
        return None
    return datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc).date().isoformat()


def _rings_bbox(rings: list) -> tuple[float, float, float, float] | None:
    xs = [p[0] for ring in rings for p in ring]
    ys = [p[1] for ring in rings for p in ring]
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def parse_ehydro_page(payload: RawPayload) -> tuple[list[BathymetryAsset], Request | None]:
    """Assets on one FeatureServer page, and the request for the next page (or None)."""
    try:
        doc = json.loads(payload.content)
    except ValueError as exc:
        raise SourceUnavailable(f"eHydro returned non-JSON: {payload.content[:200]!r}") from exc
    if "error" in doc:
        raise SourceUnavailable(f"eHydro query error: {doc['error']}")
    sr = (doc.get("spatialReference") or {}).get("wkid")
    if sr not in (4326, None):
        raise SourceUnavailable(f"eHydro returned spatialReference {sr}, expected 4326")
    assets = []
    for feat in doc.get("features", []):
        a = feat.get("attributes") or {}
        rings = (feat.get("geometry") or {}).get("rings") or []
        box = _rings_bbox(rings)
        url = a.get("sourcedatalocation")
        job = a.get("surveyjobidpk")
        if not url or not job:
            continue  # nothing to point an app at; original stays in the raw archive
        assets.append(BathymetryAsset(
            asset_id=f"usace_ehydro:{job}", provider="usace_ehydro", kind="survey",
            title=a.get("sdsfeaturename") or a.get("sdsfeaturedescription"),
            survey_date=_epoch_ms_date(a.get("surveydatestart")),
            survey_date_end=_epoch_ms_date(a.get("surveydateend")),
            version=None, district=a.get("usacedistrictcode"),
            channel_area=a.get("channelareaidfk"), survey_type=a.get("surveytype"),
            minlon=box[0] if box else None, minlat=box[1] if box else None,
            maxlon=box[2] if box else None, maxlat=box[3] if box else None,
            download_url=url, bytes=None,
            horizontal_datum=a.get("sourceprojection"), vertical_datum=None,
            outline_json=json.dumps(rings, separators=(",", ":")) if rings else None,
            source_record_json=json.dumps(a, sort_keys=True),
            raw_sha256=payload.sha256, retrieved_at_utc=payload.retrieved_at_utc))
    n = len(doc.get("features", []))
    nxt = None
    if doc.get("exceededTransferLimit") and n:
        ctx = payload.request.context
        nxt = ehydro_request(tuple(ctx["bbox"]), ctx["offset"] + n, ctx["page_size"])
    return assets, nxt


def refresh_ehydro(store: Store, fetcher: Fetcher, bbox=ESTUARY_BBOX,
                   page_size: int = EHYDRO_PAGE_SIZE) -> CatalogReport:
    report = CatalogReport("usace_ehydro")
    current: Request | None = ehydro_request(bbox, 0, page_size)
    return _run(store, report, lambda: _ehydro_pages(store, fetcher, report, current))


def _ehydro_pages(store: Store, fetcher: Fetcher, report: CatalogReport, current: Request | None):
    run_id = report._run_id  # type: ignore[attr-defined]
    seen: set[str] = set()
    while current is not None:
        if report.requests >= EHYDRO_MAX_PAGES:
            raise SourceUnavailable(f"eHydro pagination exceeded {EHYDRO_MAX_PAGES} pages")
        payload = fetcher.get(current)
        report.requests += 1
        assets, current = parse_ehydro_page(payload)
        dupes = [a.asset_id for a in assets if a.asset_id in seen]
        if dupes:
            report.notes.append(f"duplicate survey ids across pages: {dupes[:5]}")
        seen.update(a.asset_id for a in assets)
        upsert_assets(store, assets)
        store.record_raw(payload, SOURCE_ID, run_id, len(assets), None)
    report.assets = len(seen)


# --------------------------------------------------------------------------- CUDEM

def parse_cudem_index(html: bytes) -> list[str]:
    """Tile file names linked from the NOAA OCM folder index page, in page order."""
    names: list[str] = []
    for href in re.findall(r'href="([^"]+)"', html.decode("utf-8", "replace")):
        name = href.rsplit("/", 1)[-1]
        if CUDEM_TILE_RE.fullmatch(name) and name not in names:
            names.append(name)
    return names


_S3 = "{http://s3.amazonaws.com/doc/2006-03-01/}"


def parse_s3_listing(xml_bytes: bytes) -> tuple[dict[str, dict], str | None]:
    """{file name: {bytes, etag, last_modified, key}} and the continuation token if truncated."""
    root = ET.fromstring(xml_bytes)
    out = {}
    for c in root.iter(f"{_S3}Contents"):
        key = c.findtext(f"{_S3}Key")
        out[key.rsplit("/", 1)[-1]] = {
            "key": key, "bytes": int(c.findtext(f"{_S3}Size")),
            "etag": (c.findtext(f"{_S3}ETag") or "").strip('"'),
            "last_modified": c.findtext(f"{_S3}LastModified")}
    token = None
    if root.findtext(f"{_S3}IsTruncated") == "true":
        token = root.findtext(f"{_S3}NextContinuationToken")
    return out, token


def parse_vrt(xml_bytes: bytes, folder: str = "columbia_river/") -> tuple[dict[str, tuple], str | None, str | None]:
    """Tile bounds (minlon, minlat, maxlon, maxlat) from the mosaic VRT, plus horizontal/vertical datum names.

    Bounds = GeoTransform origin + DstRect offset/size x pixel size: NOAA's own
    placement of each tile, not an inference from its name.
    """
    root = ET.fromstring(xml_bytes)
    gt = [float(v) for v in root.findtext("GeoTransform").split(",")]
    x0, dx, _, y0, _, dy = gt
    srs = root.findtext("SRS") or ""
    h = re.search(r'GEOGCS\["([^"]+)"', srs)
    v = re.search(r'VERT_CS\["([^"]+)"', srs)
    bounds = {}
    for src in root.iter():
        if not src.tag.endswith("Source"):
            continue
        fn = src.findtext("SourceFilename") or ""
        rect = src.find("DstRect")
        if not fn.startswith(folder) or rect is None:
            continue
        xo, yo = float(rect.get("xOff")), float(rect.get("yOff"))
        xs, ys = float(rect.get("xSize")), float(rect.get("ySize"))
        west, north = x0 + xo * dx, y0 + yo * dy
        east, south = west + xs * dx, north + ys * dy
        bounds[fn[len(folder):]] = (round(west, 6), round(min(north, south), 6),
                                    round(east, 6), round(max(north, south), 6))
    return bounds, (h.group(1) if h else None), (v.group(1) if v else None)


def refresh_cudem(store: Store, fetcher: Fetcher) -> CatalogReport:
    report = CatalogReport("ncei_cudem")
    return _run(store, report, lambda: _cudem(store, fetcher, report))


def _cudem(store: Store, fetcher: Fetcher, report: CatalogReport) -> None:
    run_id = report._run_id  # type: ignore[attr-defined]
    idx = fetcher.get(Request(CUDEM_INDEX_URL, None, dataset="ncei_cudem_index"))
    report.requests += 1
    names = parse_cudem_index(idx.content)
    if not names:
        raise SourceUnavailable("CUDEM index page listed no tiles")
    store.record_raw(idx, SOURCE_ID, run_id, len(names), None)

    listing: dict[str, dict] = {}
    token = None
    for _ in range(20):
        params = {"list-type": "2", "prefix": CUDEM_PREFIX}
        if token:
            params["continuation-token"] = token
        page = fetcher.get(Request(CUDEM_BUCKET_URL, params, dataset="ncei_cudem_s3_listing"))
        report.requests += 1
        part, token = parse_s3_listing(page.content)
        listing.update(part)
        store.record_raw(page, SOURCE_ID, run_id, len(part), None)
        if not token:
            break

    vrt = fetcher.get(Request(CUDEM_VRT_URL, None, dataset="ncei_cudem_vrt"))
    report.requests += 1
    bounds, hdatum, vdatum = parse_vrt(vrt.content)
    store.record_raw(vrt, SOURCE_ID, run_id, len(bounds), None)

    missing_s3 = [n for n in names if n not in listing]
    missing_vrt = [n for n in names if n not in bounds]
    if missing_s3:
        report.notes.append(f"{len(missing_s3)} index tiles absent from S3 listing (bytes null): {missing_s3[:3]}")
    if missing_vrt:
        report.notes.append(f"{len(missing_vrt)} index tiles absent from VRT (bounds null): {missing_vrt[:3]}")
    extra = sorted(n for n in listing if CUDEM_TILE_RE.fullmatch(n) and n not in names)
    if extra:
        report.notes.append(f"{len(extra)} S3 tiles not on the index page (not catalogued): {extra[:3]}")

    assets = []
    for name in names:
        box = bounds.get(name)
        s3 = listing.get(name)
        version = re.search(r"_(\d{4}v\d+)\.tif$", name).group(1)
        assets.append(BathymetryAsset(
            asset_id=f"ncei_cudem19:{name[:-4]}", provider="ncei_cudem", kind="dem_tile",
            title=f"NCEI CUDEM 1/9 arc-second topobathy tile {name}",
            survey_date=None, survey_date_end=None, version=version,
            district=None, channel_area=None, survey_type=None,
            minlon=box[0] if box else None, minlat=box[1] if box else None,
            maxlon=box[2] if box else None, maxlat=box[3] if box else None,
            download_url=CUDEM_BUCKET_URL + CUDEM_PREFIX + name,
            bytes=s3["bytes"] if s3 else None,
            horizontal_datum=hdatum if box else None, vertical_datum=vdatum if box else None,
            outline_json=None,
            source_record_json=json.dumps({"file": name, "s3": s3, "vrt_bounds": box}, sort_keys=True),
            raw_sha256=idx.sha256, retrieved_at_utc=idx.retrieved_at_utc))
    upsert_assets(store, assets)
    report.assets = len(assets)


# --------------------------------------------------------------------------- eHydro survey metadata

EHYDRO_METADATA_RULE = (
    "root-level ZIP member named <surveyjobidpk>.XML (case-insensitive); else the only "
    "root-level *.xml; else none. Files in sub-folders (e.g. <job>_tin/metadata.xml, the ArcGIS "
    "geoprocessing history of the TIN) are never used.")
EHYDRO_METADATA_MAX_BYTES = 5 * 1024 * 1024
# eHydro's template writes this literal text in place of an empty value.
_EHYDRO_NULL_TEXT = "{null value / empty field entry}"


def _text(el: ET.Element | None) -> str | None:
    """Element text with outer whitespace removed; None if absent, empty or eHydro's null marker."""
    if el is None or el.text is None:
        return None
    t = el.text.strip()
    if not t or t.lower() == _EHYDRO_NULL_TEXT:
        return None
    return t


def _eainfo_attrs(root: ET.Element) -> dict[str, ET.Element]:
    """FGDC ``eainfo/detailed/attr`` elements by ``attrlabl`` (first occurrence wins)."""
    out: dict[str, ET.Element] = {}
    for attr in root.findall("./eainfo/detailed/attr"):
        label = _text(attr.find("attrlabl"))
        if label and label not in out:
            out[label] = attr
    return out


def _first(root: ET.Element, attrs: dict[str, ET.Element],
           candidates: list[tuple[str, str]]) -> tuple[str | None, str | None]:
    """First non-empty value among (source name, path). ``attr:<label>`` reads that attribute's
    enumerated-domain value (``attrdomv/edom/edomv``); anything else is a path from the root."""
    for name, path in candidates:
        if path.startswith("attr:"):
            attr = attrs.get(path[5:])
            values = [_text(v) for v in attr.findall("./attrdomv/edom/edomv")] if attr is not None else []
            values = [v for v in values if v]
            if len(values) == 1:          # several enumerated values = a code list, not a statement
                return values[0], name
            continue
        value = _text(root.find(path))
        if value:
            return value, name
    return None, None


def _vertical_note(abstract: str | None) -> str | None:
    """The abstract's ``Vertical Datum:`` passage, verbatim: the sentence that starts it and the
    following sentences while each mentions a datum. None if the abstract has no such label."""
    if not abstract:
        return None
    i = abstract.find("Vertical Datum:")
    if i < 0:
        return None
    sentences = re.split(r"(?<=\.)\s+(?=[A-Z])", abstract[i:])
    keep = [sentences[0]]
    for sent in sentences[1:]:
        if "datum" not in sent.lower():
            break
        keep.append(sent)
    return " ".join(s.strip() for s in keep)


def parse_ehydro_metadata(xml_bytes: bytes) -> dict[str, Any]:
    """Datum and coordinate facts stated in one eHydro survey's FGDC metadata XML.

    Every value is the provider's text as written (outer whitespace removed) or None when the
    XML does not state it; nothing is defaulted or inferred. Vertical datum and units are taken
    from the standard FGDC elements if present (``spref/vertdef/depthsys``, then ``altsys``),
    otherwise from the eHydro attribute domains ``elevationDatum`` / ``elevationUOM``; the
    ``*_source`` keys say which. ``attribute_ranges`` lists every attribute with a range domain
    (e.g. ``Z_depth``) with its definition, min, max and unit, so the depth sign convention can be
    read from the provider's own words. Raises ValueError for XML that is not well formed or
    carries a DOCTYPE (none is expected; refused rather than expanded).
    """
    if b"<!DOCTYPE" in xml_bytes[:4096].upper():
        raise ValueError("metadata XML has a DOCTYPE; refused")
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ValueError(f"metadata XML not well formed: {exc}") from exc
    attrs = _eainfo_attrs(root)
    vdatum, vdatum_src = _first(root, attrs, [
        ("fgdc_depthsys", "./spref/vertdef/depthsys/depthdn"),
        ("fgdc_altsys", "./spref/vertdef/altsys/altdatum"),
        ("ehydro_attr_elevationDatum", "attr:elevationDatum")])
    vunits, vunits_src = _first(root, attrs, [
        ("fgdc_depthsys", "./spref/vertdef/depthsys/depthdu"),
        ("fgdc_altsys", "./spref/vertdef/altsys/altunits"),
        ("ehydro_attr_elevationUOM", "attr:elevationUOM")])
    survey_stamp, _ = _first(root, attrs, [("ehydro_attr_SurveyDateStamp", "attr:SurveyDateStamp")])
    ranges = {}
    for label, attr in attrs.items():
        rdom = attr.find("./attrdomv/rdom")
        if rdom is not None:
            ranges[label] = {"definition": _text(attr.find("attrdef")),
                             "min": _text(rdom.find("rdommin")), "max": _text(rdom.find("rdommax")),
                             "unit": _text(rdom.find("attrunit"))}
    horiz = "./spref/horizsys"
    return {
        "metadata_standard": _text(root.find("./metainfo/metstdn")),
        "metadata_standard_version": _text(root.find("./metainfo/metstdv")),
        "title": _text(root.find("./idinfo/citation/citeinfo/title")),
        "vertical_datum": vdatum, "vertical_datum_source": vdatum_src,
        "vertical_units": vunits, "vertical_units_source": vunits_src,
        "vertical_datum_note": _vertical_note(_text(root.find("./idinfo/descript/abstract"))),
        "horizontal_datum": _text(root.find(f"{horiz}/geodetic/horizdn")),
        "ellipsoid": _text(root.find(f"{horiz}/geodetic/ellips")),
        "grid_system": _text(root.find(f"{horiz}/planar/gridsys/gridsysn")),
        "grid_zone": _text(root.find(f"{horiz}/planar/gridsys/spcs/spcszone")),
        "map_projection": _text(root.find(f"{horiz}/planar/mapproj/mapprojn")),
        "planar_units": _text(root.find(f"{horiz}/planar/planci/plandu")),
        "publication_date": _text(root.find("./idinfo/citation/citeinfo/pubdate")),
        "time_period_date": _text(root.find("./idinfo/timeperd/timeinfo/sngdate/caldate")),
        "survey_date_stamp": survey_stamp,
        "metadata_date": _text(root.find("./metainfo/metd")),
        "attribute_ranges": ranges or None,
    }


def select_ehydro_metadata_member(names: list[str], survey_job: str) -> tuple[str | None, str | None]:
    """(member name, rule used) for the survey's metadata XML in a ZIP listing, per
    :data:`EHYDRO_METADATA_RULE`; (None, None) when no member qualifies."""
    root_xml = [n for n in names if "/" not in n and n.lower().endswith(".xml")]
    exact = [n for n in root_xml if n.lower() == f"{survey_job}.xml".lower()]
    if len(exact) == 1:
        return exact[0], "job_named_root_xml"
    if not exact and len(root_xml) == 1:
        return root_xml[0], "sole_root_xml"
    return None, None


def read_ehydro_zip_datum(zip_path: Any, survey_job: str, keep_xml: list | None = None) -> dict[str, Any]:
    """Open an eHydro survey ZIP (a path, or a seekable file object) and read its metadata XML.

    Returns a record for ``datum_metadata_json``: rule, member, its bytes and sha256, and
    ``extracted`` (the :func:`parse_ehydro_metadata` dict) -- or ``error`` instead of
    ``extracted`` when no member qualifies, the member is too large or the XML cannot be parsed.
    If ``keep_xml`` is a list, the member's bytes are appended to it.
    """
    rec: dict[str, Any] = {"rule": EHYDRO_METADATA_RULE, "member": None, "selected_by": None}
    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = zf.namelist()
            member, how = select_ehydro_metadata_member(names, survey_job)
            if member is None:
                rec["error"] = "no metadata XML matched the rule"
                rec["root_xml_members"] = sorted(n for n in names if "/" not in n and n.lower().endswith(".xml"))
                return rec
            rec["member"], rec["selected_by"] = member, how
            size = zf.getinfo(member).file_size
            rec["member_bytes"] = size
            if size > EHYDRO_METADATA_MAX_BYTES:
                rec["error"] = f"metadata member is {size} bytes, over the {EHYDRO_METADATA_MAX_BYTES} limit"
                return rec
            data = zf.read(member)
    except zipfile.BadZipFile as exc:
        rec["error"] = f"not a readable ZIP: {exc}"
        return rec
    rec["member_sha256"] = hashlib.sha256(data).hexdigest()
    if keep_xml is not None:
        keep_xml.append(data)
    try:
        rec["extracted"] = parse_ehydro_metadata(data)
    except ValueError as exc:
        rec["error"] = str(exc)
    return rec


# --------------------------------------------------------------------------- shared

def _run(store: Store, report: CatalogReport, body) -> CatalogReport:
    ensure_table(store)
    today = utc_now().date()
    run_id = store.start_run(f"{SOURCE_ID}:{report.provider}", "catalog", today, today)
    report._run_id = run_id  # type: ignore[attr-defined]
    try:
        body()
        store.commit()
        report.status = "succeeded"
    except Exception as exc:
        store.db.rollback()
        report.status, report.error = "failed", f"{type(exc).__name__}: {exc}"
        store.finish_run(run_id, report.status, report.requests, report.assets, report.error)
        raise
    store.finish_run(run_id, report.status, report.requests, report.assets)
    return report


def _point_in_rings(lon: float, lat: float, rings: list) -> bool:
    """Even-odd rule over all rings (holes included), as Esri polygons are defined."""
    inside = False
    for ring in rings:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
            if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
                inside = not inside
    return inside


def assets_covering(store: Store, lat: float, lon: float, kind: str | None = None,
                    exact: bool = True) -> list[dict]:
    """Assets whose extent contains (lat, lon), newest surveys first.

    ``exact`` also tests survey outlines (point-in-polygon on the generalised
    rings); DEM tiles and assets without an outline are matched by bbox.
    """
    ensure_table(store)
    sql = ("SELECT * FROM bathymetry_assets WHERE minlon<=? AND maxlon>=? AND minlat<=? AND maxlat>=?"
           + (" AND kind=?" if kind else "")
           + " ORDER BY kind, COALESCE(survey_date, version) DESC, asset_id")
    args = [lon, lon, lat, lat] + ([kind] if kind else [])
    cur = store.db.execute(sql, args)
    cols = [d[0] for d in cur.description]
    out = []
    for row in cur:
        rec = dict(zip(cols, row))
        if exact and rec["outline_json"]:
            if not _point_in_rings(lon, lat, json.loads(rec["outline_json"])):
                continue
        out.append(rec)
    return out


def fetch_asset(store: Store, asset_id: str, dest: str | Path, session: Any = None,
                chunk: int = 1 << 20) -> tuple[Path, str, int]:
    """Stream one catalogued file to ``dest``; returns (path, sha256, bytes).

    Nothing is extracted to disk. For an eHydro survey ZIP, once the download is complete (and
    size-checked when the catalog knows the size) the survey's metadata XML is read from inside
    the ZIP and the row's ``vertical_datum``, ``vertical_units`` and ``datum_metadata_json`` are
    updated and committed. ``datum_metadata_json`` also records the ZIP's sha256 and when it was
    read. If the XML is missing or unreadable the two datum columns stay NULL and the reason is
    stored in ``datum_metadata_json.error``; the download itself still succeeds.
    """
    import requests
    ensure_table(store)
    row = store.db.execute("SELECT download_url, bytes, provider FROM bathymetry_assets WHERE asset_id=?",
                           (asset_id,)).fetchone()
    if row is None:
        raise LookupError(f"unknown asset_id {asset_id}; run bathymetry-catalog first")
    url, expected, provider = row
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    name = Path(urlsplit(url).path).name
    target = dest / name
    tmp = target.with_suffix(target.suffix + ".part")
    session = session or requests.Session()
    digest, n = hashlib.sha256(), 0
    with session.get(url, stream=True, timeout=120, headers={"User-Agent": USER_AGENT}) as resp:
        if int(resp.status_code) != 200:
            raise SourceUnavailable(f"HTTP {resp.status_code} from {url}")
        with tmp.open("wb") as fh:
            for block in resp.iter_content(chunk):
                fh.write(block)
                digest.update(block)
                n += len(block)
    if expected is not None and n != expected:
        tmp.unlink(missing_ok=True)
        raise SourceUnavailable(f"{name}: got {n} bytes, catalog says {expected}")
    tmp.replace(target)
    sha = digest.hexdigest()
    meta: dict[str, Any] = {"asset_id": asset_id, "url": url, "bytes": n, "sha256": sha,
                            "retrieved_at_utc": iso_utc(utc_now())}
    if provider == "usace_ehydro" and name.lower().endswith(".zip"):
        datum = record_ehydro_datum(store, asset_id, target, sha)
        ex = datum.get("extracted") or {}
        meta.update({"vertical_datum": ex.get("vertical_datum"), "vertical_units": ex.get("vertical_units"),
                     "metadata_member": datum.get("member"), "metadata_sha256": datum.get("member_sha256"),
                     "metadata_error": datum.get("error")})
    (dest / f"{name}.meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return target, sha, n


def record_ehydro_datum(store: Store, asset_id: str, zip_path: Path, zip_sha256: str) -> dict[str, Any]:
    """Read the datum from a downloaded eHydro ZIP and write it to the asset row (committed)."""
    rec = read_ehydro_zip_datum(zip_path, asset_id.split(":", 1)[1])
    rec["zip_sha256"] = zip_sha256
    rec["read_at_utc"] = iso_utc(utc_now())
    _store_datum(store, asset_id, rec)
    return rec


def _store_datum(store: Store, asset_id: str, rec: dict[str, Any]) -> None:
    """Write one survey's metadata record and the fields read from it (committed)."""
    ex = rec.get("extracted") or {}
    record_json = json.dumps(rec, sort_keys=True)
    store.db.execute(
        "UPDATE bathymetry_assets SET vertical_datum=?, vertical_units=?, datum_metadata_json=?, "
        "datum_name=?, datum_parse_status=?, datum_parsed_json=? WHERE asset_id=?",
        (ex.get("vertical_datum"), ex.get("vertical_units"), record_json, *datum_columns(record_json), asset_id))
    store.commit()


# --------------------------------------------------------------------------- datum without the ZIP

class HttpRangeFile:
    """Read-only, seekable view of a remote file over HTTP Range requests, for ``zipfile``.

    The last ``tail`` bytes (the ZIP directory) are fetched once; any other read is one Range
    request. A server that does not answer 206 with exactly the bytes asked for raises OSError,
    so a full download is never triggered by accident.
    """

    def __init__(self, session: Any, url: str, tail: int = 65536, timeout: int = 90):
        self.session, self.url, self.timeout = session, url, timeout
        self.pos, self.fetched, self.requests = 0, 0, 0
        head = session.head(url, timeout=timeout, headers={"User-Agent": USER_AGENT})
        if int(head.status_code) != 200 or "Content-Length" not in head.headers:
            raise OSError(f"HTTP {head.status_code} from HEAD {url}")
        self.size = int(head.headers["Content-Length"])
        self.tail_start = max(0, self.size - tail)
        self.tail = self._get(self.tail_start, self.size - 1) if self.size else b""

    def _get(self, first: int, last: int) -> bytes:
        resp = self.session.get(self.url, timeout=self.timeout,
                                headers={"User-Agent": USER_AGENT, "Range": f"bytes={first}-{last}"})
        if int(resp.status_code) != 206 or len(resp.content) != last - first + 1:
            raise OSError(f"HTTP {resp.status_code} for bytes {first}-{last} of {self.url}")
        self.fetched += len(resp.content)
        self.requests += 1
        return resp.content

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = 0) -> int:
        self.pos = offset if whence == 0 else (self.pos + offset if whence == 1 else self.size + offset)
        return self.pos

    def read(self, n: int = -1) -> bytes:
        n = self.size - self.pos if n is None or n < 0 else min(n, self.size - self.pos)
        if n <= 0:
            return b""
        if self.pos >= self.tail_start:
            data = self.tail[self.pos - self.tail_start:self.pos - self.tail_start + n]
        else:
            data = self._get(self.pos, self.pos + n - 1)
        self.pos += len(data)
        return data


def read_ehydro_datum_remote(session: Any, url: str, survey_job: str) -> tuple[dict[str, Any], bytes | None]:
    """Read one survey's metadata XML from its ZIP on the server without downloading the ZIP.

    Returns (record for ``datum_metadata_json``, the XML bytes or None). The record has
    ``read_via`` = 'http_range', ``zip_bytes``, ``range_requests`` and ``range_bytes`` in place of
    a ZIP sha256 (the ZIP as a whole is never seen). Network and Range failures are recorded as
    ``error`` with ``transient`` = True (worth another try); a ZIP that was read but has no usable
    metadata XML gets ``error`` without it. Nothing is guessed.
    """
    kept: list[bytes] = []
    try:
        rf = HttpRangeFile(session, url)
    except Exception as exc:                       # requests errors, OSError, bad headers
        return {"rule": EHYDRO_METADATA_RULE, "member": None, "selected_by": None, "read_via": "http_range",
                "url": url, "transient": True, "error": f"{type(exc).__name__}: {exc}"[:300]}, None
    try:
        rec = read_ehydro_zip_datum(rf, survey_job, keep_xml=kept)
    except Exception as exc:                       # a Range read failing part-way through the ZIP
        rec = {"rule": EHYDRO_METADATA_RULE, "member": None, "selected_by": None, "transient": True,
               "error": f"{type(exc).__name__}: {exc}"[:300]}
    rec.update(read_via="http_range", url=url, zip_bytes=rf.size,
               range_requests=rf.requests, range_bytes=rf.fetched)
    return rec, (kept[0] if kept else None)


def refresh_ehydro_datums(store: Store, session: Any = None, limit: int | None = 25, since: str | None = None,
                          asset_ids: list[str] | None = None, redo: bool = False, pause: float = 1.0,
                          xml_dir: str | Path | None = None, sleep=None) -> dict[str, Any]:
    """Read the datum of catalogued eHydro surveys that do not have one yet, newest first.

    ``limit`` bounds the surveys read in this call (None = no bound); ``since`` keeps surveys
    dated on or after that ISO date; ``asset_ids`` names surveys outright; ``redo`` re-reads
    surveys already read. Each survey costs one HEAD and one to four Range requests; ``pause``
    seconds pass between surveys. The XML bytes are saved unchanged under ``xml_dir`` (named
    ``<surveyjobidpk>.xml``) when given. A network or Range failure leaves the survey unread so
    a later call tries again; a ZIP without a usable metadata XML is stored with its ``error``
    (as :func:`fetch_asset` does) and not asked for again. Returns counts for this call.
    """
    import time
    import requests
    ensure_table(store)
    sleep = sleep or time.sleep
    session = session or requests.Session()
    sql = "SELECT asset_id, download_url FROM bathymetry_assets WHERE provider='usace_ehydro'"
    args: list[Any] = []
    if not redo:
        sql += " AND datum_metadata_json IS NULL"
    if since:
        sql += " AND survey_date >= ?"
        args.append(since)
    if asset_ids:
        sql += f" AND asset_id IN ({','.join('?' * len(asset_ids))})"
        args.extend(asset_ids)
    sql += " ORDER BY survey_date DESC, asset_id"
    if limit is not None:
        sql += " LIMIT ?"
        args.append(int(limit))
    todo = store.db.execute(sql, args).fetchall()
    today = utc_now().date()
    run_id = store.start_run(f"{SOURCE_ID}:usace_ehydro_datum", "catalog", today, today)
    out: dict[str, Any] = {"selected": len(todo), "read": 0, "errors": 0, "requests": 0, "range_bytes": 0}
    if xml_dir is not None:
        Path(xml_dir).mkdir(parents=True, exist_ok=True)
    for i, (asset_id, url) in enumerate(todo):
        if i and pause:
            sleep(pause)
        job = asset_id.split(":", 1)[1]
        rec, xml = read_ehydro_datum_remote(session, url, job)
        rec["read_at_utc"] = iso_utc(utc_now())
        out["requests"] += 1 + rec.get("range_requests", 0)
        out["range_bytes"] += rec.get("range_bytes", 0)
        if xml is not None and xml_dir is not None:
            (Path(xml_dir) / f"{re.sub(r'[^A-Za-z0-9._-]+', '_', job)}.xml").write_bytes(xml)
        if "extracted" in rec:
            out["read"] += 1
        else:
            out["errors"] += 1
            out.setdefault("error_examples", [])
            if len(out["error_examples"]) < 5:
                out["error_examples"].append({"asset_id": asset_id, "error": rec.get("error")})
        if not rec.get("transient"):                 # transient: left unread so a later call tries again
            _store_datum(store, asset_id, rec)
    store.finish_run(run_id, "succeeded", out["requests"], out["read"])
    store.commit()
    return out


def datum_summary(store: Store) -> dict[str, Any]:
    """Counts of catalogued eHydro surveys by ``datum_name`` and by ``datum_parse_status``.

    ``not_read`` = the survey's metadata XML has not been asked for, which says nothing about its
    datum; ``no_usable_xml`` = the ZIP was read but held no metadata XML that could be parsed.
    Also counts each ``issues`` value among passages read with issues.
    """
    ensure_table(store)
    q = lambda col: dict(store.db.execute(   # noqa: E731
        f"SELECT COALESCE({col}, CASE WHEN datum_metadata_json IS NULL THEN 'not_read' ELSE 'no_usable_xml' END), "
        "COUNT(*) FROM bathymetry_assets WHERE provider='usace_ehydro' GROUP BY 1 ORDER BY 2 DESC, 1"))
    issues: dict[str, int] = {}
    for (parsed,) in store.db.execute("SELECT datum_parsed_json FROM bathymetry_assets "
                                      "WHERE provider='usace_ehydro' AND datum_parse_status='stated_with_issues'"):
        for issue in json.loads(parsed)["issues"]:
            issues[issue] = issues.get(issue, 0) + 1
    total = store.db.execute("SELECT COUNT(*) FROM bathymetry_assets WHERE provider='usace_ehydro'").fetchone()[0]
    return {"surveys": total, "by_datum_name": q("datum_name"), "by_parse_status": q("datum_parse_status"),
            "issues": issues,
            "exact_offset_rows": store.db.execute("SELECT COUNT(*) FROM bathymetry_navd88_offsets_exact").fetchone()[0]}
