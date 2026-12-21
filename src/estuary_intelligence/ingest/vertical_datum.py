"""Structured reading of the "Vertical Datum:" passage in a USACE eHydro survey abstract.

Portland District (CENWP) survey abstracts say which datum the soundings are below and how far
that datum is above or below NAVD 88 at one to three named Columbia River miles, e.g.::

    Vertical Datum: Soundings are shown in feet and indicate depths below Columbia River Datum.
    CRD is 1.49 feet above the North American Vertical Datum of 1988 (NAVD 88 Geoid 09) at
    Columbia River Mile 44.6, 1.67 feet above at River Mile 47.3.

:func:`parse_vertical_datum_note` turns that text into fields. It records only what the passage
states for that survey: each number, its unit word, the provider's own ``above``/``below`` and the
river mile it is tied to. It never interpolates between river miles, never borrows a value from
another survey and never changes a depth. The river miles are the provider's reference points;
the text does not say the survey lies at or between them (lower-estuary reaches up to about river
mile 15 all quote river mile 2.0), so a stated offset is a fact about that river mile, not a
correction for every sounding in the survey.

Depths in these surveys are survey soundings on the stated date. Nothing here is navigation advice.

Wordings seen in 202 real abstracts sampled on 2026-12-21 are listed in docs/DATA_DICTIONARY.md.
"""
from __future__ import annotations

import json
import re
from typing import Any

PARSER_VERSION = "1"

# parse_status values
EXACT = "exact"                          # whole passage matched; every point has value, unit, direction, river mile
STATED_WITH_ISSUES = "stated_with_issues"  # whole passage matched, but see ``issues``
NO_OFFSET_STATED = "no_offset_stated"    # sounding datum sentence only
OFFSET_UNPARSED = "offset_unparsed"      # sounding datum read; the rest is kept as text only
UNPARSED = "unparsed"                    # passage present, not understood
NO_NOTE = "no_note"                      # abstract has no "Vertical Datum:" passage
PARSE_STATUSES = (EXACT, STATED_WITH_ISSUES, NO_OFFSET_STATED, OFFSET_UNPARSED, UNPARSED, NO_NOTE)

SIGN_CONVENTION = ("direction is the provider's word: the datum in offset_subject is `value` `unit` "
                   "above/below NAVD 88 at `river_mile`; no sign is applied to `value`")

_NUM = r"\d+(?:\.\d+)?"
_UNIT = r"feet|foot|ft\.?|meters|metres|m"
_SOUNDING = re.compile(
    r"^Vertical Datum:\s*Soundings are shown in (?P<units>[A-Za-z. ]+?) and indicate depths below "
    r"(?P<datum>[^.]+?)\.\s*", re.S)
_HEAD = re.compile(
    rf"^(?P<subject>[A-Za-z][A-Za-z ]*?) is (?P<value>{_NUM})(?: (?P<unit>{_UNIT}))? (?P<dir>above|below) "
    rf"(?P<ref>the North American Vertical Datum(?: of 1988)? \(NAVD ?88(?: (?P<geoid>Geoid ?\d+))?\)) "
    rf"at (?:Columbia )?River Mile (?P<rm>{_NUM})")
_MORE = re.compile(
    rf"^,\s*(?P<value>{_NUM})(?: (?P<unit>{_UNIT}))? (?P<dir>above|below) "
    rf"at (?:Columbia )?River Mile (?P<rm>{_NUM})")
_TAIL = re.compile(r"^\.*\s*$")   # the provider sometimes ends the passage with ".."


def classify_datum(text: str | None) -> str:
    """``MLLW`` / ``CRD`` / ``other`` for a datum as the provider writes it; ``unknown`` if empty.

    Recognised: "Mean Lower Low Water", "MLLW", "Columbia River Datum", "CRD",
    "SD (Columbia River Datum: CRD)". A text naming both is ``other``.
    """
    if not text or not text.strip():
        return "unknown"
    t = text.lower()
    mllw = "mean lower low water" in t or re.search(r"\bmllw\b", t) is not None
    crd = "columbia river datum" in t or re.search(r"\bcrd\b", t) is not None
    if mllw != crd:
        return "MLLW" if mllw else "CRD"
    return "other"


def _point(m: re.Match) -> dict[str, Any]:
    return {"value": float(m.group("value")), "value_text": m.group("value"),
            "unit": m.group("unit"), "direction": m.group("dir"),
            "river_mile": float(m.group("rm")), "river_mile_text": m.group("rm"),
            "text": m.group(0).lstrip(", ")}


def parse_vertical_datum_note(note: str | None, attribute_datum: str | None = None) -> dict[str, Any]:
    """Fields stated in one survey's "Vertical Datum:" passage.

    ``note`` is ``vertical_datum_note`` from ``parse_ehydro_metadata``. ``attribute_datum`` is the
    survey's own ``elevationDatum`` value if it was read; it is only compared, never used to fill
    a gap. Returns ``datum_name`` (MLLW / CRD / other / unknown), ``datum_text`` and
    ``sounding_units_text`` as written, ``offset_subject`` (the datum the offset sentence is
    about), ``reference_text`` and ``geoid`` as written, ``offsets`` (one dict per stated river
    mile: ``value``, ``value_text``, ``unit`` or None when the provider left the unit out,
    ``direction`` 'above'/'below', ``river_mile``, ``river_mile_text``, ``text``),
    ``parse_status`` (see :data:`PARSE_STATUSES`) and ``issues``:

    * ``unit_missing`` -- a value has no unit word ("CRD is 0.82 above ...");
    * ``direction_mixed`` -- the passage says ``above`` at one river mile and ``below`` at another;
    * ``offset_subject_differs_from_sounding_datum`` -- "depths below Mean Lower Low Water. CRD is ...";
    * ``attribute_datum_differs`` -- ``elevationDatum`` names a different datum than the passage.

    Only ``exact`` passages are used by the derived view. Nothing is defaulted.
    """
    out: dict[str, Any] = {
        "parser_version": PARSER_VERSION, "datum_name": "unknown", "datum_text": None,
        "sounding_units_text": None, "offset_subject": None, "reference_text": None, "geoid": None,
        "offsets": [], "parse_status": NO_NOTE, "issues": [], "sign_convention": SIGN_CONVENTION}
    if note is None or not note.strip():
        return out
    text = " ".join(note.split())
    m = _SOUNDING.match(text)
    if not m:
        out["parse_status"] = UNPARSED
        return out
    out["datum_text"] = m.group("datum").strip()
    out["sounding_units_text"] = m.group("units").strip()
    out["datum_name"] = classify_datum(out["datum_text"])
    rest = text[m.end():]
    if not rest.strip():
        out["parse_status"] = NO_OFFSET_STATED
        return out
    head = _HEAD.match(rest)
    if not head:
        out["parse_status"] = OFFSET_UNPARSED
        return out
    points = [_point(head)]
    rest = rest[head.end():]
    while True:
        more = _MORE.match(rest)
        if not more:
            break
        points.append(_point(more))
        rest = rest[more.end():]
    if not _TAIL.match(rest):
        out["parse_status"] = OFFSET_UNPARSED      # something follows that the grammar does not cover
        return out
    out["offset_subject"] = classify_datum(head.group("subject"))
    out["reference_text"] = head.group("ref")
    out["geoid"] = head.group("geoid")
    out["offsets"] = points
    issues = []
    if any(p["unit"] is None for p in points):
        issues.append("unit_missing")
    if len({p["direction"] for p in points}) > 1:
        issues.append("direction_mixed")
    if out["offset_subject"] != out["datum_name"] or out["datum_name"] not in ("MLLW", "CRD"):
        issues.append("offset_subject_differs_from_sounding_datum")
    if attribute_datum is not None and classify_datum(attribute_datum) != out["datum_name"]:
        issues.append("attribute_datum_differs")
    out["issues"] = issues
    out["parse_status"] = STATED_WITH_ISSUES if issues else EXACT
    return out


def datum_columns(metadata_record_json: str | None) -> tuple[str | None, str | None, str | None]:
    """(``datum_name``, ``datum_parse_status``, ``datum_parsed_json``) for a stored
    ``datum_metadata_json`` value. All None when the survey's XML has not been read or could not
    be (no ``extracted`` block): an unread survey is not the same as one without a note.
    ``datum_parsed_json`` is the :func:`parse_vertical_datum_note` dict plus ``datum_name_source``
    ('abstract', or 'elevationDatum' when the passage names no recognised datum and the survey's
    ``vertical_datum`` value was classified instead)."""
    if not metadata_record_json:
        return None, None, None
    try:
        extracted = (json.loads(metadata_record_json) or {}).get("extracted")
    except ValueError:
        return None, None, None
    if not isinstance(extracted, dict):
        return None, None, None
    parsed = parse_vertical_datum_note(extracted.get("vertical_datum_note"), extracted.get("vertical_datum"))
    # ``datum_name`` comes from the passage; only when the passage does not name a datum this
    # parser recognises is the survey's own elevationDatum value used, and the source says so.
    parsed["datum_name_source"] = "abstract" if parsed["datum_name"] != "unknown" else None
    if parsed["datum_name"] == "unknown" and extracted.get("vertical_datum"):
        parsed["datum_name"] = classify_datum(extracted["vertical_datum"])
        parsed["datum_name_source"] = "elevationDatum"
    return parsed["datum_name"], parsed["parse_status"], json.dumps(parsed, sort_keys=True)
