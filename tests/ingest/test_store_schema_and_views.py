"""Store schema versioning and the Dungeness per-tow view (offline)."""
import sqlite3

import pytest

from estuary_intelligence.ingest import core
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
