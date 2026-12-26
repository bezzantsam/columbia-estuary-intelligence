"""scripts/ci_capture.py on a GitHub runner: WDFW and ODFW files are never fetched or saved there,
because the workflow commits what it saves to a public branch. No network; answers are made up.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys

import pytest

_PATH = Path(__file__).resolve().parents[2] / "scripts" / "ci_capture.py"
_spec = importlib.util.spec_from_file_location("ci_capture_on_a_runner", _PATH)
cc = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = cc
_spec.loader.exec_module(cc)


@pytest.fixture
def runner(tmp_path, monkeypatch):
    """A made-up runner: every request that would leave it is answered and recorded, every job is one request."""
    asked: list[str] = []

    def send(self, request, **_):
        asked.append(request.url)
        answer = cc.requests.Response()
        answer.request, answer.url, answer._content, answer._content_consumed = request, request.url, b"made-up page", True
        answer.status_code = 200
        if request.url.endswith("/moves"):
            answer.status_code, answer.headers["Location"] = 302, "https://wdfw.wa.gov/moved.pdf"
        return answer

    monkeypatch.setattr(cc.requests.adapters.HTTPAdapter, "send", send)
    monkeypatch.setattr(cc, "JOBS", {name: (lambda cap, name=name: cap.get(f"https://example.org/{name}", f"{name}.html"))
                                     for name in cc.JOBS})
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.chdir(tmp_path)
    return asked


def saved(root: Path) -> set[str]:
    return {p.name for p in root.glob("captures/*/*") if p.name != "manifest.json"}


OPEN_JOBS = {"ehydro", "ehydro_datum", "estuary_salinity"}


def test_a_run_of_every_job_leaves_the_agency_jobs_out_and_says_so(runner, tmp_path, capsys):
    assert cc.main([]) == 0
    assert saved(tmp_path) == {f"{name}.html" for name in OPEN_JOBS}
    out = capsys.readouterr().out
    assert all(name in out for name in ("odfw_columbia", "odfw_halibut", "odfw_ocean_salmon", "wdfw_crc"))


@pytest.mark.parametrize("job", ["odfw_columbia", "odfw_halibut", "odfw_ocean_salmon", "wdfw_crc"])
def test_a_named_agency_job_is_refused_before_any_request(runner, tmp_path, capsys, job):
    assert cc.main(["ehydro", job]) == 2
    assert job in capsys.readouterr().err
    assert runner == [] and not (tmp_path / "captures").exists()


def test_a_new_agency_job_is_refused_without_being_listed(runner, tmp_path, monkeypatch):
    # One names the agency; the other only shows it by the address it asks for, or is sent on to.
    monkeypatch.setitem(cc.JOBS, "wdfw_new_survey", lambda cap: cap.get("https://example.org/a", "a.html"))
    monkeypatch.setitem(cc.JOBS, "coast_crab", lambda cap: [
        cap.get("https://dfw.state.or.us/MRP/crab.pdf", "crab.pdf"),
        cap.get("https://data.example.org/moves", "moved.pdf")])
    assert cc.main([]) == 0
    assert saved(tmp_path) == {f"{name}.html" for name in OPEN_JOBS}
    assert not [url for url in runner if "dfw" in url]
    (manifest,) = tmp_path.glob("captures/*/manifest.json")
    refused = [m for m in json.loads(manifest.read_text()) if "refused" in m.get("error", "")]
    assert len(refused) == 2 and not any(m.get("saved") for m in refused)


def test_away_from_a_runner_every_job_still_works(runner, tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS")
    assert cc.main(["wdfw_crc"]) == 0
    assert saved(tmp_path) == {"wdfw_crc.html"}
