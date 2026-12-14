# SPDX-License-Identifier: Apache-2.0
"""Opt-in bounded fixture comparison; does not authorize or alter runtime dependencies."""

import argparse
import hashlib
import json
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/fixtures/original-recording"
MCAP_SHA = "0acbf1037b64f4b3aceaac6a1fcd83fd5b8599943a10c2815a8e09ac636bbef4"


def probe(fixture):
    sys.path.insert(0, str(ROOT / "src"))
    from livingproof_evaluator_health import evaluate as reader

    manifest, _ = reader.document(fixture / "evidence/manifest.json")
    media, _ = reader.document(fixture / "media/media.json")
    assert manifest["format"] == "livingproof-hallway-evidence/2.0.0"
    assert media["format"] == "livingproof-hallway-media/2.0.0"
    assert media["run_id"] == manifest["run_id"]
    assert media["configuration"] == manifest["configuration"]["name"]
    trial = reader.select(manifest["trials"]["results"], 1)
    observation, observation_hash = reader.document(
        reader.child(fixture / "evidence", trial["path"])
    )
    reader.validate_observation(observation)
    assert observation_hash == trial["sha256"]
    entry = reader.select(media["trials"], 1)
    assert entry["observation_sha256"] == observation_hash
    source = entry["mcap"]
    path = reader.child(fixture / "media", source["path"])
    data = reader.read(path, reader.LIMITS.input_bytes)
    assert len(data) == source["bytes"] == 214645
    assert hashlib.sha256(data).hexdigest() == source["sha256"] == MCAP_SHA
    counts = reader.inspect_mcap(path)
    snapshots = [reader.snapshot_to_wire(s) for s in reader.read_mcap(path, limits=reader.LIMITS)]
    assert len(snapshots) == 614
    # This old media format declares simulator data only; never relabel it as robot health.
    result = {
        "provenance": "simulator",
        "robot": "not declared",
        "counts": counts,
        "snapshots": snapshots,
    }
    payload = json.dumps(result, sort_keys=True, separators=(",", ":"))
    return {
        "health": version("livingproof-health"),
        "common": version("livingproof-common"),
        "sample_count": len(snapshots),
        "recording_sha256": MCAP_SHA,
        "replay_sha256": hashlib.sha256(payload.encode()).hexdigest(),
    }


def main():
    if not __debug__:
        raise RuntimeError("Run this assertion-based compatibility probe without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-python")
    parser.add_argument("--candidate-python")
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    args = parser.parse_args()
    if args.probe:
        print(json.dumps(probe(args.fixture), sort_keys=True))
        return
    if not args.baseline_python or not args.candidate_python:
        parser.error("both --baseline-python and --candidate-python are required")
    receipts = []
    for python in (args.baseline_python, args.candidate_python):
        output = subprocess.check_output(
            [python, str(Path(__file__).resolve()), "--probe", "--fixture", str(args.fixture)],
            text=True,
            timeout=60,
        )
        receipts.append(json.loads(output))
    assert (receipts[0]["health"], receipts[0]["common"]) == ("1.0.5", "1.0.0")
    assert (receipts[1]["health"], receipts[1]["common"]) == ("1.5.9", "1.0.56")
    assert receipts[0]["replay_sha256"] == receipts[1]["replay_sha256"], receipts
    print(json.dumps({"bounded_fixture_parity": "PASS", "receipts": receipts}, indent=2))


if __name__ == "__main__":
    main()
