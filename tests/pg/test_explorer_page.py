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
import urllib.request

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from _readlayer_fixtures import call, ro_conn, seeded_url, sql_conn  # noqa: E402,F401

pytest.importorskip("psycopg")
from estuary_intelligence.pg import api, query  # noqa: E402

HTML_TYPE = "text/html; charset=utf-8"
NO_DATABASE = "postgresql://marker_user@127.0.0.1:1/marker_database"
SVG_NAMESPACE = "http://www.w3.org/2000/svg"
BUILT = {"/app/dashboard": "dashboard", "/app/plume": "plume"}
COMMANDS = {"/app/dashboard": "python -m estuary_intelligence.ingest dashboard",
            "/app/plume": "python -m estuary_intelligence.plume_view"}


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

@pytest.mark.parametrize("path, name", BUILT.items())
def test_a_built_page_is_served_and_its_link_leads_to_the_other_route(app, path, name):
    response = call(app, path)
    assert response.status == 200 and response.headers["content-type"] == HTML_TYPE
    assert f"built {name} page é" in response.text
    other = next(p for p in BUILT if p != path)
    assert f'href="{other}"' in response.text and "../" not in response.text
    rules = policy(response)
    assert rules["default-src"] == "'none'" and "connect-src" not in rules


@pytest.mark.parametrize("path, command", COMMANDS.items())
def test_a_page_that_is_not_built_yet_says_which_command_builds_it(tmp_path, path, command):
    response = call(api.create_app(NO_DATABASE, tmp_path / "none"), path)
    assert response.status == 404 and response.headers["content-type"] == HTML_TYPE
    assert command in response.text and 'href="/app"' in response.text
    assert str(tmp_path) not in response.text
    assert policy(response)["default-src"] == "'none'"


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
    assert seen["args"][-1] == Path("elsewhere")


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
