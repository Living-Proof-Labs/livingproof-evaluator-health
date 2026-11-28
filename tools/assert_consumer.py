# SPDX-License-Identifier: Apache-2.0
"""Fail unless the released consumer ran only this Health commit successfully."""

import argparse
import hashlib
import json
import re
from pathlib import Path

REPOSITORY = "Living-Proof-Labs/livingproof-evaluator-health"
IDENTITY = "livingproof-health"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def bound_file(root, uri, digest):
    require(isinstance(uri, str) and uri != "", "missing evidence path")
    require(
        not Path(uri).is_absolute()
        and all(part not in {"", ".", ".."} for part in uri.split("/"))
        and "\\" not in uri,
        "unsafe evidence path",
    )
    path = root
    for part in uri.split("/"):
        path = path / part
        require(not path.is_symlink(), "symlink in report")
    require(path.resolve().is_relative_to(root.resolve()), "evidence escapes report")
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == digest, f"digest mismatch: {uri}")
    return data


def verify_manifest(root):
    """The collector's manifest binds every final file, not intermediate paths."""
    manifest = root / "SHA256SUMS"
    require(not manifest.is_symlink(), "symlink manifest")
    listed = {}
    for line in manifest.read_text().splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        require(match is not None, "invalid checksum manifest")
        digest, uri = match.groups()
        require(uri not in listed and uri != "SHA256SUMS", "duplicate or self-listed checksum")
        bound_file(root, uri, digest)
        listed[uri] = digest
    files = set()
    for path in root.rglob("*"):
        require(not path.is_symlink(), "symlink in report")
        if path.is_file() and path != manifest:
            files.add(path.relative_to(root).as_posix())
    require(files == set(listed), "checksum manifest does not cover the complete report")
    return listed


def collected_input(item, definition, index):
    """Map the pinned collector's exact artifact names to its final evidence tree."""
    prefix = definition["artifactPrefix"] + "evidence-stock/"
    trial = f"trial-{index:02d}"
    paths = {
        "evidence-manifest": (prefix + "manifest.json", "evidence/manifest.json"),
        "observation": (prefix + f"trials/{trial}.json", f"evidence/trials/{trial}.json"),
        "media-manifest": ("media.json", "evidence/mcap/media.json"),
        "recording": (f"{trial}.mcap", f"evidence/mcap/mcap/{trial}.mcap"),
        "robot-recording": (f"{trial}.robot.mcap", f"evidence/mcap/mcap/{trial}.robot.mcap"),
    }
    require(item["role"] in paths, "unsupported evidence role")
    original, published = paths[item["role"]]
    require(item["uri"] == original, "unexpected intermediate evidence path")
    return published


def verify(plan_path, reports, commit):
    require(re.fullmatch(r"[0-9a-f]{40}", commit), "expected a full tested commit")
    line = f"{REPOSITORY}@{commit}/livingproof-evaluator.json"
    plan = json.loads(plan_path.read_bytes())
    require(plan["evaluators"]["lines"] == [line], "only the tested Health commit may be declared")
    robot = {
        "repository": "Living-Proof-Labs/livingproof-unitree-g1",
        "ref": "d554c8243a12849dc7fe8acc1921bb3d4e5239a7",
    }
    require(
        all(plan["robot"].get(key) == value for key, value in robot.items()),
        "wrong robot under test: expected released G1, not the evaluator caller",
    )
    definitions = plan["definitions"]
    require(len(definitions) == 1, "expected exactly one definition")
    require(
        definitions[0]["execution"] == "capability-verifier", "fixture mode cannot prove Health"
    )
    require(definitions[0]["configurations"] == ["stock"], "expected one stock configuration")
    require(definitions[0]["robot"] == robot, "trial matrix names the wrong robot")
    paths = list(reports.rglob("report.json"))
    require(len(paths) == 1, "expected exactly one collected report")
    path = paths[0]
    require(path.parent.resolve().is_relative_to(reports.resolve()), "report escapes artifact")
    manifest = verify_manifest(path.parent)
    report = json.loads(path.read_bytes())
    assessment = report["source_bundle"]["assessment"]
    provenance = assessment["advisory_provenance"]
    require(set(provenance) == {IDENTITY}, "unexpected advisory provenance")
    record = provenance[IDENTITY]
    for key, expected in {
        "line": line,
        "repo": REPOSITORY,
        "ref": commit,
        "commit": commit,
        "package_name": "livingproof-evaluator-health",
        "exit_code": 0,
        "outcome": "result",
    }.items():
        require(record.get(key) == expected, f"Health provenance mismatch: {key}")
    require(bool(record.get("installed_version")), "missing installed package version")
    require(not assessment.get("integrity_results"), "unexpected Run Integrity evaluator result")
    results = assessment["advisory_results"]
    require(set(results) == {IDENTITY}, "unexpected advisory results")
    result = results[IDENTITY]
    require(result["evaluator"]["kind"] == "advisory", "Health must remain advisory")
    require(result["evaluator"]["id"] == IDENTITY, "wrong evaluator identity")
    require(
        result["evaluator"]["version"]
        == re.sub(r"\.dev([0-9]+)$", r"-dev.\1", record["installed_version"]),
        "result version mismatch",
    )
    citation = result["advisory"]["details_file"]
    details = json.loads(bound_file(path.parent, citation["uri"], citation["sha256"]))
    require(details["format"] == "livingproof-evaluator-health/1", "wrong recording format")
    require(len(details["trials"]) == 1, "expected one recorded trial")
    trial = details["trials"][0]
    require(trial["simulator"]["sample_count"] > 0, "Health did not observe simulator samples")
    require(trial["trial"]["configuration"] == "stock", "wrong recorded configuration")
    bindings = result["advisory"]["trials"]
    require(
        bindings
        == [
            {
                "index": trial["trial"]["index"],
                "observation_sha256": trial["trial"]["observation_sha256"],
            }
        ],
        "recording is not bound to the result trial",
    )
    inputs = result["inputs"]
    require(
        {"observation", "evidence-manifest", "media-manifest", "recording"}
        <= {item["role"] for item in inputs},
        "missing evidence roles",
    )
    index = trial["trial"]["index"]
    require(type(index) is int and index > 0, "invalid trial index")
    require(len({item["role"] for item in inputs}) == len(inputs), "duplicate evidence role")
    for item in inputs:
        uri = collected_input(item, definitions[0], index)
        require(manifest.get(uri) == item["sha256"], "input differs from published checksum")
        bound_file(path.parent, uri, item["sha256"])
    require((path.parent / "report.html").is_file(), "missing user-facing report")
    return {
        "commit": commit,
        "installed_version": record["installed_version"],
        "samples": trial["simulator"]["sample_count"],
        "report": str(path),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--reports", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.plan, args.reports, args.commit), indent=2))
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.exit(1, f"Health consumer proof failed: {exc}\n")


if __name__ == "__main__":
    main()
