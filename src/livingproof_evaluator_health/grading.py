# SPDX-License-Identifier: Apache-2.0
"""Opt-in native grading wiring proof, not a robot health assessment."""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys

from .advisory import collect, dump
from .criterion import resolve
from .evaluate import child, document, require, select
from .identity import DISPLAY_NAME, EVALUATOR_ID, ICON, PUBLISHER, package_version


def results(manifest_path):
    reports = collect(manifest_path, None, False)
    manifest, manifest_sha = document(manifest_path)
    _, run_sha = document(manifest_path.parent / "run-manifest.json")
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    output = []
    for report in reports:
        report["run_manifest_sha256"] = run_sha
        resolve(manifest_path, report)  # Authenticate existing scenario/configuration sources.
        trial = report["trial"]
        entry = select(manifest["trials"]["results"], trial["index"])
        _, observation_sha = document(child(manifest_path.parent, entry["path"]))
        require(observation_sha == trial["observation_sha256"], "Observation changed")
        # This first slice validates the bound input but makes no posture judgment.
        # A real Health condition is deliberately not implemented here.
        summary = (
            "Wiring-only default PASS after input and provenance validation. "
            "No Health condition, upright assessment or physical robot health was evaluated."
        )
        output.append(
            {
                "format": "livingproof-evaluator-result/1.3.0",
                "evaluator": {
                    "id": EVALUATOR_ID,
                    "version": package_version(),
                    "kind": "scenario",
                    "execution": "deterministic",
                    "display_name": DISPLAY_NAME,
                    "publisher": PUBLISHER,
                    "icon": ICON,
                },
                "descriptor": {
                    "title": DISPLAY_NAME,
                    "tier": "verdict",
                    "purpose": "Wiring-only default PASS; no Health condition evaluated.",
                    "details_copy": summary,
                },
                "inputs": [
                    {"role": "evidence-manifest", "uri": "manifest.json", "sha256": manifest_sha},
                    {"role": "run-manifest", "uri": "run-manifest.json", "sha256": run_sha},
                    {"role": "observation", "uri": entry["path"], "sha256": observation_sha},
                ],
                "timestamps": {"started_at": stamp, "completed_at": stamp},
                "scenario": {
                    "trial_id": f"{trial['configuration']}-seed-{trial['index']:02d}",
                    "steps": [{"id": "health-wiring", "verdict": "PASS", "summary": summary}],
                },
            }
        )
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence_manifest", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        documents = results(args.evidence_manifest)
        args.out.mkdir(parents=True, exist_ok=True)
        for index, result in enumerate(documents, 1):
            with (args.out / f"trial-{index:02d}.json").open("xb") as stream:
                stream.write(dump(result))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Health grading refused: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
