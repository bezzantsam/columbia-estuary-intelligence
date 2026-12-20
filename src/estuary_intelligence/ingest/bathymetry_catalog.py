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

from .core import USER_AGENT, Fetcher, RawPayload, Request, SourceUnavailable, Store, iso_utc, utc_now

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
    raw_sha256 TEXT, retrieved_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS bathy_bbox ON bathymetry_assets (minlon, maxlon, minlat, maxlat);
"""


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


ASSET_COLUMNS = [f.name for f in fields(BathymetryAsset)]


def ensure_table(store: Store) -> None:
    store.db.executescript(_DDL)


def upsert_assets(store: Store, assets: list[BathymetryAsset]) -> int:
    ensure_table(store)
    sql = (f"INSERT OR REPLACE INTO bathymetry_assets ({', '.join(ASSET_COLUMNS)}) "
           f"VALUES ({', '.join('?' * len(ASSET_COLUMNS))})")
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
    """Stream one catalogued file to ``dest`` (no extraction); returns (path, sha256, bytes)."""
    import requests
    ensure_table(store)
    row = store.db.execute("SELECT download_url, bytes FROM bathymetry_assets WHERE asset_id=?",
                           (asset_id,)).fetchone()
    if row is None:
        raise LookupError(f"unknown asset_id {asset_id}; run bathymetry-catalog first")
    url, expected = row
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
    (dest / f"{name}.meta.json").write_text(json.dumps({
        "asset_id": asset_id, "url": url, "bytes": n, "sha256": sha,
        "retrieved_at_utc": iso_utc(utc_now())}, indent=2) + "\n", encoding="utf-8")
    return target, sha, n
