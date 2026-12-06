"""Synthetic regression checks, with no live raster or station inputs."""

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_bounds, from_origin
from rasterio.warp import transform, transform_bounds

from estuary_intelligence import public_optical_qa as qa


def test_landsat_quality_flags_and_clear_unsaturated_zero():
    pixel = np.array([128, 1, 1 << 1, 1 << 2, 1 << 3, 1 << 4, 1 << 5,
                      2 << 8, 128, 128, 128], dtype="uint16")
    radsat = np.array([0] * 8 + [1 << 2, 1 << 11, 1 << 0], dtype="uint16")
    flags, water = qa.quality_flags("landsat", {"qa_pixel": pixel, "qa_radsat": radsat})
    assert np.flatnonzero(water).tolist() == [0, 8, 9, 10]
    assert {name: np.flatnonzero(values).tolist() for name, values in flags.items()} == {
        "quality_fill": [1], "saturation_or_defective": [8], "terrain_occlusion": [9],
        "cloud_shadow": [5], "cloud_high_or_medium": [4, 7], "dilated_cloud": [2],
        "cirrus": [3], "snow_or_ice": [6],
    }


def test_sentinel_quality_flags_cover_all_class_codes():
    flags, water = qa.quality_flags("sentinel", {"scl": np.arange(13, dtype="uint8")})
    assert np.flatnonzero(water).tolist() == [6]
    assert np.flatnonzero(np.logical_or.reduce(list(flags.values()))).tolist() == [0, 1, 2, 3, 7, 8, 9, 10, 11, 12]


def test_range_probe_rejects_full_object_without_reading_body(monkeypatch):
    class FullResponse:
        status = 200
        headers = {}
        url = "https://example.org/synthetic.tif"

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def read(self, *_):
            pytest.fail("Range probe consumed an unbounded response")

    monkeypatch.setattr(qa, "urlopen", lambda *args, **kwargs: FullResponse())
    attempts = []
    assert qa.range_probe(FullResponse.url, attempts) is None
    assert len(attempts) == 1
    assert attempts[0]["error"] == "invalid_response"


def test_sentinel_calibration_rejects_conflicting_stac_and_tiff_packing():
    band = {"scale": 0.0001, "offset": -0.1, "nodata": 0,
            "spatial_resolution": 10, "data_type": "uint16"}
    record = {"stac_raster_bands": [band]}
    tiff = {"dtype": "uint16", "nodata": 0, "tiff_scale": 1.0, "tiff_offset": 0.0}
    assert qa.calibration("sentinel", record, tiff) == (0.0001, -0.1)
    with pytest.raises(ValueError, match="GeoTIFF calibration"):
        qa.calibration("sentinel", record, {**tiff, "tiff_scale": 0.0001})
    with pytest.raises(ValueError, match="STAC packing"):
        qa.calibration("sentinel", {"stac_raster_bands": [{**band, "offset": 0}]}, tiff)


def test_sentinel_quality_grid_is_nested_and_resampled_without_interpolation():
    native = {"transform": list(from_origin(100, 200, 10, 10))[:6], "crs": "EPSG:32610"}
    coarse_transform = list(from_origin(100, 200, 20, 20))[:6]
    scl = {"transform": coarse_transform, "window_transform": coarse_transform, "crs": "EPSG:32610"}
    qa.check_lattice(native, scl, 10, 20)
    values = np.array([[6, 9], [0, 1]], dtype="uint8")
    aligned = qa.on_grid(values, scl, (4, 4), from_origin(100, 200, 10, 10), 0)
    np.testing.assert_array_equal(aligned, np.repeat(np.repeat(values, 2, axis=0), 2, axis=1))
    shifted = {**scl, "transform": list(from_origin(105, 200, 20, 20))[:6]}
    with pytest.raises(ValueError, match="integer-aligned"):
        qa.check_lattice(native, shifted, 10, 20)


def test_tile_overlap_has_one_owner_and_missing_primary_data_falls_back():
    aoi = np.ones((3, 4), dtype=bool)
    occurrence = np.full(aoi.shape, 100, dtype="uint8")
    occurrence[2, 3] = 255
    first, second = aoi.copy(), aoi.copy()
    first[:, 3] = False
    second[:, :2] = False
    missing, cloud = np.zeros_like(aoi), np.zeros_like(aoi)
    missing[0, 2] = True
    cloud[1, 2] = True

    def tile(footprint, missing, cloud, value):
        flags = {"quality_fill": np.zeros_like(aoi), "cloud": cloud, "spectral_fill_or_nodata": missing}
        return footprint, flags, aoi, {role: np.full(aoi.shape, value) for role in qa.BANDS}

    empty = np.zeros_like(aoi)
    tiles = (tile(first, missing, cloud, 1), tile(second, empty, empty, 2))
    counts, losses, _, details, values = qa.combine_tiles(tiles, aoi, occurrence)
    assert counts["eligible_water_pixels"] == 11
    assert counts["water_reference_unknown_pixels"] == 1
    assert counts["tile_overlap_eligible_water_pixels"] == 3
    assert counts["usable_water_pixels"] == 10
    assert counts["interior_eligible_water_pixels"] == 1
    assert sum(losses.values()) == losses["cloud"] == 1
    assert details[1]["usable_water_pixels_in_overlap"] == 1
    assert details[1]["usable_water_pixels_outside_overlap"] == 2
    assert np.count_nonzero(values["red"] == 2) == 3


def test_window_read_records_native_crop_and_fill(tmp_path, monkeypatch):
    source = tmp_path / "synthetic.tif"
    affine = from_origin(-125, 47, 0.01, 0.01)
    data = np.full((200, 200), 2000, dtype="uint16")
    data[59, 69] = 0
    native_open = rasterio.open
    with native_open(source, "w", width=200, height=200, transform=affine, crs="EPSG:4326",
                     driver="GTiff", nodata=0, count=1, dtype="uint16") as dst:
        dst.write(data, 1)
    monkeypatch.setattr(rasterio, "open", lambda _: native_open(source))
    crop, valid, meta = qa.read_window("https://example.com/synthetic.tif", (-124.33, 46.37, -124.29, 46.43))
    assert crop.size < 100
    assert np.count_nonzero(~valid) == 1
    left, top, width, height = meta["window"]
    np.testing.assert_array_equal(crop, data[top:top + height, left:left + width])
    assert meta["nodata"] == 0
    assert len(meta["window_data_sha256"]) == 64
    with pytest.raises(ValueError, match="bounded-read policy"):
        qa.read_window("https://example.com/synthetic.tif", (-125, 45, -123, 47))


def test_landsat_features_only_for_accepted_overpasses():
    origin = (405000, 5125000)
    aoi_corners = [(405300, 5124700), (409500, 5124700), (409500, 5120500),
                   (405300, 5120500), (405300, 5124700)]
    aoi = {"type": "Polygon", "coordinates": [aoi_corners]}
    lon, lat = transform(qa.SITE_CRS, qa.WGS84, *zip(*aoi_corners))
    scene = {"id": "synthetic", "footprint": {"type": "Polygon", "coordinates": [list(zip(lon, lat))]}}
    utm = from_origin(*origin, 30, 30)
    shape = (160, 160)
    utm_bounds = rasterio.transform.array_bounds(*shape, utm)
    bounds = transform_bounds(qa.SITE_CRS, qa.WGS84, *utm_bounds)
    wgs_transform = from_bounds(*bounds, width=shape[1], height=shape[0])
    packing = {"dtype": "uint16", "nodata": 0, "tiff_scale": 1, "tiff_offset": 0,
               "crs": "EPSG:32610", "shape": list(shape), "transform": list(utm)[:6],
               "window_transform": list(utm)[:6]}
    assert np.isfinite(bounds).all()
    valid = np.ones(shape, dtype=bool)
    ref_meta = {"dtype": "uint8", "nodata": 255, "crs": "EPSG:4326",
                "window_transform": list(wgs_transform)[:6]}
    occurrence = (np.full(shape, 100, dtype="uint8"), valid, ref_meta)
    rasters = {role: (np.full(shape, dn, dtype="uint16"), valid, packing) for role, dn in
               {"red": 10000, "green": 12000, "nir": 9000, "qa_pixel": 128, "qa_radsat": 0}.items()}
    # Some TIFFs describe QA_RADSAT zero as nodata even though zero is unsaturated.
    rasters["qa_radsat"] = (rasters["qa_radsat"][0], ~valid, packing)
    manifest = {"assets": {role: {"stac_raster_bands": []} for role in qa.BANDS}}
    group = [(scene, rasters, manifest)]
    result = qa.evaluate(aoi, bounds, group, occurrence, "landsat")
    assert result["decision"] == "accept"
    assert result["usable_water_pixels"] == result["eligible_water_pixels"]
    assert result["features"]["median_red_reflectance"] == pytest.approx(0.075)
    assert result["features"]["median_green_reflectance"] == pytest.approx(0.13)
    rasters["qa_pixel"][0][:] |= 1 << 3
    result = qa.evaluate(aoi, bounds, group, occurrence, "landsat")
    assert result["decision"] == "reject"
    assert result["exclusive_losses"]["cloud_high_or_medium"] == result["eligible_water_pixels"]
    assert result["features"] is None

    missing_reference = (occurrence[0], ~valid, ref_meta)
    result = qa.evaluate(aoi, bounds, group, missing_reference, "landsat")
    assert result["decision"] == "blocked"
    assert result["water_reference_unknown_pixels"] == result["aoi_pixels"]
    assert result["eligible_water_pixels"] == 0
    assert result["usable_fraction"] is None
    assert result["features"] is None
