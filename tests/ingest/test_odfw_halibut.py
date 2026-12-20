"""ODFW ORBS sport halibut index page: year links only (no catch numbers on this page).

Fixture: trimmed excerpt of https://dfw.state.or.us/MRP/finfish/halibut/estimates.asp
captured 2026-12-20 (year list and footer kept verbatim; see fixtures/README.md)."""
import importlib.util
import json
from pathlib import Path

import pytest

from estuary_intelligence.ingest.sources import REGISTRY
from estuary_intelligence.ingest.sources.odfw_halibut import INDEX_URL, parse_index

from .conftest import fixture_bytes

INDEX = "odfw_halibut_index_excerpt_20261220.html"
BASE = "https://dfw.state.or.us/MRP/finfish/halibut/estimates/"


def _page() -> str:
    return fixture_bytes(INDEX).decode("utf-8")


def test_index_yields_every_linked_season_resolved_against_the_index():
    years = parse_index(_page())
    assert list(years) == list(range(2002, 2027))
    assert years[2026] == BASE + "halcatch2026.asp"      # linked twice (button + list): same URL
    assert years[2005] == BASE + "halcatch2005.asp"
    assert years[2004] == BASE + "halcatch2004.html"     # 2002-2004 pages end in .html
    assert years[2002] == BASE + "halcatch2002.html"
    assert all(u.startswith(BASE) for u in years.values())


def test_index_page_is_not_a_registered_pipeline():
    # No catch numbers on this page: registering it would store nothing and read as "no catch".
    assert "odfw_halibut" not in REGISTRY
    assert INDEX_URL == "https://dfw.state.or.us/MRP/finfish/halibut/estimates.asp"


def test_changed_layout_raises():
    page = _page()
    with pytest.raises(ValueError, match="heading"):
        parse_index(page.replace("Oregon Sport Landings of Pacific Halibut by Year", "Halibut"))
    with pytest.raises(ValueError, match="no link for years \\[2015\\]"):
        parse_index(page.replace('<li><a href="estimates/halcatch2015.asp">2015</a></li>', ""))
    with pytest.raises(ValueError, match="labelled"):
        parse_index(page.replace('halcatch2019.asp">2019<', 'halcatch2019.asp">2018<'))
    with pytest.raises(ValueError, match="unexpected"):
        parse_index(page.replace('estimates/halcatch2010.asp">2010', 'estimates/2010.pdf">2010'))
    with pytest.raises(ValueError, match="unexpected"):           # off-site year link
        parse_index(page.replace('estimates/halcatch2009.asp">', 'https://example.org/halcatch2009.asp">'))
    with pytest.raises(ValueError, match="two pages for 2026"):
        parse_index(page.replace('<a href="estimates/halcatch2026.asp"><img',
                                 '<a href="estimates/halcatch2026.html"><img'))
    with pytest.raises(ValueError, match="no per-year"):
        parse_index("<html><body><p>Oregon Sport Landings of Pacific Halibut by Year</p></body></html>")


def _load_capture_script():
    path = Path(__file__).resolve().parents[2] / "scripts" / "ci_capture.py"
    spec = importlib.util.spec_from_file_location("ci_capture_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakeCapture:
    def __init__(self, root):
        self.root, self.calls = root, []

    def get(self, url, name, params=None, keep=True):
        self.calls.append((url, name))
        return b"<html></html>"


def test_capture_step_fetches_exactly_the_linked_pages(tmp_path):
    cap_mod = _load_capture_script()
    cap = _FakeCapture(tmp_path)
    years = cap_mod.capture_halibut_years(cap, fixture_bytes(INDEX), pause=0)
    assert len(cap.calls) == 25 == len(years)
    assert cap.calls[0] == (BASE + "halcatch2026.asp", "odfw_halcatch_2026.asp")
    assert cap.calls[-1] == (BASE + "halcatch2002.html", "odfw_halcatch_2002.html")
    saved = json.loads((tmp_path / "odfw_halibut_year_links.json").read_text())
    assert saved["2011"] == BASE + "halcatch2011.asp"


def test_capture_step_fetches_nothing_when_layout_changed(tmp_path):
    cap_mod = _load_capture_script()
    cap = _FakeCapture(tmp_path)
    assert cap_mod.capture_halibut_years(cap, b"<html>moved</html>", pause=0) == {}
    assert cap.calls == []
    assert "heading" in json.loads((tmp_path / "odfw_halibut_year_links.json").read_text())["error"]
