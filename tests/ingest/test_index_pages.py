"""The four ODFW sources find their PDFs through links on an index page.

A page with no link of the kind a source knows has changed, and the run must fail. A page whose
links all fall outside the requested window is the normal off-season answer, and the run must
succeed and say so. The pages are the recorded real ones (see fixtures/README.md).
"""
from datetime import date
import json

import pytest

from estuary_intelligence.ingest import cli
from estuary_intelligence.ingest.check import check_source
from estuary_intelligence.ingest.core import Fetcher, run_source
from estuary_intelligence.ingest.sources import get_source
from estuary_intelligence.ingest.sources.odfw_ocean_sport import discover_reports

from .conftest import FakeResponse, FakeSession, fixture_bytes

SPRING_2015 = "odfw_ocean_catchindex_excerpt_20150428.html"
# source -> (recorded index page, part of every file link the source reads, a window without files)
PAGES = {
    "odfw_buoy10": ("odfw_columbia_index_excerpt_20261220.html", b"B10_", (date(2026, 12, 5), date(2026, 12, 26))),
    "odfw_lcr_summary": ("odfw_columbia_index_lcr_excerpt_20261220.html", b"Season and Catch Summary",
                         (date(2026, 1, 1), date(2026, 12, 26))),
    "odfw_ocean_salmon": ("odfw_ocean_salmon_catchindex_excerpt_20261221.html", b"_Sport_Salmon_Estimates",
                          (date(2026, 12, 1), date(2026, 12, 26))),
    "odfw_ocean_sport": ("odfw_ocean_nof_catchindex_excerpt_20261221.html", b"OF_",
                         (date(2027, 1, 1), date(2027, 1, 31))),
}


def _fetcher(html: bytes) -> tuple[Fetcher, FakeSession]:
    session = FakeSession([("", FakeResponse(html, ctype="text/html"))])
    return Fetcher(None, session=session, sleep=lambda s: None), session


@pytest.mark.parametrize("source_id", sorted(PAGES))
@pytest.mark.parametrize("change", ["files renamed", "page replaced"])
def test_index_page_without_any_known_link_fails_the_run(store, source_id, change):
    page, link_part, (start, end) = PAGES[source_id]
    html = fixture_bytes(page)
    assert link_part in html
    html = html.replace(link_part, b"renamed") if change == "files renamed" else b"<html><p>We moved.</p></html>"
    fetcher, _ = _fetcher(html)
    with pytest.raises(ValueError, match=f"{source_id}: index page https://dfw.state.or.us/.* the page changed"):
        run_source(get_source(source_id), start, end, store, fetcher)
    status, error = store.db.execute("SELECT status, error FROM ingest_runs").fetchone()
    assert status == "failed" and source_id in error


@pytest.mark.parametrize("source_id", sorted(PAGES))
def test_links_outside_the_window_are_a_successful_run_with_a_note(store, source_id):
    page, _, (start, end) = PAGES[source_id]
    fetcher, session = _fetcher(fixture_bytes(page))
    report = run_source(get_source(source_id), start, end, store, fetcher)
    assert len(session.calls) == 1                         # the index page only
    assert report.status == "succeeded" and report.observations == 0
    assert report.notes[0] == (f"{start}..{end}: nothing to request, none of the files or datasets this "
                               "source knows falls in this window")


def test_ocean_sport_spring_page_before_the_season_is_not_a_changed_page(store):
    """In April 2013 and April 2015 the page had the South of Falcon update and no North of Falcon one."""
    assert discover_reports(fixture_bytes(SPRING_2015).decode()) == {}
    fetcher, _ = _fetcher(fixture_bytes(SPRING_2015))
    report = run_source(get_source("odfw_ocean_sport"), date(2015, 4, 1), date(2015, 4, 28), store, fetcher)
    assert report.status == "succeeded" and "nothing to request" in report.notes[0]


def test_ocean_sport_north_of_falcon_file_under_a_new_name_fails():
    """ODFW renamed the southern file between 2023 and 2024; the same change here must not pass silently."""
    html = fixture_bytes(PAGES["odfw_ocean_sport"][0]).decode()
    renamed = html.replace("2026_NOF_Sport_Update.pdf", "NOF_2027_Sport_Estimation.pdf")
    assert renamed != html
    with pytest.raises(ValueError, match="odfw_ocean_sport: .*NOF_2027_Sport_Estimation.pdf"):
        discover_reports(renamed)
    with pytest.raises(ValueError, match="odfw_ocean_sport: .*NOF_2027_Sport_Estimation.pdf"):
        discover_reports(html + renamed)                  # also while last season's link is still there


@pytest.mark.parametrize("source_id", sorted(PAGES))
def test_check_says_the_page_changed_not_that_the_site_is_down(source_id):
    fetcher, _ = _fetcher(b"<html><p>We moved.</p></html>")
    result = check_source(get_source(source_id), fetcher, today=date(2026, 12, 26))
    assert result.status == "format_changed" and "the page changed" in result.error


# --- a linked document that cannot be used ---------------------------------------

@pytest.mark.parametrize("source_id, window, good", [
    ("odfw_ocean_salmon", ("2026-08-10", "2026-08-23"), b"Wk_33_2026"),
    ("odfw_ocean_sport", ("2026-08-03", "2026-08-23"), None),
])
def test_cli_prints_a_line_for_every_skipped_document(tmp_path, monkeypatch, capsys, source_id, window, good):
    """The run succeeds, but the skip must not be buried in the JSON line, above all when other
    documents of the same run were read."""
    pytest.importorskip("pypdf")
    page = fixture_bytes(PAGES[source_id][0])
    routes = [("catchindex.asp", FakeResponse(page, ctype="text/html"))]
    if good:
        routes.append((good.decode(), FakeResponse(fixture_bytes("odfw_ocean_salmon_Wk_33_2026_20261221.pdf"),
                                                   ctype="application/pdf")))
    routes.append(("", FakeResponse(b"not a PDF at all", ctype="application/pdf")))
    monkeypatch.setattr(cli, "Fetcher", lambda archive, min_interval: Fetcher(
        None, session=FakeSession(routes), sleep=lambda s: None))
    assert cli.main(["--data-dir", str(tmp_path), "backfill", "--source", source_id,
                     "--start", window[0], "--end", window[1]]) == 0
    out, err = capsys.readouterr()
    report = json.loads(out)
    skipped = [note for note in report["notes"] if "SKIPPED" in note]
    assert skipped and bool(report["observations"]) == bool(good)
    lines = [line for line in err.splitlines() if "SKIPPED" in line]
    assert lines == [f"[note] {source_id} {window[0]}..{window[1]}: {note}" for note in skipped]
