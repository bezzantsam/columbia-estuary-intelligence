"""ODFW Ocean Recreational Boat Survey (ORBS) sport Pacific halibut estimates: index page only.

Page: https://dfw.state.or.us/MRP/finfish/halibut/estimates.asp (listed in the source
inventory; captured on a hosted runner 2026-12-20 17:14 UTC, sha256 0ec29908...e1448a,
page footer "last updated: 05/13/2025").

What the page holds: **no catch numbers.** It is an index with the heading "Oregon Sport
Landings of Pacific Halibut by Year", a list of links to one page per season
(``estimates/halcatch2005.asp`` ... ``estimates/halcatch2026.asp``; 2002-2004 end in
``.html``), and a prose "Estimate Methods" section (weekly estimates per port, boat type
and trip type; catch in pounds net weight, i.e. dressed, head off, from a length-weight
table). The worked "EXAMPLE" box (130 boats x 50% x 3 fish x 18.6 lb) is illustrative, not
data, and must never be stored.

So this module is **not a registered pipeline**: a source that can only ever return zero
observations would look like "no halibut catch" downstream. It provides the strict link
extraction that the capture step (``scripts/ci_capture.py``) uses to save the per-year pages
exactly as linked. The catch tables on those pages have not been seen yet; their parser,
and the ``odfw_halibut`` registry entry, wait for a capture of them. No per-year URL here
is constructed or guessed: each comes from an ``<a href>`` on the index, resolved against
the index's own address.

Standard library only, with no package-relative imports, so the capture script can load
this file by path on a runner that has only ``requests`` installed.
"""
from __future__ import annotations

from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlsplit

INDEX_URL = "https://dfw.state.or.us/MRP/finfish/halibut/estimates.asp"
YEAR_LIST_HEADING = "Oregon Sport Landings of Pacific Halibut by Year"
_HOST = "dfw.state.or.us"
_YEAR_PATH = re.compile(r"/MRP/finfish/halibut/estimates/halcatch(\d{4})\.(?:asp|html?)", re.I)
_YEAR_TEXT = re.compile(r"\d{4}")


class _Anchors(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.anchors: list[tuple[str, str]] = []
        self.text: list[str] = []
        self._href: str | None = None
        self._atext: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href, self._atext = dict(attrs).get("href") or "", []

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.anchors.append((self._href, " ".join("".join(self._atext).split())))
            self._href = None

    def handle_data(self, data):
        self.text.append(data)
        if self._href is not None:
            self._atext.append(data)


def parse_index(html: str, base_url: str = INDEX_URL) -> dict[int, str]:
    """Year -> absolute URL of that season's estimates page, as linked from the index.

    Raises ``ValueError`` when the page no longer looks like the index captured on
    2026-12-20: heading missing, a year-named link pointing somewhere unexpected, a
    year-page link whose text is not its year, two URLs for one year, or a gap in the years.
    """
    parser = _Anchors()
    parser.feed(html)
    parser.close()
    text = " ".join(" ".join(parser.text).replace("\xa0", " ").split())
    if YEAR_LIST_HEADING not in text:
        raise ValueError(f"ODFW halibut index: heading {YEAR_LIST_HEADING!r} not found; layout changed")

    years: dict[int, str] = {}
    for href, label in parser.anchors:
        url = urljoin(base_url, href.strip())
        parts = urlsplit(url)
        m = _YEAR_PATH.fullmatch(parts.path)
        on_site = parts.hostname is not None and parts.hostname.lower() in (_HOST, "www." + _HOST)
        if m and on_site and not parts.query and not parts.fragment:
            year = int(m.group(1))
            if label and label != str(year):
                raise ValueError(f"ODFW halibut index: link {href!r} is labelled {label!r}")
            if years.get(year, url) != url:
                raise ValueError(f"ODFW halibut index: two pages for {year}: {years[year]} and {url}")
            years[year] = url
        elif _YEAR_TEXT.fullmatch(label):
            raise ValueError(f"ODFW halibut index: year link {label!r} points to unexpected {url!r}")
    if not years:
        raise ValueError("ODFW halibut index: no per-year estimate links found; layout changed")
    missing = sorted(set(range(min(years), max(years) + 1)) - set(years))
    if missing:
        raise ValueError(f"ODFW halibut index: no link for years {missing}")
    return dict(sorted(years.items()))
