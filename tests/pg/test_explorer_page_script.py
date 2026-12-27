"""The JavaScript of the explorer page, run whole under ``node`` (see explorer_page_cases.js).

No package is needed: node alone, which GitHub's ubuntu-latest runner has. The page comes from the
application, so what runs here is what a browser gets, with the provider flags the server wrote into it.
"""
from __future__ import annotations

from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from _readlayer_fixtures import call  # noqa: E402

pytest.importorskip("psycopg")
from estuary_intelligence.ingest import dashboard  # noqa: E402
from estuary_intelligence.pg import api  # noqa: E402

NODE = shutil.which("node")


def run_node(cases: Path, *args: str, page: str = "") -> subprocess.CompletedProcess:
    return subprocess.run([NODE, str(cases), *args], input=page,
                          capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)


def _node(*args: str, page: str = "") -> subprocess.CompletedProcess:
    return run_node(Path(__file__).with_name("explorer_page_cases.js"), *args, page=page)


def listed_cases(cases: Path) -> list[str]:
    """The names of the cases. A file that node cannot run, or that lists nothing, must not pass as "nothing to test"."""
    if NODE is None:
        return ["every case"]
    done = run_node(cases)
    if done.returncode or not done.stdout.strip():
        raise RuntimeError(f"{cases.name} lists no cases: {done.stderr.strip()}")
    return done.stdout.splitlines()


CASES = listed_cases(Path(__file__).with_name("explorer_page_cases.js"))


class _Body(HTMLParser):
    """The page's markup as nested ``[tag, attributes, children]``, scripts left out."""

    def __init__(self):
        super().__init__()
        self.root = ["body", {}, []]
        self.open = []

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            self.open = [self.root]
        elif self.open:
            node = [tag, dict(attrs), []]
            self.open[-1][2].append(node)
            if tag not in ("input", "img"):     # the only elements of the pages that have no end tag
                self.open.append(node)

    def handle_endtag(self, tag):
        if self.open:
            assert self.open.pop()[0] == tag, f"unbalanced <{tag}>"

    def handle_data(self, data):
        if self.open and self.open[-1][0] != "script" and data.strip():
            self.open[-1][2].append(data)


def _html() -> str:
    return call(api.create_app("postgresql://marker_user@127.0.0.1:1/marker_database"), "/app").text


def parsed(html: str) -> str:
    """The script and the markup of a page, as the cases take them."""
    body = _Body()
    body.feed(html)
    return json.dumps({"script": re.search(r"<script>(.*?)</script>", html, re.DOTALL).group(1), "tree": body.root})


@pytest.fixture(scope="module")
def page() -> str:
    return parsed(_html())


@pytest.mark.skipif(NODE is None, reason="node is not installed, so the page's JavaScript is not tested here")
@pytest.mark.parametrize("case", CASES)
def test_page_script(page, case):
    done = _node(case, page=page)
    assert done.returncode == 0, done.stderr


def test_the_page_takes_the_bad_flags_from_the_one_list_of_the_project(monkeypatch):
    def flags():
        return json.loads(re.search(r"const BAD_FLAGS = (\{.*?\});", _html()).group(1))

    assert flags() == {source: list(values) for source, values in dashboard.BAD_FLAGS.items()} != {}
    monkeypatch.setitem(dashboard.BAD_FLAGS, "made_up", ("9",))
    assert flags()["made_up"] == ["9"]
