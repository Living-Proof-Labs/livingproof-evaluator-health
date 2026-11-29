# SPDX-License-Identifier: Apache-2.0
"""Opt-in Health grading; existing source fixture with synthetic trace mutations."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
from jsonschema import Draft202012Validator

from livingproof_evaluator_health.grading import results
from test_implementation_descriptor import errors, registry


@pytest.fixture
def evidence(tmp_path):
    root = tmp_path / "evidence"
    shutil.copytree(Path(__file__).parent / "fixtures/height-criterion", root)
    return root / "manifest.json"


def change_trace(path, change):
    manifest = json.loads(path.read_bytes())
    entry = manifest["trials"]["results"][0]
    target = path.parent / entry["path"]
    observation = json.loads(target.read_bytes())
    change(observation)
    target.write_text(json.dumps(observation))
    entry["sha256"] = hashlib.sha256(target.read_bytes()).hexdigest()
    path.write_text(json.dumps(manifest))


@pytest.mark.parametrize("height,verdict", [(0.49, "PASS"), (0.5, "PASS"), (0.51, "PASS")])
def test_wiring_does_not_grade_posture(evidence, height, verdict):
    change_trace(evidence, lambda o: [row.__setitem__(3, height) for row in o["trace"]["samples"]])
    (result,) = results(evidence)
    assert result["evaluator"]["id"] == "livingproof-health"
    assert result["evaluator"]["display_name"] == "Health"
    assert result["scenario"]["steps"][0]["verdict"] == verdict
    assert errors("evaluator-result.schema.json", result) == []
    assert "advisory" not in result


def test_interior_dip_is_not_a_wiring_condition(evidence):
    change_trace(evidence, lambda o: o["trace"]["samples"][1].__setitem__(3, 0.4))
    assert results(evidence)[0]["scenario"]["steps"][0]["verdict"] == "PASS"


@pytest.mark.parametrize("fault", ["missing", "tamper", "unknown", "duplicate"])
def test_refusal_before_output(evidence, tmp_path, fault):
    manifest = json.loads(evidence.read_bytes())
    target = evidence.parent / manifest["trials"]["results"][0]["path"]
    if fault == "missing":
        target.unlink()
    elif fault == "tamper":
        target.write_text("{}")
    elif fault == "duplicate":
        manifest["trials"]["results"] *= 2
        evidence.write_text(json.dumps(manifest))
    else:
        manifest["lock"]["content"]["releases"]["specs"]["commit"] = "a" * 40
        evidence.write_text(json.dumps(manifest))
    out = tmp_path / "result"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "livingproof_evaluator_health.grading",
            str(evidence),
            "--out",
            str(out),
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 2, proc.stderr
    assert not out.exists()


def test_descriptor_and_default_preserved():
    root = Path(__file__).parents[1]
    descriptor = json.loads((root / "livingproof-grading.json").read_bytes())
    assert descriptor["grading"] == "robot"
    assert descriptor["arguments"][-1] == "{result_dir}"
    assert descriptor["kind"] == "scenario"
    schema_path = root / "tests/fixtures/native-grading-implementation.schema.json"
    schema = json.loads(schema_path.read_bytes())
    assert hashlib.sha256(schema_path.read_bytes()).hexdigest() == (
        "8398b683102a5fa10bdc786c1f48fda128a89a54e790b735fe6725c5d8ed4994"
    )
    Draft202012Validator(schema, registry=registry()).validate(descriptor)
    assert json.loads((root / "livingproof-evaluator.json").read_bytes())["kind"] == "advisory"
