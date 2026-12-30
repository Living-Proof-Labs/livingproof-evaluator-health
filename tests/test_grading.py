# SPDX-License-Identifier: Apache-2.0
"""Graded Health verdicts (#419), replayed from recorded release-qualification runs.

Fixtures under tests/fixtures/grading are recorded runs copied unchanged from the
published release-qualification reports: both Booster T1 watertight-doorway falls
(MuJoCo and Gazebo), the Unitree Go1 watertight-doorway contacts, a nominal T1
walking run, a G1 run whose shins brush the floor, and a mock run without posture.
See PROVENANCE.json beside them.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from test_advisory import schema_errors
from test_current_manifest import _make_run, _make_sim_msg

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures" / "grading"


def run_health(manifest: Path, out: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "livingproof_evaluator_health",
            str(manifest),
            "--out",
            str(out),
            *extra,
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def evaluate_fixture(tmp_path: Path, name: str, *extra: str) -> tuple[dict, dict]:
    run = tmp_path / name
    shutil.copytree(FIXTURES / name, run)
    out = tmp_path / f"{name}-out"
    proc = run_health(run / "evidence-manifest" / "manifest.json", out, *extra)
    assert proc.returncode == 0, proc.stderr
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    health = json.loads((out / "health.json").read_text(encoding="utf-8"))
    assert schema_errors(result) == []
    return result, health


@pytest.mark.parametrize(
    ("name", "kind", "item"),
    [
        ("t1-mujoco-watertight-doorway", "tilted", "upright"),
        ("t1-gazebo-watertight-doorway", "non_foot_obstacle_contact", "contacts"),
    ],
)
def test_t1_watertight_doorway_falls_are_health_fail(tmp_path, name, kind, item):
    result, health = evaluate_fixture(tmp_path, name)
    assert result["scenario"]["verdict"] == "FAIL"
    assert "advisory" not in result
    trial = health["grading"]["trials"][0]
    assert trial["verdict"] == "FAIL"
    kinds = {f["kind"] for f in trial["failures"]}
    assert {"fallen", "tilted"} <= kinds
    first = trial["failures"][0]
    assert (first["kind"], first["item"]) == (kind, item)
    assert first["time_s"] is not None
    fallen = next(f for f in trial["failures"] if f["kind"] == "fallen")
    assert fallen["threshold"] == 0.44 and fallen["value"] < 0.44
    tilted = next(f for f in trial["failures"] if f["kind"] == "tilted")
    assert tilted["threshold"] == 45.0 and tilted["peak"] > 100
    verdict_findings = [f for f in result["descriptor"]["findings"] if f["tier"] == "verdict"]
    assert verdict_findings and all("time" in f for f in verdict_findings)
    assert "Health FAIL" in result["scenario"]["summary"]


def test_go1_watertight_doorway_hip_contacts_on_the_coaming_fail(tmp_path):
    result, health = evaluate_fixture(tmp_path, "go1-gazebo-watertight-doorway")
    assert result["scenario"]["verdict"] == "FAIL"
    trial = health["grading"]["trials"][0]
    assert [f["kind"] for f in trial["failures"]] == ["non_foot_obstacle_contact"]
    failure = trial["failures"][0]
    assert failure["surface"] == "coaming"
    assert failure["body"].startswith(("FL_hip", "FR_hip"))
    assert failure["time_s"] == pytest.approx(4.42, abs=0.05)
    # The Go1 stayed upright: the failure is the non-foot contact, not a fall.
    assert {c["item"]: c["outcome"] for c in trial["checks"]}["upright.fall"] == "passed"


def test_nominal_walking_run_is_health_pass(tmp_path):
    result, health = evaluate_fixture(tmp_path, "t1-mujoco-doorway-90cm-nominal")
    assert result["scenario"]["verdict"] == "PASS"
    trial = health["grading"]["trials"][0]
    assert trial["failures"] == [] and trial["not_graded_reasons"] == []
    assert "success_copy" in result["descriptor"]
    # Hardware telemetry absent in simulation does not fail Health.
    assert {"torque", "current", "temperature", "battery"} <= {
        n["id"] for n in health["trials"][0]["not_recorded"]
    }


def test_g1_shin_contact_with_the_floor_is_attention_not_fail(tmp_path):
    result, health = evaluate_fixture(tmp_path, "g1-mujoco-walk-corner-left")
    assert result["scenario"]["verdict"] == "PASS"
    trial = health["grading"]["trials"][0]
    assert trial["attention"], "shin contact with the floor should be recorded as attention"
    assert all(a["kind"] == "non_foot_walking_surface_contact" for a in trial["attention"])
    assert any("shin" in a["body"] for a in trial["attention"])


def test_missing_posture_is_inconclusive_not_pass(tmp_path):
    result, health = evaluate_fixture(tmp_path, "mock-missing-posture")
    assert result["scenario"]["verdict"] == "INCONCLUSIVE"
    reasons = health["grading"]["trials"][0]["not_graded_reasons"]
    assert "base height not recorded" in reasons


@pytest.mark.parametrize(
    ("name", "verdict", "text"),
    [
        (
            "t1-mujoco-watertight-doorway",
            "FAIL",
            "Health FAIL: body tilt 46.58 deg above the maximum upright tilt 45 deg",
        ),
        ("t1-gazebo-watertight-doorway", "FAIL", "Health FAIL: non-foot body"),
        (
            "go1-gazebo-watertight-doorway",
            "FAIL",
            "Health FAIL: non-foot body FL_hip_geom_1 touching world surface coaming",
        ),
        (
            "mock-missing-posture",
            "INCONCLUSIVE",
            "Health INCONCLUSIVE: base height not recorded; orientation (tilt) not recorded.",
        ),
    ],
)
def test_verdict_finding_is_first_on_fail_and_inconclusive(tmp_path, name, verdict, text):
    result, _health = evaluate_fixture(tmp_path, name)
    assert result["scenario"]["verdict"] == verdict
    findings = result["descriptor"]["findings"]
    assert findings[0]["tier"] == "verdict"
    assert findings[0]["text"].startswith(text)
    tiers = [finding.get("tier") for finding in findings]
    first_other = next((i for i, tier in enumerate(tiers) if tier != "verdict"), len(tiers))
    assert all(tier != "verdict" for tier in tiers[first_other:])


def test_advisory_mode_is_an_explicit_opt_in(tmp_path):
    result, health = evaluate_fixture(tmp_path, "t1-mujoco-watertight-doorway", "--advisory")
    assert "scenario" not in result
    assert "advisory" in result
    assert health["grading"]["mode"] == "advisory"
    assert health["dynamic_health"]["participation"] == "advisory"
    graded_result, graded_health = evaluate_fixture(
        tmp_path / "graded", "t1-mujoco-watertight-doorway"
    )
    assert graded_health["dynamic_health"]["participation"] == "grading"
    assert graded_health["grading"]["mode"] == "graded"
    assert graded_result["scenario"]["verdict"] == "FAIL"


def _synthetic(tmp_path: Path, name: str, msgs, parameters=None) -> tuple[dict, dict]:
    manifest = _make_run(
        tmp_path / name, run_id="g1-mujoco-walk-hallway", parameters=parameters, sim_msgs=msgs
    )
    out = tmp_path / f"{name}-out"
    proc = run_health(manifest, out)
    assert proc.returncode == 0, proc.stderr
    return (
        json.loads((out / "result.json").read_text(encoding="utf-8")),
        json.loads((out / "health.json").read_text(encoding="utf-8")),
    )


def test_tilt_above_limit_fails_even_when_base_height_stays_above_threshold(tmp_path):
    msgs = [
        (0, _make_sim_msg(0, 0.0, z=0.74)),
        (100_000_000, _make_sim_msg(1, 0.1, z=0.70, pitch_deg=60.0)),
        (200_000_000, _make_sim_msg(2, 0.2, z=0.72)),
    ]
    result, health = _synthetic(tmp_path, "tilt", msgs)
    assert result["scenario"]["verdict"] == "FAIL"
    failure = health["grading"]["trials"][0]["failures"][0]
    assert failure["kind"] == "tilted" and failure["time_s"] == pytest.approx(0.1)
    assert failure["threshold"] == 45.0


def test_missing_orientation_is_inconclusive(tmp_path):
    msgs = []
    for step in range(3):
        msg = _make_sim_msg(step, step * 0.02, z=0.74, include_sensors=False)
        del msg["values"]["base_pose"]["orientation"]
        msgs.append((step * 20_000_000, msg))
    result, health = _synthetic(tmp_path, "no-orientation", msgs)
    assert result["scenario"]["verdict"] == "INCONCLUSIVE"
    assert "orientation (tilt) not recorded" in health["grading"]["trials"][0]["not_graded_reasons"]


def test_stale_posture_samples_are_inconclusive(tmp_path):
    msgs = [
        (0, _make_sim_msg(0, 0.0, z=0.74)),
        (20_000_000, _make_sim_msg(1, 0.02, z=0.74)),
        (5_000_000_000, _make_sim_msg(2, 5.0, z=0.74)),
    ]
    result, health = _synthetic(tmp_path, "stale", msgs)
    assert result["scenario"]["verdict"] == "INCONCLUSIVE"
    assert any("stale" in r for r in health["grading"]["trials"][0]["not_graded_reasons"])


def test_undeclared_fall_threshold_is_inconclusive(tmp_path):
    msgs = [(i * 20_000_000, _make_sim_msg(i, i * 0.02, z=0.74)) for i in range(3)]
    result, health = _synthetic(tmp_path, "no-threshold", msgs, parameters={"command_speed": 0.5})
    assert result["scenario"]["verdict"] == "INCONCLUSIVE"
    assert "fall base height not declared" in health["grading"]["trials"][0]["not_graded_reasons"]


def _verifier_run(tmp_path: Path, health_args: list[str]) -> dict:
    pytest.importorskip("livingproof_verifier")
    mock = (
        Path(pytest.importorskip("livingproof_evaluator_mock").__file__).parent
        / "descriptors"
        / "mock-evaluator-pass.json"
    )
    health = json.loads((ROOT / "livingproof-evaluator.json").read_text(encoding="utf-8"))
    health["arguments"] = [*health["arguments"], *health_args]
    health_descriptor = tmp_path / "health-descriptor.json"
    health_descriptor.write_text(json.dumps(health), encoding="utf-8")
    config = tmp_path / "verifier.json"
    config.write_text(
        json.dumps(
            {
                "format": "livingproof-verifier-config/2.0.0",
                "trial": {
                    "name": "health-grading-mock",
                    "world": {"id": "hallway-open", "version": "0.2.0"},
                    "duration_s": 0.2,
                },
                "evaluators": [{"descriptor": str(mock)}, {"descriptor": str(health_descriptor)}],
            }
        ),
        encoding="utf-8",
    )
    results = tmp_path / "results"
    proc = subprocess.run(
        [
            str(Path(sys.executable).with_name("livingproof-verifier")),
            "run",
            "--config",
            str(config),
            "--robot",
            "mock",
            "--sim",
            "mock",
            "--output",
            str(results),
            "--no-media",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    (run_json,) = (results / "runs").glob("*/run.json")
    return json.loads(run_json.read_text(encoding="utf-8"))


def test_graded_health_verdict_is_folded_into_the_run_verdict(tmp_path):
    run = _verifier_run(tmp_path, [])
    entries = {e["id"]: e for e in run["evaluators"]}
    assert entries["mock-evaluator-pass"]["verdict"] == "PASS"
    health = entries["livingproof-health"]
    assert "participation" not in health
    # The mock trial records no posture: graded Health is INCONCLUSIVE, never a healthy PASS,
    # and it counts toward the run verdict.
    assert health["verdict"] == "INCONCLUSIVE"
    assert run["verdict"] == "INCONCLUSIVE"


def test_advisory_opt_in_keeps_health_out_of_the_run_verdict(tmp_path):
    run = _verifier_run(tmp_path, ["--advisory"])
    entries = {e["id"]: e for e in run["evaluators"]}
    assert entries["livingproof-health"]["participation"] == "advisory"
    assert "verdict" not in entries["livingproof-health"]
    assert run["verdict"] == "PASS"
