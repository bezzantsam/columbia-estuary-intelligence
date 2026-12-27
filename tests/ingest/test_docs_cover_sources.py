"""Every registered pipeline must be described in the inventory and the data dictionary,
and every canonical variable must appear in the dictionary, so the docs cannot drift."""
from pathlib import Path
import re

from estuary_intelligence.ingest.sources import REGISTRY
from estuary_intelligence.ingest.units import CANONICAL_UNITS

DOCS = Path(__file__).resolve().parents[2] / "docs"


def test_every_source_is_in_inventory_and_dictionary():
    inventory = (DOCS / "SOURCE_INVENTORY.md").read_text(encoding="utf-8")
    dictionary = (DOCS / "DATA_DICTIONARY.md").read_text(encoding="utf-8")
    missing = [sid for sid in REGISTRY if f"`{sid}`" not in inventory and sid not in inventory]
    assert not missing, f"not in SOURCE_INVENTORY.md: {missing}"
    missing = [sid for sid in REGISTRY if sid not in dictionary]
    assert not missing, f"not in DATA_DICTIONARY.md: {missing}"


def _expand(text: str) -> str:
    """Spell out the dictionary's shorthand: ``est_{a,b}_kept`` and ``air_temperature_max / _min``."""
    def braces(m):
        return " ".join(m.group(1) + part + m.group(3) for part in m.group(2).split(","))
    text = re.sub(r"(\w*)\{([\w,]+)\}(\w*)", braces, text)
    def slash(m):
        stem = m.group(1).rsplit("_", 1)[0]
        return f"{m.group(1)} {stem}{m.group(2)}"
    return re.sub(r"(\w+) / (_\w+)", slash, text)


def test_every_canonical_variable_is_in_dictionary():
    words = set(re.findall(r"\w+", _expand((DOCS / "DATA_DICTIONARY.md").read_text(encoding="utf-8"))))
    missing = [v for v in CANONICAL_UNITS if v not in words]
    assert not missing, f"variables missing from DATA_DICTIONARY.md: {missing}"


WDFW_NOTICE = ("This is a reproduction of a Washington Department of Fish and Wildlife document and is not the "
               "official document or regulations of the Washington Department of Fish and Wildlife. The accuracy "
               "of the reproduction cannot be guaranteed by WDFW.")


def test_wdfw_excerpts_carry_the_notice_wdfw_requires():
    """https://wdfw.wa.gov/privacy section H: any copy, or portion of one, must include this text."""
    fixtures = Path(__file__).with_name("fixtures")
    assert list(fixtures.glob("wdfw_*")), "no WDFW excerpts left: remove the notice and this test"
    notice = (fixtures / "NOTICE_WDFW.md").read_text(encoding="utf-8").replace("\n> ", " ").replace("> ", "")
    assert WDFW_NOTICE in notice
    assert "NOTICE_WDFW.md" in (fixtures / "README.md").read_text(encoding="utf-8")


def test_the_oldest_python_promised_is_the_oldest_one_tested():
    """Python 3.10 cannot read a timestamp that ends in Z, and no test ran on it to say so."""
    root = DOCS.parent
    tested = re.search(r"python-version: \['([\d.]+)'", (root / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    for name, text in (("pyproject.toml", 'requires-python = ">={}"'), ("README.md", "Install Python {}+"),
                       ("docs/iee505/README.md", "| Python | {} or newer")):
        assert text.format(tested[1]) in (root / name).read_text(encoding="utf-8"), name
