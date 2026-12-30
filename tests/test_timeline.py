# SPDX-License-Identifier: Apache-2.0
"""Health chart regressions: observable points, not inferred posture or time."""

import xml.etree.ElementTree as ET

from livingproof_evaluator_health.metrics import _snapshots_from_trial_json
from livingproof_evaluator_health.timeline import filename, render

NS = {"s": "http://www.w3.org/2000/svg"}


def sample(t, height, quat, frame="world"):
    return {
        "time_ns": str(t),
        "items": {
            "base_pose": {
                "position": {"z": height},
                "orientation": quat,
                "unit": "m",
                "frame_id": frame,
            },
        },
    }


def test_recorded_points_are_separate_marks_and_missing_samples_are_not_inferred():
    data = [
        sample(100_000_000, 0.8, [1, 0, 0, 0]),
        sample(300_000_000, float("nan"), [float("inf"), 0, 0, 0]),
        sample(900_000_000, 0.4, [0, 1, 0, 0]),
    ]
    svg = render(1, data, 0.5, "MCAP log time", "Simulator observations")
    root = ET.fromstring(svg)
    assert root.get("role") == "img"
    assert root.find("s:title", NS) is not None and root.find("s:desc", NS) is not None
    marks = root.findall("s:path", NS)
    assert len(marks) == 2
    assert all(m.get("d").count("M") == 2 for m in marks)
    assert all("L" not in m.get("d") for m in marks)
    # Original samples 0.8 m at 0 s and 0.4 m at 0.8 s, with missing middle
    # and 0.5 m recorded threshold. Check projected positions and dashed line.
    assert marks[0].get("d") == "M95 90h1 M795 216h1"
    assert marks[1].get("d") == "M95 436h1 M795 310h1"
    assert root.find("s:line", NS).get("y1") == "184.5"
    assert b"world Z (m, not ground clearance)" in svg
    assert b"world vertical" in svg
    assert b"2 of 3 timed samples recorded" in svg
    assert b"0.8 s" in svg and b"threshold 0.5 m" in svg
    assert root.find("s:line", NS).get("stroke-dasharray") == "6 4"
    assert svg == render(1, data, 0.5, "MCAP log time", "Simulator observations")


def test_empty_and_mixed_frames_are_not_recorded():
    svg = render(2, [], None, "no recorded clock", "No recorded observations")
    assert svg.count(b"Not recorded") == 2
    assert b"Fall threshold not declared" in svg and b"Time not recorded" in svg
    assert not ET.fromstring(svg).findall("s:path", NS)
    mixed = render(3, [sample(0, 1, None), sample(5, 1, None, "other")], None, "clock", "source")
    assert b"mixed, non-world or unknown frames" in mixed
    assert not ET.fromstring(mixed).findall("s:path", NS)


def test_no_invented_trial_json_time_and_no_executable_markup():
    doc = {
        "observations": [
            {"values": {}},
            {"time_s": 0.5, "values": {}},
        ]
    }
    assert len(_snapshots_from_trial_json(doc)) == 2
    recorded = _snapshots_from_trial_json(doc, chart_only=True)
    assert len(recorded) == 1 and recorded[0]["time_ns"] == "500000000"
    svg = render(1, recorded, None, "clock", "<script>surprise</script>")
    root = ET.fromstring(svg)
    assert not root.findall("s:script", NS)
    assert b"&lt;script&gt;" in svg and b"<script>" not in svg
    assert filename(12) == "health-timeline-trial-12.svg"


def test_verifier_collects_svg_and_markdown(tmp_path):
    import hashlib
    import importlib.metadata
    import json
    import subprocess
    import sys
    from pathlib import Path

    import pytest

    pytest.importorskip("livingproof_verifier")
    config = tmp_path / "verifier.json"
    config.write_text(
        json.dumps(
            {
                "format": "livingproof-verifier-config/2.0.0",
                "trial": {
                    "name": "health-timeline-mock",
                    "world": {"id": "hallway-open", "version": "0.2.0"},
                    "duration_s": 0.2,
                },
                "evaluators": [
                    {
                        "package": "livingproof-evaluator-health",
                        "version": importlib.metadata.version("livingproof-evaluator-health"),
                    }
                ],
            }
        )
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
    )
    assert proc.returncode == 0, proc.stderr
    (run_json,) = (results / "runs").glob("*/run.json")
    run = json.loads(run_json.read_text())
    assert run["evaluators"][0]["grading"] == "none"
    # Graded by default (#419): the mock trial records no posture, so Health is
    # INCONCLUSIVE rather than advisory.
    assert "participation" not in run["evaluators"][0]
    assert run["evaluators"][0]["verdict"] == "INCONCLUSIVE"
    (chart,) = [a for a in run["artifacts"] if a["path"].endswith(".svg")]
    assert chart["role"] == "evaluator-output"
    assert chart["producer"] == "livingproof-health"
    assert chart["media_type"] == "image/svg+xml"
    assert (
        chart["sha256"]
        == hashlib.sha256((run_json.parent / chart["path"]).read_bytes()).hexdigest()
    )
    (md,) = [a for a in run["artifacts"] if a["path"].endswith("health.md")]
    assert md["role"] == "evaluator-output"
    assert filename(1) in (run_json.parent / md["path"]).read_text()


def test_chart_only_fallback_frame_and_unit_are_not_invented():
    canonical = {"position": [0.0, 0.0, 0.7], "quaternion": [1.0, 0.0, 0.0, 0.0]}
    legacy = {"position": [0.0, 0.0, 0.7], "orientation": [1.0, 0.0, 0.0, 0.0]}
    doc = {
        "observations": [
            {"step": 0, "time_s": 0.0, "values": {"base_pose": canonical}},
            {"step": 1, "time_s": 0.1, "values": {"base_pose": legacy}},
        ]
    }
    snaps = _snapshots_from_trial_json(doc, chart_only=True)
    assert snaps[0]["items"]["base_pose"]["frame_id"] == "world"
    assert snaps[0]["items"]["base_pose"]["unit"] == "m"
    assert snaps[0]["items"]["base_pose"]["orientation"]["w"] == 1.0
    assert snaps[1]["items"]["base_pose"]["frame_id"] is None
    assert snaps[1]["items"]["base_pose"]["unit"] is None


def test_chart_ignores_nonworld_pose_and_unreferenced_orientation_sensor():
    frame = sample(0, 0.5, [1, 0, 0, 0], "robot-local")
    frame["items"]["sensors"] = {"orientation_pelvis": [1, 0, 0, 0]}
    svg = render(1, [frame], 0.4, "clock", "source")
    assert not ET.fromstring(svg).findall("s:path", NS)
    assert b"non-world" in svg


def test_extreme_finite_quaternion_scaling_does_not_report_falsely_upright():
    import pytest

    from livingproof_evaluator_health.timeline import _tilt_degrees

    for scalar in (1e-320, 1e308):
        assert _tilt_degrees([0.0, scalar, 0.0, 0.0]) == 180.0
        assert _tilt_degrees([scalar, scalar, 0.0, 0.0]) == pytest.approx(90.0)
    assert _tilt_degrees([0.0, 0.0, 0.0, 0.0]) is None
    assert _tilt_degrees([float("inf"), 0.0, 0.0, 0.0]) is None
