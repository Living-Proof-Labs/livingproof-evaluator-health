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


def _write_world_doc(run_root: Path, world_doc: dict) -> tuple[str, Path]:
    import hashlib

    world_path = run_root / "world" / "world.json"
    world_path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(world_doc).encode("utf-8")
    world_path.write_bytes(raw)
    sha_hex = hashlib.sha256(raw).hexdigest()
    manifest_path = run_root / "evidence-manifest" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["world"] = {
        "id": world_doc.get("id", "custom"),
        "version": world_doc.get("content_version", "0.1.0"),
        "sha256": sha_hex,
    }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return sha_hex, manifest_path


def test_g1_gazebo_descend_stairs_treats_landing_shin_as_attention_and_fails_on_wall(tmp_path):
    source = ROOT / "reports" / "sources" / "runs" / "01a2c3c1-d48a-704b-a088-44f084af972e"
    run = tmp_path / "g1-descend"
    shutil.copytree(source, run)
    out = tmp_path / "g1-descend-out"
    proc = run_health(run / "evidence-manifest" / "manifest.json", out)
    assert proc.returncode == 0, proc.stderr
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    health = json.loads((out / "health.json").read_text(encoding="utf-8"))
    assert schema_errors(result) == []
    assert result["scenario"]["verdict"] == "FAIL"
    trial = health["grading"]["trials"][0]
    assert trial["surface_classification"]["source"] == "world-metadata"
    assert trial["surface_classification"]["world_path"] == "world/world.json"
    assert [f["kind"] for f in trial["failures"]] == ["non_foot_obstacle_contact"]
    failure = trial["failures"][0]
    assert failure["body"] == "left_hand_collision"
    assert failure["surface"] == "wall-right"
    assert failure["classification"] == "declared-obstacle"
    assert failure["time_s"] == pytest.approx(6.84, abs=0.05)
    attention = {a["body"]: a for a in trial["attention"]}
    assert set(attention) == {"left_shin", "right_shin"}
    assert attention["left_shin"]["surface"] == "landing-top"
    assert attention["left_shin"]["classification"] == "declared-walkable"
    assert attention["left_shin"]["time_s"] == pytest.approx(0.46, abs=0.05)
    assert attention["right_shin"]["surface"] == "landing-top"
    assert attention["right_shin"]["classification"] == "declared-walkable"


def test_g1_gazebo_descend_stairs_upright_landing_prefix_passes(tmp_path):
    from livingproof_health.recording import read_mcap
    from livingproof_health.snapshots import snapshot_to_wire

    from livingproof_evaluator_health.grading import grade_trial, world_surfaces_from_document

    source = ROOT / "reports" / "sources" / "runs" / "01a2c3c1-d48a-704b-a088-44f084af972e"
    world_doc = json.loads((source / "world" / "world.json").read_text(encoding="utf-8"))
    world_surfaces = world_surfaces_from_document(world_doc, source="world/world.json")
    all_samples = [
        snapshot_to_wire(snap)
        for snap in read_mcap(source / "observation" / "sim-observations.mcap", topic=None)
    ]
    # Keep samples strictly before the wall-right hand contact at 6.84 s.
    upright_samples = [s for s in all_samples if int(s["time_ns"]) < 6_840_000_000]
    report = {"trial": {"index": 1}, "threshold": {"value_m": 0.5}}
    graded = grade_trial(report, upright_samples, "g1", world_surfaces=world_surfaces)
    assert graded["verdict"] == "PASS"
    assert graded["failures"] == []
    assert {a["body"] for a in graded["attention"]} == {"left_shin", "right_shin"}
    assert all(a["surface"] == "landing-top" for a in graded["attention"])


@pytest.mark.parametrize(
    ("geom_a", "geom_b"),
    [
        ("door_panel", "left_shin"),
        ("left_shin", "door_panel"),
    ],
)
def test_unknown_door_contact_fails_without_world_metadata(tmp_path, geom_a, geom_b):
    msgs = [
        (
            0,
            _make_sim_msg(
                0,
                0.0,
                z=0.74,
                contacts=[{"geom_a": "floor", "geom_b": "left_foot", "depth": 0.001}],
            ),
        ),
        (
            20_000_000,
            _make_sim_msg(
                1,
                0.02,
                z=0.74,
                contacts=[{"geom_a": geom_a, "geom_b": geom_b, "depth": 0.001}],
            ),
        ),
    ]
    result, health = _synthetic(tmp_path, f"door-{geom_a}", msgs)
    assert result["scenario"]["verdict"] == "FAIL"
    trial = health["grading"]["trials"][0]
    assert trial["surface_classification"]["source"] == "prefix-fallback"
    failure = trial["failures"][0]
    assert failure["kind"] == "non_foot_obstacle_contact"
    assert failure["body"] == "left_shin"
    assert failure["surface"] == "door_panel"
    assert failure["classification"] == "unknown"


def test_unlisted_and_unknown_role_door_contact_fail_with_world_metadata(tmp_path):
    run_unlisted = tmp_path / "door-unlisted"
    msgs = [
        (
            0,
            _make_sim_msg(
                0,
                0.0,
                z=0.74,
                contacts=[{"geom_a": "door_panel", "geom_b": "left_shin", "depth": 0.001}],
            ),
        ),
    ]
    _make_run(run_unlisted, run_id="g1-mujoco-walk-hallway", sim_msgs=msgs)
    _, manifest_path = _write_world_doc(
        run_unlisted,
        {"geometry": [{"name": "floor", "type": "box", "role": "floor"}]},
    )
    out = tmp_path / "door-unlisted-out"
    proc = run_health(manifest_path, out)
    assert proc.returncode == 0, proc.stderr
    health = json.loads((out / "health.json").read_text(encoding="utf-8"))
    failure = health["grading"]["trials"][0]["failures"][0]
    assert failure["body"] == "left_shin"
    assert failure["surface"] == "door_panel"
    assert failure["classification"] == "unknown"

    run_role = tmp_path / "door-role"
    _make_run(run_role, run_id="g1-mujoco-walk-hallway", sim_msgs=msgs)
    _, manifest_role = _write_world_doc(
        run_role,
        {
            "geometry": [
                {"name": "floor", "type": "box", "role": "floor"},
                {"name": "door_panel", "type": "box", "role": "door"},
            ]
        },
    )
    out_role = tmp_path / "door-role-out"
    proc_role = run_health(manifest_role, out_role)
    assert proc_role.returncode == 0, proc_role.stderr
    health_role = json.loads((out_role / "health.json").read_text(encoding="utf-8"))
    failure_role = health_role["grading"]["trials"][0]["failures"][0]
    assert failure_role["body"] == "left_shin"
    assert failure_role["surface"] == "door_panel"
    assert failure_role["classification"] == "declared-obstacle"


def test_world_metadata_overrides_prefix_and_expands_stepped_ramps(tmp_path):
    run_dir = tmp_path / "metadata"
    msgs = [
        (
            0,
            _make_sim_msg(
                0,
                0.0,
                z=0.74,
                contacts=[
                    {"geom_a": "deck_surface", "geom_b": "left_shin", "depth": 0.001},
                    {"geom_a": "ramp-main-step-2", "geom_b": "right_shin", "depth": 0.001},
                ],
            ),
        ),
    ]
    _make_run(run_dir, run_id="g1-mujoco-walk-hallway", sim_msgs=msgs)
    _, manifest_path = _write_world_doc(
        run_dir,
        {
            "geometry": [
                {"name": "deck_surface", "type": "box", "role": "ramp"},
                {"name": "ramp-main", "type": "steps", "role": "ramp", "steps": 3},
            ]
        },
    )
    out = tmp_path / "metadata-out"
    proc = run_health(manifest_path, out)
    assert proc.returncode == 0, proc.stderr
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    health = json.loads((out / "health.json").read_text(encoding="utf-8"))
    assert result["scenario"]["verdict"] == "PASS"
    assert {a["surface"] for a in health["grading"]["trials"][0]["attention"]} == {
        "deck_surface",
        "ramp-main-step-2",
    }

    override_dir = tmp_path / "override"
    override_msgs = [
        (
            0,
            _make_sim_msg(
                0,
                0.0,
                z=0.74,
                contacts=[{"geom_a": "stair-1", "geom_b": "left_shin", "depth": 0.001}],
            ),
        ),
    ]
    _make_run(override_dir, run_id="g1-mujoco-walk-hallway", sim_msgs=override_msgs)
    _, override_manifest = _write_world_doc(
        override_dir,
        {"geometry": [{"name": "stair-1", "type": "box", "role": "obstacle"}]},
    )
    override_out = tmp_path / "override-out"
    override_proc = run_health(override_manifest, override_out)
    assert override_proc.returncode == 0, override_proc.stderr
    override_result = json.loads((override_out / "result.json").read_text(encoding="utf-8"))
    override_health = json.loads((override_out / "health.json").read_text(encoding="utf-8"))
    assert override_result["scenario"]["verdict"] == "FAIL"
    assert override_health["grading"]["trials"][0]["failures"][0]["classification"] == (
        "declared-obstacle"
    )


def test_prefix_fallback_and_conflict_and_unnamed_and_foot_rules(tmp_path):
    from livingproof_evaluator_health.grading import grade_trial, world_surfaces_from_document

    report = {"trial": {"index": 1}, "threshold": {"value_m": 0.5}}

    def snap(contacts, pitch_deg=0.0):
        return {
            "time_ns": "0",
            "items": {
                "base_pose": {
                    "position": {"z": 0.74},
                    "orientation": [1.0, 0.0, 0.0, 0.0]
                    if pitch_deg == 0.0
                    else _make_sim_msg(0, 0.0, z=0.74, pitch_deg=pitch_deg)["values"]["base_pose"][
                        "orientation"
                    ],
                },
                "contacts": contacts,
            },
        }

    # Prefix fallback classifies stairs, landings, ramps, and floor bumps as walkable.
    for surface in ("floor", "ground_plane", "stair-2", "landing-top", "ramp-ada", "bump-1"):
        res = grade_trial(report, [snap([{"geom_a": surface, "geom_b": "left_shin"}])], "g1")
        assert res["verdict"] == "PASS", surface
        assert res["attention"][0]["classification"] == "prefix-walkable"

    # Non-walkable prefixes fail.
    for surface in ("wall-left", "coaming", "threshold", "debris-1", "jamb-left"):
        res = grade_trial(report, [snap([{"geom_a": surface, "geom_b": "left_shin"}])], "g1")
        assert res["verdict"] == "FAIL", surface
        assert res["failures"][0]["classification"] == "prefix-obstacle"

    # Conflicting roles for the same geometry name fail safe as obstacle.
    conflict = world_surfaces_from_document(
        {
            "geometry": [
                {"name": "floor", "type": "box", "role": "floor"},
                {"name": "floor", "type": "box", "role": "obstacle"},
            ]
        }
    )
    res_conflict = grade_trial(
        report,
        [snap([{"geom_a": "floor", "geom_b": "left_shin"}])],
        "g1",
        world_surfaces=conflict,
    )
    assert res_conflict["verdict"] == "FAIL"

    # Unnamed body on unknown surface passes when upright, fails when tilted past 45 deg.
    assert (
        grade_trial(report, [snap([{"geom_a": "", "geom_b": "door_panel"}])], "g1")["verdict"]
        == "PASS"
    )
    assert (
        grade_trial(report, [snap([{"geom_a": "", "geom_b": "door_panel"}], pitch_deg=50.0)], "g1")[
            "verdict"
        ]
        == "FAIL"
    )

    # Foot touching unknown surface passes.
    assert (
        grade_trial(report, [snap([{"geom_a": "door_panel", "geom_b": "left_foot"}])], "g1")[
            "verdict"
        ]
        == "PASS"
    )


def test_tampered_world_document_is_refused(tmp_path):
    run_dir = tmp_path / "tampered"
    msgs = [(0, _make_sim_msg(0, 0.0, z=0.74))]
    _make_run(run_dir, run_id="g1-mujoco-walk-hallway", sim_msgs=msgs)
    _, manifest_path = _write_world_doc(
        run_dir,
        {"geometry": [{"name": "wall-left", "type": "box", "role": "wall"}]},
    )
    # Tamper with world.json after recording its digest in manifest.json.
    (run_dir / "world" / "world.json").write_text(
        json.dumps({"geometry": [{"name": "wall-left", "type": "box", "role": "floor"}]}),
        encoding="utf-8",
    )
    out = tmp_path / "tampered-out"
    proc = run_health(manifest_path, out)
    assert proc.returncode == 2
    assert "SHA-256 mismatch" in proc.stderr
    assert not out.exists()


def test_x_world_path_escape_is_refused(tmp_path):
    run_dir = tmp_path / "escape"
    msgs = [(0, _make_sim_msg(0, 0.0, z=0.74))]
    manifest_path = _make_run(run_dir, run_id="g1-mujoco-walk-hallway", sim_msgs=msgs)
    (run_dir / "run.json").write_text(
        json.dumps(
            {
                "artifacts": [
                    {"role": "x-world", "path": "../outside-world.json"},
                ]
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "escape-out"
    proc = run_health(manifest_path, out)
    assert proc.returncode == 2
    assert "Unsafe evidence path" in proc.stderr
    assert not out.exists()


@pytest.mark.parametrize(
    "surface",
    ["wheel_obstacle", "console", "footprint_marker", "toebox"],
)
def test_unknown_robot_does_not_treat_foot_substrings_as_feet(surface):
    from livingproof_evaluator_health.grading import grade_trial, is_foot

    assert is_foot(surface, None) is False
    assert is_foot("left_foot_1", None) is True
    assert is_foot("right-toe", "custom-bot") is True
    report = {"trial": {"index": 1}, "threshold": {"value_m": 0.5}}
    snap = {
        "time_ns": "0",
        "items": {
            "base_pose": {"position": {"z": 0.74}, "orientation": [1.0, 0.0, 0.0, 0.0]},
            "contacts": [{"geom_a": surface, "geom_b": "left_shin"}],
        },
    }
    res = grade_trial(report, [snap], None)
    assert res["verdict"] == "FAIL"
    assert res["failures"][0]["body"] == "left_shin"
    assert res["failures"][0]["surface"] == surface
    assert res["failures"][0]["classification"] == "unknown"


def test_unnamed_tilted_unknown_surface_records_classification_and_label():
    from livingproof_evaluator_health.grading import grade_trial

    report = {"trial": {"index": 1}, "threshold": {"value_m": 0.5}}
    snap = {
        "time_ns": "0",
        "items": {
            "base_pose": {
                "position": {"z": 0.74},
                "orientation": _make_sim_msg(0, 0.0, z=0.74, pitch_deg=50.0)["values"]["base_pose"][
                    "orientation"
                ],
            },
            "contacts": [{"geom_a": "", "geom_b": "door_panel"}],
        },
    }
    res = grade_trial(report, [snap], "g1")
    assert res["verdict"] == "FAIL"
    failure = next(f for f in res["failures"] if f["kind"] == "non_foot_obstacle_contact")
    assert failure["body"] == "unnamed"
    assert failure["surface"] == "door_panel"
    assert failure["classification"] == "unknown"
    assert "unclassified world surface door_panel" in failure["reason"]


def test_walkable_contact_followed_by_obstacle_records_both_attention_and_failure():
    from livingproof_evaluator_health.grading import grade_trial, world_surfaces_from_document

    ws = world_surfaces_from_document(
        {
            "geometry": [
                {"name": "landing-top", "type": "box", "role": "step"},
                {"name": "wall-right", "type": "box", "role": "wall"},
            ]
        }
    )
    report = {"trial": {"index": 1}, "threshold": {"value_m": 0.5}}
    samples = [
        {
            "time_ns": "100000000",
            "items": {
                "base_pose": {"position": {"z": 0.74}, "orientation": [1.0, 0.0, 0.0, 0.0]},
                "contacts": [{"geom_a": "landing-top", "geom_b": "left_shin"}],
            },
        },
        {
            "time_ns": "200000000",
            "items": {
                "base_pose": {"position": {"z": 0.74}, "orientation": [1.0, 0.0, 0.0, 0.0]},
                "contacts": [{"geom_a": "left_shin", "geom_b": "wall-right"}],
            },
        },
    ]
    res = grade_trial(report, samples, "g1", world_surfaces=ws)
    assert res["verdict"] == "FAIL"
    assert res["failures"][0]["surface"] == "wall-right"
    assert res["attention"][0]["surface"] == "landing-top"


def test_run_json_symlink_escape_and_directory_are_refused(tmp_path):
    outside = tmp_path / "outside-run.json"
    outside.write_text(json.dumps({"artifacts": []}), encoding="utf-8")
    escape_dir = tmp_path / "run-symlink"
    manifest_escape = _make_run(
        escape_dir, run_id="g1-mujoco-walk-hallway", sim_msgs=[(0, _make_sim_msg(0, 0.0, z=0.74))]
    )
    (escape_dir / "run.json").symlink_to(outside)
    out_escape = tmp_path / "run-symlink-out"
    proc_escape = run_health(manifest_escape, out_escape)
    assert proc_escape.returncode == 2
    assert "Evidence path escapes" in proc_escape.stderr
    assert not out_escape.exists()

    dir_case = tmp_path / "run-dir"
    manifest_dir = _make_run(
        dir_case, run_id="g1-mujoco-walk-hallway", sim_msgs=[(0, _make_sim_msg(0, 0.0, z=0.74))]
    )
    (dir_case / "run.json").mkdir()
    out_dir = tmp_path / "run-dir-out"
    proc_dir = run_health(manifest_dir, out_dir)
    assert proc_dir.returncode == 2
    assert "Not a regular file" in proc_dir.stderr
    assert not out_dir.exists()


def test_custom_x_world_path_digest_mismatch_multiple_entries_and_dangling_symlink(tmp_path):
    import hashlib

    # Valid non-default x-world path with matching digest in manifest and run.json.
    custom = tmp_path / "custom-x-world"
    msgs = [
        (
            0,
            _make_sim_msg(
                0,
                0.0,
                z=0.74,
                contacts=[{"geom_a": "walk_deck", "geom_b": "left_shin", "depth": 0.001}],
            ),
        )
    ]
    manifest_path = _make_run(custom, run_id="g1-mujoco-walk-hallway", sim_msgs=msgs)
    world_path = custom / "metadata" / "scene.json"
    world_path.parent.mkdir(parents=True)
    raw = json.dumps({"geometry": [{"name": "walk_deck", "type": "box", "role": "ramp"}]}).encode(
        "utf-8"
    )
    world_path.write_bytes(raw)
    sha_hex = hashlib.sha256(raw).hexdigest()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["world"] = {"id": "custom", "version": "0.1.0", "sha256": sha_hex}
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    (custom / "run.json").write_text(
        json.dumps(
            {
                "world": {"sha256": sha_hex},
                "artifacts": [
                    {
                        "role": "x-world",
                        "path": "metadata/scene.json",
                        "sha256": f"sha256:{sha_hex}",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "custom-x-world-out"
    proc = run_health(manifest_path, out)
    assert proc.returncode == 0, proc.stderr
    health = json.loads((out / "health.json").read_text(encoding="utf-8"))
    assert health["grading"]["verdict"] == "PASS"
    assert health["grading"]["trials"][0]["surface_classification"] == {
        "source": "world-metadata",
        "world_path": "metadata/scene.json",
        "world_sha256": sha_hex,
    }

    # run.json digest disagrees with manifest.json digest.
    (custom / "run.json").write_text(
        json.dumps(
            {
                "world": {"sha256": "a" * 64},
                "artifacts": [{"role": "x-world", "path": "metadata/scene.json"}],
            }
        ),
        encoding="utf-8",
    )
    proc_mismatch = run_health(manifest_path, tmp_path / "mismatch-out")
    assert proc_mismatch.returncode == 2
    assert "SHA-256 mismatch" in proc_mismatch.stderr

    # Multiple x-world artifacts are refused.
    (custom / "run.json").write_text(
        json.dumps(
            {
                "artifacts": [
                    {"role": "x-world", "path": "metadata/scene.json"},
                    {"role": "x-world", "path": "world/world.json"},
                ]
            }
        ),
        encoding="utf-8",
    )
    proc_multi = run_health(manifest_path, tmp_path / "multi-out")
    assert proc_multi.returncode == 2
    assert "Multiple x-world" in proc_multi.stderr

    # Dangling internal symlink at world/world.json is refused instead of falling back.
    dangling = tmp_path / "dangling"
    manifest_dangling = _make_run(
        dangling, run_id="g1-mujoco-walk-hallway", sim_msgs=[(0, _make_sim_msg(0, 0.0, z=0.74))]
    )
    (dangling / "world").mkdir()
    (dangling / "world" / "world.json").symlink_to(dangling / "missing.json")
    proc_dangling = run_health(manifest_dangling, tmp_path / "dangling-out")
    assert proc_dangling.returncode == 2


def test_empty_geometry_step_bounds_and_verify_unchanged(tmp_path):
    from livingproof_evaluator_health.evaluate import ManifestContext
    from livingproof_evaluator_health.grading import (
        load_world_surfaces,
        world_surfaces_from_document,
    )

    assert world_surfaces_from_document({}) is None
    assert world_surfaces_from_document({"geometry": []}) is None
    # Boolean steps values are ignored rather than treated as 1.
    bool_ws = world_surfaces_from_document(
        {"geometry": [{"name": "ramp-x", "type": "steps", "role": "ramp", "steps": True}]}
    )
    assert bool_ws is not None and "ramp-x-step-1" not in bool_ws.walkable
    with pytest.raises(ValueError, match="exceeds maximum stepped-ramp"):
        world_surfaces_from_document(
            {"geometry": [{"name": "ramp-x", "type": "steps", "role": "ramp", "steps": 10_001}]}
        )

    run_dir = tmp_path / "mutation"
    manifest_path = _make_run(
        run_dir, run_id="g1-mujoco-walk-hallway", sim_msgs=[(0, _make_sim_msg(0, 0.0, z=0.74))]
    )
    _write_world_doc(run_dir, {"geometry": [{"name": "floor", "type": "box", "role": "floor"}]})
    ctx = ManifestContext(manifest_path.parent, None)
    manifest, _ = ctx.manifest
    assert load_world_surfaces(ctx.evidence, manifest, context=ctx) is not None
    ctx.verify_unchanged()
    (run_dir / "world" / "world.json").write_text(
        json.dumps({"geometry": [{"name": "floor", "type": "box", "role": "obstacle"}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Input changed: world.json"):
        ctx.verify_unchanged()


def test_fixtures_with_world_metadata_use_declared_classification(tmp_path):
    for name in (
        "g1-mujoco-walk-corner-left",
        "go1-gazebo-watertight-doorway",
        "t1-gazebo-watertight-doorway",
        "t1-mujoco-doorway-90cm-nominal",
        "t1-mujoco-watertight-doorway",
    ):
        _result, health = evaluate_fixture(tmp_path, name)
        sc = health["grading"]["trials"][0]["surface_classification"]
        assert sc["source"] == "world-metadata", name
        assert sc["world_path"] == "world/world.json", name


def test_missing_declared_or_pinned_world_document_is_refused(tmp_path):
    # Pinned manifest world.sha256 without world/world.json must fail closed.
    pinned = tmp_path / "pinned-missing"
    manifest_pinned = _make_run(
        pinned, run_id="g1-mujoco-walk-hallway", sim_msgs=[(0, _make_sim_msg(0, 0.0, z=0.74))]
    )
    manifest = json.loads(manifest_pinned.read_text(encoding="utf-8"))
    manifest["world"] = {"id": "custom", "version": "0.1.0", "sha256": "a" * 64}
    manifest_pinned.write_text(json.dumps(manifest), encoding="utf-8")
    proc_pinned = run_health(manifest_pinned, tmp_path / "pinned-missing-out")
    assert proc_pinned.returncode == 2
    assert "Declared world document is missing" in proc_pinned.stderr

    # Conflicting digests fail even when world/world.json is absent.
    (pinned / "run.json").write_text(
        json.dumps(
            {
                "world": {"sha256": "a" * 64},
                "artifacts": [{"role": "x-world", "path": "world/world.json", "sha256": "b" * 64}],
            }
        ),
        encoding="utf-8",
    )
    proc_conflict = run_health(manifest_pinned, tmp_path / "conflict-missing-out")
    assert proc_conflict.returncode == 2
    assert "SHA-256 mismatch" in proc_conflict.stderr

    # Internal symlink pointing to a missing directory with declared x-world fails closed.
    broken_dir = tmp_path / "broken-dir"
    manifest_broken = _make_run(
        broken_dir, run_id="g1-mujoco-walk-hallway", sim_msgs=[(0, _make_sim_msg(0, 0.0, z=0.74))]
    )
    (broken_dir / "meta").symlink_to(broken_dir / "missing-dir")
    (broken_dir / "run.json").write_text(
        json.dumps({"artifacts": [{"role": "x-world", "path": "meta/scene.json"}]}),
        encoding="utf-8",
    )
    proc_broken = run_health(manifest_broken, tmp_path / "broken-dir-out")
    assert proc_broken.returncode == 2
    assert "Declared world document is missing" in proc_broken.stderr

    # Whitespace-padded x-world path resolves after stripping.
    padded = tmp_path / "padded"
    manifest_padded = _make_run(
        padded, run_id="g1-mujoco-walk-hallway", sim_msgs=[(0, _make_sim_msg(0, 0.0, z=0.74))]
    )
    sha_hex, _ = _write_world_doc(
        padded, {"geometry": [{"name": "floor", "type": "box", "role": "floor"}]}
    )
    (padded / "run.json").write_text(
        json.dumps(
            {"artifacts": [{"role": "x-world", "path": " world/world.json ", "sha256": sha_hex}]}
        ),
        encoding="utf-8",
    )
    padded_out = tmp_path / "padded-out"
    proc_padded = run_health(manifest_padded, padded_out)
    assert proc_padded.returncode == 0, proc_padded.stderr
    padded_health = json.loads((padded_out / "health.json").read_text(encoding="utf-8"))
    sc = padded_health["grading"]["trials"][0]["surface_classification"]
    assert sc == {
        "source": "world-metadata",
        "world_path": "world/world.json",
        "world_sha256": sha_hex,
    }


def test_retargeted_internal_world_symlink_is_detected_by_verify_unchanged(tmp_path):
    import hashlib

    from livingproof_evaluator_health.evaluate import ManifestContext
    from livingproof_evaluator_health.grading import load_world_surfaces

    run_dir = tmp_path / "retarget"
    manifest_path = _make_run(
        run_dir, run_id="g1-mujoco-walk-hallway", sim_msgs=[(0, _make_sim_msg(0, 0.0, z=0.74))]
    )
    world_dir = run_dir / "world"
    world_dir.mkdir()
    doc_a = world_dir / "a.json"
    doc_b = world_dir / "b.json"
    raw_a = json.dumps({"geometry": [{"name": "wall-left", "type": "box", "role": "wall"}]}).encode(
        "utf-8"
    )
    doc_a.write_bytes(raw_a)
    doc_b.write_text(
        json.dumps({"geometry": [{"name": "wall-left", "type": "box", "role": "floor"}]}),
        encoding="utf-8",
    )
    link = world_dir / "world.json"
    link.symlink_to(doc_a)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["world"] = {
        "id": "custom",
        "version": "0.1.0",
        "sha256": hashlib.sha256(raw_a).hexdigest(),
    }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    ctx = ManifestContext(manifest_path.parent, None)
    loaded, _ = ctx.manifest
    assert load_world_surfaces(ctx.evidence, loaded, context=ctx) is not None
    ctx.verify_unchanged()
    link.unlink()
    link.symlink_to(doc_b)
    with pytest.raises(ValueError, match="Input changed: world.json"):
        ctx.verify_unchanged()


def test_robot_aliases_prefix_delimiters_and_unknown_contact_ordering():
    from livingproof_evaluator_health.grading import grade_trial, is_foot

    assert is_foot("left_ankle_roll_link_geom_0", "unitree-g1") is True
    assert is_foot("left_ankle_roll_link_geom_0", "G1") is True
    assert is_foot("FL_geom_0", "unitree-go1") is True
    assert is_foot("FL_geom_0", "Go1") is True
    assert is_foot("left_foot_link", "booster-t1") is True
    assert is_foot("left_foot_link", "t1") is True

    report = {"trial": {"index": 1}, "threshold": {"value_m": 0.5}}

    def snap(contacts):
        return {
            "time_ns": "0",
            "items": {
                "base_pose": {"position": {"z": 0.74}, "orientation": [1.0, 0.0, 0.0, 0.0]},
                "contacts": contacts,
            },
        }

    # Alias-normalized foot touching a wall stays a pass.
    assert (
        grade_trial(
            report,
            [snap([{"geom_a": "left_ankle_roll_link_geom_0", "geom_b": "wall-left"}])],
            "unitree-g1",
        )["verdict"]
        == "PASS"
    )
    # bumper_front must not collide with the bump walking prefix.
    bumper_wall = grade_trial(
        report, [snap([{"geom_a": "bumper_front", "geom_b": "wall-left"}])], None
    )
    assert bumper_wall["verdict"] == "FAIL"
    assert bumper_wall["failures"][0]["body"] == "bumper_front"
    assert bumper_wall["failures"][0]["surface"] == "wall-left"
    # Unknown robot: toe-rail touching left_shin must fail, not be skipped as a foot.
    toe_rail = grade_trial(report, [snap([{"geom_a": "left_shin", "geom_b": "toe-rail"}])], None)
    assert toe_rail["verdict"] == "FAIL"
    assert toe_rail["failures"][0]["body"] == "left_shin"
    assert toe_rail["failures"][0]["surface"] == "toe-rail"
    # Known robot: exact foot touching an obstacle containing a body token stays a pass.
    assert (
        grade_trial(report, [snap([{"geom_a": "hand_rail", "geom_b": "left_foot"}])], "g1")[
            "verdict"
        ]
        == "PASS"
    )
    # Gazebo robot geom takes body role even when obstacle contains a body token sorting earlier.
    gz_body = grade_trial(
        report, [snap([{"geom_a": "hand_rail", "geom_b": "left_shin_geom_0"}])], "g1"
    )
    assert gz_body["verdict"] == "FAIL"
    assert gz_body["failures"][0]["body"] == "left_shin_geom_0"
    assert gz_body["failures"][0]["surface"] == "hand_rail"


def test_symlink_loops_refuse_cleanly_pre_and_post_load(tmp_path):
    import hashlib

    from livingproof_evaluator_health.evaluate import ManifestContext, child
    from livingproof_evaluator_health.grading import load_world_surfaces

    loop_dir = tmp_path / "loop"
    manifest_loop = _make_run(
        loop_dir, run_id="g1-mujoco-walk-hallway", sim_msgs=[(0, _make_sim_msg(0, 0.0, z=0.74))]
    )
    world_dir = loop_dir / "world"
    world_dir.mkdir()
    link_a = world_dir / "world.json"
    link_b = world_dir / "other.json"
    link_a.symlink_to(link_b)
    link_b.symlink_to(link_a)
    with pytest.raises(ValueError, match="Symlink loop"):
        child(loop_dir, "world/world.json")
    proc = run_health(manifest_loop, tmp_path / "loop-out")
    assert proc.returncode == 2
    assert "symlink loop" in proc.stderr.lower()

    post_dir = tmp_path / "post-loop"
    manifest_post = _make_run(
        post_dir, run_id="g1-mujoco-walk-hallway", sim_msgs=[(0, _make_sim_msg(0, 0.0, z=0.74))]
    )
    post_world = post_dir / "world"
    post_world.mkdir()
    real_world = post_world / "real.json"
    raw = json.dumps({"geometry": [{"name": "floor", "type": "box", "role": "floor"}]}).encode(
        "utf-8"
    )
    real_world.write_bytes(raw)
    post_link = post_world / "world.json"
    post_link.symlink_to(real_world)
    manifest = json.loads(manifest_post.read_text(encoding="utf-8"))
    manifest["world"] = {
        "id": "custom",
        "version": "0.1.0",
        "sha256": hashlib.sha256(raw).hexdigest(),
    }
    manifest_post.write_text(json.dumps(manifest), encoding="utf-8")

    ctx = ManifestContext(manifest_post.parent, None)
    loaded, _ = ctx.manifest
    assert load_world_surfaces(ctx.evidence, loaded, context=ctx) is not None
    post_link.unlink()
    post_link.symlink_to(post_link)
    with pytest.raises(ValueError, match="Symlink loop"):
        ctx.verify_unchanged()


@pytest.mark.parametrize(
    "surface",
    [
        "floor_obstacle",
        "floor-obstacle",
        "floor_door",
        "ramp_rail",
        "ramp-rail",
        "step_wall",
        "stair_railing",
        "landing_guard",
        "bump_obstacle",
        "ground_wall",
    ],
)
def test_prefix_fallback_treats_obstacle_suffixes_as_obstacles(surface):
    from livingproof_evaluator_health.grading import grade_trial

    report = {"trial": {"index": 1}, "threshold": {"value_m": 0.5}}
    samples = [
        {
            "time_ns": "0",
            "items": {
                "base_pose": {"position": {"z": 0.74}, "orientation": [1.0, 0.0, 0.0, 0.0]},
                "contacts": [{"geom_a": "left_shin", "geom_b": surface}],
            },
        }
    ]
    graded = grade_trial(report, samples, "g1")
    assert graded["verdict"] == "FAIL"
    assert graded["failures"][0]["classification"] == "prefix-obstacle"
    assert graded["failures"][0]["surface"] == surface


@pytest.mark.parametrize(
    "surface",
    ["stairs-1", "steps-1", "ramps-1", "landings-1", "bumps-1", "floors-1", "grounds-1"],
)
def test_prefix_fallback_accepts_plural_walkable_surfaces(surface):
    from livingproof_evaluator_health.grading import grade_trial

    report = {"trial": {"index": 1}, "threshold": {"value_m": 0.5}}
    samples = [
        {
            "time_ns": "0",
            "items": {
                "base_pose": {"position": {"z": 0.74}, "orientation": [1.0, 0.0, 0.0, 0.0]},
                "contacts": [{"geom_a": "left_shin", "geom_b": surface}],
            },
        }
    ]
    graded = grade_trial(report, samples, "g1")
    assert graded["verdict"] == "PASS"
    assert graded["attention"][0]["classification"] == "prefix-walkable"
    assert graded["attention"][0]["surface"] == surface


def test_unknown_robot_obstacle_foot_token_and_robot_text_normalization():
    from livingproof_evaluator_health.grading import grade_trial, is_foot

    assert is_foot("toe-rail", None) is False
    assert is_foot("toe-rail", "custom") is False
    assert is_foot("foot-guard", "custom") is False
    assert is_foot("left_ankle_roll_link_geom_0", "g1-sim") is True
    assert is_foot("FL_geom_0", "go1-sim") is True
    assert is_foot("left_foot_link", "t1-sim") is True

    report = {"trial": {"index": 1}, "threshold": {"value_m": 0.5}}

    def snap(contacts):
        return {
            "time_ns": "0",
            "items": {
                "base_pose": {"position": {"z": 0.74}, "orientation": [1.0, 0.0, 0.0, 0.0]},
                "contacts": contacts,
            },
        }

    # Unknown robot: toe-rail is not a foot, so left_foot vs toe-rail stays a foot-only contact
    # (PASS), while toe-rail vs left_shin or custom_bumper fails Health.
    from livingproof_evaluator_health.grading import _classify_contact

    assert _classify_contact("toe-rail", "left_foot", "custom", None) == (
        "left_foot",
        "toe-rail",
        "unknown",
    )
    assert (
        grade_trial(report, [snap([{"geom_a": "toe-rail", "geom_b": "left_foot"}])], "custom")[
            "verdict"
        ]
        == "PASS"
    )
    assert (
        grade_trial(report, [snap([{"geom_a": "toe-rail", "geom_b": "left_shin"}])], "custom")[
            "verdict"
        ]
        == "FAIL"
    )
    assert (
        grade_trial(report, [snap([{"geom_a": "toe-rail", "geom_b": "custom_bumper"}])], "custom")[
            "verdict"
        ]
        == "FAIL"
    )


def test_normalized_x_world_path_and_combined_stepped_ramp_cap(tmp_path):
    from livingproof_evaluator_health.evaluate import ManifestContext
    from livingproof_evaluator_health.grading import (
        load_world_surfaces,
        world_surfaces_from_document,
    )

    with pytest.raises(ValueError, match="exceeds maximum stepped-ramp"):
        world_surfaces_from_document(
            {
                "geometry": [
                    {"name": "ramp-a", "type": "steps", "role": "ramp", "steps": 6_000},
                    {"name": "ramp-b", "type": "steps", "role": "ramp", "steps": 6_000},
                ]
            }
        )

    for raw_path in ("./world/world.json", "world//world.json"):
        run_dir = tmp_path / raw_path.replace("/", "_").replace(".", "dot")
        manifest_path = _make_run(
            run_dir, run_id="g1-mujoco-walk-hallway", sim_msgs=[(0, _make_sim_msg(0, 0.0, z=0.74))]
        )
        _write_world_doc(run_dir, {"geometry": [{"name": "floor", "type": "box", "role": "floor"}]})
        (run_dir / "run.json").write_text(
            json.dumps({"artifacts": [{"role": "x-world", "path": raw_path}]}),
            encoding="utf-8",
        )
        ctx = ManifestContext(manifest_path.parent, None)
        manifest, _ = ctx.manifest
        ws = load_world_surfaces(ctx.evidence, manifest, context=ctx)
        assert ws is not None
        assert ws.source == "world/world.json"


def test_metrics_non_foot_contacts_align_with_walkable_and_robot_foot_rules():
    from livingproof_evaluator_health.grading import world_surfaces_from_document
    from livingproof_evaluator_health.metrics import _is_non_foot_contact, compute_trial_health

    ws = world_surfaces_from_document(
        {
            "geometry": [
                {"name": "floor", "type": "box", "role": "floor"},
                {"name": "stair-1", "type": "box", "role": "step"},
                {"name": "landing-top", "type": "box", "role": "step"},
                {"name": "ramp-ada", "type": "box", "role": "ramp"},
                {"name": "deck-custom", "type": "box", "role": "floor"},
            ]
        }
    )
    assert _is_non_foot_contact("left_foot", "stair-1") is False
    assert _is_non_foot_contact("left_foot", "landing-top") is False
    assert _is_non_foot_contact("right_foot", "ramp-ada") is False
    assert _is_non_foot_contact("left_foot", "deck-custom", world_surfaces=ws) is False
    assert (
        _is_non_foot_contact("left_ankle_roll_link_geom_0", "floor", world_surfaces=ws, robot="g1")
        is False
    )
    assert _is_non_foot_contact("FL_geom_0", "floor", world_surfaces=ws, robot="go1") is False
    assert _is_non_foot_contact("left_shin", "floor", world_surfaces=ws, robot="g1") is True
    assert _is_non_foot_contact("left_shin", "landing-top", world_surfaces=ws, robot="g1") is True
    assert _is_non_foot_contact("left_shin", "floor_obstacle") is True
    assert _is_non_foot_contact("toe-rail", "left_foot") is False
    assert _is_non_foot_contact("hand_rail", "left_foot", robot="custom") is False
    assert _is_non_foot_contact("", "coaming", world_surfaces=ws, robot="t1") is False

    # Non-string geom names are skipped instead of coerced to "None".
    trial_doc = {
        "observations": [
            {
                "tick": 0,
                "time_s": 0.0,
                "values": {
                    "base_pose": {"position": [0.0, 0.0, 0.74], "quaternion": [1.0, 0.0, 0.0, 0.0]},
                    "contacts": [
                        {"geom_a": None, "geom_b": "floor"},
                        {"geom_a": "left_foot", "geom_b": "stair-1"},
                    ],
                },
            }
        ]
    }
    report = compute_trial_health(
        manifest={"trial": {"index": 1, "name": "g1-stairs"}, "threshold": {"value_m": 0.5}},
        trial_index=1,
        trial_name="g1-stairs",
        observation_sha256="0" * 64,
        trial_doc=trial_doc,
        world_surfaces=ws,
        robot="g1",
    )
    by_id = {m["id"]: m for m in report["metrics"]}
    assert by_id["non_foot_contacts"]["value"] == 0


def test_real_doorway_fixtures_exclude_foot_and_unnamed_contacts_from_metrics(tmp_path):
    for name, excluded in (
        ("go1-gazebo-watertight-doorway", ("FR/coaming", "FL/coaming")),
        ("t1-gazebo-watertight-doorway", ("coaming/right_foot_1", "coaming/right_foot_2")),
        ("t1-mujoco-watertight-doorway", ("coaming/unnamed",)),
    ):
        _result, health = evaluate_fixture(tmp_path / name, name)
        by_id = {m["id"]: m for m in health["trials"][0]["metrics"]}
        note = by_id["non_foot_contacts"]["note"]
        for pair in excluded:
            assert pair not in note, (name, pair, note)


def test_unknown_robot_obstacle_body_token_and_digit_plural_tokens():
    from livingproof_evaluator_health.grading import (
        _classify_contact,
        _classify_surface,
        _normalize_digest,
        grade_trial,
        is_foot,
    )

    def snap(contacts):
        return {
            "time_ns": "0",
            "items": {
                "base_pose": {"position": {"z": 0.74}, "orientation": [1.0, 0.0, 0.0, 0.0]},
                "contacts": contacts,
            },
        }

    report = {"trial": {"index": 1}, "threshold": {"value_m": 0.5}}
    # Unknown robot: obstacle tokens overlapping robot body words must not flip the surface.
    assert _classify_contact("hand_rail", "left_foot", "custom", None) == (
        "left_foot",
        "hand_rail",
        "unknown",
    )
    assert (
        grade_trial(report, [snap([{"geom_a": "hand_rail", "geom_b": "left_foot"}])], "custom")[
            "verdict"
        ]
        == "PASS"
    )
    # Digit-suffixed and plural obstacle tokens on walkable prefixes / unknown-robot feet.
    assert _classify_surface("ramp-wall2", None) == "prefix-obstacle"
    assert _classify_surface("floor_obstacle1", None) == "prefix-obstacle"
    assert _classify_surface("floor_obstacles", None) == "prefix-obstacle"
    assert _classify_surface("stair-rail2", None) == "prefix-obstacle"
    assert is_foot("toe-rail1", "custom") is False
    assert is_foot("foot-guard2", "custom") is False
    assert is_foot("toe_rails", "custom") is False
    # Space- and slash-separated robot names normalize cleanly for Gazebo foot links.
    assert is_foot("FL_geom_0", "unitree go1") is True
    assert is_foot("left_ankle_roll_link_geom_0", "unitree g1") is True
    assert is_foot("left_foot_link_geom_0", "booster t1") is True
    assert is_foot("left_ankle_roll_link_geom_0", "unitree/g1") is True
    assert is_foot("FL_geom_0", "t10") is False
    # Uppercase prefix / leading whitespace normalized before prefix stripping.
    hex_digest = "a" * 64
    assert _normalize_digest(f"  SHA256:{hex_digest}  ", "test") == hex_digest
    assert _normalize_digest(f"sha256: {hex_digest}", "test") == hex_digest


def test_ramp_industrial_metadata_classifies_go1_gazebo_contacts():
    from livingproof_evaluator_health.grading import grade_trial, world_surfaces_from_document

    ws = world_surfaces_from_document(
        {
            "id": "ramp-industrial",
            "version": "0.1.0",
            "geometry": [
                {"name": "floor", "type": "box", "role": "floor"},
                {"name": "wall-left", "type": "box", "role": "wall"},
                {"name": "wall-right", "type": "box", "role": "wall"},
                {"name": "ramp-industrial", "type": "box", "role": "ramp"},
                {"name": "landing-top", "type": "box", "role": "step"},
            ],
        }
    )
    report = {"trial": {"index": 1}, "threshold": {"value_m": 0.25}}

    def snap(contacts):
        return {
            "time_ns": "0",
            "items": {
                "base_pose": {"position": {"z": 0.35}, "orientation": [1.0, 0.0, 0.0, 0.0]},
                "contacts": contacts,
            },
        }

    walkable_run = grade_trial(
        report,
        [
            snap(
                [
                    {"geom_a": "FL", "geom_b": "ramp-industrial"},
                    {"geom_a": "FL_geom_0", "geom_b": "landing-top"},
                    {"geom_a": "FL_calf_geom_0", "geom_b": "landing-top"},
                ]
            )
        ],
        "go1",
        world_surfaces=ws,
    )
    assert walkable_run["verdict"] == "PASS"
    assert [a["body"] for a in walkable_run["attention"]] == ["FL_calf_geom_0"]
    assert walkable_run["attention"][0]["classification"] == "declared-walkable"

    wall_run = grade_trial(
        report,
        [snap([{"geom_a": "FL_hip_geom_1", "geom_b": "wall-left"}])],
        "go1",
        world_surfaces=ws,
    )
    assert wall_run["verdict"] == "FAIL"
    assert wall_run["failures"][0]["surface"] == "wall-left"
    assert wall_run["failures"][0]["classification"] == "declared-obstacle"


def test_metrics_stream_fallback_priority_matches_grading():
    from livingproof_health.snapshots import Replay, snapshot_from_wire

    from livingproof_evaluator_health.metrics import compute_trial_health

    trial_doc = {
        "observations": [
            {
                "tick": 0,
                "time_s": 0.0,
                "values": {
                    "base_pose": {"position": [0.0, 0.0, 0.72], "quaternion": [1.0, 0.0, 0.0, 0.0]},
                },
            }
        ]
    }
    rob_snap = snapshot_from_wire(
        {
            "time_ns": "0",
            "source": {"topic": "/robot/observation"},
            "items": {
                "base_pose": {"position": {"z": 0.65}, "orientation": [1.0, 0.0, 0.0, 0.0]},
            },
        }
    )
    # Empty sim_replay falls back to trial_doc when no robot replay is present.
    empty_sim = compute_trial_health(
        manifest={"trial": {"index": 1, "name": "g1-empty-sim"}, "threshold": {"value_m": 0.5}},
        trial_index=1,
        trial_name="g1-empty-sim",
        observation_sha256="0" * 64,
        sim_replay=Replay([]),
        trial_doc=trial_doc,
    )
    assert empty_sim["source"]["stream"] == "trial.json"
    # Non-empty robot replay takes precedence over trial_doc (matching _replay_samples).
    rob_over_trial = compute_trial_health(
        manifest={"trial": {"index": 1, "name": "g1-rob"}, "threshold": {"value_m": 0.5}},
        trial_index=1,
        trial_name="g1-rob",
        observation_sha256="0" * 64,
        rob_replay=Replay([rob_snap]),
        trial_doc=trial_doc,
    )
    assert rob_over_trial["source"]["kind"] == "robot"
    assert rob_over_trial["source"]["stream"] == "/robot/observation"
    by_id = {m["id"]: m for m in rob_over_trial["metrics"]}
    assert by_id["min_base_height"]["value"] == 0.65


def test_legacy_multitrial_grade_uses_per_trial_verified_snapshots():
    from livingproof_evaluator_health.advisory import _grade

    class _FakeContext:
        evidence = Path(".")
        media = None
        manifest = (
            {
                "format": "livingproof-hallway-evidence/2.0.0",
                "trials": {"results": [{"index": 1}, {"index": 2}]},
            },
            "0" * 64,
        )

    def snap(z):
        return {
            "time_ns": "0",
            "items": {
                "base_pose": {"position": {"z": z}, "orientation": [1.0, 0.0, 0.0, 0.0]},
                "contacts": [],
            },
        }

    reports = [
        {
            "trial": {"index": 1, "name": "g1-trial-1"},
            "threshold": {"value_m": 0.5},
            "simulator": {"snapshots": [snap(0.74)]},
        },
        {
            "trial": {"index": 2, "name": "g1-trial-2"},
            "threshold": {"value_m": 0.5},
            "simulator": {"snapshots": [snap(0.20)]},
        },
    ]
    grading = _grade(_FakeContext(), reports, {"trials": []}, False, world_surfaces=None)
    assert [t["verdict"] for t in grading["trials"]] == ["PASS", "FAIL"]
    assert grading["verdict"] == "FAIL"
