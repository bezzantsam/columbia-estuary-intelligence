"""Write the entity-relationship diagrams of docs/iee505 from the real schema.

    CEI_DATABASE_URL=... .venv/bin/python scripts/iee505_er_diagrams.py            # the .mmd sources
    npx -y @mermaid-js/mermaid-cli@12.2.0 -i docs/iee505/er_scenes.mmd -o docs/iee505/er_scenes.svg
    npx -y @mermaid-js/mermaid-cli@12.2.0 -i docs/iee505/er_scenes.mmd -o docs/iee505/er_scenes.png -s 3

The tables, columns, types, keys and lines come from the catalog of a migrated database. Only two
things are chosen here: which columns the two printed diagrams show, and the words on the lines.
PK, FK and UK mark every column of a key; UK is a unique key that is not the primary key.
A foreign key without words stops the script, so a new one cannot be left out unseen.
``tests/pg/test_er_diagrams.py`` compares the committed files with the schema.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys

DOCS = Path(__file__).resolve().parents[1] / "docs" / "iee505"
ALL = None                      # every column

# What each printed diagram shows. The order of the tables decides the layout: this one keeps every line clear
# of the boxes.
OBSERVATIONS = {
    "source": ["source_id", "title", "data_origin"],
    "variable": ALL,
    "dataset_range": ["source_id", "dataset", "variable", "plausible_min", "plausible_max"],
    "station": ["source_id", "station_id", "name", "latitude", "longitude", "metadata_status"],
    "observation": ["source_id", "dataset", "station_id", "variable", "aggregation", "timestamp_utc", "time_basis",
                    "value", "unit", "original_value", "original_unit", "depth_m", "quality_flag", "raw_sha256",
                    "run_id", "data_origin"],
    "raw_file": ["raw_file_id", "source_id", "run_id", "sha256", "request_url", "http_status", "retrieved_at_utc"],
    "ingest_run": ["run_id", "source_id", "mode", "status", "started_at_utc", "data_origin"],
    "sqlite_copy": ["run_id", "sqlite_run_ids"],
}
SCENES = {
    "season": ["season", "months"],
    "ingest_run": ["run_id"],
    "variable": ["variable", "canonical_unit"],
    "station": ["source_id", "station_id", "name"],
    "scene": ["scene_id", "provider", "provider_scene_id", "acquired_utc", "season", "data_origin",
              "cloud_cover_fraction", "usable_by_automated_criteria", "manual_review_status", "record_sha256",
              "load_run_id"],
    "scene_check": ALL,
    "scene_feature": ["scene_id", "water_pixel_count", "median_red_reflectance_water",
                      "median_green_reflectance_water", "median_ndwi_water", "validation_status"],
    "scene_condition": ["scene_id", "variable", "unit", "source_id", "station_id", "matched", "value",
                        "matched_timestamp_utc", "offset_minutes", "tolerance_minutes"],
    "scene_tide_change": ["scene_id", "source_id", "station_id", "at_value_m", "before_value_m", "change_m",
                          "direction"],
}

# Words on the line from the parent to the child, for each foreign key.
WORDS = {
    ("source", "station"): "has",
    ("source", "ingest_run"): "is run as",
    ("source", "raw_file"): "answered with",
    ("source", "observation"): "provides",
    ("source", "dataset_range"): "has",
    ("variable", "dataset_range"): "is narrowed by",
    ("variable", "observation"): "names",
    ("variable", "scene_condition"): "names",
    ("station", "observation"): "measured",
    ("station", "scene_condition"): "was read for",
    ("station", "scene_tide_change"): "was read for",
    ("ingest_run", "raw_file"): "fetched",
    ("ingest_run", "observation"): "wrote",
    ("ingest_run", "sqlite_copy"): "covered",
    ("ingest_run", "scene"): "loaded",
    ("season", "scene"): "holds",
    ("scene", "scene_check"): "passes or fails",
    ("scene", "scene_feature"): "has proxies",
    ("scene", "scene_condition"): "is matched to",
    ("scene", "scene_tide_change"): "tide before it",
}
# The one relationship without a foreign key: a hash can stand in several raw_file rows.
BY_HASH = '    raw_file }o..o{ observation : "by sha256, no FK"'

TYPES = {"timestamp with time zone": "timestamptz", "double precision": "float8", "integer": "int"}

_COLUMNS = """
SELECT c.relname, a.attname, format_type(a.atttypid, NULL)
  FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid
 WHERE c.relnamespace = 'cei'::regnamespace AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped
 ORDER BY c.relname, a.attnum"""
_KEYS = """
SELECT k.contype::text, c.relname, p.relname,
       ARRAY(SELECT attname::text FROM pg_attribute WHERE attrelid = k.conrelid AND attnum = ANY(k.conkey))
  FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid LEFT JOIN pg_class p ON p.oid = k.confrelid
 WHERE k.connamespace = 'cei'::regnamespace AND k.contype IN ('p', 'f')
 ORDER BY c.relname, p.relname"""
# Read from the indexes, so that a unique index without a constraint counts too.
_UNIQUE = """
SELECT c.relname, ARRAY(SELECT attname::text FROM pg_attribute WHERE attrelid = c.oid AND attnum = ANY(x.indkey::int2[]))
  FROM pg_index x JOIN pg_class c ON c.oid = x.indrelid
 WHERE c.relnamespace = 'cei'::regnamespace AND x.indisunique AND NOT x.indisprimary
 ORDER BY x.indexrelid"""


def _type(name: str) -> str:
    return TYPES.get(name, name).replace("[]", "_list").replace(" ", "_")


def _schema(conn) -> tuple[dict, dict, dict, dict, list]:
    """Columns ``{table: [(name, type)]}``, primary, foreign and unique keys by table, and the lines."""
    columns: dict[str, list] = {}
    for table, name, kind in conn.execute(_COLUMNS):
        columns.setdefault(table, []).append((name, _type(kind)))
    keys = conn.execute(_KEYS).fetchall()
    primary = {child: set(names) for kind, child, _, names in keys if kind == "p"}
    foreign: dict[str, set] = {}
    lines = []
    for kind, child, parent, names in keys:
        if kind != "f":
            continue
        foreign.setdefault(child, set()).update(names)
        if (parent, child) not in WORDS:
            raise SystemExit(f"no words for the foreign key {parent} -> {child}: add them to WORDS")
        end = "o|" if set(names) == primary[child] else "o{"           # one child row at most, or many
        lines.append((parent, child, end))
    unique: dict[str, list] = {}
    for table, names in conn.execute(_UNIQUE):
        unique.setdefault(table, []).append(set(names))
    return columns, primary, foreign, unique, lines


def _entity(table: str, shown, columns, primary, foreign, unique) -> list[str]:
    rows = [f"    {table} {{"]
    names = {name for name, _ in columns[table]} if shown is ALL else set(shown)
    whole = {name for key in unique.get(table, ()) if key <= names for name in key}      # half a key says nothing
    if shown is not ALL and set(shown) - {name for name, _ in columns[table]}:
        raise SystemExit(f"{table} has no column {sorted(set(shown) - {name for name, _ in columns[table]})}")
    for name, kind in columns[table]:
        if shown is ALL or name in shown:
            marks = [mark for mark, keys in (("PK", primary.get(table, ())), ("FK", foreign.get(table, ())), ("UK", whole))
                     if name in keys]
            rows.append(f"        {kind} {name}" + (" " + ", ".join(marks) if marks else ""))
    return rows + ["    }"]


def _head(layout: str, direction: str) -> list[str]:
    """Large text and little padding, so that a page in landscape stays readable (about 7 points)."""
    return ["---", "config:", f"  layout: {layout}", "  er:", "    entityPadding: 5", "    nodeSpacing: 45",
            "    rankSpacing: 60", "    fontSize: 22", "  themeVariables:", "    fontSize: 22px",
            '  themeCSS: ".edgeLabel, .edgeLabel p, .edgeLabel span { font-size: 22px !important; }"', "---",
            "erDiagram", f"    direction {direction}"]


def _diagram(tables: dict, schema, layout: str = "elk", direction: str = "TB") -> str:
    columns, primary, foreign, unique, lines = schema
    out = _head(layout, direction)
    order = list(tables)                      # the layout follows the order of the lines
    drawn = [line for line in lines if line[0] in tables and line[1] in tables]
    out += [f'    {parent} ||--{end} {child} : "{WORDS[parent, child]}"'
            for parent, child, end in sorted(drawn, key=lambda line: order.index(line[1]))]
    if {"raw_file", "observation"} <= set(tables):
        out.append(BY_HASH)
    for table, shown in tables.items():
        out += _entity(table, shown, columns, primary, foreign, unique)
    return "\n".join(out) + "\n"


# ``observation`` repeats these on every reading although they do not depend on its time. The words say what
# fixes them (DATA_MODEL.md section 5.11). ``source_id`` is part of the key; the foreign key to the run fixes it as well.
SERIES_KEY = ["source_id", "dataset", "station_id", "variable", "aggregation"]
REPEATED = {"time_basis": "fixed by the series", "vertical_datum": "fixed by the series",
            "depth_m": "fixed by dataset, station", "unit": "fixed by variable", "latitude": "fixed by station",
            "longitude": "fixed by station", "data_origin": "fixed by ingest_run", "source_id": "also fixed by ingest_run"}
IN_SERIES = ["time_basis", "vertical_datum", "depth_m"]


def _observation_by_series(schema) -> str:
    """The table as built, and beside it the two tables of a more normalized design."""
    columns, primary, foreign, unique, _ = schema
    kinds = dict(columns["observation"])
    built = _entity("observation", ALL, columns, primary, foreign, unique)[1:]
    built = [f'{row} "{REPEATED[row.split()[1]]}"' if len(row.split()) > 1 and row.split()[1] in REPEATED else row
             for row in built]
    in_series = SERIES_KEY + IN_SERIES
    gone = set(in_series) | set(REPEATED) | {"timestamp_utc"}
    return "\n".join([
        *_head("elk", "LR"), '    observation }o..|| series : "would split into"', '    series ||--o{ reading : "has"',
        '    observation["observation (built)"] {', *built,
        '    series["series (not built)"] {', "        bigint series_id PK",
        *(f"        {kinds[name]} {name}" + (" FK, UK" if name in ("source_id", "station_id", "variable") else
                                             " UK" if name in SERIES_KEY else "") for name in in_series), "    }",
        '    reading["reading (not built)"] {', "        bigint series_id PK, FK",
        "        timestamptz timestamp_utc PK",
        *(f"        {kind} {name}" + (" FK" if name == "run_id" else "") for name, kind in columns["observation"]
          if name not in gone), "    }"]) + "\n"


def diagrams(conn) -> dict[str, str]:
    """``{file name without suffix: Mermaid source}`` for the database behind ``conn``."""
    schema = _schema(conn)
    return {"er_observations": _diagram(OBSERVATIONS, schema, "dagre", "LR"), "er_scenes": _diagram(SCENES, schema),
            "er_observation_series": _observation_by_series(schema),
            "er_diagram": _diagram({table: ALL for table in schema[0]}, schema)}


def main() -> int:
    url = os.environ.get("CEI_DATABASE_URL")
    if not url:
        print("Set CEI_DATABASE_URL to a migrated database.", file=sys.stderr)
        return 2
    import psycopg

    with psycopg.connect(url, connect_timeout=5) as conn:
        for name, source in diagrams(conn).items():
            (DOCS / f"{name}.mmd").write_text(source, encoding="utf-8")
            print(f"wrote docs/iee505/{name}.mmd")
    return 0


if __name__ == "__main__":
    sys.exit(main())
