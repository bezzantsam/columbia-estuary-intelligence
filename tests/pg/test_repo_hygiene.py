"""Repository hygiene scans for the IEE 505 deliverables. No database is needed.

AC-24 / NFR-03  no credential in the files added on this branch.
AC-25 / NFR-04  no imagery raster or archive in the repository; nothing in the PostgreSQL
                package or its tests reaches the Planet API or its download code.
AC-27 / NFR-07  the deliverable documents, the seed and the API contract make no affirmative
                statement that a scene feature is a water-quality measurement or a checked product.
AC-29 / NFR-11  the traceability matrix names every requirement and criterion, and only tests that exist.
NFR-09          with no database reachable, the database tests skip with a stated reason.

The scans are text rules, so they are a guard, not a proof: AC-27 and AC-29 remain manual
reviews (``docs/iee505/TRACEABILITY.md`` section 3). When a rule fires on a sentence that is a
real claim, the right fix is to change the sentence, not to widen the rule.
"""
from __future__ import annotations

import ast
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS = REPO_ROOT / "docs" / "iee505"
HISTORY = REPO_ROOT / "docs" / "history"      # dated records, outside the folder that is handed in
# The files this project added (the scan scope given in the test brief).
SCOPE_PREFIXES = ("db/", "docs/iee505/", "docs/history/", "src/estuary_intelligence/pg/", "tests/pg/")
SCOPE_FILES = ("scripts/pg_local.sh", "pyproject.toml")
PG_CODE_PREFIXES = ("src/estuary_intelligence/pg/", "tests/pg/")


def _git(*args: str) -> list[str]:
    try:
        done = subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        pytest.skip(f"git is not available to list the repository files ({type(exc).__name__})")
    if done.returncode != 0:
        pytest.skip("not a git checkout: the tracked-file scans cannot run")
    return [line for line in done.stdout.splitlines() if line]


def repository_files() -> list[str]:
    """Tracked files plus untracked files that are not ignored (what a commit could contain)."""
    names = set(_git("ls-files")) | set(_git("ls-files", "--others", "--exclude-standard"))
    return sorted(name for name in names if (REPO_ROOT / name).is_file())


def scoped_text_files() -> list[tuple[str, str]]:
    """``(relative path, text)`` of every UTF-8 text file in the scan scope."""
    found = []
    for name in repository_files():
        if not (name.startswith(SCOPE_PREFIXES) or name in SCOPE_FILES):
            continue
        try:
            found.append((name, (REPO_ROOT / name).read_text(encoding="utf-8")))
        except UnicodeDecodeError:
            continue                    # binary (rendered diagrams); checked by suffix below
    return found


def test_the_scan_scope_is_not_empty():
    names = [name for name, _ in scoped_text_files()]
    for expected in ("db/migrations/0001_core_ingest.sql", "db/seeds/synthetic_seed.sql", "scripts/pg_local.sh",
                     "docs/iee505/REQUIREMENTS.md", "src/estuary_intelligence/pg/store.py", "pyproject.toml",
                     "tests/pg/test_repo_hygiene.py"):
        assert expected in names
    assert len(names) >= 30


# --------------------------------------------------------------------------- AC-24: credentials

# Each pattern is written so that this file does not match itself.
_URL_WITH_PASSWORD = re.compile(r"[a-z][a-z0-9+.\-]*://([^\s/:@'\"`<>{}]+):([^\s/@'\"`]+)@", re.IGNORECASE)
# Names that hold a secret: any case for the explicit words, upper case for *_KEY / *_TOKEN / *_SECRET
# (so a data field such as ``record_key`` is not one).
_SECRET_NAME = (r"(?:[A-Za-z0-9_\-]*(?i:api[_\-]?key|apikey|secret|token|passw(?:or)?d|access[_\-]?key|private[_\-]?key)"
                r"|[A-Z0-9_]*(?:_KEY|_TOKEN|_SECRET))")
_SECRET_ASSIGNMENT = re.compile(r"(?<![A-Za-z0-9_])(" + _SECRET_NAME + r")[\"']?\s*[:=]\s*[\"']?([A-Za-z0-9_+/=.\-]{16,})")
_AUTH_HEADER = re.compile(r"\bauthorization[\"']?\s*[:=]\s*[\"']?\s*((?:bearer|basic|api-key|token)\s+)?([A-Za-z0-9_+/=.\-]{8,})",
                          re.IGNORECASE)
_PRIVATE_KEY = re.compile("-{5}BEGIN" + r"[A-Z ]*PRIVATE KEY-{5}")
_PLANET_KEY = re.compile(r"\bPLAK[0-9a-f]{32}\b")
_AWS_KEY = re.compile(r"\bAKIA[0-9A-Z]{16}\b")

# Narrow allowlist. A value passes only if it is visibly not a secret:
#   * it says SYNTHETIC (the label every fabricated test value carries),
#   * or it is a placeholder / variable reference, not a literal.
_PLACEHOLDER = re.compile(r"^(?:\$\{?[A-Za-z_]\w*\}?|<[^>]*>?|\*+|x+|REDACTED|password|PASSWORD|\.\.\.|…)$")


def _is_labelled_or_placeholder(value: str) -> bool:
    return "SYNTHETIC" in value.upper() or bool(_PLACEHOLDER.match(value)) or value.startswith("{")


def _code_reference(value: str, line: str) -> bool:
    """The right-hand side is code, not a literal: an unquoted lower-case name or dotted call
    (``os.environ.get``), or an unquoted UPPER_CASE constant. Mixed case with digits is a literal."""
    if re.search(r"[\"']" + re.escape(value), line):
        return False
    return bool(re.fullmatch(r"[a-z_][a-z0-9_.]*|[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+", value))


def credential_findings(name: str, text: str) -> list[str]:
    """``file:line: what`` for every credential-looking string. Values are never included."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        where = f"{name}:{number}"
        for match in _URL_WITH_PASSWORD.finditer(line):
            if not _is_labelled_or_placeholder(match.group(2)):
                found.append(f"{where}: connection string with a password")
        for match in _SECRET_ASSIGNMENT.finditer(line):
            value = match.group(2)
            if not (_is_labelled_or_placeholder(value) or _code_reference(value, line)):
                found.append(f"{where}: key-like value assigned to {match.group(1)}")
        for match in _AUTH_HEADER.finditer(line):
            value = match.group(2)
            if not (_is_labelled_or_placeholder(value) or _code_reference(value, line)):
                found.append(f"{where}: Authorization header with a value")
        if _PRIVATE_KEY.search(line):
            found.append(f"{where}: private key block")
        if _PLANET_KEY.search(line) or _AWS_KEY.search(line):
            found.append(f"{where}: provider key format")
    return found


def test_no_credential_pattern_in_the_files_added_on_this_branch():
    """AC-24: connection strings with a password, key-like assignments, Authorization headers, private keys."""
    findings = [item for name, text in scoped_text_files() for item in credential_findings(name, text)]
    assert findings == []


def test_the_credential_scan_catches_what_it_is_meant_to():
    """The scanner itself, on SYNTHETIC strings assembled here (none is a real credential)."""
    fake = "Zx9" + "Qw7Lm2Pk4Vb6Nc8Hd0"                         # SYNTHETIC, assembled so no literal is scanned
    bad = [
        "CEI_DATABASE_URL=postgresql://cei:" + fake + "@db.example.invalid:5432/cei",
        "PLANET_API_KEY = '" + fake + "'",
        'export USGS_API_KEY="' + fake + '"',
        "api_key: " + fake,
        "Authorization: Bearer " + fake,
        "headers = {'Authorization': 'api-key " + fake + "'}",
        "-----BEGIN" + " RSA PRIVATE KEY-----",
        "key = PLAK" + "0123456789abcdef" * 2,
    ]
    for line in bad:
        assert credential_findings("synthetic", line), line
    good = [
        'export CEI_DATABASE_URL="$(scripts/pg_local.sh url)"',
        "postgresql://cei@127.0.0.1:55432/cei",
        "postgresql://user:<password>@host:5432/db",
        "url = f'postgresql://cei:{password}@127.0.0.1:1/cei'",
        "SYNTHETIC_SECRET = 'SYNTHETIC-NOT-A-KEY-0123456789'",
        "api_key = os.environ.get('PL_API_KEY', '')",
        "KEY_VARIABLES = ('PLANET_API_KEY', 'PL_API_KEY')",
        '"record_key": "usgs_instantaneous_discharge", "matched_timestamp_utc": "2026-07-03T19:15:00Z"',
        "Authentication: none. The header `Authorization` is not sent.",
    ]
    for line in good:
        assert credential_findings("synthetic", line) == [], line
    assert not any(fake in item for line in bad for item in credential_findings("synthetic", line))


SECRET_ENV_NAMES = ("PLANET_API_KEY", "PL_API_KEY", "USGS_API_KEY")
DATABASE_ENV_NAMES = ("CEI_DATABASE_URL", "CEI_TEST_DATABASE_URL")


def _password_of(url: str) -> str | None:
    match = _URL_WITH_PASSWORD.search(url)
    if match:
        return match.group(2)
    match = re.search(r"\bpassword\s*=\s*('(?:[^'\\]|\\.)*'|\S+)", url)
    return match.group(1).strip("'") if match else None


def test_the_values_of_the_named_environment_variables_appear_in_no_file():
    """AC-24: the secret itself, if one is set in this environment. Names only are ever reported."""
    secrets = {name: os.environ[name] for name in SECRET_ENV_NAMES if len(os.environ.get(name, "")) >= 8}
    for name in DATABASE_ENV_NAMES:
        password = _password_of(os.environ.get(name, ""))
        if password and len(password) >= 4:
            secrets[f"the password in {name}"] = password
    if not secrets:
        pytest.skip("none of " + ", ".join(SECRET_ENV_NAMES + DATABASE_ENV_NAMES)
                    + " holds a secret in this environment (the local database uses trust authentication), "
                      "so there is no value to search for; the pattern scan above still ran")
    leaks = sorted({f"{path} contains the value of {name}" for path, text in scoped_text_files()
                    for name, value in secrets.items() if value in text})
    assert leaks == []


def test_the_local_run_script_sets_no_password_and_binds_to_loopback():
    text = (REPO_ROOT / "scripts" / "pg_local.sh").read_text(encoding="utf-8")
    assert "127.0.0.1" in text and "0.0.0.0" not in text and "listen_addresses='*'" not in text
    assert not re.search(r"PGPASSWORD\s*=\s*\S", text) and "--pwfile" not in text


# --------------------------------------------------------------------------- AC-25: imagery and Planet

RASTER_AND_ARCHIVE_SUFFIXES = (".tif", ".tiff", ".jp2", ".zip")
MORE_BINARY_SUFFIXES = (".geotiff", ".gtiff", ".vrt.gz", ".tar", ".tgz", ".tar.gz", ".7z", ".nc", ".h5", ".hdf", ".safe",
                        ".sqlite", ".dump")
PLANET_HOST = "api." + "planet" + ".com"                       # assembled: this file is in the scan
# Functions and modules that talk to the Planet API (src/estuary_intelligence/first_scene.py,
# pilot.py, search.py). ``run_first_scene`` is allowed only as a dry run (checked below).
PLANET_LIVE_NAMES = ("download_asset", "activate_asset", "search_catalog", "verify_subscription", "quick_search")
PLANET_LIVE_MODULES = ("estuary_intelligence.pilot", "estuary_intelligence.search")


def test_no_raster_or_archive_file_is_in_the_repository():
    """AC-25: nothing with a raster or archive suffix is tracked or about to be (whole repository)."""
    names = repository_files()
    assert len(names) > 100
    found = [n for n in names if n.lower().endswith(RASTER_AND_ARCHIVE_SUFFIXES)]
    assert found == []
    scoped = [n for n in names if n.startswith(SCOPE_PREFIXES) and n.lower().endswith(MORE_BINARY_SUFFIXES)]
    assert scoped == []
    # The only binary files this project added are the rendered diagrams.
    binary = [n for n in names if n.startswith(SCOPE_PREFIXES) and n not in dict(scoped_text_files())]
    assert all(n.startswith("docs/iee505/") and n.endswith(".png") for n in binary), binary


def _python_files(prefixes) -> list[tuple[str, str]]:
    return [(n, t) for n, t in scoped_text_files() if n.startswith(prefixes) and n.endswith(".py")]


def test_postgresql_package_and_its_tests_never_name_the_planet_api_host():
    hits = [name for name, text in scoped_text_files()
            if name.startswith(PG_CODE_PREFIXES + ("db/", "scripts/")) and PLANET_HOST in text.lower()]
    assert hits == []


def _imports(tree: ast.AST) -> set[str]:
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            module = ("." * node.level) + (node.module or "")
            names.add(module)
            names |= {f"{module}.{alias.name}" for alias in node.names}
    return names


def test_postgresql_package_and_its_tests_do_not_import_the_planet_download_path():
    """AC-25: no import of the live Planet functions or modules; the dry run is the only use of first_scene."""
    files = _python_files(PG_CODE_PREFIXES)
    assert len(files) >= 15
    problems = []
    for name, text in files:
        tree = ast.parse(text)
        imported = _imports(tree)
        for module in PLANET_LIVE_MODULES:
            if any(i == module or i.startswith(module + ".") for i in imported):
                problems.append(f"{name} imports {module}")
        if name != "tests/pg/test_repo_hygiene.py":
            for live in PLANET_LIVE_NAMES:
                if re.search(rf"\b{live}\b", text):
                    problems.append(f"{name} uses {live}")
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "run_first_scene":
                dry = [k for k in node.keywords if k.arg == "dry_run"]
                if not (dry and isinstance(dry[0].value, ast.Constant) and dry[0].value.value is True):
                    problems.append(f"{name}:{node.lineno} calls run_first_scene without dry_run=True")
                if any(k.arg == "api_key" for k in node.keywords):
                    problems.append(f"{name}:{node.lineno} passes an api_key to run_first_scene")
    assert problems == []


def test_the_postgresql_package_opens_no_network_connection_of_its_own():
    """The package talks to the database driver only; HTTP stays in the existing ingest fetcher."""
    network = ("requests", "urllib.request", "urllib3", "http.client", "httpx", "aiohttp", "socket", "ftplib",
               "planet", "boto3")
    problems = []
    for name, text in _python_files(("src/estuary_intelligence/pg/",)):
        imported = _imports(ast.parse(text))
        problems += [f"{name} imports {m}" for m in network
                     if any(i == m or i.startswith(m + ".") for i in imported)]
    # The API server uses the standard-library WSGI server; that is the only listener.
    assert problems == []
    script = (REPO_ROOT / "scripts" / "pg_local.sh").read_text(encoding="utf-8")
    assert not re.search(r"\b(curl|wget|nc|scp|rsync)\b", script)


_SIGNED_URL = re.compile(
    r"(X-Amz-(Signature|Credential|Security-Token)|[?&](sig|signature|token|sv|se|Expires|AWSAccessKeyId|"
    r"Key-Pair-Id|Policy)=)", re.IGNORECASE)


def test_no_signed_url_or_download_link_in_the_database_files():
    """AC-25: migrations and seed hold no signed URL, and no http(s) link at all besides none expected."""
    problems = []
    for name, text in scoped_text_files():
        if not name.startswith("db/"):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if _SIGNED_URL.search(line):
                problems.append(f"{name}:{number}: looks like a signed URL")
            for url in re.findall(r"https?://[^\s'\"<>)]+", line):
                host = url.split("//", 1)[1].split("/", 1)[0].lower()
                if not host.endswith((".invalid", ".example", ".test")) and host not in ("example.com", "example.org"):
                    problems.append(f"{name}:{number}: link to {host}")
    assert problems == []
    assert _SIGNED_URL.search("https://storage.example.invalid/a.tif?X-Amz-Signature=SYNTHETIC")
    assert _SIGNED_URL.search("https://example.invalid/asset?token=SYNTHETIC")


# --------------------------------------------------------------------------- AC-27: claim words

CLAIM_WORDS = re.compile(r"\b(turbidity|sediment\w*|plumes?|validated)\b", re.IGNORECASE)
# A sentence is a caveat, a prohibition or a negation when one of these is in it.
NEGATION = re.compile(
    r"\b(not|no|never|none|nothing|neither|nor|cannot|without|unvalidated|pending|until|refused|refuses?|"
    r"rejects?|rejected|prohibited|must\s+not|shall\s+not|does\s+not|out\s+of\s+scope|not\s+yet|proposal|"
    r"has\s+not\s+been|is\s+not|are\s+not|n't)\b|\bun-?validated\b", re.IGNORECASE)
# A heading or bold lead-in that makes the lines under it a list of exclusions.
EXCLUSION_CONTEXT = re.compile(r"out[\s-]+of[\s-]+scope|not\s+(in\s+scope|done|verified|validated|answerable|built)"
                               r"|what\s+(is|was|has)\s+not|limits|caveat|prohibited|never", re.IGNORECASE)
# Words that tie a sentence to the scene features (as opposed to an in-situ sensor variable).
FEATURE_TERMS = re.compile(r"\b(features?|prox(y|ies)|reflectance|ndwi|red[/\s-]green|scenes?|satellite|optical|"
                           r"imagery|pixels?)\b", re.IGNORECASE)
INLINE_CODE = re.compile(r"`[^`\n]*`")
# Reviewed exceptions: "validated" used for an input check on a timestamp, nothing to do with features.
#   docs/history/API_ACCESS.md  "validated by `provenance.acquisition_timestamp_utc`"
#   docs/iee505/DATA_MODEL.md  "(validated by **prov** `acquisition_timestamp_utc`)"
REVIEWED_PHRASES = [re.compile(r"validated by (\*\*prov\*\* )?`(provenance\.)?acquisition_timestamp_utc`")]


def _sentences(text: str) -> list[str]:
    return [part for part in re.split(r"(?<=[.!?])\s+|\s*;\s*|\s*\|\s*", text) if part.strip()]


def claim_findings(name: str, text: str, *, markdown: bool = True) -> list[str]:
    """Sentences that use a claim word affirmatively. See the rules in the comments above."""
    found, context, in_fence = [], "", False
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if markdown:
            if line.startswith("```"):
                in_fence = not in_fence
                continue
            heading = re.match(r"^(#{1,6}\s+.*|\*\*[^*]+\*\*:?)$", line)
            if heading and not in_fence:
                context = line
        if not CLAIM_WORDS.search(line):
            continue
        for phrase in REVIEWED_PHRASES:
            line = phrase.sub("", line)
        # A table row or line that names an in-situ sensor variable or provider field in code
        # (`turbidity`, `turbidity_ntu`) and says nothing about scene features is vocabulary.
        names_sensor_variable = (re.search(r"`[^`]*turbidity[^`]*`", line, re.IGNORECASE)
                                 and not FEATURE_TERMS.search(INLINE_CODE.sub("", line)))
        for sentence in _sentences(INLINE_CODE.sub("", line) if markdown and not in_fence else line):
            for match in CLAIM_WORDS.finditer(sentence):
                word = match.group(1).lower()
                if NEGATION.search(sentence):
                    continue
                if markdown and EXCLUSION_CONTEXT.search(context):
                    continue
                if word == "turbidity" and names_sensor_variable:
                    continue
                found.append(f"{name}:{number}: affirmative use of {word!r}: {sentence.strip()[:120]}")
    return found


def test_the_claim_scan_catches_a_claim_and_passes_a_caveat():
    """The scanner itself, on SYNTHETIC sentences written for this test."""
    claims = [
        "The red/green ratio measures turbidity in the estuary.",
        "Features show the plume reaching the bar on ebb tides.",
        "These are validated products.",
        "Median red reflectance tracks suspended sediment.",
        "| `median_red_reflectance_water` | turbidity proxy (`turbidity`) for each scene |",
    ]
    for sentence in claims:
        assert claim_findings("synthetic.md", sentence), sentence
    caveats = [
        "Unvalidated reflectance proxies. Not turbidity, not plume extent, not a result.",
        "No feature is described as a measurement of turbidity, sediment or plume extent.",
        "The features have not been validated against any in-situ measurement.",
        "| `63680` | turbidity | `turbidity` | `turbidity` |",
        "| `validation_status` | must be `unvalidated`; `validated` is refused by the schema |",
        "validation is pending on every record",
    ]
    for sentence in caveats:
        assert claim_findings("synthetic.md", sentence) == [], sentence
    listed = "**Out of scope**\n\n- A validated turbidity, sediment or plume product."
    assert claim_findings("synthetic.md", listed) == []
    assert claim_findings("synthetic.md", "## Results\n\n- A validated turbidity product.") != []


def test_deliverable_documents_make_no_affirmative_feature_claim():
    """AC-27 text scan over every document, the dated records too. A manual review is still required."""
    documents = [*sorted(DOCS.rglob("*.md")), *sorted(HISTORY.glob("*.md"))]
    assert len(documents) >= 5
    findings = []
    for path in documents:
        findings += claim_findings(path.relative_to(REPO_ROOT).as_posix(), path.read_text(encoding="utf-8"))
    assert findings == []


def test_seed_makes_no_affirmative_feature_claim():
    findings = []
    for path in sorted((REPO_ROOT / "db" / "seeds").glob("*.sql")):
        findings += claim_findings(path.relative_to(REPO_ROOT).as_posix(), path.read_text(encoding="utf-8"),
                                   markdown=False)
    assert findings == []


def _strings(node, path="$"):
    if isinstance(node, dict):
        for key, value in node.items():
            yield f"{path}.{key}", str(key)
            yield from _strings(value, f"{path}.{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _strings(value, f"{path}[{index}]")
    elif isinstance(node, str):
        yield path, node


def test_openapi_document_makes_no_affirmative_feature_claim():
    """AC-27 on the API contract: every key and every string of the OpenAPI document."""
    from estuary_intelligence.pg.api import openapi_document

    document = openapi_document()
    strings = list(_strings(document))
    assert len(strings) > 100
    findings = []
    for where, text in strings:
        # Variable names of in-situ sensors may appear as enum values or examples.
        if re.fullmatch(r"[a-z][a-z0-9_]*", text):
            continue
        if text == "/app/plume":                               # the address of a page, exactly; not a statement
            continue
        findings += claim_findings(f"openapi {where}", text, markdown=False)
    assert findings == []
    keys = {text for where, text in strings if where.endswith("." + text)}
    assert not [k for k in keys if CLAIM_WORDS.search(k.replace("_", " ")) and "unvalidated" not in k
                and k not in ("turbidity", "turbidity_ntu", "/app/plume")]


# A document "mentions features" when it names the feature table or record block, or speaks of
# scene / optical / derived features. (GeoJSON ``features[]`` and ``feature/`` branch names do not count.)
MENTIONS_SCENE_FEATURES = re.compile(
    r"scene_feature|\br\.features\b|\b(scene|optical|derived|stored|reflectance)\s+features?\b"
    r"|\bfeatures?\s+(row|rows|value|values|set|sets|table|columns?)\b|\bfeatures\s+are\b", re.IGNORECASE)
UNVALIDATED_STATEMENT = re.compile(r"\bunvalidated\b[^.\n]{0,80}\bprox(y|ies)\b|\bprox(y|ies)\b[^.\n]{0,80}\bunvalidated\b",
                                   re.IGNORECASE)


def _documents_that_mention_features() -> list[Path]:
    return [path for path in [*sorted(DOCS.rglob("*.md")), *sorted(HISTORY.glob("*.md"))]
            if MENTIONS_SCENE_FEATURES.search(path.read_text(encoding="utf-8"))]


def test_the_feature_mention_rule_finds_the_documents_it_should():
    names = {path.name for path in _documents_that_mention_features()}
    assert {"DATA_MODEL.md", "REQUIREMENTS.md", "API_REFERENCE.md"} <= names


def test_every_document_that_mentions_features_says_they_are_unvalidated():
    """NFR-07, second sentence: the unvalidated-proxy statement is in each such document.

    One test over all documents (not one per file), so adding a document does not change the test count.
    """
    documents = _documents_that_mention_features()
    assert len(documents) >= 3
    missing = [path.name for path in documents
               if not UNVALIDATED_STATEMENT.search(path.read_text(encoding="utf-8"))]
    assert missing == [], f"these mention scene features but never say they are unvalidated proxies: {missing}"


PRODUCT_WORDS = re.compile(r"\b(turbidity|sediment\w*|plumes?)\b", re.IGNORECASE)
VALIDATED_PRODUCT = re.compile(r"\bvalidated\b.*\b(features?|products?|prox(y|ies)|reflectance|scenes?)\b"
                               r"|\b(features?|products?|prox(y|ies)|reflectance|scenes?)\b.*\bvalidated\b", re.IGNORECASE)


def test_no_test_name_in_the_postgresql_tests_names_a_derived_product():
    """NFR-07 "test name": no test is named as if a feature were a water-quality or checked product.

    ``..._arguments_are_validated`` (input checking) is not such a name; ``validated`` counts only
    next to feature / product / proxy / reflectance / scene.
    """
    names = [(name, match) for name, text in _python_files(("tests/pg/",))
             for match in re.findall(r"^def (test_\w+)", text, re.MULTILINE)]
    assert len(names) > 100
    bad = []
    for name, test in names:
        words = test.replace("_", " ")
        if (PRODUCT_WORDS.search(words) or VALIDATED_PRODUCT.search(words)) and not NEGATION.search(words):
            bad.append(f"{name}::{test}")
    assert bad == []
    assert VALIDATED_PRODUCT.search("test features are validated") and PRODUCT_WORDS.search("test plume extent")


# --------------------------------------------------------------------------- AC-29: traceability

REQUIREMENTS = DOCS / "REQUIREMENTS.md"
TRACEABILITY = DOCS / "TRACEABILITY.md"
NODE_ID = re.compile(r"`(tests/[\w/]+\.py)::(test_\w+)(?:\[[^`]*\])?`")


def _requirement_ids(kind: str) -> list[str]:
    """IDs defined in REQUIREMENTS.md: a table row whose first cell is the ID."""
    return re.findall(rf"^\|\s*({kind}-\d+)\s*\|", REQUIREMENTS.read_text(encoding="utf-8"), re.MULTILINE)


def _rows(path: Path, kind: str) -> dict[str, str]:
    rows = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(rf"^\|\s*({kind}-\d+)\s*\|", line)
        if match:
            assert match.group(1) not in rows, f"{path.name} has two rows for {match.group(1)}"
            rows[match.group(1)] = line
    return rows


def _test_functions(relative: str) -> set[str]:
    path = REPO_ROOT / relative
    if not path.is_file():
        return set()
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {node.name for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


def test_requirements_define_the_expected_id_ranges():
    assert _requirement_ids("FR") == [f"FR-{n:02d}" for n in range(1, 40)]
    assert _requirement_ids("NFR") == [f"NFR-{n:02d}" for n in range(1, 13)]
    assert _requirement_ids("AC") == [f"AC-{n:02d}" for n in range(1, 38)]


def test_traceability_matrix_has_one_row_for_every_requirement():
    """AC-29: every FR and NFR in REQUIREMENTS.md has exactly one row, with a design element and a check."""
    for kind in ("FR", "NFR"):
        rows = _rows(TRACEABILITY, kind)
        assert sorted(rows) == sorted(_requirement_ids(kind))
        for requirement, line in rows.items():
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            assert len(cells) == 6, f"{requirement}: expected 6 cells, found {len(cells)}"
            _, text, design, tests, criteria, status = cells
            assert text and design and status, requirement
            assert "`" in design, f"{requirement}: the design element names no file or object"
            assert NODE_ID.search(tests) or re.search(r"\bmanual\b", tests, re.IGNORECASE), \
                f"{requirement}: neither a test nor a manual check is named"
            assert re.search(r"\bAC-\d\d\b", criteria) or criteria == "—", requirement


def test_the_matrix_names_a_check_for_every_acceptance_criterion():
    """AC-29: section 3 of the matrix has one row per criterion, with a test or the words of a manual check."""
    rows = _rows(TRACEABILITY, "AC")
    assert sorted(rows) == sorted(_requirement_ids("AC"))
    for criterion, line in rows.items():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        assert len(cells) == 3, f"{criterion}: expected 3 cells, found {len(cells)}"
        assert NODE_ID.search(cells[2]) or cells[2].startswith("Manual"), criterion


def test_every_acceptance_criterion_covers_known_requirements_and_every_requirement_has_one():
    """Each FR and NFR is named by at least one criterion in REQUIREMENTS.md section 7."""
    covered = set()
    for criterion, line in _rows(REQUIREMENTS, "AC").items():
        named = set(re.findall(r"\bN?FR-\d+\b", line.strip().strip("|").split("|")[-1]))
        assert named, criterion
        covered |= named
    assert covered == set(_requirement_ids("FR")) | set(_requirement_ids("NFR"))


def test_every_test_cited_in_the_documents_exists():
    """AC-29: each ``tests/...py::test_name`` cited is a test function in that file.

    The dated records are left out: a test they name may have been renamed since.
    """
    assert len(set(NODE_ID.findall(TRACEABILITY.read_text(encoding="utf-8")))) >= 30
    missing = [f"{document.name}: {path}::{name}" for document in sorted(DOCS.glob("*.md"))
               for path, name in sorted(set(NODE_ID.findall(document.read_text(encoding="utf-8"))))
               if name not in _test_functions(path)]
    assert missing == []


def test_acceptance_criteria_cited_in_the_matrix_exist():
    known = set(_requirement_ids("AC"))
    cited = set(re.findall(r"\bAC-\d+\b", TRACEABILITY.read_text(encoding="utf-8")))
    assert cited <= known and len(cited) >= 25


# --------------------------------------------------------------------------- the set of documents

GRADED = {"README.md", "REQUIREMENTS.md", "DATA_MODEL.md", "ARCHITECTURE.md", "API_REFERENCE.md", "TRACEABILITY.md",
          "TEST_RESULTS.md", "REPORT_DRAFT.md", "DEMO.md"}
APPENDIX = "working-papers/COLUMN_DICTIONARY.md"
# A file named in the text: a Markdown link target, or a path in backticks that ends in a known suffix.
_LINK = re.compile(r"\]\((?!https?://|#)([^)#\s]+)(?:#[^)]*)?\)")
_NAMED_DOCUMENT = re.compile(r"`((?:[\w.\-]+/)*[\w.\-]+\.(?:md|mmd))`")


def test_the_documents_to_grade_are_a_small_fixed_set():
    """Beside them stands the appendix of the data model. Adding a page here is a decision, so it changes this test."""
    assert {path.relative_to(DOCS).as_posix() for path in DOCS.rglob("*.md")} == GRADED | {APPENDIX}


def test_every_record_in_the_history_says_first_that_it_is_a_dated_record():
    papers = sorted(HISTORY.glob("*.md"))
    assert len(papers) >= 5
    for path in papers:
        first = path.read_text(encoding="utf-8").splitlines()[0]
        assert first.startswith("> **Working paper"), path.name
        assert re.search(r"\b20\d\d-\d\d-\d\d\b", first), path.name
        assert "kept as a record and not updated" in first, path.name


def test_every_document_named_in_the_graded_documents_exists():
    """A link is read from the document's own folder; a name in backticks from there or from the repository root."""
    missing = []
    for path in sorted(DOCS.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        missing += [f"{path.name}: {name}" for name in _LINK.findall(text) if not (DOCS / name).exists()]
        missing += [f"{path.name}: {name}" for name in _NAMED_DOCUMENT.findall(text)
                    if not (DOCS / name).exists() and not (REPO_ROOT / name).exists()]
    assert missing == []


# --------------------------------------------------------------------------- NFR-09: no database

INNER_RUN_ENV = "CEI_HYGIENE_INNER_RUN"


@pytest.mark.skipif(os.environ.get(INNER_RUN_ENV) == "1", reason="inner run of the no-database check itself")
def test_database_tests_skip_with_a_reason_when_no_server_is_reachable():
    """NFR-09: ``tests/pg`` in a child process with the database URL pointing at a closed port.

    Nothing may error or fail; the database tests are skipped and each skip names the cause.
    Without the driver every skip names the driver instead, so there is no server case to check.
    """
    pytest.importorskip("psycopg", reason="psycopg is not installed (pip install '.[pg]')")
    env = {**os.environ, "CEI_TEST_DATABASE_URL": "postgresql://cei@127.0.0.1:1/postgres?connect_timeout=2",
           INNER_RUN_ENV: "1"}
    env.pop("CEI_DATABASE_URL", None)
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/pg", "-q", "-rs", "-p", "no:cacheprovider", "--no-header"],
        cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=600)
    output = done.stdout + done.stderr
    summary = output.strip().splitlines()[-1]
    assert done.returncode == 0, output[-3000:]
    counts = {word: int(number) for number, word in re.findall(r"(\d+) (passed|skipped|failed|errors?|xfailed|xpassed)",
                                                               summary)}
    assert counts.get("failed", 0) == 0 and counts.get("error", 0) == 0 and counts.get("errors", 0) == 0
    assert counts.get("skipped", 0) >= 150 and counts.get("passed", 0) >= 50
    reasons = [line for line in output.splitlines() if line.startswith("SKIPPED")]
    database_reasons = [line for line in reasons if "no PostgreSQL server reachable" in line]
    assert database_reasons, "no skip names the unreachable database"
    other = [line for line in reasons if "no PostgreSQL server reachable" not in line and "inner run" not in line
             and "holds a secret in this environment" not in line]
    assert other == [], other
    assert all("scripts/pg_local.sh start" in line for line in database_reasons)
    assert "127.0.0.1:1" in "".join(database_reasons) or "local default" in "".join(database_reasons)
