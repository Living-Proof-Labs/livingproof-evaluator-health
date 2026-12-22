# SPDX-License-Identifier: Apache-2.0
"""Check the published descriptor against installed Evaluator schemas, offline."""

import json
import re
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from livingproof_evaluator_schema import SCHEMA_ROOT
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[1]
DESCRIPTOR = ROOT / "livingproof-evaluator.json"
README = ROOT / "README.md"
DESCRIPTOR_LINE = "Living-Proof-Labs/livingproof-evaluator-health@<tag>/livingproof-evaluator.json"
PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
FIXED = {"evidence_manifest", "media_dir", "result_dir"}


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def descriptor():
    return load(DESCRIPTOR)


def installed_schema(name):
    return load(SCHEMA_ROOT / name)


def registry():
    resources = []
    for path in sorted(
        path for path in SCHEMA_ROOT.iterdir() if path.name.endswith(".schema.json")
    ):
        contents = json.loads(path.read_text(encoding="utf-8"))
        resources.append((contents["$id"], Resource.from_contents(contents)))
    return Registry().with_resources(resources)


def validator(name):
    schema = installed_schema(name)
    return Draft202012Validator(schema, registry=registry())


def errors(name, instance):
    return list(validator(name).iter_errors(instance))


def test_descriptor_fields():
    document = descriptor()
    assert document["format"] == "livingproof-evaluator-implementation/2"
    assert document["id"] == "livingproof-health"
    assert "kind" not in document
    assert document["grading"] == "none"
    assert document["result"] == "livingproof-evaluator-result/2.0.0"
    assert document["package"] == {"name": "livingproof-evaluator-health"}
    assert document["runtime"] == {"python": "3.12"}
    assert document["entrypoint"] == {"module": "livingproof_evaluator_health"}
    assert document["exit_codes"] == {"0": "result", "2": "refused"}


def test_arguments_use_only_fixed_placeholders():
    arguments = descriptor()["arguments"]
    assert arguments == [
        "{evidence_manifest}",
        {"if": "media_dir", "then": ["--media", "{media_dir}"]},
        "--out",
        "{result_dir}",
    ]
    top_level = set()
    conditional = {}
    for item in arguments:
        if isinstance(item, str):
            top_level.update(PLACEHOLDER.findall(item))
            continue
        assert set(item) == {"if", "then"}
        found = set()
        for part in item["then"]:
            found.update(PLACEHOLDER.findall(part))
        conditional[item["if"]] = found
    assert top_level <= {"evidence_manifest", "result_dir"}
    assert "evidence_manifest" in top_level and "result_dir" in top_level
    assert "media_dir" not in top_level
    assert conditional == {"media_dir": {"media_dir"}}
    used = top_level | set().union(*conditional.values())
    assert used <= FIXED


def test_exit_2_is_refused():
    document = descriptor()
    assert errors("implementation.schema.json", document) == []
    assert document["exit_codes"].get("2") == "refused"


def test_descriptor_matches_installed_schema():
    assert errors("implementation.schema.json", descriptor()) == []
    extra = {**descriptor(), "note": "not in the schema"}
    assert errors("implementation.schema.json", extra)


def test_legacy_schema_copies_stay_removed():
    assert not (ROOT / "tests" / "fixtures" / "evaluator-schema").exists()
    for name in ("scenario", "integrity"):
        assert not (SCHEMA_ROOT / name).is_dir()


def test_readme_names_the_descriptor_line():
    text = README.read_text(encoding="utf-8")
    matches = [line for line in text.splitlines() if DESCRIPTOR_LINE in line]
    assert matches
    assert "livingproof-evaluator.json" in matches[0]


SHIPPED_DESCRIPTOR = "livingproof_evaluator_health/livingproof-evaluator.json"


@pytest.fixture(scope="module")
def distributions(tmp_path_factory):
    """Build the sdist and the wheel from it, as the release does."""
    uv = shutil.which("uv")
    if uv is None:
        pytest.fail("uv is required to build the candidate distributions")
    out = tmp_path_factory.mktemp("dist")
    subprocess.run(
        [uv, "build", "--out-dir", str(out)],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )
    (sdist,) = out.glob("*.tar.gz")
    (wheel,) = out.glob("*.whl")
    return sdist, wheel


def test_wheel_ships_implementation_descriptor(distributions):
    _, wheel = distributions
    with zipfile.ZipFile(wheel) as archive:
        assert SHIPPED_DESCRIPTOR in archive.namelist()
        shipped = archive.read(SHIPPED_DESCRIPTOR)
    assert json.loads(shipped) == descriptor()
    assert shipped == DESCRIPTOR.read_bytes()


def test_sdist_carries_implementation_descriptor_for_the_wheel_build(distributions):
    sdist, _ = distributions
    with tarfile.open(sdist, "r:gz") as archive:
        members = [
            name for name in archive.getnames() if name.endswith("/livingproof-evaluator.json")
        ]
        assert len(members) == 1, members
        shipped = archive.extractfile(members[0]).read()
    assert shipped == DESCRIPTOR.read_bytes()
