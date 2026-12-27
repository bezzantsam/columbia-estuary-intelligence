"""Store schema versioning and the Dungeness per-tow view (offline)."""
import contextlib
import shutil
import sqlite3

import pytest

from estuary_intelligence.ingest import cli, core
from estuary_intelligence.ingest.bathymetry_catalog import ensure_table
from estuary_intelligence.ingest.core import Store

from .test_nwfsc_trawl import IN_BOX, _parsed


def _store_with_trawl(tmp_path, with_catch=True):
    store = Store(tmp_path / "cei.sqlite")
    _, hres, cres = _parsed()
    store.upsert_observations(hres.observations, "run1")
    if with_catch:
        store.upsert_observations(cres.observations, "run1")
    store.commit()
    return store


def _rows(store):
    cur = store.db.execute("SELECT * FROM nwfsc_dungeness_per_tow ORDER BY trawl_id")
    cols = [d[0] for d in cur.description]
    return {r[0]: dict(zip(cols, r)) for r in cur}


def test_per_tow_view_has_one_row_per_in_box_tow_and_infers_zeros(tmp_path):
    # The fixture is a trimmed excerpt (4 of 228 Dungeness rows), so the two "zero" tows here
    # only test the view's logic; they are not a claim about the real 2022 catch.
    store = _store_with_trawl(tmp_path)
    rows = _rows(store)
    assert set(rows) == IN_BOX
    caught = rows["202203008033"]
    assert caught["catch_status"] == "caught"
    assert (caught["crab_count"], caught["crab_count_filled"]) == (362, 362)
    assert caught["crab_weight_kg_filled"] == pytest.approx(187.05)
    assert caught["tow_date"] == "2022-09-03T00:00:00Z" and caught["depth_m"] == 66.9
    for tid in ("202203008005", "202203008006"):
        r = rows[tid]
        assert r["catch_status"] == "zero_inferred"
        assert r["crab_count"] is None and r["crab_cpue_kg_per_ha"] is None   # raw stays missing
        assert (r["crab_count_filled"], r["crab_weight_kg_filled"], r["crab_cpue_kg_per_ha_filled"]) == (0, 0, 0)
    blank = rows["202203017029"]          # weight-only record: count stays NULL even when filled
    assert blank["catch_status"] == "caught" and blank["crab_count_filled"] is None
    # nothing was written to observations for the zeros
    n = store.db.execute("SELECT COUNT(*) FROM observations WHERE dataset='catch'").fetchone()[0]
    assert n == 9
    store.close()


def test_no_zero_inferred_when_catch_data_for_the_year_was_never_fetched(tmp_path):
    store = _store_with_trawl(tmp_path, with_catch=False)
    rows = _rows(store)
    assert {r["catch_status"] for r in rows.values()} == {"unknown"}
    assert all(r["crab_cpue_kg_per_ha_filled"] is None for r in rows.values())
    store.close()


def test_new_store_records_current_schema_version(tmp_path):
    store = Store(tmp_path / "cei.sqlite")
    assert store.schema_version == core.SCHEMA_VERSION
    store.close()


def test_legacy_store_without_schema_info_is_migrated_and_keeps_rows(tmp_path):
    path = tmp_path / "cei.sqlite"
    store = _store_with_trawl(tmp_path)
    n = store.db.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
    store.db.execute("DROP TABLE schema_info")      # what a store made before versioning looks like
    store.db.commit()
    store.close()
    again = Store(path)
    assert again.schema_version == core.SCHEMA_VERSION
    assert again.db.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == n
    again.close()


def test_store_from_newer_code_is_refused(tmp_path):
    path = tmp_path / "cei.sqlite"
    Store(path).close()
    db = sqlite3.connect(path)
    db.execute("UPDATE schema_info SET value='99.0' WHERE key='schema_version'")
    db.commit()
    db.close()
    with pytest.raises(RuntimeError, match="newer than this code"):
        Store(path)


def test_every_migration_chain_reaches_current_version():
    v = "1.0"
    seen = set()
    while v != core.SCHEMA_VERSION:
        assert v not in seen and v in core.MIGRATIONS
        seen.add(v)
        v = core.MIGRATIONS[v][0]


def test_opening_a_current_store_writes_nothing(tmp_path):
    store = _store_with_trawl(tmp_path)
    ensure_table(store)
    store.close()
    before = store.path.read_bytes()        # holds a counter that SQLite raises with every write
    again = Store(store.path)
    ensure_table(again)
    again.close()
    assert store.path.read_bytes() == before


VIEWS = ["bathymetry_navd88_offsets_exact", "nwfsc_dungeness_per_tow", "observations_screened"]


def _views(path):
    with contextlib.closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=0)) as db:
        return dict(db.execute("SELECT name, sql FROM sqlite_master WHERE type='view' ORDER BY name"))


def test_a_view_whose_text_changed_is_replaced_without_ever_being_missing(tmp_path, monkeypatch):
    path = tmp_path / "cei.sqlite"
    store = Store(path)
    ensure_table(store)
    store.close()
    current = _views(path)
    assert list(current) == VIEWS
    db = sqlite3.connect(path)
    for name in VIEWS:                      # what older code left behind
        db.executescript(f"DROP VIEW {name}; CREATE VIEW {name} AS SELECT 1 AS old;")
    db.close()

    seen = []                               # the views another program finds before each statement
    connect = sqlite3.connect

    def watched(target, **kwargs):
        db = connect(target, **kwargs)
        if target == path:
            db.set_trace_callback(lambda statement: seen.append(list(_views(path))))
        return db

    monkeypatch.setattr(core.sqlite3, "connect", watched)
    store = Store(path)
    ensure_table(store)
    store.close()
    assert len(seen) > 10 and all(names == VIEWS for names in seen)
    assert _views(path) == current


def test_export_only_reads_the_store(tmp_path):
    store = Store(tmp_path / "processed" / "cei.sqlite")
    store.upsert_observations(_parsed()[2].observations, "run1")
    store.commit()
    store.db.executescript("DROP VIEW observations_screened; DROP TABLE schema_info;")   # an open would write
    store.close()
    before, out = store.path.read_bytes(), tmp_path / "trawl.csv"
    assert cli.main(["--data-dir", str(tmp_path), "export", "--source", "nwfsc_trawl", "--output", str(out)]) == 0
    assert store.path.read_bytes() == before
    lines = out.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("source_id,dataset,station_id,") and len(lines) == 1 + 9


def test_export_after_a_killed_ingest_says_what_to_do(tmp_path):
    """A half-written change has to be undone first, and that needs a program that may write."""
    source = tmp_path / "running" / "cei.sqlite"
    Store(source).close()
    writer = sqlite3.connect(source)
    writer.execute("PRAGMA cache_size=1")
    writer.execute("CREATE TABLE filler (x)")
    writer.commit()
    writer.executemany("INSERT INTO filler VALUES (?)", [("x" * 3000,)] * 200)   # spills into the file
    left = tmp_path / "processed"                                               # what a kill leaves behind
    shutil.copytree(source.parent, left)
    writer.rollback()
    writer.close()
    assert (left / "cei.sqlite-journal").stat().st_size > 0

    with pytest.raises(SystemExit) as caught:
        cli.main(["--data-dir", str(tmp_path), "export", "--source", "ndbc", "--output", str(tmp_path / "x.csv")])
    assert "ingest update" in str(caught.value.code)
    assert not (tmp_path / "x.csv").exists()


def test_export_without_a_store_says_so_and_makes_none(tmp_path):
    with pytest.raises(FileNotFoundError, match="run a backfill first"):
        cli.main(["--data-dir", str(tmp_path), "export", "--source", "ndbc", "--output", str(tmp_path / "x.csv")])
    assert list(tmp_path.iterdir()) == []
