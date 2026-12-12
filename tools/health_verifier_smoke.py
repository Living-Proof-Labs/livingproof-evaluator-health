# SPDX-License-Identifier: Apache-2.0
"""Manual Health-only evidence replay through the installed Verifier and Results."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import sysconfig

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/height-criterion"
EVALUATOR = "livingproof-health"
TRIAL = "health-evidence-smoke"


def load(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def fixture_hashes():
    return {p.relative_to(FIXTURE): digest(p) for p in FIXTURE.rglob("*") if p.is_file()}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def invoke(command, *args, cwd):
    subprocess.run([command, *args], check=True, cwd=cwd, timeout=45)


def run(output):
    require(not output.is_relative_to(FIXTURE), "Output cannot be inside the original evidence")
    output.mkdir(parents=True)
    manifest = FIXTURE / "manifest.json"
    media = FIXTURE / "mcap"
    descriptor_path = ROOT / "livingproof-evaluator.json"
    descriptor = load(descriptor_path)
    before = fixture_hashes()
    direct = output / "direct/result.json"
    invoke(
        sys.executable,
        "-m",
        descriptor["entrypoint"]["module"],
        manifest,
        "--media",
        media,
        "--out",
        direct,
        cwd=output,
    )

    results = output / "results"
    config = output / "verifier.json"
    config.write_text(
        json.dumps(
            {
                "format": "livingproof-verifier-config/1.0.0",
                "trial": {
                    "name": TRIAL,
                    "evidence_manifest": str(manifest),
                    "media_dir": str(media),
                },
                "evaluators": [{"descriptor": str(descriptor_path)}],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    scripts = Path(sysconfig.get_path("scripts"))
    invoke(
        scripts / "livingproof-verifier", "run", "--config", config, "--output", results, cwd=output
    )
    invoke(scripts / "livingproof-results", "verify", results, cwd=output)
    paths = list((results / "runs").glob("*/run.json"))
    require(len(paths) == 1, "Expected exactly one verified run")
    run_file = paths[0]
    record = load(run_file)
    require(
        record["verdict"] == "INCONCLUSIVE"
        and not {"robot", "simulator"} & record["provenance"].keys()
        and [(e["id"], e["grading"]) for e in record["evaluators"]] == [(EVALUATOR, "none")],
        "Expected an ungraded Health-only run with no robot or simulator",
    )
    (result_file,) = [a for a in record["artifacts"] if a["role"] == "evaluator-result"]
    bundled_result = run_file.parent / result_file["path"]
    result = load(bundled_result)
    require(result["format"] == descriptor["result"], "Evaluator result format changed")
    advisory = result["advisory"]
    require(advisory == load(direct)["advisory"], "Verifier changed the advisory")
    require(
        "574 matching samples; 0 unavailable" in advisory["details"]
        and "0.74814 m at 8.46 s" in advisory["details"]
        and "No robot health telemetry" in advisory["details"],
        "Health's recorded observations changed",
    )
    details = advisory["details_file"]
    require(details["uri"] == "health.json", "Unexpected Health sidecar reference")
    require(
        digest(direct.parent / details["uri"]) == details["sha256"], "Direct sidecar hash mismatch"
    )
    require(fixture_hashes() == before, "Original evidence bytes changed")
    print("PASS: one Health-only INCONCLUSIVE run; Results inventory and direct sidecar verified.")

    expected = (bundled_result.parent / details["uri"]).relative_to(run_file.parent).as_posix()
    portable = any(
        a["path"] == expected and a["sha256"] == details["sha256"] for a in record["artifacts"]
    )
    if not portable:
        print(
            f"INCOMPLETE: {expected} with SHA-256 {details['sha256']} is not in the run inventory.",
            file=sys.stderr,
        )
        return 2
    print("PASS: the run also retains the exact advisory sidecar.")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, required=True, help="New directory for smoke evidence"
    )
    args = parser.parse_args()
    try:
        return run(args.output.resolve())
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
