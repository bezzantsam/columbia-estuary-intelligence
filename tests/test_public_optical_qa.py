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


def test_sentinel_offset_nodata_and_coarse_scene_classes_reach_the_loss_table():
    """Synthetic 10 m bands and a 20 m SCL: packing offset, DN 0 fill and cloud losses."""
    shape, coarse = (300, 300), (150, 150)
    fine_grid, coarse_grid = from_origin(405000, 5125000, 10, 10), from_origin(405000, 5125000, 20, 20)
    utm_bounds = rasterio.transform.array_bounds(*shape, fine_grid)
    corners = [(405200, 5124800), (407800, 5124800), (407800, 5122200), (405200, 5122200), (405200, 5124800)]
    aoi = {"type": "Polygon", "coordinates": [corners]}
    edge = [(utm_bounds[0], utm_bounds[3]), (utm_bounds[2], utm_bounds[3]), (utm_bounds[2], utm_bounds[1]),
            (utm_bounds[0], utm_bounds[1]), (utm_bounds[0], utm_bounds[3])]
    lon, lat = transform(qa.SITE_CRS, qa.WGS84, *zip(*edge))
    scene = {"id": "synthetic", "footprint": {"type": "Polygon", "coordinates": [list(zip(lon, lat))]}}
    bounds = transform_bounds(qa.SITE_CRS, qa.WGS84, *utm_bounds)
    reference = {"dtype": "uint8", "nodata": 255, "crs": "EPSG:4326",
                 "window_transform": list(from_bounds(*bounds, width=300, height=300))[:6]}
    occurrence = (np.full(shape, 100, dtype="uint8"), np.ones(shape, dtype=bool), reference)

    def meta(grid, size, dtype):
        return {"dtype": dtype, "nodata": 0, "tiff_scale": 1.0, "tiff_offset": 0.0, "crs": "EPSG:32610",
                "shape": list(size), "transform": list(grid)[:6], "window_transform": list(grid)[:6],
                "bounds": list(utm_bounds)}

    dn = {"red": 1500, "green": 1800, "nir": 1200}
    bands = {role: np.full(shape, value, dtype="uint16") for role, value in dn.items()}
    bands["red"][100:110, 100:120] = 0       # 200 fill pixels in one band only
    bands["nir"][150:160, 100:110] = 980     # 100 dark-water pixels with NIR at -0.002: kept
    bands["nir"][160:170, 100:110] = 1       # 100 pixels clamped at the lowest number the product stores
    scl = np.full(coarse, 6, dtype="uint8")
    scl[100:105, 100:110] = 9                # 50 coarse cells, 200 fine pixels
    valid = np.ones(shape, dtype=bool)
    rasters = {role: (values, valid, meta(fine_grid, shape, "uint16")) for role, values in bands.items()}
    rasters["scl"] = (scl, np.ones(coarse, dtype=bool), meta(coarse_grid, coarse, "uint8"))
    packing = {"scale": 0.0001, "offset": -0.1, "nodata": 0, "spatial_resolution": 10, "data_type": "uint16"}
    record = {"assets": {role: {"stac_raster_bands": [packing]} for role in qa.BANDS}}

    result = qa.evaluate(aoi, bounds, [(scene, rasters, record)], occurrence, "sentinel")
    assert result["decision"] == "accept"
    assert result["eligible_water_pixels"] == result["aoi_pixels"] == 260 * 260
    losses = {reason: count for reason, count in result["exclusive_losses"].items() if count}
    assert losses == {"cloud_medium_or_high": 200, "spectral_fill_or_nodata": 200,
                      "reflectance_outside_valid_range": 100}
    # Fill decodes to the bare offset, so it is also flagged out of range independently.
    assert result["independent_flags"]["reflectance_outside_valid_range"] == 300
    assert result["usable_water_pixels"] == 260 * 260 - 500
    assert result["usable_water_km2"] == pytest.approx((260 * 260 - 500) * 1e-4)
    assert result["scene_water_label_agreement_usable_pixels"] == result["usable_water_pixels"]
    features = result["features"]
    assert features["median_red_reflectance"] == pytest.approx(0.05)
    assert features["median_green_reflectance"] == pytest.approx(0.08)
    assert features["median_ndwi"] == pytest.approx(0.6)
    assert features["median_red_green_ratio"] == pytest.approx(0.625)
    assert record["assets"]["red"]["effective_calibration"]["offset"] == -0.1

    # A band on a shifted or coarser grid must stop the overpass instead of being resampled.
    shifted = dict(rasters, green=(bands["green"], valid, meta(from_origin(405010, 5125000, 10, 10), shape, "uint16")))
    with pytest.raises(ValueError, match="green does not match the native reflectance grid"):
        qa.evaluate(aoi, bounds, [(scene, shifted, record)], occurrence, "sentinel")
    moved = dict(rasters, scl=(scl, np.ones(coarse, dtype=bool),
                               dict(meta(coarse_grid, coarse, "uint8"), bounds=[0, 0, 1, 1])))
    with pytest.raises(ValueError, match="Sentinel SCL bounds"):
        qa.evaluate(aoi, bounds, [(scene, moved, record)], occurrence, "sentinel")


def test_lowest_valid_number_follows_each_product_and_matches_the_sentinel_module():
    from estuary_intelligence import sentinel
    # Sentinel-2 stores slightly negative reflectance on purpose; USGS gives 7273-43636 (0 to 1) as
    # the valid range of Landsat Collection 2 surface reflectance.
    assert qa.LOWEST_VALID_DN == {"sentinel": sentinel.FLOOR_DN + 1, "landsat": 7273}
    assert 7273 * 0.0000275 - 0.2 >= 0 > 7272 * 0.0000275 - 0.2


def test_index_from_negative_near_infrared_stays_at_or_below_one():
    green, nir = np.array([0.02, 0.02, -0.001], "float32"), np.array([-0.0015, 0.01, -0.002], "float32")
    assert qa.water_index(green, nir) == pytest.approx([1.0, 1 / 3])      # the third has no index value


def test_lattice_check_rejects_other_crs_and_pixel_sizes():
    native = {"transform": list(from_origin(100, 200, 30, 30))[:6], "crs": "EPSG:32610"}
    qa.check_lattice(native, native, 30, 30)
    with pytest.raises(ValueError, match="native UTM zone 10N"):
        qa.check_lattice(native, {**native, "crs": "EPSG:32609"}, 30, 30)
    with pytest.raises(ValueError, match="native UTM zone 10N"):
        qa.check_lattice({**native, "crs": "EPSG:4326"}, {**native, "crs": "EPSG:4326"}, 30, 30)
    with pytest.raises(ValueError, match="pixel sizes"):
        qa.check_lattice(native, native, 10, 10)


def test_landsat_calibration_requires_uint16_fill_zero_and_known_packing():
    tiff = {"dtype": "uint16", "nodata": 0, "tiff_scale": 1.0, "tiff_offset": 0.0}
    record = {"stac_raster_bands": []}
    assert qa.calibration("landsat", record, tiff) == (0.0000275, -0.2)
    assert "USGS Collection 2" in record["effective_calibration"]["source"]
    assert qa.calibration("landsat", record, {**tiff, "tiff_scale": 2.75e-05, "tiff_offset": -0.2})
    assert "GeoTIFF packing agrees" in record["effective_calibration"]["source"]
    for changed in ({"dtype": "int16"}, {"nodata": 65535}):
        with pytest.raises(ValueError, match="uint16 with product fill DN 0"):
            qa.calibration("landsat", record, {**tiff, **changed})
    with pytest.raises(ValueError, match="GeoTIFF calibration"):
        qa.calibration("landsat", record, {**tiff, "tiff_scale": 0.0001, "tiff_offset": -0.1})


def test_interior_erodes_diagonal_neighbors_and_the_array_edge():
    mask = np.ones((5, 5), dtype=bool)
    mask[0, 0] = False
    inner = qa.interior(mask)
    assert np.argwhere(inner).tolist() == [[1, 2], [1, 3], [2, 1], [2, 2], [2, 3], [3, 1], [3, 2], [3, 3]]


class _Reply:
    status = 200
    url = "https://example.org/synthetic.json?sig=synthetic-signature"

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass


@pytest.mark.parametrize("code, expected_attempts", [(503, qa.PROBE_ATTEMPTS), (404, 1)])
def test_http_failures_are_retried_only_when_transient_and_never_save_queries(monkeypatch, code, expected_attempts):
    def fail(request, **_):
        raise qa.HTTPError(request.full_url, code, "synthetic", {}, None)

    monkeypatch.setattr(qa, "urlopen", fail)
    monkeypatch.setattr(qa.time, "sleep", lambda _: None)
    attempts = []
    assert qa.request_with_retry(_Reply.url, lambda *_: True, attempts) is None
    assert [a["http_status"] for a in attempts] == [code] * expected_attempts
    assert all(a["status"] == "failed" and a["endpoint"] == "https://example.org/synthetic.json" for a in attempts)

    monkeypatch.setattr(qa, "urlopen", lambda *args, **kwargs: _Reply())
    assert qa.request_with_retry(_Reply.url, lambda *_: "body", attempts) == "body"
    assert "synthetic-signature" not in repr(attempts)


SIGNED = "https://synthetic.blob.core.windows.net/c/p/LC08_B4.TIF?sv=2024&sig=abc%2Bdef%3D"


def _window_failure(monkeypatch, message):
    def fail(*_):
        raise OSError(message)

    monkeypatch.setattr(qa, "range_probe", lambda *_: True)
    monkeypatch.setattr(qa, "read_window", fail)
    record = {}
    assert qa.fetch_raster(SIGNED, (0, 0, 1, 1), record) is None
    assert len(record["attempts"]) == qa.PROBE_ATTEMPTS
    return repr(record)


def test_failed_signed_read_keeps_the_verbatim_query_out_of_the_record(monkeypatch):
    saved = _window_failure(monkeypatch, f"HTTP 403 for '/vsicurl/{SIGNED}'; query was sv=2024&sig=abc%2Bdef%3D")
    assert "sig=" not in saved and "abc%2Bdef" not in saved
    assert "https://synthetic.blob.core.windows.net/c/p/LC08_B4.TIF" in saved


def test_failed_signed_read_redacts_a_percent_decoded_signature(monkeypatch):
    saved = _window_failure(monkeypatch, "HTTP 403; server said signature abc+def= did not match")
    assert "abc+def=" not in saved
    assert "did not match" in saved


def test_redaction_leaves_short_non_secret_values_and_unsigned_urls_alone():
    assert qa.redact_signed_text("HTTP 403 in 2024 for sv", SIGNED) == "HTTP 403 in 2024 for sv"
    plain = "https://synthetic.example/c/LC08_B4.TIF"
    assert qa.redact_signed_text(f"HTTP 404 for {plain}", plain) == f"HTTP 404 for {plain}"


def test_landsat_mirror_signs_only_exact_product_assets_on_the_expected_host(monkeypatch):
    product = "LC08_L2SP_048028_20260705_20260716_02_T1"
    blob = f"https://synthetic.blob.core.windows.net/landsat-c2/level-2/{product}"
    item = {"id": product, "collection": "landsat-c2-l2", "assets": {
        "red": {"href": f"{blob}/{product}_SR_B4.TIF"},
        "green": {"href": f"https://example.org/landsat-c2/{product}_SR_B3.TIF"},
        "nir08": {"href": f"{blob}/LC09_other_SR_B5.TIF"},
        "qa_pixel": {"href": f"{blob}/{product}_QA_PIXEL.TIF?already=signed"},
    }}
    calls = []

    def respond(url, reader, attempts, headers=None):
        calls.append(url)
        attempts.append({"endpoint": qa.public_url(url), "status": "ok"})
        return {"token": "?sig=synthetic-signature"} if "/sas/" in url else item

    monkeypatch.setattr(qa, "request_with_retry", respond)
    attempts = []
    urls = qa.landsat_mirror(product + "_SR", ["red", "green", "nir08", "qa_pixel", "qa_radsat"], attempts)
    assert urls == {"red": f"{blob}/{product}_SR_B4.TIF?sig=synthetic-signature"}
    assert calls == [f"{qa.PC}/stac/v1/collections/landsat-c2-l2/items/{product}",
                     f"{qa.PC}/sas/v1/token/synthetic/landsat-c2"]
    assert "synthetic-signature" not in repr(attempts)
    item["id"] = "LC08_L2SP_048028_20260705_20260716_02_T2"
    with pytest.raises(ValueError, match="exact Collection 2 product ID"):
        qa.landsat_mirror(product + "_SR", ["red"], [])


@pytest.mark.parametrize("message", [
    "HTTP 403 after redirect to https://synthetic.blob.core.windows.net/x.TIF?sv=2024&sig=OTHERSECRETVALUE",
    "HTTP 403; query sig=abc%2bdef%3d (lower-case escapes)",
    "HTTP 403; truncated echo ...&sig=abc%2Bde",
    "AccessDenied: X-Amz-Signature=deadbeefcafe in request",
])
def test_signature_parameters_are_redacted_whatever_their_encoding(message):
    saved = qa.redact_signed_text(message, SIGNED)
    for secret in ("OTHERSECRETVALUE", "abc%2bdef%3d", "abc%2Bde", "deadbeefcafe"):
        assert secret not in saved
    assert "[redacted]" in saved
