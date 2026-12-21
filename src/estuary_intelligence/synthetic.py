"""Synthetic stand-ins for Planet, NOAA and USGS used by the first-scene dry run.

Everything here is fabricated for rehearsing the software path offline. No
value produced from it is a satellite or station observation.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

import numpy as np
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from .insitu import ASTORIA, NOAA_URL, PORT_WESTWARD, USGS_URL
from .pilot import ASSET_ROOT, MASK_ASSET
from .search import API_URL

SYNTHETIC_API_KEY = "SYNTHETIC-NOT-A-KEY"
DOWNLOAD_ROOT = "https://api.planet.com/data/v1/download"
SIZE = 300


def synthetic_raster(kind: str) -> bytes:
    """A 300x300 EPSG:4326 GeoTIFF: 4-band surface reflectance or 8-band UDM2."""
    rows = np.arange(SIZE)[:, None] * np.ones((1, SIZE), dtype=int)
    cols = np.ones((SIZE, 1), dtype=int) * np.arange(SIZE)[None, :]
    if kind == "sr":
        land = cols >= 220
        data = np.zeros((4, SIZE, SIZE), dtype=np.uint16)
        data[0] = 700                                   # blue
        data[1] = np.where(land, 900, 1200 + rows)      # green
        data[2] = np.where(land, 1100, 600 + 2 * rows)  # red
        data[3] = np.where(land, 3000, 300)             # nir
    else:
        data = np.zeros((8, SIZE, SIZE), dtype=np.uint8)
        cloud = (rows < 60) & (cols < 90)
        data[0] = np.where(cloud, 0, 1)  # clear
        data[5] = np.where(cloud, 1, 0)  # cloud
        data[6] = 95                     # confidence
    with MemoryFile() as memory:
        with memory.open(driver="GTiff", width=SIZE, height=SIZE, count=data.shape[0], dtype=data.dtype,
                         crs="EPSG:4326", transform=from_origin(-124.1, 46.3, 0.0001, 0.0001)) as dst:
            dst.write(data)
        return memory.read()


class SyntheticResponse:
    def __init__(self, payload=None, status=200, content=b""):
        self.payload, self.status_code, self.content = payload, status, content

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("synthetic HTTP error")

    def json(self):
        return self.payload

    def iter_content(self, chunk_size=65536):
        for i in range(0, len(self.content), chunk_size):
            yield self.content[i:i + chunk_size]


class SyntheticSession:
    """Answers the exact requests the live path makes, with fabricated content."""

    def __init__(self, start: date):
        day = start.strftime("%Y%m%d")
        self.acquired = datetime.combine(start, time(19, 20, 5), tzinfo=timezone.utc)
        # The clearest scene lacks download permission, so entitlement filtering is exercised.
        self.scenes = {
            f"SYNTHETIC_{day}_A": {"clear_percent": 97, "cloud_cover": 0.01, "download": False},
            f"SYNTHETIC_{day}_B": {"clear_percent": 91, "cloud_cover": 0.03, "download": True},
            f"SYNTHETIC_{day}_C": {"clear_percent": 55, "cloud_cover": 0.2, "download": True},
        }
        self.activated = set()
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append(("POST", url))
        if url != API_URL:
            return SyntheticResponse(status=404)
        return SyntheticResponse({"_links": {}, "features": [
            {"id": scene_id, "type": "Feature", "geometry": None, "properties": {
                "item_type": "PSScene", "acquired": self.acquired.isoformat().replace("+00:00", "Z"),
                "cloud_cover": meta["cloud_cover"], "clear_percent": meta["clear_percent"],
                "instrument": "SYNTHETIC", "quality_category": "standard"}}
            for scene_id, meta in self.scenes.items()]})

    def get(self, url, params=None, **kwargs):
        self.calls.append(("GET", url.split("?")[0]))
        if url.endswith("/my/subscriptions"):
            return SyntheticResponse([{
                "plan": {"name": "SYNTHETIC plan"}, "state": "active",
                "active_from": "2000-01-01T00:00:00Z", "active_to": "2999-01-01T00:00:00Z",
                "quota_sqkm": 1000.0, "quota_used": 0.0}])
        if url.startswith(ASSET_ROOT):
            scene_id, action = url[len(ASSET_ROOT) + 1:].split("/", 1)
            if scene_id not in self.scenes:
                return SyntheticResponse(status=404)
            if action.startswith("activate/"):
                self.activated.add((scene_id, action.split("/", 1)[1]))
                return SyntheticResponse(status=202)
            return SyntheticResponse({name: self._asset(scene_id, name)
                                      for name in ("ortho_analytic_4b_sr", MASK_ASSET)})
        if url.startswith(DOWNLOAD_ROOT):
            kind = "udm" if url.endswith(MASK_ASSET) else "sr"
            return SyntheticResponse(content=synthetic_raster(kind))
        if url == NOAA_URL:
            return SyntheticResponse({"data": self._noaa(params)})
        if url == USGS_URL:
            return SyntheticResponse({"features": self._usgs(params), "links": []})
        return SyntheticResponse(status=404)

    def _asset(self, scene_id: str, name: str) -> dict:
        active = (scene_id, name) in self.activated
        asset = {"status": "active" if active else "inactive",
                 "_permissions": ["download"] if self.scenes[scene_id]["download"] else [],
                 "_links": {"activate": f"{ASSET_ROOT}/{scene_id}/activate/{name}"}}
        if active:
            asset["location"] = f"{DOWNLOAD_ROOT}?token=SYNTHETIC&asset={name}"
        return asset

    def _noaa(self, params: dict) -> list[dict]:
        if params["station"] != ASTORIA:
            return []
        hour = self.acquired.replace(minute=0, second=0)
        if params["product"] == "wind":
            return [{"t": (hour + timedelta(hours=h)).strftime("%Y-%m-%d %H:%M"),
                     "s": "4.2", "d": "290", "g": "6.0", "f": "0,0"} for h in (-1, 0, 1)]
        return [{"t": (hour + timedelta(minutes=6 * i)).strftime("%Y-%m-%d %H:%M"),
                 "v": f"{1.2 + 0.01 * i:.2f}", "f": "0,0,0,0"} for i in range(10)]

    def _usgs(self, params: dict) -> list[dict]:
        hour = self.acquired.replace(minute=0, second=0)
        return [{"properties": {
            "monitoring_location_id": PORT_WESTWARD, "parameter_code": params["parameter_code"],
            "time": (hour + timedelta(hours=h)).isoformat(), "value": "250000",
            "unit_of_measure": "ft^3/s", "approval_status": "Provisional",
            "time_series_id": "SYNTHETIC"}} for h in (0, 1)]
