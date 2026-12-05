# SPDX-License-Identifier: Apache-2.0
"""Consumer proof rejects false successes, using tiny synthetic artifact fixtures."""

import hashlib
import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("consumer", ROOT / "tools/assert_consumer.py")
consumer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(consumer)
SHA = "a" * 40


@pytest.fixture
def artifacts(tmp_path):
    tmp_path = tmp_path / "unitree-g1-stock-mujoco-hallway" / "stock"
    tmp_path.mkdir(parents=True)
    line = f"{consumer.REPOSITORY}@{SHA}/livingproof-evaluator.json"
    plan = {
        "evaluators": {"lines": [line]},
        "definitions": [{"execution": "capability-verifier", "configurations": ["stock"]}],
    }
    robot = {
        "repository": "Living-Proof-Labs/livingproof-unitree-g1",
        "ref": "d554c8243a12849dc7fe8acc1921bb3d4e5239a7",
    }
    plan["robot"] = robot.copy()
    plan["definitions"][0]["robot"] = robot.copy()
    plan["definitions"][0]["artifactPrefix"] = "vra-unitree-g1-stock-mujoco-hallway-"
    prefix = "vra-unitree-g1-stock-mujoco-hallway-evidence-stock/"
    # Actual final ZIP layout from hosted artifact 15281592512, with small synthetic bytes.
    paths = [
        ("observation", prefix + "trials/trial-01.json", "evidence/trials/trial-01.json"),
        ("evidence-manifest", prefix + "manifest.json", "evidence/manifest.json"),
        ("media-manifest", "media.json", "evidence/mcap/media.json"),
        ("recording", "trial-01.mcap", "evidence/mcap/mcap/trial-01.mcap"),
        ("robot-recording", "trial-01.robot.mcap", "evidence/mcap/mcap/trial-01.robot.mcap"),
    ]
    inputs = []
    for role, original, final in paths:
        data = role.encode()
        path = tmp_path / final
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        inputs.append({"role": role, "uri": original, "sha256": hashlib.sha256(data).hexdigest()})
    (tmp_path / "evidence/evidence-ending.json").write_bytes(b"unrelated retained evidence")
    binding = {"index": 1, "observation_sha256": inputs[0]["sha256"]}
    details = {
        "format": "livingproof-evaluator-health/1",
        "trials": [
            {"trial": {**binding, "configuration": "stock"}, "simulator": {"sample_count": 2}}
        ],
    }
    raw = json.dumps(details).encode()
    (tmp_path / "health.json").write_bytes(raw)
    record = {
        "line": line,
        "repo": consumer.REPOSITORY,
        "ref": SHA,
        "commit": SHA,
        "package_name": "livingproof-evaluator-health",
        "installed_version": "1.4.2.dev1",
        "exit_code": 0,
        "outcome": "result",
    }
    result = {
        "evaluator": {"id": consumer.IDENTITY, "kind": "advisory", "version": "1.4.2-dev.1"},
        "inputs": inputs,
        "advisory": {
            "trials": [binding],
            "details_file": {"uri": "health.json", "sha256": hashlib.sha256(raw).hexdigest()},
        },
    }
    report = {
        "source_bundle": {
            "assessment": {
                "advisory_provenance": {consumer.IDENTITY: record},
                "advisory_results": {consumer.IDENTITY: result},
            }
        }
    }
    (tmp_path / "report.html").write_text("report fixture")
    return tmp_path, plan, report


def run(fixture):
    root, plan, report = fixture
    (root.parent / "plan.json").write_text(json.dumps(plan))
    (root / "report.json").write_text(json.dumps(report))
    write_sums(root)
    return consumer.verify(root.parent / "plan.json", root, SHA)


def test_accepts_bound_success(artifacts):
    assert run(artifacts)["samples"] == 2


@pytest.mark.parametrize(
    "field,value",
    [
        ("commit", "b" * 40),
        ("ref", "v1.4.1"),
        ("outcome", "refused"),
        ("exit_code", 2),
        ("installed_version", ""),
    ],
)
def test_rejects_wrong_or_unsuccessful_source(artifacts, field, value):
    artifacts[2]["source_bundle"]["assessment"]["advisory_provenance"][consumer.IDENTITY][field] = (
        value
    )
    with pytest.raises(ValueError):
        run(artifacts)


@pytest.mark.parametrize("kind", ["extra", "fixture", "tamper", "missing", "integrity", "trial"])
def test_rejects_false_proof(artifacts, kind):
    root, plan, report = artifacts
    assessment = report["source_bundle"]["assessment"]
    if kind == "extra":
        plan["evaluators"]["lines"].append("another evaluator")
    elif kind == "fixture":
        plan["definitions"][0]["execution"] = "fixture"
    elif kind == "tamper":
        (root / "evidence/mcap/mcap/trial-01.mcap").write_bytes(b"changed")
    elif kind == "missing":
        (root / "health.json").unlink()
    elif kind == "integrity":
        assessment["integrity_results"] = {"other": {}}
    else:
        assessment["advisory_results"][consumer.IDENTITY]["advisory"]["trials"] = []
    with pytest.raises((ValueError, OSError)):
        run(artifacts)


def test_workflow_trust_boundary_and_lock():
    workflow = (ROOT / ".github/workflows/verify.yml").read_text()
    consumer_job = workflow.split("\n  consumer:\n")[1].split("\n  consumer-proof:")[0]
    assert "needs: verify" in consumer_job
    assert "github.event_name == 'push' && github.ref == 'refs/heads/main'" in consumer_job
    assert "comment: ${{ github.event_name == 'pull_request' }}" in consumer_job
    assert "github.event.pull_request.head.repo.full_name == github.repository" in consumer_job
    assert "@${{ github.sha }}/livingproof-evaluator.json" in consumer_job
    (pin,) = re.findall(
        r"(?m)^    uses: Living-Proof-Labs/verification-reports-action/"
        r"\.github/workflows/report\.yml@([0-9a-f]{40})(?: +#.*)?$",
        consumer_job,
    )
    assert "pull_request_target:" not in workflow
    assert "secrets: inherit" not in workflow
    proof = workflow.split("\n  consumer-proof:\n")[1].split("\n  consumer-skip:")[0]
    assert "pull-requests: write" not in proof
    assert re.findall(
        r"(?m)^        uses: Living-Proof-Labs/verification-reports-action/site@"
        r"([0-9a-f]{40})(?: +#.*)?$",
        proof,
    ) == [pin]
    lock = json.loads(
        (ROOT / "tests/consumer/unitree-g1-stock-mujoco-hallway.lock.json").read_bytes()
    )
    definition = ROOT / "tests/consumer" / lock["definition"]["path"]
    assert hashlib.sha256(definition.read_bytes()).hexdigest() == lock["definition"]["sha256"]
    assert f"repository: {lock['robot']['repository']}" in consumer_job
    assert f"ref: {lock['robot']['commit']} # {lock['robot']['ref']}" in consumer_job
    assert "evaluators" not in lock
    assert lock["plan"]["trials"]["count"] == 1


@pytest.mark.parametrize("target", ["robot", "matrix"])
def test_rejects_evaluator_caller_as_robot(artifacts, target):
    plan = artifacts[1]
    destination = plan["robot"] if target == "robot" else plan["definitions"][0]["robot"]
    destination.update(repository=consumer.REPOSITORY, ref=SHA)
    with pytest.raises(ValueError, match="robot"):
        run(artifacts)


@pytest.mark.parametrize(
    "event,ref,head_repo,expected",
    [
        ("push", "refs/heads/main", "", True),
        ("push", "refs/heads/feature", "", False),
        ("pull_request", "refs/pull/22/merge", consumer.REPOSITORY, True),
        ("pull_request", "refs/pull/22/merge", "fork/health", False),
        ("merge_group", "refs/heads/gh-readonly-queue/main/test", consumer.REPOSITORY, False),
    ],
)
def test_actual_consumer_condition(event, ref, head_repo, expected):
    workflow = (ROOT / ".github/workflows/verify.yml").read_text()
    job = workflow.split("\n  consumer:\n")[1].split("\n  consumer-proof:")[0]
    condition = job.split("    if: >-\n")[1].split("    permissions:")[0].strip()
    for key, value in {
        "github.event.pull_request.head.repo.full_name": head_repo,
        "github.event_name": event,
        "github.repository": consumer.REPOSITORY,
        "github.ref": ref,
    }.items():
        condition = condition.replace(key, repr(value))
    # Evaluate only this checked-in boolean expression, with no builtins available.
    condition = condition.replace("||", "or").replace("&&", "and")
    assert eval(" ".join(condition.splitlines()), {"__builtins__": {}}) is expected


def write_sums(root):
    (root / "SHA256SUMS").write_text(
        "".join(
            f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(root).as_posix()}\n"
            for path in sorted(root.rglob("*"))
            if path.is_file() and path.name != "SHA256SUMS"
        )
    )


def test_collected_zip_refuses_wrong_tested_sha(artifacts):
    run(artifacts)
    root = artifacts[0]
    with pytest.raises(ValueError, match="tested Health commit"):
        consumer.verify(root.parent / "plan.json", root, "b" * 40)


@pytest.mark.parametrize(
    "change", ["tamper", "extra", "missing", "symlink", "duplicate", "traversal"]
)
def test_complete_manifest_and_containment(artifacts, change):
    run(artifacts)
    root = artifacts[0]
    evidence = root / "evidence/evidence-ending.json"
    if change == "tamper":
        evidence.write_bytes(b"changed unrelated evidence")
    elif change == "extra":
        (root / "unlisted.txt").write_bytes(b"extra")
    elif change == "missing":
        evidence.unlink()
    elif change == "symlink":
        evidence.unlink()
        evidence.symlink_to(root / "health.json")
    elif change == "duplicate":
        sums = root / "SHA256SUMS"
        sums.write_text(sums.read_text() + sums.read_text().splitlines()[0] + "\n")
    else:
        sums = root / "SHA256SUMS"
        sums.write_text(sums.read_text() + "a" * 64 + "  ../outside\n")
    with pytest.raises((ValueError, OSError)):
        consumer.verify(root.parent / "plan.json", root, SHA)


def test_input_uri_is_not_a_free_form_search_hint(artifacts):
    result = artifacts[2]["source_bundle"]["assessment"]["advisory_results"][consumer.IDENTITY]
    result["inputs"][0]["uri"] = "../manifest.json"
    with pytest.raises(ValueError, match="intermediate evidence path"):
        run(artifacts)
