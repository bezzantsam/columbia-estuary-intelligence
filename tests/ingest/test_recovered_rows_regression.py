"""Rows of the seasons that were already parsed must not change when skipped groups are recovered.

``BASELINE`` holds the SHA-256 of the parsed output (every observation field, in order, plus the
run note) of each fixture that was supported before the 2013 summer group and the 2002-2004
halibut pages were recovered. The digests were computed with this file's ``digest_*`` functions
running against commit 77611b2 (the parent of the recovery change), so a difference here means
the change altered a row of another year.
"""
from dataclasses import asdict
import hashlib
import json

import pytest

from estuary_intelligence.ingest.core import Request
from estuary_intelligence.ingest.sources.odfw_halibut import OdfwHalibut
from estuary_intelligence.ingest.sources.odfw_lcr_summary import OdfwLcrSummary

from .conftest import fetch_one, fixture_bytes

BASELINE = {
    "lcr_2009": "0cd0a685e2f12e5e17282f04c9cbfc67681fe7bf4038f4bc04f4b519812ea7d5",
    "lcr_2012": "bfec1e8402c650214ec6f68cdfad47e0b6a0c85bb1b37915742f4a6763d9a9b9",
    "lcr_2017": "2c86eb261d69514d26ad5ef526283474e841037a6a4631c75cd4a6cc951911c0",
    "lcr_2022": "72ba081041655c38d82c2389d0685b47ecc79e4373bfd8bfe5be7c7ddabd6240",
    "halibut_2008": "ac2e33c65ec7f164d002170f772144f50354ad1f9a255486e97517a1d811c5a8",
    "halibut_2014": "4e68dd3fc0ad332c32c8288240220c731c022565f0896b490191fef1ebd8a538",
    "halibut_2023": "e87d90b169e0d9612b82312146c204d9156a03612f8cb423bc917408f46c20fa",
    "halibut_2025": "53e426ea1952680741a218b3a4c739e9a58e804d4aef6c78eb71f76b5a88a32d",
}


def _digest(result) -> str:
    body = {"rows": [asdict(o) for o in result.observations], "note": result.note}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()


def digest_lcr(year: int) -> str:
    text = fixture_bytes(f"odfw_lcr_{year}_pypdf_text_20261220.txt").decode("utf-8")
    ctx = {"start": f"{year}-01-01", "end": f"{year}-12-31", "year": year}
    return _digest(OdfwLcrSummary().parse_extracted(text, ctx, "sha"))


def digest_halibut(year: int) -> str:
    req = Request(f"https://dfw.state.or.us/MRP/finfish/halibut/estimates/halcatch{year}.asp", None,
                  dataset="season_page",
                  context={"start": f"{year}-01-01", "end": f"{year}-12-31", "year": year})
    _, res = fetch_one(OdfwHalibut(), req, fixture_bytes(f"odfw_halcatch_{year}_excerpt_20261220.html"),
                       ctype="text/html")
    return _digest(res)


@pytest.mark.parametrize("key", sorted(BASELINE))
def test_already_supported_fixture_parses_to_the_same_rows(key):
    source, year = key.split("_")
    got = digest_lcr(int(year)) if source == "lcr" else digest_halibut(int(year))
    assert got == BASELINE[key]
