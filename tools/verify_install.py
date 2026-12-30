# SPDX-License-Identifier: Apache-2.0
"""Build and exercise a clean wheel install outside the checkout; never publish."""

import hashlib
import json
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(*args, cwd=ROOT):
    return subprocess.check_output(args, cwd=cwd, text=True).strip()


with tempfile.TemporaryDirectory(prefix="health-install-") as directory:
    root = Path(directory)
    run("uv", "build", "--wheel", "--out-dir", str(root / "dist"))
    run("uv", "venv", "--python", sys.executable, str(root / "env"))
    python = str(root / "env/bin/python")
    wheel = next((root / "dist").glob("*.whl"))
    run("uv", "pip", "install", "--python", python, str(wheel), cwd=root)
    # livingproof-verifier resolves {"package": "livingproof-evaluator-health"} from the
    # installed distribution's files, so the clean wheel install must carry the descriptor.
    installed_descriptor = Path(
        run(
            python,
            "-c",
            "from importlib.metadata import distribution; "
            "print(distribution('livingproof-evaluator-health').locate_file("
            "'livingproof_evaluator_health/livingproof-evaluator.json'))",
            cwd=root,
        )
    )
    assert installed_descriptor.is_file(), f"wheel install lacks {installed_descriptor.name}"
    assert installed_descriptor.read_bytes() == (ROOT / "livingproof-evaluator.json").read_bytes()
    assert json.loads(installed_descriptor.read_text())["id"] == "livingproof-health"
    cli = (python, "-m", "livingproof_evaluator_health")
    installed = run(*cli, "--version", cwd=root)
    assert installed == run(sys.executable, "-m", "livingproof_evaluator_health", "--version")
    assert "--evidence" in run(*cli, "--help", cwd=root)
    fixture = ROOT / "tests/fixtures/original-recording"
    for name in ("health.json", "repeat.json"):
        run(
            *cli,
            "--evidence",
            str(fixture / "evidence"),
            "--media",
            str(fixture / "media"),
            "--trial",
            "1",
            "--output",
            name,
            cwd=root,
        )
    data = (root / "health.json").read_bytes()
    assert data == (root / "repeat.json").read_bytes()
    result = json.loads(data)
    assert result["simulator"]["sample_count"] == 614
    assert result["simulator"]["minimum_recorded_base_height_by_frame"] == {
        "world": {"height_m": 0.74637, "time_ns": "4440000000"}
    }
    # Exercise mandatory DataEnd through the actual clean-installed wheel too.
    recorded = root / "recording"
    shutil.copytree(fixture, recorded)
    media_path = recorded / "media/media.json"
    media = json.loads(media_path.read_text())
    media["format"] = "livingproof-hallway-media/2.2.0"

    def record(opcode, body):
        return struct.pack("<BQ", opcode, len(body)) + body

    magic = b"\x89MCAP0\r\n"
    for valid in (False, True):
        content = (
            magic
            + record(1, bytes(8))
            + (record(15, bytes(4)) if valid else b"")
            + record(2, bytes(20))
            + magic
        )
        robot = recorded / "media/mcap/robot.mcap"
        robot.write_bytes(content)
        media["trials"][0]["robot_mcap"] = {
            "path": "mcap/robot.mcap",
            "bytes": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
        }
        media_path.write_text(json.dumps(media))
        target = root / ("valid-empty.json" if valid else "malformed.json")
        checked = subprocess.run(
            [
                *cli,
                "--evidence",
                str(recorded / "evidence"),
                "--media",
                str(recorded / "media"),
                "--trial",
                "1",
                "--output",
                str(target),
            ],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if valid:
            assert checked.returncode == 0, checked.stderr
            assert json.loads(target.read_text())["robot"]["status"] == "no robot health telemetry"
        else:
            assert checked.returncode == 2 and "DataEnd" in checked.stderr, checked.stderr
            assert not target.exists()
    hallway = ROOT / "tests/fixtures/historical-hallway"
    for name in ("hallway.json", "hallway-repeat.json"):
        run(
            *cli,
            "--evidence",
            str(hallway),
            "--media",
            str(hallway),
            "--trial",
            "1",
            "--output",
            name,
            cwd=root,
        )
    hallway_data = (root / "hallway.json").read_bytes()
    assert hallway_data == (root / "hallway-repeat.json").read_bytes()
    hallway_result = json.loads(hallway_data)
    assert hallway_result["simulator"]["sample_count"] == 481
    assert hallway_result["simulator"]["minimum_recorded_base_height_by_frame"] == {
        "world": {"height_m": 0.70652, "time_ns": "2900000000"}
    }
    # Producer route through-places remain null until visited. Synthetic variant
    # of the retained route fixture, with both hash bindings updated explicitly.
    unvisited = root / "unvisited-route"
    shutil.copytree(fixture, unvisited)
    observation_path = unvisited / "evidence/trials/trial-01.json"
    observation = json.loads(observation_path.read_text())
    observation.update(end="time_limit", exit_time=None)
    observation["places_entered"]["corner"] = None
    observation_path.write_text(json.dumps(observation))
    observation_hash = hashlib.sha256(observation_path.read_bytes()).hexdigest()
    for relative in ("evidence/manifest.json", "media/media.json"):
        target = unvisited / relative
        doc = json.loads(target.read_text())
        if relative.startswith("evidence"):
            doc["trials"]["results"][0]["sha256"] = observation_hash
        else:
            doc["trials"][0]["observation_sha256"] = observation_hash
        target.write_text(json.dumps(doc))
    run(
        *cli,
        "--evidence",
        str(unvisited / "evidence"),
        "--media",
        str(unvisited / "media"),
        "--trial",
        "1",
        "--output",
        "unvisited-health.json",
        cwd=root,
    )
    unvisited_result = json.loads((root / "unvisited-health.json").read_text())
    assert unvisited_result["trial"]["observation_sha256"] == observation_hash
    assert unvisited_result["simulator"]["sample_count"] == 614
    # Actual published G1 evidence through the descriptor entry point, using
    # packaged criterion bytes from this installed wheel outside the checkout.
    current = ROOT / "tests/fixtures/height-criterion"
    advisory_output = root / "current/result.json"
    implementation = json.loads((ROOT / "livingproof-evaluator.json").read_text())
    advisory_cli = (python, "-m", implementation["entrypoint"]["module"])
    run(
        *advisory_cli,
        str(current / "manifest.json"),
        "--media",
        str(current / "mcap"),
        "--out",
        str(advisory_output),
        "--advisory",
        cwd=root,
    )
    envelope = json.loads(advisory_output.read_text())
    assert envelope["format"] == implementation["result"]
    assert envelope["evaluator"]["id"] == implementation["id"]
    assert implementation["grading"] == "none"
    assert "kind" not in envelope["evaluator"]
    assert envelope["descriptor"]["tier"] == "observation"
    assert not {"verdict", "grade", "scenario", "integrity"} & envelope.keys()
    advisory = envelope["advisory"]
    replay_path = advisory_output.parent / advisory["details_file"]["uri"]
    assert (
        hashlib.sha256(replay_path.read_bytes()).hexdigest() == advisory["details_file"]["sha256"]
    )
    assert "at or above 0.5 m" in advisory["summary"]
    assert "0.74814 m at 8.46 s" in advisory["details"]
    assert "574 matching samples; 0 unavailable from 0 to 11.46 s" in advisory["details"]
    assert "No robot health telemetry" in advisory["details"]
    current_replay = json.loads((advisory_output.parent / "health.json").read_text())
    assert current_replay["trials"][0]["simulator"]["sample_count"] == 574
    graded_output = root / "graded/result.json"
    run(
        *advisory_cli,
        str(current / "manifest.json"),
        "--media",
        str(current / "mcap"),
        "--out",
        str(graded_output),
        cwd=root,
    )
    graded = json.loads(graded_output.read_text())
    assert graded["format"] == implementation["result"]
    assert "advisory" not in graded
    assert graded["scenario"]["verdict"] in {"PASS", "FAIL", "INCONCLUSIVE"}
    assert "verdict" not in graded and "grade" not in graded
    refusal_output = root / "refused/result.json"
    refused = subprocess.run(
        [*advisory_cli, str(current / "manifest.json"), "--out", str(refusal_output)],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert implementation["exit_codes"][str(refused.returncode)] == "refused"
    assert refused.stderr.strip() == "Health was not run: media missing."
    assert not refusal_output.exists() and not refusal_output.with_name("health.json").exists()
    summary = {
        "installed": installed,
        "health_version": result["health_version"],
        "wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
        "result_sha256": hashlib.sha256(data).hexdigest(),
        "sample_count": 614,
        "minimum_height_m": 0.74637,
        "time_ns": "4440000000",
        "repeat_identical": True,
        "missing_data_end_refused": True,
        "valid_empty_robot_verified": True,
        "historical_hallway_sample_count": 481,
        "historical_hallway_repeat_identical": True,
        "unvisited_route_place_verified": True,
        "hosted_stock_baseline_replayed": True,
        "hosted_source_run": "46122371783",
        "recorded_base_height_threshold_m": 0.5,
        "hosted_stock_sample_count": 574,
        "advisory_result_format": envelope["format"],
        "advisory_details_sha256": advisory["details_file"]["sha256"],
        "advisory_missing_media_refusal": refused.returncode,
        "hosted_stock_minimum_height_m": 0.74814,
        "hosted_stock_minimum_time_ns": "8460000000",
        "scope": "candidate clean install; not a released artifact",
    }
    (ROOT / "artifacts").mkdir(exist_ok=True)
    (ROOT / "artifacts/install-evidence.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, sort_keys=True))
