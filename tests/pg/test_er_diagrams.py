"""The entity-relationship diagrams in ``docs/iee505`` are the schema, not a memory of it.

``scripts/iee505_er_diagrams.py`` writes the Mermaid sources from the catalog of a migrated
database. These tests run it on the test database and compare with the committed files, so a new
migration that changes a table fails here until the diagrams are written again.
"""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS = REPO_ROOT / "docs" / "iee505"
SCRIPT = REPO_ROOT / "scripts" / "iee505_er_diagrams.py"


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("iee505_er_diagrams_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _entities(source: str) -> dict[str, list[str]]:
    """``{table: [column, ...]}`` of a Mermaid ER source."""
    found = {}
    for name, body in re.findall(r"^    (\w+)(?:\[[^\]]*\])? \{\n(.*?)^    \}", source, re.MULTILINE | re.DOTALL):
        found[name] = [line.split()[1] for line in body.splitlines()]
    return found


def _marked(source: str, mark: str) -> dict[str, set[str]]:
    """``{table: {column, ...}}`` of the columns that carry ``mark`` (PK, FK or UK)."""
    found = {}
    for name, body in re.findall(r"^    (\w+)(?:\[[^\]]*\])? \{\n(.*?)^    \}", source, re.MULTILINE | re.DOTALL):
        columns = {line.split()[1] for line in body.splitlines() if re.search(rf"\b{mark}\b", line.split('"')[0])}
        if columns:
            found[name] = columns
    return found


def test_the_committed_diagram_sources_are_what_the_schema_gives(script, pg_conn):
    drawn = script.diagrams(pg_conn)
    assert set(drawn) == {"er_observations", "er_scenes", "er_observation_series", "er_diagram"}
    for name, source in drawn.items():
        assert (DOCS / f"{name}.mmd").read_text(encoding="utf-8") == source, \
            f"{name}.mmd is not the schema: run scripts/iee505_er_diagrams.py and render it again"


def test_the_full_diagram_has_every_column_and_the_two_printed_ones_together_every_table(script, pg_conn):
    real = {}
    for table, column in pg_conn.execute(
            "SELECT c.relname, a.attname FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid"
            " WHERE c.relnamespace = 'cei'::regnamespace AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped"
            " ORDER BY c.relname, a.attnum"):
        real.setdefault(table, []).append(column)
    drawn = {name: _entities(source) for name, source in script.diagrams(pg_conn).items()}
    assert drawn["er_diagram"] == real
    printed = {**drawn["er_observations"], **drawn["er_scenes"]}
    assert set(printed) == set(real) - {"schema_migrations"}
    keys = pg_conn.execute(
        "SELECT conrelid::regclass::text, attname FROM pg_constraint JOIN pg_attribute ON attrelid = conrelid AND"
        " attnum = ANY(conkey) WHERE connamespace = 'cei'::regnamespace AND contype IN ('p', 'f')").fetchall()
    for table, column in keys:
        table = table.removeprefix("cei.")
        assert table == "schema_migrations" or any(
            column in drawn[name].get(table, []) for name in ("er_observations", "er_scenes")), f"{table}.{column}"


def test_every_foreign_key_is_a_line_in_the_full_diagram(script, pg_conn):
    source = script.diagrams(pg_conn)["er_diagram"]
    lines = set(re.findall(r"^    (\w+) \S+--\S+ (\w+) :", source, re.MULTILINE))
    real = {(parent, child) for parent, child in pg_conn.execute(
        "SELECT p.relname, c.relname FROM pg_constraint k JOIN pg_class p ON p.oid = k.confrelid"
        " JOIN pg_class c ON c.oid = k.conrelid WHERE k.connamespace = 'cei'::regnamespace AND k.contype = 'f'")}
    assert lines == real


def test_every_unique_key_that_is_not_the_primary_key_is_marked(script, pg_conn):
    """UK marks the columns of such a key. A printed diagram marks a key only if it shows all of its columns."""
    keys = [(table, set(columns)) for table, columns in pg_conn.execute(
        "SELECT c.relname, ARRAY(SELECT attname::text FROM pg_attribute WHERE attrelid = c.oid AND attnum = ANY(x.indkey::int2[]))"
        " FROM pg_index x JOIN pg_class c ON c.oid = x.indrelid"
        " WHERE c.relnamespace = 'cei'::regnamespace AND x.indisunique AND NOT x.indisprimary")]
    assert ("scene", {"provider", "provider_scene_id"}) in keys
    drawn = script.diagrams(pg_conn)
    for name in ("er_diagram", "er_observations", "er_scenes"):
        shown = {table: set(columns) for table, columns in _entities(drawn[name]).items()}
        expected = {}
        for table, columns in keys:
            if columns <= shown.get(table, set()):
                expected.setdefault(table, set()).update(columns)
        assert _marked(drawn[name], "UK") == expected, name
    # The design that was not built: its number replaces a key of five parts, which has to stay unique.
    assert _marked(drawn["er_observation_series"], "UK") == {
        "series": {"source_id", "dataset", "station_id", "variable", "aggregation"}}


@pytest.mark.parametrize("name", ["er_observations", "er_scenes", "er_observation_series", "er_diagram"])
def test_the_rendered_picture_was_made_from_the_committed_source(name):
    """No renderer runs here, so this compares the words: each table and column of the source is in the SVG."""
    source = (DOCS / f"{name}.mmd").read_text(encoding="utf-8")
    words = set(re.findall(r">\s*([^<>]+?)\s*<", (DOCS / f"{name}.svg").read_text(encoding="utf-8")))
    entities = _entities(source)
    assert len(entities) >= 3
    wanted = {column for columns in entities.values() for column in columns} | {
        label or table for table, label in re.findall(r'^    (\w+)(?:\["([^"]*)"\])? \{$', source, re.MULTILINE)}
    assert sorted(wanted - words) == []
    assert (DOCS / f"{name}.png").is_file()
