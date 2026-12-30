# SPDX-License-Identifier: Apache-2.0
"""Build the published Health demonstration reports with the current Reporter.

Three recorded release-qualification runs are committed under `reports/sources`:
a passing Booster T1 90 cm doorway run, the Booster T1 watertight-doorway fall,
and the Unitree G1 Gazebo descend-stairs-straight run (whose upright shin
contacts on `landing-top` stay attention items while hand contact on `wall-right`
grades FAIL).
Each run is copied unchanged except that the large raw `health-snapshots.json`
output is left out (its manifest entry is removed too). The build removes the
advisory Health result recorded by the older Health version, replays the
installed Health evaluator (graded by default) on the recorded evidence, and
records that result as a graded Health revision with `livingproof-verifier
grade-revision`. `livingproof-reporter assemble` then renders the interactive
report. The archived v1.5.0 G1 report stays available under `reports/unitree-g1`.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCES = ROOT / "reports" / "sources" / "runs"
LEGACY = ROOT / "reports" / "legacy"
HEALTH_ID = "livingproof-health"
PREFIX = f"evaluators/{HEALTH_ID}/"

# Run id -> expected graded Health verdict.
EXPECTED = {
    "01a2c3be-68b1-7d96-98d0-163c231bff16": "PASS",
    "01a2c2e9-366c-7664-83bc-333c379b46a3": "FAIL",
    "01a2c3c1-d48a-704b-a088-44f084af972e": "FAIL",
}

OUTPUT_DESCRIPTIONS = {
    "health.json": "A file evaluator 'livingproof-health' wrote while grading: health.json.",
    "health.md": "A file evaluator 'livingproof-health' wrote while grading: health.md.",
}


def run(args: list[str]) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(args, text=True, capture_output=True, check=False)
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout + proc.stderr)
        raise SystemExit(f"Command failed: {' '.join(args)}")
    return proc


def tool(name: str) -> str:
    candidate = Path(sys.executable).with_name(name)
    return str(candidate) if candidate.exists() else name


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def strip_recorded_health(run_dir: Path) -> None:
    manifest_path = run_dir / "run.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["artifacts"] = [a for a in manifest["artifacts"] if not a["path"].startswith(PREFIX)]
    manifest["evaluators"] = [e for e in manifest["evaluators"] if e["id"] != HEALTH_ID]
    write_json(manifest_path, manifest)
    shutil.rmtree(run_dir / "evaluators" / HEALTH_ID)


def replay_health(run_dir: Path, out: Path) -> tuple[dict, str]:
    run(
        [
            sys.executable,
            "-m",
            "livingproof_evaluator_health",
            str(run_dir / "evidence-manifest" / "manifest.json"),
            "--out",
            str(out),
        ]
    )
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    verdict = result.get("scenario", {}).get("verdict")
    if verdict not in {"PASS", "FAIL", "INCONCLUSIVE"} or "advisory" in result:
        raise SystemExit(f"Health did not write a graded result for {run_dir.name}: {verdict!r}")
    health = json.loads((out / "health.json").read_text(encoding="utf-8"))
    robot = health["dynamic_health"]["trials"][0]["adapters"]["robot"]
    if robot.get("coverage") == "none":
        raise SystemExit(
            f"Robot health adapter {robot.get('adapter')!r} is not installed; "
            "install the robot packages so per-robot health items are recorded"
        )
    return result, verdict


def bundle(out: Path, bundle_dir: Path, result: dict, verdict: str) -> Path:
    target = bundle_dir / "evaluators" / HEALTH_ID
    (target / "output").mkdir(parents=True)
    shutil.copyfile(out / "result.json", target / "result.json")
    files = [
        {
            "path": PREFIX + "result.json",
            "role": "evaluator-result",
            "title": "Evaluator result",
            "description": (
                "The result of evaluator 'livingproof-health', as JSON: "
                "its verdict and the checks behind it."
            ),
        }
    ]
    for name in sorted(p.name for p in out.iterdir() if p.is_file()):
        if name in {"result.json", "health-snapshots.json"}:
            continue
        shutil.copyfile(out / name, target / "output" / name)
        files.append(
            {
                "path": PREFIX + "output/" + name,
                "role": "evaluator-output",
                "title": "Evaluator output",
                "description": OUTPUT_DESCRIPTIONS.get(
                    name, f"A file evaluator 'livingproof-health' wrote while grading: {name}."
                ),
            }
        )
    evaluator = {
        "id": HEALTH_ID,
        "title": "Health",
        "version": result["evaluator"]["version"],
        "grading": "none",
        "verdict": verdict,
        "result_format": result["format"],
        "participation": "grading",
    }
    index = bundle_dir / "bundle.json"
    write_json(index, [{"evaluator": evaluator, "files": files}])
    return index


def build_run(source: Path, results: Path, work: Path) -> dict:
    run_id = source.name
    predecessor = work / f"{run_id}-predecessor"
    shutil.copytree(source, predecessor)
    run([tool("livingproof-results"), "verify", str(predecessor)])
    strip_recorded_health(predecessor)
    out = work / f"{run_id}-health"
    result, verdict = replay_health(predecessor, out)
    if verdict != EXPECTED[run_id]:
        raise SystemExit(f"Run {run_id}: Health graded {verdict}, expected {EXPECTED[run_id]}")
    index = bundle(out, work / f"{run_id}-bundle", result, verdict)
    successor = results / "runs" / run_id
    graded = run(
        [
            tool("livingproof-verifier"),
            "grade-revision",
            "--run",
            str(predecessor),
            "--bundle",
            str(index),
            "--output",
            str(successor),
        ]
    )
    print(graded.stdout.strip())
    manifest = json.loads((successor / "run.json").read_text(encoding="utf-8"))
    entry = next(e for e in manifest["evaluators"] if e["id"] == HEALTH_ID)
    if entry.get("verdict") != verdict:
        raise SystemExit(f"Run {run_id}: recorded Health verdict differs from the result")
    timeline = sorted(p.name for p in (successor / PREFIX / "output").glob("*.svg"))
    if not timeline:
        raise SystemExit(f"Run {run_id}: Health wrote no SVG timeline")
    return {
        "id": run_id,
        "trial": manifest["trial"]["name"],
        "run_verdict": manifest["verdict"],
        "health_verdict": verdict,
        "health_version": entry["version"],
        "health_summary": result["scenario"].get("summary"),
        "revision": manifest.get("revision"),
        "detail": f"index.html#run={run_id}&evaluator={HEALTH_ID}",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New reports directory to write")
    parser.add_argument("--release-tag", default=os.environ.get("RELEASE_TAG", ""))
    parser.add_argument("--release-commit", default=os.environ.get("RELEASE_COMMIT", ""))
    args = parser.parse_args()
    output = args.output
    if output.exists():
        raise SystemExit(f"Refusing to overwrite {output}")

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        results = work / "results"
        (results / "runs").mkdir(parents=True)
        records = [build_run(SOURCES / run_id, results, work) for run_id in EXPECTED]
        run([tool("livingproof-results"), "index", "rebuild", "--store", str(results)])
        run([tool("livingproof-results"), "verify", str(results)])
        assembled = work / "reports"
        run(
            [
                tool("livingproof-reporter"),
                "assemble",
                "--results-dir",
                str(results),
                "--output",
                str(assembled),
            ]
        )
        shutil.copytree(assembled, output)

    legacy_target = output / "unitree-g1"
    if legacy_target.exists():
        raise SystemExit("Assembled report already contains the archived route")
    shutil.copytree(LEGACY / "unitree-g1", legacy_target)

    publication = {
        "release_tag": args.release_tag or None,
        "release_commit": args.release_commit or None,
        "health_version": metadata.version("livingproof-evaluator-health"),
        "reporter_version": metadata.version("livingproof-reporter"),
        "verifier_version": metadata.version("livingproof-verifier"),
        "source": "https://docs.livingprooflabs.com/release-qualification/docs/reports/",
        "runs": records,
        "archived_report": {
            "release_tag": "v1.5.0",
            "detail": "unitree-g1/stock-mujoco-hallway/runs/46222733869/index.html",
        },
    }
    write_json(output / "publication.json", publication)
    print(json.dumps(publication, indent=2))


if __name__ == "__main__":
    main()
