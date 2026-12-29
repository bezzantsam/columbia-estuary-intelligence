"""The JavaScript of the satellite page, run whole under ``node`` (see plume_page_cases.js).

The scenes are made up; the script and the markup are the template's, as ``plume_view`` writes them.
"""
from __future__ import annotations

import json
from pathlib import Path
import re

import pytest

from .test_explorer_page_script import NODE, listed_cases, parsed, run_node

pytest.importorskip("psycopg")
from estuary_intelligence import plume_view  # noqa: E402

CASES_FILE = Path(__file__).with_name("plume_page_cases.js")


@pytest.fixture(scope="module")
def plume_page() -> str:
    return parsed(plume_view.TEMPLATE.read_text(encoding="utf-8"))


@pytest.mark.skipif(NODE is None, reason="node is not installed, so the page's JavaScript is not tested here")
@pytest.mark.parametrize("case", listed_cases(CASES_FILE))
def test_page_script(plume_page, case):
    done = run_node(CASES_FILE, case, page=plume_page)
    assert done.returncode == 0, done.stderr


def test_the_page_never_writes_text_as_html():
    """The notes are what a person typed, and this page's policy lets inline scripts run."""
    text = plume_view.TEMPLATE.read_text(encoding="utf-8")
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert sink not in text, sink


def test_the_page_asks_only_its_own_server():
    text = plume_view.TEMPLATE.read_text(encoding="utf-8")
    assert re.findall(r"fetch\(`?([^?`)]*)", text) == ["/scenes"]
    assert "://" not in json.loads(parsed(text))["script"]
