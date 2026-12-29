"""The browser page of the API (``/app``), the two built pages beside it, and ``/sources``.

The pages need no database, so most tests here run without one: the application gets an address
where nothing listens. ``/sources`` reads the SYNTHETIC seed.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
from pathlib import Path
import re
import socket
import sys
import threading
from urllib.parse import urlencode
import urllib.request

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from _readlayer_fixtures import SCENE_A, SCENE_D, call, ro_conn, seeded_url, sql_conn  # noqa: E402,F401

pytest.importorskip("psycopg")
from estuary_intelligence.pg import api, query  # noqa: E402

HTML_TYPE = "text/html; charset=utf-8"
NO_DATABASE = "postgresql://marker_user@127.0.0.1:1/marker_database"
SVG_NAMESPACE = "http://www.w3.org/2000/svg"
BUILT = {"/app/dashboard": "dashboard", "/app/plume": "plume"}
COMMANDS = {"/app/dashboard": ".venv/bin/python -m estuary_intelligence.ingest dashboard",
            "/app/plume": ".venv/bin/python -m estuary_intelligence.plume_view"}
PICTURES = {"/app/scene-preview": "scene_preview.png", "/app/scene-mask": "quality_mask.png"}


@pytest.fixture
def pages(tmp_path):
    """A pages folder with both built pages (hand-made content) and a file that must stay private."""
    for name, other in (("dashboard", "plume"), ("plume", "dashboard")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "index.html").write_text(
            f'<!DOCTYPE html><p>built {name} page é</p><a href="../{other}/index.html">other</a>', encoding="utf-8")
    (tmp_path / "secret.txt").write_text("PRIVATE-MARKER", encoding="utf-8")
    return tmp_path


@pytest.fixture
def app(pages):
    return api.create_app(NO_DATABASE, pages)


def policy(response) -> dict[str, str]:
    """The Content-Security-Policy as ``{directive: value}``."""
    parts = (p.strip().partition(" ") for p in response.headers["content-security-policy"].split(";"))
    return {name: value for name, _, value in parts}


# ----------------------------------------------------------------- the page

def test_the_page_is_served_without_a_database(app):
    response = call(app, "/app")
    assert response.status == 200
    assert response.headers["content-type"] == HTML_TYPE
    assert int(response.headers["content-length"]) == len(response.body)
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.text.startswith("<!DOCTYPE html>")
    for view in ("overview", "scenes", "observations", "crab"):
        assert f'href="#{view}"' in response.text and f'id="{view}"' in response.text


def test_the_root_is_still_the_openapi_document(app):
    assert call(app, "/").json()["openapi"].startswith("3.")


@pytest.mark.parametrize("path", ["/app", *BUILT])
def test_head_has_the_headers_and_no_body(app, path):
    head, full = call(app, path, method="HEAD"), call(app, path)
    assert head.status == full.status == 200 and head.body == b""
    assert head.headers == full.headers


@pytest.mark.parametrize("path", ["/app", *BUILT])
def test_other_methods_and_parameters_are_refused_in_the_module_style(app, path):
    response = call(app, path, method="POST")
    assert response.status == 405 and response.headers["allow"] == "GET, HEAD"
    assert response.json()["error"]["code"] == "method_not_allowed"
    refused = call(app, path, "file=../secret.txt")
    assert refused.status == 400 and refused.json()["error"]["parameter"] == "file"


def test_the_policy_allows_only_this_pages_own_code_and_same_origin_requests(app):
    response = call(app, "/app")
    rules = policy(response)
    assert rules["default-src"] == "'none'" and rules["connect-src"] == "'self'"
    assert rules["img-src"] == "'self' data:" and '<link rel="icon" href="data:,">' in response.text    # or its own icon is refused
    assert rules["base-uri"] == rules["form-action"] == rules["frame-ancestors"] == "'none'"
    for tag, directive in (("script", "script-src"), ("style", "style-src")):
        blocks = re.findall(rf"<{tag}[^>]*>(.*?)</{tag}>", response.text, re.DOTALL)
        assert len(blocks) == 1
        digest = base64.b64encode(hashlib.sha256(blocks[0].encode("utf-8")).digest()).decode("ascii")
        assert rules[directive] == f"'sha256-{digest}'"


def test_the_page_makes_no_outside_request(app):
    text = call(app, "/app").text
    assert re.findall(r"[a-z][a-z0-9+.\-]*://[^\s'\"<>)]*", text) == [SVG_NAMESPACE]
    assert not re.search(r"""(?:src|href|url|fetch)\s*[=(]\s*["'`]?//""", text)
    assert "@import" not in text


def test_the_page_never_writes_text_from_the_api_as_html(app):
    text = call(app, "/app").text
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function",
                 "setAttribute('style'", " onclick="):
        assert sink not in text, sink
    # An inline style attribute would be refused by the policy above.
    assert not re.search(r"<[a-z][^>]*\sstyle=", text)


# ----------------------------------------------------------------- the two built pages

def header(app) -> str:
    return re.search(r"</h1>(.*?)<noscript>", call(app, "/app").text, re.DOTALL).group(1)


@pytest.mark.parametrize("path, name", BUILT.items())
def test_the_header_links_only_to_pages_that_are_built(app, pages, path, name):
    other = next(p for p in BUILT if p != path)
    assert header(app).count("<a ") == 3 and "not built" not in header(app)
    (pages / name / "index.html").unlink()                       # looked up for each request, not when the server starts
    text = header(app)
    assert f'href="{path}"' not in text and f'href="{other}"' in text and 'href="/openapi.json"' in text
    label = {"dashboard": "Dashboard", "plume": "Satellite images"}[name]
    assert re.search(rf"<summary>{label}: not built yet</summary>", text)
    assert f"<code>{COMMANDS[path]}</code>" in text              # how to build it, one click away
    (pages / name / "index.html").write_text("built", encoding="utf-8")
    assert f'<a href="{path}">{label}</a>' in header(app)


@pytest.mark.parametrize("path, name", BUILT.items())
def test_a_built_page_is_served_and_its_link_leads_to_the_other_route(app, path, name):
    response = call(app, path)
    assert response.status == 200 and response.headers["content-type"] == HTML_TYPE
    assert f"built {name} page é" in response.text
    other = next(p for p in BUILT if p != path)
    assert f'href="{other}"' in response.text and "../" not in response.text
    rules = policy(response)
    asks = {"connect-src": "'self'"} if name == "plume" else {}            # it asks this API for the reviews; the dashboard for nothing
    assert rules == {"default-src": "'none'", "base-uri": "'none'", "form-action": "'none'", "frame-ancestors": "'none'",
                     "script-src": "'unsafe-inline'", "style-src": "'unsafe-inline'", "img-src": "data:", **asks}


@pytest.mark.parametrize("path, command", COMMANDS.items())
def test_a_page_that_is_not_built_yet_says_which_command_builds_it(tmp_path, path, command):
    response = call(api.create_app(NO_DATABASE, tmp_path / "none"), path)
    assert response.status == 404 and response.headers["content-type"] == HTML_TYPE
    # As a whole line: scripts/cei makes .venv, and a Mac has no "python" outside it.
    assert f"<pre>{command}</pre>" in response.text and 'href="/app"' in response.text
    assert str(tmp_path) not in response.text
    assert policy(response)["default-src"] == "'none'"


def test_the_dashboard_page_says_what_to_do_when_there_are_no_readings_to_make_it_from(tmp_path):
    """The command stops without a store, which is what a new copy of the project has."""
    app = api.create_app(NO_DATABASE, tmp_path / "none")
    assert re.search(r"scripts/cei sample</code> and then <code>scripts/cei start", call(app, "/app/dashboard").text)
    assert "scripts/cei sample" not in call(app, "/app/plume").text


@pytest.mark.parametrize("path", [
    "/app/", "/app/secret.txt", "/app/../secret.txt", "/app/dashboard/../../secret.txt", "/app/dashboard/index.html",
    "/app/dashboard/", "/app//dashboard", "/app/%2e%2e/secret.txt", "/app\\..\\secret.txt", "/app/plume\x00",
    "/outputs/dashboard/index.html", "/plume/index.html", "/app/explorer_template.html"])
def test_no_part_of_the_request_path_reaches_the_file_system(app, path, monkeypatch):
    def refuse(self, *args, **kwargs):
        raise AssertionError(f"{self} was opened")

    for reader in ("open", "read_bytes", "read_text"):
        monkeypatch.setattr(Path, reader, refuse)
    assert call(app, "/app/dashboard").status == 500          # the trap works: this route does open its file
    response = call(app, path)
    assert response.status == 404 and response.json()["error"]["code"] == "not_found"
    assert "PRIVATE-MARKER" not in response.text


def test_the_pages_folder_is_an_option_of_the_command(monkeypatch):
    parser = argparse.ArgumentParser()
    api.add_arguments(parser)
    assert parser.parse_args([]).pages_dir == Path("outputs")
    seen = {}
    monkeypatch.setattr(api, "serve", lambda *args: seen.update(args=args))
    assert api.main(["--pages-dir", "elsewhere"]) == 0
    assert seen["args"][-2] == Path("elsewhere")


# ----------------------------------------------------------------- the pictures of a scene

@pytest.fixture
def scenes_dir(tmp_path):
    """A records folder with hand-made bytes in place of the two pictures of one SYNTHETIC scene."""
    folder = tmp_path / "scenes" / SCENE_D
    folder.mkdir(parents=True)
    for name in PICTURES.values():
        (folder / name).write_bytes(b"\x89PNG SYNTHETIC " + name.encode())
        (tmp_path / name).write_bytes(b"PRIVATE-MARKER")        # one folder up, where ".." would lead
    return tmp_path / "scenes"


@pytest.fixture
def pictures(seeded_url, scenes_dir):
    return api.create_app(seeded_url, scenes_dir=scenes_dir)


def picture_query(scene_id, provider="sentinel-2-l2a", **more):
    return urlencode({"provider": provider, "provider_scene_id": scene_id, "include_synthetic": "true", **more})


def test_the_picture_routes_are_routed():
    assert set(api.PICTURE_ROUTES) == set(PICTURES) and set(PICTURES) <= set(api.ROUTES)


@pytest.mark.parametrize("path, name", PICTURES.items())
def test_a_picture_of_a_stored_scene_is_served(pictures, path, name):
    response = call(pictures, path, picture_query(SCENE_D))
    assert response.status == 200 and response.body == b"\x89PNG SYNTHETIC " + name.encode()
    assert response.headers["content-type"] == "image/png"
    assert int(response.headers["content-length"]) == len(response.body)
    assert response.headers["cache-control"] == "no-store" and response.headers["x-content-type-options"] == "nosniff"
    assert policy(response) == {"default-src": "'none'"}
    head = call(pictures, path, picture_query(SCENE_D), method="HEAD")
    assert head.status == 200 and head.body == b"" and head.headers == response.headers


@pytest.mark.parametrize("path", PICTURES)
def test_a_scene_without_pictures_says_so(pictures, path):
    response = call(pictures, path, picture_query(SCENE_A, "planetscope"))
    assert response.status == 404 and response.json()["error"]["code"] == "not_found"
    assert "no picture" in response.json()["error"]["message"].lower()


@pytest.mark.parametrize("path", PICTURES)
def test_a_picture_follows_the_synthetic_rule_and_names_a_bad_parameter(pictures, path):
    hidden = call(pictures, path, urlencode({"provider": "sentinel-2-l2a", "provider_scene_id": SCENE_D}))
    assert hidden.status == 404 and "include_synthetic" in hidden.json()["error"]["message"]
    for query_string, parameter in (("provider=sentinel-2-l2a", "provider_scene_id"),
                                    (f"provider_scene_id={SCENE_D}", "provider"),
                                    (picture_query(SCENE_D, "landsat"), "provider"),
                                    (picture_query(SCENE_D, file="x"), "file")):
        refused = call(pictures, path, query_string)
        assert refused.status == 400 and refused.json()["error"]["parameter"] == parameter


@pytest.mark.parametrize("path", PICTURES)
@pytest.mark.parametrize("scene_id", ["..", ".", "../scenes/" + SCENE_D, SCENE_D + "/.", "/etc", "NO_SUCH_SCENE"])
def test_an_id_that_is_not_stored_reaches_no_file(pictures, path, scene_id, monkeypatch):
    opened = []
    monkeypatch.setattr(Path, "read_bytes", lambda self: opened.append(self))
    response = call(pictures, path, picture_query(scene_id))
    assert response.status == 404 and response.json()["error"]["message"].startswith("No such scene.")
    assert opened == []


@pytest.mark.parametrize("path", PICTURES)
@pytest.mark.parametrize("stored", ["..", ".", "", ".hidden", "a/b", "../scenes", "a\\b", "/etc", "a\x00b", "a\n", "é"])
def test_a_stored_id_that_is_not_one_plain_folder_name_reaches_no_file(pictures, path, stored, monkeypatch):
    opened = []
    monkeypatch.setattr(query, "get_scene", lambda *args, **kwargs: {"provider_scene_id": stored})
    monkeypatch.setattr(Path, "read_bytes", lambda self: opened.append(self))
    response = call(pictures, path, picture_query("ANY"))
    assert response.status == 404 and "no picture" in response.json()["error"]["message"].lower()
    assert opened == []


@pytest.mark.parametrize("path", PICTURES)
def test_the_file_is_named_by_the_stored_id_not_by_the_request(pictures, path, monkeypatch):
    monkeypatch.setattr(query, "get_scene", lambda *args, **kwargs: {"provider_scene_id": SCENE_D})
    assert call(pictures, path, picture_query("../..")).status == 200


@pytest.mark.parametrize("path", PICTURES)
def test_a_picture_without_a_database_is_the_usual_503(tmp_path, path):
    response = call(api.create_app(NO_DATABASE, scenes_dir=tmp_path), path, picture_query(SCENE_D))
    assert response.status == 503 and response.json()["error"]["code"] == "database_unavailable"


def test_the_scenes_folder_is_an_option_of_the_command(monkeypatch):
    parser = argparse.ArgumentParser()
    api.add_arguments(parser)
    assert parser.parse_args([]).scenes_dir == Path("results/first_scenes")
    seen = {}
    monkeypatch.setattr(api, "serve", lambda *args: seen.update(args=args))
    assert api.main(["--scenes-dir", "elsewhere"]) == 0
    assert seen["args"][-1] == Path("elsewhere")


def test_the_mask_caption_names_the_colours_the_mask_is_drawn_in(app):
    """The caption says blue, tan, grey and white; the drawing code must still mean the same by them."""
    drawing = (Path(__file__).parents[2] / "src/estuary_intelligence/first_scene_sentinel.py").read_text(encoding="utf-8")
    assert 'ListedColormap(["#ffffff", "#b3b3b3", "#c9a66b", "#2b6ca3"])' in drawing
    assert ('MASK_LEGEND = ("outside AOI", "excluded by quality mask", "clear, not NDWI water", "clear NDWI water")'
            in drawing)
    text = call(app, "/app").text
    for words in ("Blue: cloud-free water", "Tan: cloud-free, not water", "Grey: left out", "unclassified", "White: outside the study area"):
        assert words in text


def test_the_crab_page_explains_unknown_by_the_day_as_the_api_does(app):
    """Migration 0010: a day's catches are stored or not; the year decides nothing."""
    note = re.search(r'<p class="note">("No crab".*?)</p>', call(app, "/app").text, re.DOTALL).group(1)
    note = " ".join(note.split())
    assert "catches of that day are stored" in note and "catches of that day are not known to be stored" in note
    assert "year" not in note and "not zero" in note
    assert "catches of that day are not known to be stored" in " ".join(query.TOW_NOTE.split())


# ----------------------------------------------------------------- serving a browser

def test_a_connection_that_sends_nothing_does_not_hold_up_the_next_request(app):
    """A browser opens spare connections ahead of need; a one-at-a-time server waits on them for ever."""
    server = api.make_api_server("127.0.0.1", 0, app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with (socket.create_connection(("127.0.0.1", server.server_port), timeout=5),
              urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/app", timeout=5) as response):
            assert response.status == 200
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


# ----------------------------------------------------------------- /sources

def test_sources_are_counted_as_plain_sql_counts_them(ro_conn, sql_conn):
    body = query.list_sources(ro_conn, include_synthetic=True)
    assert body["total"] == len(body["items"]) == sql_conn.execute("SELECT count(*) FROM cei.source").fetchone()[0]
    assert [s["source_id"] for s in body["items"]] == sorted(s["source_id"] for s in body["items"])
    seeded = [s for s in body["items"] if s["observations"]]
    assert seeded and all(s["data_origin"] == "synthetic" for s in seeded)
    for source in body["items"]:
        rows, newest = sql_conn.execute(
            "SELECT count(*), max(timestamp_utc) FILTER (WHERE value IS NOT NULL) FROM cei.observation "
            "WHERE source_id = %s", (source["source_id"],)).fetchone()
        stations = sql_conn.execute("SELECT count(*) FROM cei.station WHERE source_id = %s",
                                    (source["source_id"],)).fetchone()[0]
        assert (source["observations"], source["stations"]) == (rows, stations)
        assert source["newest_reading_utc"] == (newest and query._iso(newest))


def test_sources_leave_synthetic_rows_out_unless_asked(seeded_url):
    app = api.create_app(seeded_url)
    real = call(app, "/sources").json()["items"]
    assert real and all(s["data_origin"] == "real" and s["observations"] == 0 for s in real)
    everything = call(app, "/sources", "include_synthetic=true").json()["items"]
    assert len(everything) > len(real)


def test_a_prediction_or_an_empty_row_is_not_the_newest_reading(pg_store, pg_url):
    """SYNTHETIC rows: one reading, then a row without a value, then a prediction."""
    from datetime import date, datetime, timezone

    run = pg_store.start_run("noaa_coops", "backfill", date(2026, 1, 1), date(2026, 1, 3))
    pg_store.commit()
    with query.connect_readonly(pg_url) as conn:
        assert query.list_sources(conn)["items"][0]["newest_reading_utc"] is None
    import psycopg

    with psycopg.connect(pg_url) as conn:
        conn.execute("INSERT INTO cei.station (source_id, station_id) VALUES ('noaa_coops', 'X')")
        for day, variable, value in ((1, "water_level", 1.0), (2, "water_level", None), (3, "water_level_predicted", 1.0)):
            conn.execute("INSERT INTO cei.observation (source_id, dataset, station_id, timestamp_utc, time_basis, variable, "
                         "aggregation, value, unit, run_id) VALUES ('noaa_coops', 'd', 'X', %s, 'instant_utc', %s, "
                         "'instantaneous', %s, 'm', %s)",
                         (datetime(2026, 1, day, tzinfo=timezone.utc), variable, value, run))
    with query.connect_readonly(pg_url) as conn:
        source = next(s for s in query.list_sources(conn)["items"] if s["source_id"] == "noaa_coops")
    assert (source["observations"], source["stations"]) == (3, 1)
    assert source["newest_reading_utc"] == "2026-01-01T00:00:00Z"
