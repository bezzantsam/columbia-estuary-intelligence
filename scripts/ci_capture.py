"""Save real provider files on a hosted runner so new parsers can be built and tested
against them. Every file goes to ``captures/<UTC date>/`` with a manifest entry recording
URL, final URL, HTTP status, SHA-256, bytes and retrieval time. Files are saved exactly as
received. Only addresses already recorded in docs/SOURCE_INVENTORY.md, or linked from those
pages, are fetched.

Targets: ``odfw_columbia``, ``odfw_halibut``, ``wdfw_crc``, ``ehydro``. All run unless
``scripts/capture_targets.txt`` exists (one target name per line, ``#`` comments); a capture
branch that only needs one provider commits that file so the others are not re-fetched.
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
# WDFW Washington State Sport Catch Report: report year -> publication page. Each id was found
# with the site's own publication search and its page title read on 2026-12-21
# (docs/SOURCE_INVENTORY.md); none is built from a pattern.
WDFW_CRC_PUBLICATIONS = {
    2013: "https://wdfw.wa.gov/publications/01790",
    2014: "https://wdfw.wa.gov/publications/01835",
    2015: "https://wdfw.wa.gov/publications/01886",
    2016: "https://wdfw.wa.gov/publications/02002",
    2017: "https://wdfw.wa.gov/publications/02108",
    2018: "https://wdfw.wa.gov/publications/02158",
    2019: "https://wdfw.wa.gov/publications/02257",
    2020: "https://wdfw.wa.gov/publications/02326",
    2021: "https://wdfw.wa.gov/publications/02469",
}
WDFW_CRC_PDF_YEARS = (2018, 2019, 2020, 2021)   # the years the wdfw_crc parser reads; pages only for the rest
WDFW_CRC_MAX_FILE = 20_000_000                  # the 2018 report is 15,017,710 bytes, just over MAX_FILE
TARGETS_FILE = Path(__file__).resolve().parent / "capture_targets.txt"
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

    def get(self, url: str, name: str, params: dict | None = None, keep: bool = True,
            max_file: int = MAX_FILE) -> bytes | None:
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
        if keep and r.status_code == 200 and len(body) <= max_file and self.total + len(body) <= MAX_TOTAL:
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


def capture_wdfw_crc(cap, pause: float = 3.0) -> dict[int, str]:
    """Save each listed Sport Catch Report publication page and, for ``WDFW_CRC_PDF_YEARS``,
    the one report PDF that page links under its own files folder.

    A page whose text does not state "<year> Washington State Sport Catch Report", or that does
    not link exactly one such PDF, gets no PDF request; the reason is written to the links file.
    """
    found: dict[int, str] = {}
    notes: dict[str, str] = {}
    first = True
    for year, page_url in sorted(WDFW_CRC_PUBLICATIONS.items(), reverse=True):
        if not first and pause:
            time.sleep(pause)
        first = False
        pub = page_url.rsplit("/", 1)[-1]
        page = cap.get(page_url, f"wdfw_publication_{pub}.html")
        if not page:
            notes[str(year)] = "publication page not fetched"
            continue
        text = " ".join(re.sub(r"<[^>]+>", " ", page.decode("utf-8", errors="replace")).split())
        if f"{year} Washington State Sport Catch Report" not in text:
            notes[str(year)] = "page does not state this report year"
            continue
        pdfs = sorted({u for u, _ in pdf_links(page, page_url, "wdfw.wa.gov") if f"/publications/{pub}/" in u})
        if len(pdfs) != 1:
            notes[str(year)] = f"expected one report PDF link, found {len(pdfs)}"
            continue
        found[year] = pdfs[0]
        if year in WDFW_CRC_PDF_YEARS:
            if pause:
                time.sleep(pause)
            cap.get(pdfs[0], "wdfw_" + safe(Path(urlparse(pdfs[0]).path).name), max_file=WDFW_CRC_MAX_FILE)
    (cap.root / "wdfw_crc_report_links.json").write_text(
        json.dumps({"pdf_by_year": found, "not_used": notes}, indent=2))
    return found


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


TARGETS = {"odfw_columbia": capture_odfw_columbia, "odfw_halibut": capture_odfw_halibut,
           "wdfw_crc": capture_wdfw_crc, "ehydro": capture_ehydro}


def selected_targets(path: Path = TARGETS_FILE) -> list[str]:
    """Every target, or the ones named in ``capture_targets.txt`` when that file exists."""
    if not path.exists():
        return list(TARGETS)
    names = [ln.split("#", 1)[0].strip() for ln in path.read_text(encoding="utf-8").splitlines()]
    names = [n for n in names if n]
    unknown = [n for n in names if n not in TARGETS]
    if unknown or not names:
        raise SystemExit(f"{path.name}: unknown or no capture targets {unknown}; known: {sorted(TARGETS)}")
    return names


def main() -> int:
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    targets = selected_targets()
    cap = Capture(Path("captures") / day)
    for name in targets:
        TARGETS[name](cap)
    cap.write_manifest()
    ok = sum(1 for m in cap.manifest if m.get("status") == 200)
    print(f"::notice title=Capture summary::{ok} of {len(cap.manifest)} requests returned 200; "
          f"{cap.total} bytes saved under {cap.root} (targets: {', '.join(targets)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
