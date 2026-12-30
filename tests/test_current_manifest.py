# SPDX-License-Identifier: Apache-2.0
"""Functional tests for current single-trial evidence manifests, honest MCAP metrics, and {result_dir}."""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path

from livingproof_health.recording import (
    ROBOT_OBSERVATION_SCHEMA,
    ROBOT_OBSERVATION_TOPIC,
    SIM_OBSERVATION_SCHEMA,
    SIM_OBSERVATION_TOPIC,
)
from mcap.writer import Writer

from test_advisory import assert_unique_trials, schema_errors
from test_implementation_descriptor import descriptor


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_json_mcap(path: Path, topic: str, schema_name: str, messages: list[tuple[int, dict]]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as stream:
        writer = Writer(stream)
        writer.start()
        schema_id = writer.register_schema(name=schema_name, encoding="jsonschema", data=b"{}")
        channel_id = writer.register_channel(
            topic=topic, message_encoding="json", schema_id=schema_id
        )
        for time_ns, payload in messages:
            raw = json.dumps(payload).encode("utf-8")
            writer.add_message(
                channel_id=channel_id,
                log_time=time_ns,
                publish_time=time_ns,
                data=raw,
            )
        writer.finish()


def _quat_pitch(deg: float) -> list[float]:
    rad = math.radians(deg)
    return [math.cos(rad / 2), 0.0, math.sin(rad / 2), 0.0]


def _make_sim_msg(
    step: int,
    time_s: float,
    *,
    z: float,
    pitch_deg: float = 0.0,
    gyro: list[float] | None = None,
    linvel: list[float] | None = None,
    joint_pos: float = 0.5,
    joint_vel: float = 1.0,
    contacts: list[dict] | None = None,
    include_sensors: bool = True,
    include_joints: bool = True,
    include_contacts: bool = True,
) -> dict:
    values: dict = {
        "base_pose": {
            "position": [float(step) * 0.05, 0.0, z],
            "orientation": _quat_pitch(pitch_deg),
        }
    }
    if include_sensors:
        values["sensors"] = {
            "gyro_pelvis": gyro if gyro is not None else [0.1, 0.2, 0.0],
            "local_linvel_pelvis": linvel if linvel is not None else [0.5, 0.0, 0.0],
            "orientation_pelvis": _quat_pitch(pitch_deg),
        }
    if include_joints:
        values["joints"] = {
            "left_knee_joint": {"position": joint_pos, "velocity": joint_vel},
        }
    if include_contacts:
        values["contacts"] = (
            contacts
            if contacts is not None
            else [
                {"geom_a": "floor", "geom_b": "left_foot", "depth": 0.001},
                {"geom_a": "", "geom_b": "floor", "depth": 0.0005},
            ]
        )
    return {"step": step, "time_s": time_s, "values": values}


def _make_run(
    root: Path,
    *,
    run_id: str = "g1-mujoco-walk-hallway",
    parameters: dict | None = None,
    sim_msgs: list[tuple[int, dict]] | None = None,
    rob_msgs: list[tuple[int, dict]] | None = None,
    trial_observations: list[dict] | None = None,
) -> Path:
    ev_dir = root / "evidence-manifest"
    trial_path = ev_dir / "trials" / run_id / "trial.json"
    trial_path.parent.mkdir(parents=True, exist_ok=True)
    trial_doc = {"end": "mission-done", "observations": trial_observations or []}
    trial_bytes = json.dumps(trial_doc).encode("utf-8")
    trial_path.write_bytes(trial_bytes)

    manifest = {
        "format": "livingproof-hallway-evidence/2.0.0",
        "id": run_id,
        "scenario": "walk-hallway@0.2.0",
        "parameters": (
            parameters if parameters is not None else {"fall_base_height": 0.5, "fall_height": 0.5}
        ),
        "world": {"id": "hallway", "version": "0.2.0", "sha256": "0" * 64},
        "trial": {
            "name": run_id,
            "path": f"trials/{run_id}/trial.json",
            "sha256": _sha256(trial_bytes),
            "outcome": "PASS",
        },
    }
    manifest_path = ev_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    if sim_msgs is not None:
        _write_json_mcap(
            root / "observation" / "sim-observations.mcap",
            SIM_OBSERVATION_TOPIC,
            SIM_OBSERVATION_SCHEMA,
            sim_msgs,
        )
    if rob_msgs is not None:
        _write_json_mcap(
            root / "observation" / "observations.mcap",
            ROBOT_OBSERVATION_TOPIC,
            ROBOT_OBSERVATION_SCHEMA,
            rob_msgs,
        )
    return manifest_path


def _run_evaluator(manifest_path: Path, out_dir: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            descriptor()["entrypoint"]["module"],
            str(manifest_path),
            "--out",
            str(out_dir),
            "--advisory",
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )


def test_current_manifest_upright_pass_with_mcaps_and_result_dir(tmp_path):
    sim_msgs = [
        (0, _make_sim_msg(0, 0.0, z=0.75, pitch_deg=1.0, joint_pos=0.50, joint_vel=2.0)),
        (
            20_000_000,
            _make_sim_msg(
                1,
                0.02,
                z=0.71,
                pitch_deg=6.0,
                gyro=[1.0, 2.0, 2.0],
                linvel=[0.6, 0.8, 0.0],
                joint_pos=0.60,
                joint_vel=-8.5,
            ),
        ),
        (60_000_000, _make_sim_msg(2, 0.06, z=0.73, pitch_deg=3.0, joint_pos=0.55, joint_vel=1.5)),
    ]
    rob_msgs = [
        (0, {"tick": 0, "time_s": 0.0, "values": {}}),
        (
            20_000_000,
            {"tick": 1, "time_s": 0.02, "values": {"actuator_targets": {"left_knee": 0.95}}},
        ),
        (
            60_000_000,
            {"tick": 2, "time_s": 0.06, "values": {"actuator_targets": {"left_knee": 0.60}}},
        ),
    ]
    manifest = _make_run(tmp_path / "run", sim_msgs=sim_msgs, rob_msgs=rob_msgs)
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    proc = _run_evaluator(manifest, out_dir)
    assert proc.returncode == 0, proc.stderr

    result_path = out_dir / "result.json"
    health_path = out_dir / "health.json"
    md_path = out_dir / "health.md"
    assert result_path.is_file() and health_path.is_file() and md_path.is_file()

    result = json.loads(result_path.read_text(encoding="utf-8"))
    assert schema_errors(result) == []
    assert_unique_trials(result)
    assert "verdict" not in result and "grade" not in result
    assert result["advisory"]["details_file"] == {
        "uri": "health.json",
        "sha256": _sha256(health_path.read_bytes()),
    }

    # Descriptor facts: only setting / not_checked (never passed / failed)
    facts = result["descriptor"]["facts"]
    assert all(f["state"] in ("setting", "not_checked") for f in facts)
    not_checked_labels = {f["label"] for f in facts if f["state"] == "not_checked"}
    assert {
        "Joint torque",
        "Motor current",
        "Actuator temperature",
        "Battery state",
    } <= not_checked_labels
    assert "findings" not in result["descriptor"]
    assert "success_copy" in result["descriptor"]

    # health.json exact locked contract
    health = json.loads(health_path.read_text(encoding="utf-8"))
    trial = health["trials"][0]
    assert trial["source"]["kind"] == "simulator"
    assert trial["source"]["stream"] == "/sim/observation"
    assert trial["source"]["engine"] == "mujoco"
    assert trial["threshold"] == {
        "name": "fall_base_height",
        "value_m": 0.5,
        "source": "manifest.parameters.fall_base_height",
        "fall_height_m": 0.5,
    }

    by_id = {m["id"]: m for m in trial["metrics"]}
    assert by_id["min_base_height"]["value"] == 0.71
    assert by_id["min_base_height"]["time_s"] == 0.02
    assert by_id["min_base_height"]["comparison"] == "above"
    assert by_id["peak_tilt_deg"]["value"] == 6.0
    assert by_id["peak_gyro_rate"]["value"] == 3.0
    assert by_id["peak_linear_velocity"]["value"] == 1.0
    assert by_id["peak_joint_velocity"]["value"] == 8.5
    assert by_id["peak_actuator_tracking_error"]["value"] == 0.35
    assert by_id["non_foot_contacts"]["value"] == 0  # unnamed "" geom not counted
    assert by_id["sample_coverage"]["value"] == 3
    assert by_id["max_sample_gap"]["value"] == 0.04
    assert by_id["end_base_height"]["value"] == 0.73
    assert by_id["end_tilt_deg"]["value"] == 3.0

    not_rec_ids = {item["id"] for item in trial["not_recorded"]}
    assert {"torque", "current", "temperature", "battery"} <= not_rec_ids

    # health.md links the self-contained SVG output for this trial
    md = md_path.read_text(encoding="utf-8")
    assert "[Recorded health timeline for trial 1](health-timeline-trial-1.svg)" in md
    assert "![" not in md and "See evaluator Outputs for the chart." in md
    svg = (out_dir / "health-timeline-trial-1.svg").read_text()
    assert "MCAP log time" in svg and "3 of 3 timed samples recorded" in svg
    assert "recorded fall threshold 0.5 m" in svg
    assert "fall_base_height" in md and "torque" in md


def test_fallen_run_emits_health_finding_and_omits_success_copy(tmp_path):
    sim_msgs = [
        (0, _make_sim_msg(0, 0.0, z=0.74, pitch_deg=1.0)),
        (100_000_000, _make_sim_msg(1, 0.10, z=0.38, pitch_deg=58.0)),
    ]
    manifest = _make_run(
        tmp_path / "fallen",
        run_id="g1-gazebo-walk-corner-left",
        parameters={"fall_height": 0.5},  # tests fall_height fallback
        sim_msgs=sim_msgs,
    )
    out_dir = tmp_path / "out"
    proc = _run_evaluator(manifest, out_dir)
    assert proc.returncode == 0, proc.stderr

    result = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
    assert schema_errors(result) == []
    assert "success_copy" not in result["descriptor"]
    findings = result["descriptor"]["findings"]
    assert len(findings) == 1
    assert findings[0]["tier"] == "health_finding"
    assert findings[0]["time"] == "0.1 s"
    assert "below" in result["advisory"]["summary"].lower()

    health = json.loads((out_dir / "health.json").read_text(encoding="utf-8"))
    trial = health["trials"][0]
    assert trial["source"]["engine"] == "gazebo"
    assert trial["threshold"] == {
        "name": "fall_base_height",
        "value_m": 0.5,
        "source": "manifest.parameters.fall_height",
        "fall_height_m": 0.5,
    }
    by_id = {m["id"]: m for m in trial["metrics"]}
    assert by_id["min_base_height"]["comparison"] == "below"


def test_non_foot_contacts_detected_and_reported_as_health_finding(tmp_path):
    sim_msgs = [
        (
            0,
            _make_sim_msg(
                0,
                0.0,
                z=0.72,
                contacts=[
                    {"geom_a": "floor", "geom_b": "right_foot", "depth": 0.001},
                    {"geom_a": "floor", "geom_b": "right_shin", "depth": 0.002},
                ],
            ),
        ),
    ]
    manifest = _make_run(tmp_path / "nfc", sim_msgs=sim_msgs)
    out_dir = tmp_path / "out"
    proc = _run_evaluator(manifest, out_dir)
    assert proc.returncode == 0, proc.stderr

    result = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
    assert "success_copy" not in result["descriptor"]
    assert any(
        f["tier"] == "health_finding" and "non-foot" in f["text"].lower()
        for f in result["descriptor"]["findings"]
    )

    health = json.loads((out_dir / "health.json").read_text(encoding="utf-8"))
    by_id = {m["id"]: m for m in health["trials"][0]["metrics"]}
    assert by_id["non_foot_contacts"]["value"] == 1
    assert "right_shin" in by_id["non_foot_contacts"]["note"]


def test_trial_json_fallback_and_absent_signals_reported_not_recorded(tmp_path):
    # No MCAP files at all; trial.json has only base_pose (no sensors, joints, contacts, targets)
    obs = [
        _make_sim_msg(
            0, 0.0, z=0.68, include_sensors=False, include_joints=False, include_contacts=False
        ),
        _make_sim_msg(
            1, 0.02, z=0.66, include_sensors=False, include_joints=False, include_contacts=False
        ),
    ]
    manifest = _make_run(tmp_path / "fallback", trial_observations=obs)
    out_dir = tmp_path / "out"
    proc = _run_evaluator(manifest, out_dir)
    assert proc.returncode == 0, proc.stderr

    result = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
    assert schema_errors(result) == []

    health = json.loads((out_dir / "health.json").read_text(encoding="utf-8"))
    trial = health["trials"][0]
    assert trial["source"]["stream"] == "trial.json"
    by_id = {m["id"]: m for m in trial["metrics"]}
    assert by_id["min_base_height"]["status"] == "recorded"
    assert by_id["min_base_height"]["value"] == 0.66
    for missing_id in (
        "peak_gyro_rate",
        "peak_linear_velocity",
        "peak_joint_velocity",
        "peak_actuator_tracking_error",
        "non_foot_contacts",
    ):
        assert by_id[missing_id]["status"] == "not_recorded"
        assert by_id[missing_id]["value"] is None
    not_rec_ids = {item["id"] for item in trial["not_recorded"]}
    assert {
        "torque",
        "current",
        "temperature",
        "battery",
        "sensors",
        "joints",
        "contacts",
    } <= not_rec_ids


def _evaluate(tmp_path: Path, name: str, **kwargs) -> tuple[dict, dict, str]:
    manifest = _make_run(tmp_path / name, **kwargs)
    out_dir = tmp_path / f"{name}-out"
    proc = _run_evaluator(manifest, out_dir)
    assert proc.returncode == 0, proc.stderr
    result_text = (out_dir / "result.json").read_text(encoding="utf-8")
    health = json.loads((out_dir / "health.json").read_text(encoding="utf-8"))
    return json.loads(result_text), health, result_text


_UPRIGHT = [
    (0, _make_sim_msg(0, 0.0, z=0.75, pitch_deg=1.0)),
    (3_400_000_000, _make_sim_msg(1, 3.40, z=0.71, pitch_deg=4.0)),
    (4_000_000_000, _make_sim_msg(2, 4.00, z=0.73, pitch_deg=2.0)),
]
_FALLEN = [
    (0, _make_sim_msg(0, 0.0, z=0.74, pitch_deg=1.0)),
    (3_400_000_000, _make_sim_msg(1, 3.40, z=0.38, pitch_deg=58.0)),
]


def test_undeclared_fall_threshold_omits_success_copy_on_upright_run(tmp_path):
    result, health, text = _evaluate(
        tmp_path, "upright-undeclared", parameters={"command_speed": 0.5}, sim_msgs=_UPRIGHT
    )
    trial = health["trials"][0]
    assert trial["threshold"]["value_m"] is None
    assert trial["threshold"]["source"] == "not_declared"
    assert "fall_height_m" not in trial["threshold"]
    by_id = {m["id"]: m for m in trial["metrics"]}
    assert by_id["min_base_height"]["comparison"] is None
    assert by_id["min_base_height"]["status"] == "recorded"
    assert "success_copy" not in result["descriptor"]
    assert "above the fall threshold" not in text.lower()
    facts = {f["label"]: f for f in result["descriptor"]["facts"]}
    assert facts["Fall height threshold"]["state"] == "not_checked"


def test_undeclared_fall_threshold_makes_no_threshold_claim_on_fallen_run(tmp_path):
    result, health, text = _evaluate(
        tmp_path,
        "fallen-undeclared",
        run_id="g1-gazebo-walk-corner-left",
        parameters={},
        sim_msgs=_FALLEN,
    )
    trial = health["trials"][0]
    assert trial["threshold"]["source"] == "not_declared"
    by_id = {m["id"]: m for m in trial["metrics"]}
    assert by_id["min_base_height"]["value"] == 0.38
    assert by_id["min_base_height"]["comparison"] is None
    assert by_id["min_base_height"]["status"] == "recorded"
    assert "success_copy" not in result["descriptor"]
    assert "above the fall threshold" not in text.lower()
    assert "threshold)" not in result["advisory"]["summary"].lower()


def test_declared_threshold_still_emits_success_copy_when_upright(tmp_path):
    result, _, _ = _evaluate(tmp_path, "upright-declared", sim_msgs=_UPRIGHT)
    assert "success_copy" in result["descriptor"]


def test_health_json_carries_reporter_5_15_timestamps_and_trial_name(tmp_path):
    _, health, _ = _evaluate(tmp_path, "aliases", sim_msgs=_UPRIGHT)
    trial = health["trials"][0]
    assert trial["name"] == "g1-mujoco-walk-hallway"
    assert trial["name"] == trial["trial"]["name"]
    by_id = {m["id"]: m for m in trial["metrics"]}
    assert by_id["min_base_height"]["at_s"] == 3.4
    assert by_id["min_base_height"]["at_s"] == by_id["min_base_height"]["time_s"]
    for m in trial["metrics"]:
        if m["time_s"] is not None and m["id"] != "sample_coverage":
            assert m["at_s"] == m["time_s"], m["id"]
    assert "at_s" not in by_id["sample_coverage"]


def test_health_json_carries_reporter_5_15_threshold_reference(tmp_path):
    _, health, _ = _evaluate(
        tmp_path, "threshold-alias", parameters={"fall_height": 0.5}, sim_msgs=_UPRIGHT
    )
    trial = health["trials"][0]
    assert trial["threshold"]["fall_height_m"] == 0.5
    assert trial["threshold"]["value_m"] == 0.5


def test_below_threshold_min_height_status_is_below_threshold(tmp_path):
    result, health, _ = _evaluate(
        tmp_path,
        "fallen-status",
        run_id="g1-gazebo-walk-corner-left",
        sim_msgs=_FALLEN,
    )
    by_id = {m["id"]: m for m in health["trials"][0]["metrics"]}
    assert by_id["min_base_height"]["status"] == "below_threshold"
    assert by_id["min_base_height"]["comparison"] == "below"
    assert by_id["end_base_height"]["status"] == "below_threshold"
    # The below-threshold measurement is still reported as a measured fact and finding.
    findings = result["descriptor"]["findings"]
    assert len(findings) == 1 and findings[0]["tier"] == "health_finding"
    facts = {f["label"]: f for f in result["descriptor"]["facts"]}
    assert facts["Minimum base height"]["state"] == "setting"
    assert "0.38 m" in facts["Minimum base height"]["detail"]
    assert "below" in result["advisory"]["summary"].lower()
    assert "success_copy" not in result["descriptor"]


def test_health_json_carries_reporter_5_15_source_chip_fields(tmp_path):
    _, health, _ = _evaluate(
        tmp_path, "source-gazebo", run_id="g1-gazebo-walk-corner-left", sim_msgs=_UPRIGHT
    )
    source = health["trials"][0]["source"]
    assert source["simulator"] == "Gazebo"
    assert source["name"] == "Gazebo"
    assert source["topic"] == "/sim/observation"
    assert source["topics"] == ["/sim/observation"]
    assert source["engine"] == "gazebo" and source["stream"] == "/sim/observation"

    _, health, _ = _evaluate(tmp_path, "source-mujoco", sim_msgs=_UPRIGHT)
    source = health["trials"][0]["source"]
    assert source["simulator"] == "MuJoCo"
    assert source["topic"] == "/sim/observation"


def test_trial_json_fallback_source_chip_names_trial_json(tmp_path):
    obs = [_make_sim_msg(0, 0.0, z=0.68), _make_sim_msg(1, 0.02, z=0.66)]
    manifest = _make_run(tmp_path / "fallback-chip", trial_observations=obs)
    out_dir = tmp_path / "fallback-chip-out"
    proc = _run_evaluator(manifest, out_dir)
    assert proc.returncode == 0, proc.stderr
    trial = json.loads((out_dir / "health.json").read_text(encoding="utf-8"))["trials"][0]
    assert trial["source"]["topic"] == "trial.json"
    assert trial["source"]["simulator"] == "MuJoCo"
    assert trial["name"] == "g1-mujoco-walk-hallway"
