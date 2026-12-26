from datetime import date

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from rasterio.warp import transform, transform_geom

from estuary_intelligence import sentinel
from estuary_intelligence.sentinel import (
    COLLECTION, STAC_SEARCH, _asset_scale_offset, _valid_asset_href,
    search_scenes, select_scene,
)


class Response:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class Session:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return Response(self.payload)


def polygon(left=-125, bottom=45, right=-123, top=47):
    return {"type": "Polygon", "coordinates": [[[left, bottom], [right, bottom],
            [right, top], [left, top], [left, bottom]]]}


def feature(scene_id, acquired, cloud, geometry=None):
    return {"type": "Feature", "id": scene_id, "collection": COLLECTION,
            "geometry": geometry or polygon(), "properties": {
                "datetime": acquired, "eo:cloud_cover": cloud}}


def test_search_uses_public_sentinel_l2a_catalog_and_inclusive_dates():
    session = Session({"features": [feature("s2-test", "2025-08-22T19:22:00Z", 1)]})
    aoi = polygon(-124.2, 46.1, -123.9, 46.4)
    found = search_scenes(aoi, date(2025, 8, 1), date(2025, 8, 31), session=session)
    assert [x["id"] for x in found] == ["s2-test"]
    method, url, args = session.calls[0]
    assert (method, url) == ("POST", STAC_SEARCH)
    assert args["json"]["collections"] == [COLLECTION]
    assert args["json"]["datetime"].endswith("2025-08-31T23:59:59Z")
    assert args["json"]["intersects"] == aoi


def test_select_scene_prefers_latest_item_covering_aoi_center():
    aoi = polygon(-124.2, 46.1, -123.9, 46.4)
    items = [
        feature("latest-low-cloud", "2025-08-22T19:00:00Z", 2),
        feature("older-clear", "2025-08-12T19:00:00Z", 0.01),
        feature("latest-other-tile", "2025-08-22T19:00:00Z", 0,
                polygon(-124.8, 46.1, -124.5, 46.4)),
    ]
    assert select_scene(items, aoi)["id"] == "latest-low-cloud"


def test_scale_offset_is_read_from_each_stac_raster_asset():
    assert _asset_scale_offset({"raster:bands": [{"scale": 0.0001, "offset": -0.1}]}) == (0.0001, -0.1)
    assert _asset_scale_offset({}) == (1.0, 0.0)


def test_sentinel_asset_must_use_expected_public_cog_host():
    assert _valid_asset_href({"href": "https://e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com/a.tif"}).endswith("a.tif")
    with pytest.raises(ValueError, match="Unexpected Sentinel asset host"):
        _valid_asset_href({"href": "https://attacker.invalid/a.tif?token=secret"})


def test_scene_search_rejects_invalid_date_and_cloud_parameters():
    with pytest.raises(ValueError, match="end cannot precede"):
        search_scenes(polygon(), date(2025, 8, 2), date(2025, 8, 1), session=Session({"features": []}))
    with pytest.raises(ValueError, match="0..100"):
        search_scenes(polygon(), date(2025, 8, 1), date(2025, 8, 2), 101, session=Session({"features": []}))


class PagedSession:
    """Two POST pages that share one URL, as Earth Search returns them, then a last page."""

    def __init__(self, merge=False):
        self.calls, self.merge = [], merge

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        page = len(self.calls)
        nxt = {"rel": "next", "method": "POST", "href": STAC_SEARCH, "merge": self.merge,
               "body": {"next": f"token-{page}"} if self.merge else {**kwargs["json"], "next": f"token-{page}"}}
        return Response({"features": [feature(f"s2-{page}", "2025-08-22T19:22:00Z", 1)],
                         "links": [nxt] if page < 3 else []})


@pytest.mark.parametrize("merge", [False, True])
def test_post_pagination_follows_tokens_on_one_url_and_keeps_filters(merge):
    session = PagedSession(merge)
    aoi = polygon(-124.2, 46.1, -123.9, 46.4)
    found = search_scenes(aoi, date(2025, 8, 1), date(2025, 8, 31), limit=10, session=session)
    assert [x["id"] for x in found] == ["s2-1", "s2-2", "s2-3"]
    for _, url, kwargs in session.calls[1:]:
        assert url == STAC_SEARCH and kwargs["json"]["intersects"] == aoi
        assert kwargs["json"]["collections"] == [COLLECTION] and kwargs["json"]["next"].startswith("token-")


def test_repeated_identical_request_is_a_loop():
    class Looping(PagedSession):
        def request(self, method, url, **kwargs):
            self.calls.append(1)
            return Response({"features": [feature("s2-x", "2025-08-22T19:22:00Z", 1)], "links": [
                {"rel": "next", "method": "POST", "href": STAC_SEARCH, "body": {"next": "same"}}]})
    with pytest.raises(ValueError, match="loop"):
        search_scenes(polygon(), date(2025, 8, 1), date(2025, 8, 2), limit=50, session=Looping())


def test_missing_cloud_cover_does_not_break_selection_and_signed_assets_are_refused():
    aoi = polygon(-124.2, 46.1, -123.9, 46.4)
    items = [feature("no-cloud", "2025-08-22T19:00:00Z", 1), feature("clear", "2025-08-22T19:00:00Z", 0.5)]
    items[0]["properties"]["eo:cloud_cover"] = None
    assert select_scene(items, aoi)["id"] == "clear"
    with pytest.raises(ValueError, match="signed"):
        _valid_asset_href({"href": "https://sentinel-cogs.s3.us-west-2.amazonaws.com/B04.tif?X-Amz-Signature=x"})


# --- pixel rule, on a small obviously synthetic scene (20 m blocks of constant digital numbers) ---

def _synthetic_scene(tmp_path, monkeypatch, blocks, *, offshore_blocks=0):
    """Write a one-row Sentinel-like scene and return (item, aoi).

    ``blocks`` holds one dict of digital numbers (green, red, nir, swir16, scl) per 20 m block.
    The first ``offshore_blocks`` of them lie west of the offshore limit, the others east of it.
    """
    limit_x, limit_y = transform("EPSG:4326", "EPSG:32610", [sentinel.OFFSHORE_WEST_OF_LON], [46.26])
    left, top, rows = limit_x[0] - 20 * offshore_blocks, limit_y[0], 8
    assets = {}
    for name in ("green", "red", "nir", "swir16", "scl"):
        size = 10 if name in ("green", "red", "nir") else 20
        line = np.repeat([block[name] for block in blocks], 20 // size)
        data = np.tile(line, (rows * 20 // size, 1)).astype("uint8" if name == "scl" else "uint16")
        path = tmp_path / f"{name}.tif"
        with rasterio.open(path, "w", driver="GTiff", width=data.shape[1], height=data.shape[0], count=1,
                           dtype=data.dtype, crs="EPSG:32610", transform=from_origin(left, top, size, size)) as dst:
            dst.write(data, 1)
        assets[name] = {"href": str(path)}
        if name != "scl":
            assets[name]["raster:bands"] = [{"nodata": 0, "scale": 0.0001, "offset": -0.1}]
    monkeypatch.setattr(sentinel, "_valid_asset_href", lambda asset: asset["href"])
    right, bottom = left + 20 * len(blocks), top - 20 * rows
    ring = [(left, top), (right, top), (right, bottom), (left, bottom), (left, top)]
    aoi = transform_geom("EPSG:32610", "EPSG:4326", {"type": "Polygon", "coordinates": [ring]}, precision=9)
    return {"id": "SYNTHETIC_S2", "properties": {"datetime": "2026-01-19T19:21:42Z"}, "assets": assets}, aoi


def _block(green=1250, red=1080, nir=1020, swir16=1010, scl=6):
    return {"green": green, "red": red, "nir": nir, "swir16": swir16, "scl": scl}


PER_BLOCK = 2 * 16      # 10 m pixels in one 20 m block over the eight rows


def test_dark_water_with_slightly_negative_near_infrared_is_kept(tmp_path, monkeypatch):
    # Two blocks of dark clear water (NIR -0.0012) and one brighter block. Dropping the dark ones
    # leaves only the bright block and moves the median red from 0.0060 to 0.0200.
    dark = _block(green=1210, red=1060, nir=988)
    item, aoi = _synthetic_scene(tmp_path, monkeypatch, [dark, dark, _block(green=1400, red=1200, nir=1050)])
    row, _ndwi, _water, masks = sentinel.process_item_with_masks(item, aoi)
    assert masks["valid"].sum() == masks["inside"].sum() == 3 * PER_BLOCK
    assert row["ndwi_water_pixel_count"] == 3 * PER_BLOCK
    assert row["median_red_reflectance_ndwi_water"] == pytest.approx(0.0060, abs=1e-6)


def test_dark_water_with_slightly_negative_red_or_green_is_kept(tmp_path, monkeypatch):
    item, aoi = _synthetic_scene(tmp_path, monkeypatch, [
        _block(red=995), _block(green=998, red=1005, nir=985), _block()])
    row, _, _, masks = sentinel.process_item_with_masks(item, aoi)
    assert masks["valid"].sum() == 3 * PER_BLOCK
    # The middle block has neither green nor NIR above zero, so NDWI cannot call it water; the
    # median is over the other two: (-0.0005 + 0.0080) / 2.
    assert row["ndwi_water_pixel_count"] == 2 * PER_BLOCK
    assert row["median_red_reflectance_ndwi_water"] == pytest.approx(0.00375, abs=1e-6)


def test_no_data_and_values_clamped_at_the_encoding_floor_are_not_measurements(tmp_path, monkeypatch):
    # Digital number 0 is the no-data code; 1 is where the product clamps anything darker than -0.0999.
    item, aoi = _synthetic_scene(tmp_path, monkeypatch, [_block(nir=0), _block(nir=1), _block(red=1), _block()])
    row, _, water, masks = sentinel.process_item_with_masks(item, aoi)
    assert masks["valid"].sum() == water.sum() == PER_BLOCK
    assert row["median_red_reflectance_ndwi_water"] == pytest.approx(0.0080, abs=1e-6)


def test_index_stays_between_minus_one_and_one_when_a_band_is_negative():
    green = np.array([0.02, 0.02, 0.0002, -0.0004, 0.02, -0.001], "float32")
    nir = np.array([-0.0012, 0.01, -0.0003, 0.02, 0.0, -0.002], "float32")
    ndwi = sentinel.water_index(green, nir)
    assert ndwi[:5] == pytest.approx([1.0, 1 / 3, 1.0, -1.0, 1.0], abs=1e-6)
    assert np.isnan(ndwi[5])            # neither band is above zero: the index has no value, not a guess


def test_red_green_ratio_keeps_a_slightly_negative_red(tmp_path, monkeypatch):
    item, aoi = _synthetic_scene(tmp_path, monkeypatch, [_block(green=1200, red=1100), _block(green=1200, red=990)])
    row, _, _, _ = sentinel.process_item_with_masks(item, aoi)
    assert row["median_red_green_ratio_ndwi_water"] == pytest.approx((0.5 - 0.05) / 2, abs=1e-5)


# --- haze and glint measure ---

def test_haze_measure_is_the_median_shortwave_infrared_over_offshore_water_only(tmp_path, monkeypatch):
    hazy, clean = _block(swir16=1300), _block(swir16=1010)
    item, aoi = _synthetic_scene(tmp_path, monkeypatch, [hazy, hazy, clean, clean, clean, clean], offshore_blocks=3)
    row, _, _, _ = sentinel.process_item_with_masks(item, aoi)
    assert row["offshore_water_pixel_count"] == 3 * PER_BLOCK
    assert row["median_swir16_reflectance_offshore_water"] == pytest.approx(0.03, abs=1e-6)
    assert row["offshore_water_fraction_above_haze_limit"] == pytest.approx(2 / 3)


def test_haze_measure_ignores_sediment_that_brightens_red_and_near_infrared(tmp_path, monkeypatch):
    # Very turbid water: red 0.12 and NIR 0.05, but the 1.6 um band stays dark because water absorbs it.
    item, aoi = _synthetic_scene(tmp_path, monkeypatch, [
        _block(green=2100, red=2200, nir=1500, swir16=1020)] * 2, offshore_blocks=2)
    row, _, _, _ = sentinel.process_item_with_masks(item, aoi)
    assert row["median_swir16_reflectance_offshore_water"] < sentinel.HAZE_SWIR16_LIMIT
    assert row["offshore_water_fraction_above_haze_limit"] == 0


def test_haze_that_defeats_the_water_index_is_still_measured(tmp_path, monkeypatch):
    # Haze lifts NIR above green, so NDWI no longer says water; the scene classification still does.
    item, aoi = _synthetic_scene(tmp_path, monkeypatch, [
        _block(green=1900, red=1850, nir=1950, swir16=1600), _block()], offshore_blocks=1)
    row, _, _, _ = sentinel.process_item_with_masks(item, aoi)
    assert row["ndwi_water_pixel_count"] == PER_BLOCK
    assert row["median_swir16_reflectance_offshore_water"] == pytest.approx(0.06, abs=1e-6)


def test_haze_measure_leaves_out_offshore_water_without_a_measured_value(tmp_path, monkeypatch):
    # No data (0) and the clamped floor (1) are not dark water: counted, they would pull a hazy scene under the limit.
    item, aoi = _synthetic_scene(tmp_path, monkeypatch, [
        _block(swir16=0), _block(swir16=1), _block(swir16=1), _block(swir16=1600), _block()], offshore_blocks=4)
    row, _, _, _ = sentinel.process_item_with_masks(item, aoi)
    assert row["offshore_water_pixel_count"] == PER_BLOCK
    assert row["median_swir16_reflectance_offshore_water"] == pytest.approx(0.06, abs=1e-6)
    assert row["offshore_water_fraction_above_haze_limit"] == 1


def test_haze_measure_has_no_value_without_offshore_water(tmp_path, monkeypatch):
    item, aoi = _synthetic_scene(tmp_path, monkeypatch, [_block(scl=9), _block()], offshore_blocks=1)
    row, _, _, _ = sentinel.process_item_with_masks(item, aoi)
    assert row["offshore_water_pixel_count"] == 0
    assert row["median_swir16_reflectance_offshore_water"] is None
    assert row["offshore_water_fraction_above_haze_limit"] is None
