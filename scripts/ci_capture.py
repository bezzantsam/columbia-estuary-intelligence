"""Save real provider files on a hosted runner so new parsers can be built and tested
against them. Every file goes to ``captures/<UTC date>/`` with a manifest entry recording
URL, final URL, HTTP status, SHA-256, bytes and retrieval time. Files are saved exactly as
received. Only addresses already recorded in docs/SOURCE_INVENTORY.md, or linked from those
pages, are fetched.

``python scripts/ci_capture.py`` runs every job; ``python scripts/ci_capture.py ehydro_datum``
(any of the names in ``JOBS``) runs only the named ones, so a new parser's files can be captured
without fetching everything else again.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from html.parser import HTMLParser
import importlib.util
import io
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import urljoin, urlparse
import zipfile

import requests

UA = "ColumbiaEstuaryIntelligence-capture/0.1 (research data pipeline)"
MAX_FILE = 15_000_000
MAX_TOTAL = 120_000_000

ODFW_COLUMBIA = "https://dfw.state.or.us/fish/OSCRP/CRM/sport_fishery_updates/columbia.asp"
ODFW_HALIBUT = "https://dfw.state.or.us/MRP/finfish/halibut/estimates.asp"
WDFW_CRC = "https://wdfw.wa.gov/publications/02326"
EHYDRO = ("https://services7.arcgis.com/n1YM8pTrFmm7L4hs/arcgis/rest/services/"
          "eHydro_Survey_Data/FeatureServer/0/query")
ESTUARY = (-124.3, 46.0, -123.2, 46.4)


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href, self._text = None, []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href, self._text = dict(attrs).get("href"), []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href:
            self.links.append((self._href, " ".join("".join(self._text).split())))
            self._href = None


class Capture:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.manifest: list[dict] = []
        self.total = 0
        self.session = requests.Session()
        self.session.headers["User-Agent"] = UA

    def get(self, url: str, name: str, params: dict | None = None, keep: bool = True) -> bytes | None:
        rec = {"name": name, "url": url, "params": params,
               "retrieved_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        try:
            r = self.session.get(url, params=params, timeout=90)
            body = r.content
            rec.update(status=r.status_code, final_url=r.url, bytes=len(body),
                       content_type=r.headers.get("Content-Type"),
                       sha256=hashlib.sha256(body).hexdigest())
        except requests.RequestException as exc:
            rec.update(status=None, error=f"{type(exc).__name__}: {exc}"[:400])
            self.manifest.append(rec)
            return None
        if keep and r.status_code == 200 and len(body) <= MAX_FILE and self.total + len(body) <= MAX_TOTAL:
            (self.root / name).write_bytes(body)
            self.total += len(body)
            rec["saved"] = name
        else:
            rec["saved"] = None
        self.manifest.append(rec)
        return body if r.status_code == 200 else None

    def write_manifest(self):
        (self.root / "manifest.json").write_text(json.dumps(self.manifest, indent=2))


def safe(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text)[:120]


def pdf_links(html: bytes, base: str, host: str) -> list[tuple[str, str]]:
    p = Links()
    p.feed(html.decode("utf-8", errors="replace"))
    out = []
    for href, text in p.links:
        url = urljoin(base, href)
        if url.lower().endswith(".pdf") and urlparse(url).hostname == host:
            out.append((url, text))
    return out


def _odfw_halibut_module():
    """Load the stdlib-only index parser by path (the runner installs only ``requests``)."""
    path = Path(__file__).resolve().parents[1] / "src/estuary_intelligence/ingest/sources/odfw_halibut.py"
    spec = importlib.util.spec_from_file_location("odfw_halibut_index", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module     # dataclasses look their module up here while executing
    spec.loader.exec_module(module)
    return module


def capture_halibut_years(cap, index_html: bytes, pause: float = 1.0) -> dict[int, str]:
    """Save every per-season ORBS halibut estimates page linked from the index page.

    The URLs come only from the index's own links (``parse_index``); a layout change makes
    ``parse_index`` raise, which is recorded in the links file instead of fetching anything.
    """
    mod = _odfw_halibut_module()
    try:
        years = mod.parse_index(index_html.decode("utf-8", errors="replace"), ODFW_HALIBUT)
    except ValueError as exc:
        (cap.root / "odfw_halibut_year_links.json").write_text(json.dumps({"error": str(exc)}, indent=2))
        return {}
    (cap.root / "odfw_halibut_year_links.json").write_text(json.dumps(years, indent=2))
    for i, (year, url) in enumerate(sorted(years.items(), reverse=True)):
        if i and pause:
            time.sleep(pause)
        cap.get(url, f"odfw_halcatch_{year}{Path(urlparse(url).path).suffix.lower()}")
    return years


# Surveys whose metadata XML is captured for the vertical-datum parser. Picked on 2026-12-21 after
# reading 202 abstracts in the estuary box: one survey per distinct "Vertical Datum:" wording, the
# Hammond and Tongue Point surveys used in the NOAA cross-check, and two surveys from outside the
# box (Coos Bay, Grays Harbor) whose wording the Columbia River grammar must leave unparsed.
EHYDRO_DATUM_JOBS = (
    "CL_00_MCR_20261031_CS", "CL_05_TNG_20261105_CS", "CL_06_MLN_20261116_CS",
    "CL_07_PIL_20261110_CS", "CL_08_BKW_20261109_CS", "CL_09_SKM_20261118_CS",
    "CM_08_HMB_20140527", "CM_13_ELO_20201229_CS", "CM_14_CC1_20170210_CS",
    "CM_15_SKC_20261110_BD_AA1", "CB_07_CB7_20261124_CS", "GH_04_CHR_20261124_BD_E_5_2_1030",
)


class RangeFile:
    """Read-only, seekable view of a remote file over HTTP Range requests, for ``zipfile``.

    Survey ZIPs run from 2 MB to 100 MB while the metadata XML inside is about 30 KB, so only
    the end of the ZIP (its directory) and the one member are requested.
    """

    def __init__(self, session, url: str, tail: int = 65536):
        self.session, self.url, self.pos, self.fetched, self.requests = session, url, 0, 0, 0
        head = session.head(url, timeout=90)
        head.raise_for_status()
        self.size = int(head.headers["Content-Length"])
        self.tail_start = max(0, self.size - tail)
        self.tail = self._get(self.tail_start, self.size - 1)

    def _get(self, first: int, last: int) -> bytes:
        r = self.session.get(self.url, headers={"Range": f"bytes={first}-{last}"}, timeout=90)
        if r.status_code != 206 or len(r.content) != last - first + 1:
            raise OSError(f"HTTP {r.status_code} for bytes {first}-{last} of {self.url}")
        self.fetched += len(r.content)
        self.requests += 1
        return r.content

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = 0) -> int:
        self.pos = offset if whence == 0 else (self.pos + offset if whence == 1 else self.size + offset)
        return self.pos

    def read(self, n: int = -1) -> bytes:
        n = self.size - self.pos if n < 0 else min(n, self.size - self.pos)
        if n <= 0:
            return b""
        if self.pos >= self.tail_start:
            data = self.tail[self.pos - self.tail_start:self.pos - self.tail_start + n]
        else:
            data = self._get(self.pos, self.pos + n - 1)
        self.pos += len(data)
        return data


def capture_ehydro_datum(cap, jobs=EHYDRO_DATUM_JOBS, pause: float = 2.0) -> None:
    """Save the FGDC metadata XML of the named eHydro surveys, unchanged, without the ZIP around it.

    ZIP addresses come only from the eHydro index (``sourcedatalocation``). The member is the
    root-level ``<surveyjobidpk>.XML`` (any case), the same rule the pipeline uses. Each manifest
    entry records the ZIP address and size, the member name, its bytes and SHA-256, and how many
    bytes were requested.
    """
    quoted = ",".join("'" + j.replace("'", "") + "'" for j in jobs)
    q = {"where": f"surveyjobidpk IN ({quoted})",
         "outFields": "surveyjobidpk,sourcedatalocation,usacedistrictcode,channelareaidfk,surveydatestart",
         "orderByFields": "surveyjobidpk", "returnGeometry": "false", "f": "json"}
    body = cap.get(EHYDRO, "ehydro_datum_index.json", params=q)
    if not body:
        return
    for i, feat in enumerate(json.loads(body).get("features", [])):
        a = feat.get("attributes", {})
        job, url = a.get("surveyjobidpk"), a.get("sourcedatalocation")
        if not job or not url:
            continue
        if i and pause:
            time.sleep(pause)
        rec = {"name": None, "url": url, "params": None, "survey": job,
               "retrieved_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        try:
            rf = RangeFile(cap.session, url)
            with zipfile.ZipFile(rf) as zf:
                root = [n for n in zf.namelist() if "/" not in n and n.lower() == f"{job}.xml".lower()]
                rec.update(zip_bytes=rf.size, zip_members=len(zf.namelist()))
                if len(root) != 1:
                    rec.update(status=206, saved=None, error=f"expected one root {job}.XML, found {root}")
                else:
                    data = zf.read(root[0])          # zipfile checks the member's CRC-32
                    name = f"ehydro_{safe(job)}__{safe(root[0])}"
                    (cap.root / name).write_bytes(data)
                    cap.total += len(data)
                    rec.update(status=206, name=name, saved=name, member=root[0], bytes=len(data),
                               sha256=hashlib.sha256(data).hexdigest())
            rec.update(range_requests=rf.requests, range_bytes=rf.fetched)
        except (OSError, KeyError, zipfile.BadZipFile, requests.RequestException) as exc:
            rec.update(status=None, saved=None, error=f"{type(exc).__name__}: {exc}"[:400])
        cap.manifest.append(rec)


def capture_odfw_columbia(cap) -> None:
    page = cap.get(ODFW_COLUMBIA, "odfw_columbia_index.html")
    if page:
        links = pdf_links(page, ODFW_COLUMBIA, "dfw.state.or.us")
        (cap.root / "odfw_columbia_pdf_links.json").write_text(json.dumps(links, indent=2))
        for url, _ in links:
            name = "odfw_" + safe(Path(urlparse(url).path).name)
            if not name.lower().startswith("odfw_b10_"):   # B10 PDFs already have a pipeline
                cap.get(url, name)


def capture_odfw_halibut(cap) -> None:
    halibut = cap.get(ODFW_HALIBUT, "odfw_halibut_estimates.html")
    if halibut:
        capture_halibut_years(cap, halibut)


def capture_wdfw_crc(cap) -> None:
    pub = cap.get(WDFW_CRC, "wdfw_publication_02326.html")
    if pub:
        for url, _ in pdf_links(pub, WDFW_CRC, "wdfw.wa.gov")[:3]:
            cap.get(url, "wdfw_" + safe(Path(urlparse(url).path).name))


def capture_ehydro(cap) -> None:
    q = {"where": "1=1", "geometry": ",".join(map(str, ESTUARY)), "geometryType": "esriGeometryEnvelope",
         "inSR": "4326", "spatialRel": "esriSpatialRelIntersects", "outFields": "*",
         "orderByFields": "surveydatestart DESC", "resultRecordCount": "3",
         "returnGeometry": "false", "f": "json"}
    body = cap.get(EHYDRO, "ehydro_newest3.json", params=q)
    if body:
        for feat in json.loads(body).get("features", [])[:2]:
            a = feat.get("attributes", {})
            url = a.get("sourcedatalocation")
            if not url:
                continue
            z = cap.get(url, "ehydro_" + safe(str(a.get("surveyjobidpk", "survey"))) + ".zip", keep=False)
            if z:
                with zipfile.ZipFile(io.BytesIO(z)) as zf:
                    for info in zf.infolist():
                        if info.filename.lower().endswith(".xml") and info.file_size < 2_000_000:
                            out = cap.root / ("ehydro_" + safe(str(a.get("surveyjobidpk"))) + "__"
                                              + safe(Path(info.filename).name))
                            out.write_bytes(zf.read(info))
                    (cap.root / ("ehydro_" + safe(str(a.get("surveyjobidpk"))) + "__zip_listing.json")).write_text(
                        json.dumps([[i.filename, i.file_size] for i in zf.infolist()], indent=2))


JOBS = {
    "odfw_columbia": capture_odfw_columbia,
    "odfw_halibut": capture_odfw_halibut,
    "wdfw_crc": capture_wdfw_crc,
    "ehydro": capture_ehydro,
    "ehydro_datum": capture_ehydro_datum,
}


def main(argv: list[str] | None = None) -> int:
    names = list(sys.argv[1:] if argv is None else argv) or list(JOBS)
    unknown = [n for n in names if n not in JOBS]
    if unknown:
        print(f"unknown capture job(s) {unknown}; choose from {sorted(JOBS)}", file=sys.stderr)
        return 2
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    cap = Capture(Path("captures") / day)
    for name in names:
        JOBS[name](cap)
    cap.write_manifest()
    ok = sum(1 for m in cap.manifest if m.get("status") == 200)
    print(f"::notice title=Capture summary::{ok} of {len(cap.manifest)} requests returned 200; "
          f"{cap.total} bytes saved under {cap.root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
