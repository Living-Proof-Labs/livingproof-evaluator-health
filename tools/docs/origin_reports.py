# SPDX-License-Identifier: Apache-2.0
"""Validate freshly verified origin Health reports and write publication metadata."""

from __future__ import annotations

import argparse
import json
import os
import shutil
from pathlib import Path

from livingproof_evaluator_health.identity import semantic_package_version

ROOT = Path(__file__).resolve().parents[2]
LEGACY = ROOT / "reports" / "legacy"
HEALTH_ID = "livingproof-health"
ALLOWED_EVALUATORS = {HEALTH_ID, "livingproof-run-integrity", "livingproof-scenario"}
FORBIDDEN_EVALUATORS = {"ai-agent"}
EXPECTED_SCENARIOS = {
    ("walk-hallway-doorway-90cm", "0.1.0"): "PASS",
    ("walk-hallway-watertight-doorway", "0.1.0"): "FAIL",
}


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def finalize(
    reports_dir: Path,
    *,
    health_version: str = "",
    release_tag: str = "",
    release_commit: str = "",
    runtime_image: str = "",
) -> dict:
    if not (reports_dir / "index.html").is_file() or not (reports_dir / "index.json").is_file():
        raise SystemExit(f"Missing assembled report index under {reports_dir}")

    index = _read_json(reports_dir / "index.json")
    run_entries = index.get("runs")
    if not isinstance(run_entries, list) or not run_entries:
        raise SystemExit("Assembled report index lists no runs")

    records: list[dict] = []
    seen_scenarios: set[tuple[str, str]] = set()
    detected_health_version = semantic_package_version(health_version) if health_version else ""

    for entry in run_entries:
        run_id = entry.get("id", "")
        run_dir = reports_dir / "runs" / run_id
        manifest = _read_json(run_dir / "run.json")
        evaluators = manifest.get("evaluators", [])
        eval_ids = {e.get("id") for e in evaluators}

        forbidden = [
            eid
            for eid in eval_ids
            if eid in FORBIDDEN_EVALUATORS
            or (isinstance(eid, str) and eid.startswith("human-review-"))
        ]
        if forbidden:
            raise SystemExit(f"Run {run_id} includes disallowed downstream evaluators: {forbidden}")
        unexpected = [eid for eid in eval_ids if eid not in ALLOWED_EVALUATORS]
        if unexpected:
            raise SystemExit(f"Run {run_id} includes unexpected evaluators: {unexpected}")
        if "livingproof-run-integrity" not in eval_ids:
            raise SystemExit(f"Run {run_id} is missing livingproof-run-integrity")

        health_entries = [e for e in evaluators if e.get("id") == HEALTH_ID]
        if len(health_entries) != 1:
            raise SystemExit(f"Run {run_id} must record exactly one {HEALTH_ID} evaluator")
        health_entry = health_entries[0]
        recorded_version = health_entry.get("version")
        if not detected_health_version:
            detected_health_version = recorded_version or ""
        if not recorded_version or recorded_version != detected_health_version:
            raise SystemExit(
                f"Run {run_id} recorded Health version {recorded_version!r}, "
                f"expected {detected_health_version!r}"
            )

        if release_commit:
            recorded_commit = manifest.get("provenance", {}).get("commit")
            if recorded_commit != release_commit:
                raise SystemExit(
                    f"Run {run_id} recorded commit {recorded_commit!r}, expected {release_commit!r}"
                )

        health_result_path = run_dir / "evaluators" / HEALTH_ID / "result.json"
        if not health_result_path.is_file():
            raise SystemExit(f"Run {run_id} is missing {health_result_path}")
        health_result = _read_json(health_result_path)
        if health_result.get("evaluator", {}).get("version") != recorded_version:
            raise SystemExit(f"Run {run_id} result version disagrees with manifest")
        verdict = health_entry.get("verdict")
        if verdict not in {"PASS", "FAIL", "INCONCLUSIVE"}:
            raise SystemExit(f"Run {run_id} has invalid Health verdict {verdict!r}")
        if health_result.get("scenario", {}).get("verdict") != verdict:
            raise SystemExit(f"Run {run_id} manifest verdict disagrees with Health result.json")

        videos = [
            a.get("path", "")
            for a in manifest.get("artifacts", [])
            if str(a.get("path", "")).endswith((".webm", ".mp4"))
        ]
        if not videos or not all((run_dir / rel).is_file() for rel in videos):
            raise SystemExit(f"Run {run_id} is missing recorded video replay media")

        scenario = manifest.get("scenario", {})
        scenario_ref = (scenario.get("id"), scenario.get("version"))
        expected = EXPECTED_SCENARIOS.get(scenario_ref)
        if expected is None or scenario_ref in seen_scenarios:
            raise SystemExit(f"Run {run_id} has unexpected or duplicate scenario {scenario_ref!r}")
        if verdict != expected:
            raise SystemExit(
                f"Run {run_id} scenario {scenario_ref!r} graded {verdict}, expected {expected}"
            )
        seen_scenarios.add(scenario_ref)
        records.append(
            {
                "id": run_id,
                "trial": manifest["trial"]["name"],
                "run_verdict": manifest["verdict"],
                "health_verdict": verdict,
                "health_version": recorded_version,
                "health_summary": health_result.get("scenario", {}).get("summary"),
                "revision": manifest.get("revision"),
                "detail": f"index.html#run={run_id}&evaluator={HEALTH_ID}",
            }
        )

    if seen_scenarios != set(EXPECTED_SCENARIOS):
        raise SystemExit(
            f"Origin reports missing scenarios: {set(EXPECTED_SCENARIOS) - seen_scenarios}"
        )

    legacy_target = reports_dir / "unitree-g1"
    if legacy_target.exists():
        raise SystemExit("Assembled report already contains the archived route")
    shutil.copytree(LEGACY / "unitree-g1", legacy_target)

    publication = {
        "release_tag": release_tag or None,
        "release_commit": release_commit or None,
        "runtime_image": runtime_image or None,
        "health_version": detected_health_version,
        "runs": records,
        "archived_report": {
            "release_tag": "v1.5.0",
            "detail": "unitree-g1/stock-mujoco-hallway/runs/46222733869/index.html",
        },
    }
    _write_json(reports_dir / "publication.json", publication)
    return publication


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports_dir", type=Path, help="Assembled reports directory")
    parser.add_argument("--health-version", default=os.environ.get("HEALTH_VERSION", ""))
    parser.add_argument("--release-tag", default=os.environ.get("RELEASE_TAG", ""))
    parser.add_argument("--release-commit", default=os.environ.get("RELEASE_COMMIT", ""))
    parser.add_argument("--runtime-image", default=os.environ.get("RUNTIME_IMAGE", ""))
    args = parser.parse_args()

    publication = finalize(
        args.reports_dir,
        health_version=args.health_version,
        release_tag=args.release_tag,
        release_commit=args.release_commit,
        runtime_image=args.runtime_image,
    )
    print(json.dumps(publication, indent=2))


if __name__ == "__main__":
    main()
