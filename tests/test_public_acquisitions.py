"""Offline STAC metadata and saved-station join tests."""
import json
from urllib.parse import parse_qs, urlsplit

import pytest
from requests import ConnectionError

from estuary_intelligence import public_acquisitions
from estuary_intelligence.station_match import TOLERANCE_SECONDS


def _rectangle(west, south, east, north):
    return [[west, south], [east, south], [east, north], [west, north], [west, south]]


def test_overlap_uses_footprint_intersection_and_subtracts_holes():
    bounds = (0, 0, 2, 2)
    geometry = {"type": "MultiPolygon", "coordinates": [
        [_rectangle(-1, 0, 1, 2), _rectangle(0, 0.5, 0.5, 1.5)],
        [_rectangle(1.5, 0, 3, 2)],
    ]}
    assert public_acquisitions.overlap_fraction(geometry, bounds) == pytest.approx(0.625)
    touching = {"type": "Polygon", "coordinates": [_rectangle(2, 0, 3, 2)]}
    assert public_acquisitions.overlap_fraction(touching, bounds) == 0.0


@pytest.fixture
def inputs(tmp_path):
    aoi = tmp_path / "aoi.geojson"
    aoi.write_text(json.dumps({"features": [
        {"geometry": {"type": "Polygon", "coordinates": [_rectangle(0, 0, 2, 2)]}},
    ]}))
    observations = {source: [] for source in TOLERANCE_SECONDS}
    observations["noaa-water"] = [{"timestamp_utc": "2026-07-02T12:06:00Z", "value": 2.1, "datum": "MLLW"}]
    observations["usgs-turbidity"] = [{"timestamp_utc": "2026-07-02T12:05:00Z", "value": None}]
    station = tmp_path / "station.json"
    station.write_text(json.dumps({"start_utc": "2026-07-01T00:00:00Z",
                                   "end_utc_exclusive": "2026-07-08T00:00:00Z",
                                   "complete_observation_window": True, "observations": observations}))
    manifest = tmp_path / "manifest.json"
    report = tmp_path / "join.json"
    args = ["--catalog", "sentinel2", "--aoi", str(aoi), "--station-report", str(station),
            "--manifest", str(manifest), "--join-report", str(report)]
    return args, manifest, report


def test_saved_stac_metadata_runs_station_matcher_and_keeps_unmatched_feeds(monkeypatch, inputs, tmp_path):
    def get(*args, **kwargs):
        pytest.fail("Metadata replay must stay offline")

    monkeypatch.setattr(public_acquisitions.requests, "get", get)
    raw_stac = tmp_path / "stac.json"
    raw_stac.write_text(json.dumps({"type": "FeatureCollection", "features": [{
        "id": "synthetic-sentinel-2-scene",
        "collection": "sentinel-2-c1-l2a",
        "geometry": {"type": "Polygon", "coordinates": [_rectangle(1, -1, 3, 3)]},
        "properties": {"datetime": "2026-07-02T12:04:15Z", "eo:cloud_cover": 68, "platform": "sentinel-2c"},
        "links": [{"rel": "self", "href": "https://example.org/item.json"}],
        "assets": {"image": {"href": "https://example.org/scene.tif"}},
    }]}))
    args, manifest_path, join_path = inputs
    public_acquisitions.main(args + ["--stac", str(raw_stac)])
    manifest = json.loads(manifest_path.read_text())
    scene, = manifest["scenes"]
    assert scene["acquired"] == "2026-07-02T12:04:15+00:00"
    assert scene["cloud_cover_percent"] == 68 and scene["aoi_overlap_fraction"] == 0.5
    assert scene["source_url"] == "https://example.org/item.json"
    assert "scene.tif" not in manifest_path.read_text()
    join = json.loads(join_path.read_text())
    statuses = join["matches"][0]["stations"]
    assert statuses["noaa-water"]["offset_seconds"] == 105
    assert statuses["noaa-water"]["observation"]["datum"] == "MLLW"
    assert statuses["usgs-turbidity"]["status"] == "null_value"
    assert statuses["usgs-turbidity"]["offset_seconds"] == 45
    assert statuses["usgs-tidal-flow"]["status"] == "no_match"
    assert join["matches"][0]["unmatched_feeds"] == ["noaa-wind", "usgs-discharge", "usgs-tidal-flow"]


@pytest.mark.parametrize("failure, expected", [(True, "catalog_unverified"), (False, "no_qualifying_scenes")])
def test_catalog_transport_failure_differs_from_a_complete_empty_response(monkeypatch, inputs, failure, expected):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"type": "FeatureCollection", "features": []}

    def get(url, **kwargs):
        query = parse_qs(urlsplit(url).query)
        assert query["datetime"] == ["2026-07-01T00:00:00Z/2026-07-08T00:00:00Z"]
        assert query["bbox"] == ["0,0,2,2"]
        if failure:
            raise ConnectionError("DNS failed")
        return Response()

    monkeypatch.setattr(public_acquisitions.requests, "get", get)
    args, manifest_path, join_path = inputs
    if failure:
        with pytest.raises(SystemExit, match="1"):
            public_acquisitions.main(args)
    else:
        public_acquisitions.main(args)
    manifest = json.loads(manifest_path.read_text())
    assert manifest["status"] == expected and manifest["scenes"] == []
    assert manifest["catalog_queries"][0]["returned_items"] == (None if failure else 0)
    assert json.loads(join_path.read_text())["join_status"] == expected


def test_search_reads_next_page_from_the_catalog_endpoint(monkeypatch):
    url = "https://example.org/stac/search?limit=100"
    requests = []

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            pass

        def json(self):
            return self.payload

    def get(href, **kwargs):
        requests.append(href)
        links = [{"rel": "next", "href": "?token=second"}] if href == url else []
        return Response({"type": "FeatureCollection", "features": [], "links": links})

    monkeypatch.setattr(public_acquisitions.requests, "get", get)
    assert len(public_acquisitions._fetch_stac(url)) == 2
    assert requests == [url, "https://example.org/stac/search?token=second"]


@pytest.mark.parametrize("count", [{"numberMatched": 1}, {"context": {"matched": 1}}])
def test_truncated_saved_search_is_unverified(inputs, tmp_path, count):
    args, manifest_path, join_path = inputs
    saved = tmp_path / "incomplete.json"
    saved.write_text(json.dumps({"type": "FeatureCollection", "features": [], **count}))
    with pytest.raises(SystemExit, match="1"):
        public_acquisitions.main(args + ["--stac", str(saved)])
    manifest = json.loads(manifest_path.read_text())
    assert manifest["catalog_queries"][0]["status"] == "incomplete"
    assert manifest["catalog_search_complete"] is False
    assert json.loads(join_path.read_text())["join_status"] == "catalog_unverified"


def test_live_pagination_cannot_count_a_duplicate_as_a_second_match(monkeypatch):
    item = {"collection": "synthetic", "id": "duplicate"}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"type": "FeatureCollection", "numberMatched": 2, "features": [item, item]}

    monkeypatch.setattr(public_acquisitions.requests, "get", lambda *args, **kwargs: Response())
    with pytest.raises(ValueError, match="before all reported matches"):
        public_acquisitions._fetch_stac("https://example.org/search")


def test_unsupported_pagination_method_cannot_be_replayed_as_get(monkeypatch):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"type": "FeatureCollection", "features": [], "links": [
                {"rel": "next", "href": "/search", "method": "POST", "body": {"page": 2}},
            ]}

    monkeypatch.setattr(public_acquisitions.requests, "get", lambda *args, **kwargs: Response())
    with pytest.raises(ValueError, match="request method"):
        public_acquisitions._fetch_stac("https://example.org/search")


def test_date_filter_uses_half_open_utc_window(inputs, tmp_path):
    args, manifest_path, _ = inputs
    features = [
        {"id": scene, "collection": "sentinel-2-c1-l2a",
         "geometry": {"type": "Polygon", "coordinates": [_rectangle(0, 0, 2, 2)]},
         "properties": {"datetime": acquired}}
        for scene, acquired in [("first", "2026-06-30T17:00:00-07:00"),
                                ("last", "2026-07-07T23:59:59.9Z"),
                                ("excluded", "2026-07-07T17:00:00-07:00")]
    ]
    saved = tmp_path / "bounds.json"
    saved.write_text(json.dumps({"type": "FeatureCollection", "features": features}))
    public_acquisitions.main(args + ["--stac", str(saved)])
    assert [scene["id"] for scene in json.loads(manifest_path.read_text())["scenes"]] == ["first", "last"]


def test_concave_and_partial_footprints_use_clipped_area():
    notch = [[0, 0], [3, 0], [3, 3], [2, 3], [2, 1], [1, 1], [1, 3], [0, 3], [0, 0]]
    geometry = {"type": "Polygon", "coordinates": [notch]}
    assert public_acquisitions.overlap_fraction(geometry, (0, 0, 3, 3)) == pytest.approx(7 / 9)
    assert public_acquisitions.overlap_fraction(geometry, (0, 2, 3, 3)) == pytest.approx(2 / 3)
    # Ring direction must not change the sign of the area.
    reverse = {"type": "Polygon", "coordinates": [notch[::-1]]}
    assert public_acquisitions.overlap_fraction(reverse, (0, 0, 3, 3)) == pytest.approx(7 / 9)
    corner = {"type": "Polygon", "coordinates": [[[1, 1], [5, 1], [1, 5], [1, 1]]]}
    assert public_acquisitions.overlap_fraction(corner, (0, 0, 2, 2)) == pytest.approx(0.25)
    with pytest.raises(ValueError, match="polygon footprint"):
        public_acquisitions.overlap_fraction({"type": "Point", "coordinates": [1, 1]}, (0, 0, 2, 2))


@pytest.mark.parametrize("features", [
    [{"geometry": {"type": "Polygon", "coordinates": [[[0, 0], [2, 0], [1, 2], [0, 0]]]}}],
    [{"geometry": {"type": "Polygon", "coordinates": [[[0, 0], [2, 0], [2, 2], [0.5, 2], [0, 0]]]}}],
    [{"geometry": {"type": "Polygon", "coordinates": [_rectangle(0, 0, 2, 2)]}}] * 2,
    [{"geometry": {"type": "Polygon", "coordinates": [_rectangle(0, 0, 0, 2)]}}],
])
def test_only_one_rectangular_pilot_area_is_accepted(features):
    with pytest.raises(ValueError):
        public_acquisitions._pilot_bounds({"features": features})


@pytest.mark.parametrize("href, reason", [
    ("https://other.example.org/stac/search?token=second", "left the public search endpoint"),
    ("/stac/items?token=second", "left the public search endpoint"),
    ("?limit=100", "did not terminate"),
])
def test_pagination_must_stay_on_the_search_endpoint_and_terminate(monkeypatch, href, reason):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"type": "FeatureCollection", "features": [], "links": [{"rel": "next", "href": href}]}

    monkeypatch.setattr(public_acquisitions.requests, "get", lambda *args, **kwargs: Response())
    with pytest.raises(ValueError, match=reason):
        public_acquisitions._fetch_stac("https://example.org/stac/search?limit=100")


def test_item_from_another_collection_is_recorded_as_a_catalog_error(inputs, tmp_path):
    args, manifest_path, join_path = inputs
    saved = tmp_path / "other-collection.json"
    saved.write_text(json.dumps({"type": "FeatureCollection", "features": [{
        "id": "synthetic-other", "collection": "synthetic-other-collection",
        "geometry": {"type": "Polygon", "coordinates": [_rectangle(0, 0, 2, 2)]},
        "properties": {"datetime": "2026-07-02T12:04:15Z"},
    }]}))
    with pytest.raises(SystemExit, match="1"):
        public_acquisitions.main(args + ["--stac", str(saved)])
    manifest = json.loads(manifest_path.read_text())
    receipt, = manifest["catalog_queries"]
    assert (receipt["status"], receipt["error_type"]) == ("error", "ValueError")
    assert manifest["status"] == "catalog_unverified" and manifest["scenes"] == []
    assert json.loads(join_path.read_text())["matches"] == []
