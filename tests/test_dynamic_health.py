# SPDX-License-Identifier: Apache-2.0
"""Functional tests for dynamic robot-adapter health items and host vitals (#319).

Fixtures under tests/fixtures/phase2 are real recordings copied unchanged:
G1, Go1 and T1 observation streams from livingproof-health tests/fixtures/observations
(MuJoCo and Gazebo), the G1 MuJoCo PASS/FAIL and Gazebo PASS runs from
livingproof-unitree-g1 tests/data/health, and an observation/host-health.json written
by livingproof-verifier. See the PROVENANCE files beside them.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures" / "phase2"
STATUSES = {"nominal", "attention", "unknown", "not_checked", "stale", "partial"}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_run(
    root: Path,
    *,
    robot: str | None = "g1",
    engine: str = "mujoco",
    sim: Path | None = None,
    rob: Path | None = None,
    host: str | bytes | None = "recorded",
    configuration: str | None = "playground",
    scenario: str = "walk-hallway",
    run_json: bool = True,
) -> Path:
    ev = root / "evidence-manifest"
    trial = ev / "trials" / "t" / "trial.json"
    trial.parent.mkdir(parents=True, exist_ok=True)
    trial_bytes = b'{"end":"mission-done","observations":[]}'
    trial.write_bytes(trial_bytes)
    name = f"{robot or 'robot'}-{engine}-{scenario}"
    manifest: dict = {
        "format": "livingproof-hallway-evidence/2.0.0",
        "id": name,
        "scenario": f"{scenario}@0.2.0",
        "parameters": {"fall_base_height": 0.5},
        "world": {"id": "hallway-open", "version": "0.2.0"},
        "trial": {
            "name": name,
            "path": "trials/t/trial.json",
            "sha256": _sha(trial_bytes),
            "outcome": "PASS",
        },
    }
    if configuration:
        manifest["configuration"] = {"name": configuration}
    (ev / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    obs = root / "observation"
    obs.mkdir(parents=True, exist_ok=True)
    if sim is not None:
        shutil.copyfile(sim, obs / "sim-observations.mcap")
    if rob is not None:
        shutil.copyfile(rob, obs / "observations.mcap")
    if host == "recorded":
        shutil.copyfile(FIXTURES / "recorded-host-health.json", obs / "host-health.json")
    elif isinstance(host, bytes):
        (obs / "host-health.json").write_bytes(host)
    elif isinstance(host, str):
        (obs / "host-health.json").write_text(host, encoding="utf-8")
    if run_json and robot is not None:
        record = {
            "format": "livingproof-run/1",
            "trial": {"name": name},
            "scenario": {"id": scenario, "version": "0.2.0"},
            "provenance": {
                "robot": {"name": robot, "distribution": f"livingproof-{robot}"},
                "simulator": {"name": engine},
            },
        }
        (root / "run.json").write_text(json.dumps(record), encoding="utf-8")
    return ev / "manifest.json"


def run_health(
    manifest: Path, out: Path, pythonpath: Path | None = None
) -> subprocess.CompletedProcess[str]:
    import os

    env = dict(os.environ)
    if pythonpath is not None:
        env["PYTHONPATH"] = str(pythonpath)
    return subprocess.run(
        [sys.executable, "-m", "livingproof_evaluator_health", str(manifest), "--out", str(out)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env=env,
    )


def evaluate(tmp_path: Path, name: str = "run", pythonpath: Path | None = None, **kwargs):
    manifest = make_run(tmp_path / name, **kwargs)
    out = tmp_path / f"{name}-out"
    proc = run_health(manifest, out, pythonpath)
    assert proc.returncode == 0, proc.stderr
    health = json.loads((out / "health.json").read_text(encoding="utf-8"))
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    return out, health, result


class _FakeAdapter:
    """Minimal contract-conforming adapter registered for tests."""

    def declared_items(self):
        from livingproof_health import HealthItem

        return (
            HealthItem("upright", "Fake robot upright", unit="m"),
            HealthItem("real.battery", "Real battery", unit="percent", real_robot_only=True),
        )

    def evaluate(self, observation):
        from livingproof_health import HealthItemResult

        snapshot = observation.snapshot or {}
        pose = (snapshot.get("items") or {}).get("base_pose")
        if not isinstance(pose, dict):
            return [HealthItemResult("upright", "unknown", None, None, "no base pose")]
        height = pose["position"]["z"]
        status = "nominal" if height >= 0.2 else "attention"
        return [HealthItemResult("upright", status, height, observation.time_ns)]


def _register(monkeypatch, tmp_path: Path, names: dict[str, str]) -> None:
    """Register adapters through real entry-point metadata in a temporary dist-info."""
    site = tmp_path / "fake-site"
    info = site / "fake_robot_adapters-0.0.1.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: fake-robot-adapters\nVersion: 0.0.1\n", encoding="utf-8"
    )
    lines = ["[livingproof.health_adapters]"] + [f"{k} = {v}" for k, v in names.items()]
    (info / "entry_points.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (site / "fake_health_adapter_module.py").write_text(
        f"import sys\nsys.path.insert(0, {str(Path(__file__).parent)!r})\nfrom test_dynamic_health import _FakeAdapter\n",
        encoding="utf-8",
    )
    return site


def _trial(health):
    return health["dynamic_health"]["trials"][0]


def _items(health, adapter=None):
    return {
        (i["adapter"], i["id"]): i
        for i in _trial(health)["items"]
        if adapter is None or i["adapter"] == adapter
    }


# --- structure, advisory, backward compatibility -------------------------------------


def test_dynamic_health_section_is_advisory_and_keeps_existing_fields(tmp_path):
    _out, health, result = evaluate(
        tmp_path,
        sim=FIXTURES / "g1-mujoco-pass" / "sim-observations.mcap",
        rob=FIXTURES / "g1-mujoco-pass" / "observations.mcap",
    )
    assert health["format"] == "livingproof-evaluator-health/1"
    trial = health["trials"][0]
    # Fields read by the released livingproof-reporter 5.15.0 Health panel.
    for key in ("trial", "name", "source", "threshold", "metrics", "not_recorded", "availability"):
        assert key in trial
    assert "dynamic_health" not in trial
    dynamic = health["dynamic_health"]
    assert dynamic["advisory"] is True
    assert dynamic["grading"] == "none"
    assert dynamic["participation"] == "advisory"
    assert dynamic["entry_point_group"] == "livingproof.health_adapters"
    assert "verdict" not in result and "grade" not in result
    assert "verdict" not in json.dumps(dynamic)
    descriptor = json.loads((ROOT / "livingproof-evaluator.json").read_text(encoding="utf-8"))
    assert descriptor["grading"] == "none"


def test_named_items_carry_status_units_freshness_behavior_and_evidence(tmp_path):
    _, health, _ = evaluate(
        tmp_path,
        sim=FIXTURES / "mujoco-g1-sim.mcap",
        rob=FIXTURES / "mujoco-g1-robot.mcap",
    )
    items = _trial(health)["items"]
    assert items
    for item in items:
        assert item["status"] in STATUSES
        for key in ("id", "adapter", "unit", "observed_at_ns", "age_ns", "behavior", "evidence"):
            assert key in item, key
        assert isinstance(item["evidence"], list)
    host = _items(health, "host-vitals")
    assert set(host) == {
        ("host-vitals", "host.cpu"),
        ("host-vitals", "host.memory"),
        ("host-vitals", "host.disk"),
    }
    for item in host.values():
        assert item["unit"] == "percent"
        assert item["evidence"][0]["uri"] == "observation/host-health.json"
        assert len(item["evidence"][0]["sha256"]) == 64


# --- robot adapter discovery ----------------------------------------------------------


def test_missing_robot_adapter_is_explicit_no_coverage_never_healthy(tmp_path):
    _, health, _ = evaluate(
        tmp_path,
        robot="go1",
        sim=FIXTURES / "mujoco-go1-sim.mcap",
        rob=FIXTURES / "mujoco-go1-robot.mcap",
    )
    robot = _trial(health)["adapters"]["robot"]
    assert robot["robot"] == "go1"
    assert robot["adapter"] == "lpl_go1"
    assert robot["coverage"] == "none"
    assert robot["status"] == "not_checked"
    assert "no robot-specific coverage (not healthy)" in robot["reason"]
    assert not _items(health, "lpl_go1")
    assert all(
        i["status"] != "nominal" or i["adapter"] == "host-vitals" for i in _trial(health)["items"]
    )


def test_unidentified_robot_reports_no_robot_specific_coverage(tmp_path):
    manifest = make_run(tmp_path / "run", robot=None, run_json=False, sim=None)
    # Trial name without a robot token.
    doc = json.loads(manifest.read_text())
    doc["id"] = "closed-loop"
    doc["trial"]["name"] = "closed-loop"
    manifest.write_text(json.dumps(doc))
    out = tmp_path / "out"
    assert run_health(manifest, out).returncode == 0
    health = json.loads((out / "health.json").read_text())
    robot = _trial(health)["adapters"]["robot"]
    assert robot["coverage"] == "none" and robot["status"] == "not_checked"
    assert "no robot-specific coverage" in robot["reason"]


def test_registered_robot_adapter_is_discovered_and_executed(tmp_path, monkeypatch):
    site = _register(monkeypatch, tmp_path, {"lpl_go1": "fake_health_adapter_module:_FakeAdapter"})
    _, health, _ = evaluate(
        tmp_path,
        pythonpath=site,
        robot="go1",
        sim=FIXTURES / "gazebo-go1-sim.mcap",
        rob=FIXTURES / "gazebo-go1-robot.mcap",
        engine="gazebo",
    )
    robot = _trial(health)["adapters"]["robot"]
    assert robot["adapter"] == "lpl_go1"
    assert robot["status"] == "checked"
    assert robot["coverage"] in {"covered", "partial"}
    items = _items(health, "lpl_go1")
    assert items[("lpl_go1", "upright")]["status"] == "nominal"
    battery = items[("lpl_go1", "real.battery")]
    assert battery["status"] == "unknown" and battery["real_robot_only"] is True
    assert battery["value"] is None
    assert items[("lpl_go1", "upright")]["evidence"][0]["role"] == "recording"


def test_adapter_registered_under_plain_robot_name_is_found(tmp_path, monkeypatch):
    site = _register(monkeypatch, tmp_path, {"t1": "fake_health_adapter_module:_FakeAdapter"})
    _, health, _ = evaluate(
        tmp_path,
        robot="t1",
        pythonpath=site,
        sim=FIXTURES / "mujoco-t1-sim.mcap",
        rob=FIXTURES / "mujoco-t1-robot.mcap",
    )
    assert _trial(health)["adapters"]["robot"]["adapter"] == "t1"
    assert _items(health, "t1")[("t1", "upright")]["status"] in {"nominal", "attention"}


def _g1_adapter_installed() -> bool:
    from livingproof_health import load_health_adapter

    return load_health_adapter("lpl_g1").found


@pytest.mark.skipif(not _g1_adapter_installed(), reason="reference G1 adapter not installed")
@pytest.mark.parametrize("case", ["g1-mujoco-pass", "g1-gazebo-pass"])
def test_reference_g1_adapter_items_on_real_recordings(tmp_path, case):
    engine = "gazebo" if "gazebo" in case else "mujoco"
    _, health, _ = evaluate(
        tmp_path,
        engine=engine,
        sim=FIXTURES / case / "sim-observations.mcap",
        rob=FIXTURES / case / "observations.mcap",
    )
    robot = _trial(health)["adapters"]["robot"]
    assert robot["adapter"] == "lpl_g1" and robot["status"] == "checked"
    items = _items(health, "lpl_g1")
    assert items[("lpl_g1", "upright")]["status"] in {"nominal", "attention"}
    for real in robot["real_robot_only_items"]:
        assert items[("lpl_g1", real)]["status"] == "unknown"


# --- host vitals ----------------------------------------------------------------------


def test_host_vitals_present(tmp_path):
    _, health, _ = evaluate(tmp_path, sim=FIXTURES / "mujoco-t1-sim.mcap", robot="t1")
    host = _trial(health)["adapters"]["host-vitals"]
    assert host["host_health"]["status"] == "recorded"
    assert host["host_health"]["sample_count"] == 2
    statuses = {i["status"] for i in _items(health, "host-vitals").values()}
    # The recorded start sample has no cpu_percent: unknown, never healthy.
    assert statuses <= {"nominal", "stale", "unknown"}
    assert "nominal" in statuses or "stale" in statuses


@pytest.mark.parametrize(
    "host",
    [None, b"{not json", b"\xff\xfe", "[]", json.dumps({"format": "other/1", "samples": []})],
)
def test_host_vitals_missing_or_unreadable_is_unknown(tmp_path, host):
    _, health, _ = evaluate(tmp_path, sim=FIXTURES / "mujoco-g1-sim.mcap", host=host)
    items = _items(health, "host-vitals")
    assert len(items) == 3
    for item in items.values():
        assert item["status"] == "unknown"
        assert item["value"] is None
        assert item["reason"]
    assert _trial(health)["adapters"]["host-vitals"]["coverage"] == "none"


# --- behavior context -----------------------------------------------------------------


def test_behavior_context_from_run_json_and_manifest(tmp_path):
    _, health, _ = evaluate(
        tmp_path,
        robot="g1",
        engine="gazebo",
        configuration="stock",
        sim=FIXTURES / "gazebo-g1-sim.mcap",
    )
    trial = _trial(health)
    behavior = trial["behavior"]
    assert behavior["scenario"] == "walk-hallway@0.2.0"
    assert behavior["configuration"] == "stock"
    assert behavior["robot"] == "g1"
    assert behavior["simulator"] == "gazebo"
    assert behavior["trial"] == "g1-gazebo-walk-hallway"
    assert behavior["trial_outcome"] == "PASS"
    assert trial["adapters"]["robot"]["robot_source"] == "run.json provenance.robot"
    roles = {c["role"] for c in trial["context_sources"]}
    assert {"run-record", "evidence-manifest"} <= roles
    for item in trial["items"]:
        assert item["behavior"] == behavior


def test_robot_identified_from_trial_name_without_run_json(tmp_path):
    _, health, _ = evaluate(
        tmp_path, robot="t1", run_json=False, engine="gazebo", sim=FIXTURES / "gazebo-t1-sim.mcap"
    )
    robot = _trial(health)["adapters"]["robot"]
    assert robot["robot"] == "t1"
    assert robot["robot_source"] == "trial name"


# --- replayable snapshots -------------------------------------------------------------


def test_replayable_snapshots_written_to_result_dir(tmp_path):
    from livingproof_health.snapshots import Replay

    out, health, _ = evaluate(
        tmp_path,
        sim=FIXTURES / "g1-mujoco-pass" / "sim-observations.mcap",
        rob=FIXTURES / "g1-mujoco-pass" / "observations.mcap",
    )
    path = out / "health-snapshots.json"
    assert path.is_file()
    data = path.read_bytes()
    ref = _trial(health)["snapshots"]
    assert ref["uri"] == "health-snapshots.json"
    assert ref["format"] == "livingproof-health/1"
    assert ref["sha256"] == _sha(data)
    replay = Replay.from_json(data.decode("utf-8"))
    samples = list(replay)
    assert len(samples) == ref["count"] == 473
    assert "health/host-vitals" in samples[0]["items"]
    assert samples[-1]["time_ns"] >= samples[0]["time_ns"]


def test_no_recordings_still_reports_unknown_not_healthy(tmp_path):
    out, health, _ = evaluate(tmp_path, sim=None, rob=None, host=None)
    trial = _trial(health)
    assert trial["observations"]["status"] == "not_checked"
    assert (out / "health-snapshots.json").is_file()
    for item in _items(health, "host-vitals").values():
        assert item["status"] == "unknown"


def test_existing_snapshot_file_is_never_overwritten(tmp_path):
    manifest = make_run(tmp_path / "run", sim=FIXTURES / "mujoco-g1-sim.mcap")
    out = tmp_path / "out"
    out.mkdir()
    (out / "health-snapshots.json").write_text("keep", encoding="utf-8")
    proc = run_health(manifest, out)
    assert proc.returncode == 2
    assert (out / "health-snapshots.json").read_text() == "keep"
    assert not (out / "health.json").exists()


def test_legacy_multi_trial_path_adds_dynamic_health(tmp_path):
    original = Path(__file__).parent / "fixtures" / "original-recording"
    result = tmp_path / "result.json"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "livingproof_evaluator_health",
            str(original / "evidence" / "manifest.json"),
            "--media",
            str(original / "media"),
            "--out",
            str(result),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    health = json.loads((tmp_path / "health.json").read_text())
    trials = health["dynamic_health"]["trials"]
    assert len(trials) == len(health["trials"])
    assert trials[0]["adapters"]["robot"]["robot"] in {"g1", "unitree-g1"}
    assert trials[0]["adapters"]["robot"]["adapter"] == "lpl_g1"
    name = trials[0]["snapshots"]["uri"]
    assert (tmp_path / name).is_file()


# --- recordings matrix ----------------------------------------------------------------


@pytest.mark.parametrize("robot", ["g1", "go1", "t1"])
@pytest.mark.parametrize("engine", ["mujoco", "gazebo"])
def test_g1_go1_t1_mujoco_and_gazebo_recordings(tmp_path, robot, engine):
    _, health, result = evaluate(
        tmp_path,
        robot=robot,
        engine=engine,
        sim=FIXTURES / f"{engine}-{robot}-sim.mcap",
        rob=FIXTURES / f"{engine}-{robot}-robot.mcap",
    )
    trial = _trial(health)
    assert trial["observations"]["status"] == "replayed"
    assert trial["behavior"]["robot"] == robot
    assert trial["behavior"]["simulator"] == engine
    robot_cov = trial["adapters"]["robot"]
    assert robot_cov["coverage"] in {"none", "partial", "covered"}
    if robot_cov["status"] == "not_checked":
        assert robot_cov["coverage"] == "none"
    assert len(_items(health, "host-vitals")) == 3
    assert "verdict" not in result


# --- wheel packaging ------------------------------------------------------------------


def test_wheel_ships_descriptor_and_dynamic_module(tmp_path):
    subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(tmp_path)],
        cwd=ROOT,
        check=True,
        capture_output=True,
        timeout=300,
    )
    (wheel,) = tmp_path.glob("*.whl")
    names = set(zipfile.ZipFile(wheel).namelist())
    assert "livingproof_evaluator_health/livingproof-evaluator.json" in names
    assert "livingproof_evaluator_health/dynamic.py" in names
