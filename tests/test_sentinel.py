from datetime import date

import pytest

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
