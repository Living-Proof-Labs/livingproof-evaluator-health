# SPDX-License-Identifier: Apache-2.0
"""Validate freshly verified origin Health reports and write publication metadata."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath

from livingproof_evaluator_health.identity import semantic_package_version

ROOT = Path(__file__).resolve().parents[2]
LEGACY = ROOT / "reports" / "legacy"
HEALTH_ID = "livingproof-health"
RUN_INTEGRITY_ID = "livingproof-run-integrity"
ALLOWED_EVALUATORS = {HEALTH_ID, RUN_INTEGRITY_ID, "livingproof-scenario"}
FORBIDDEN_EVALUATORS = {"ai-agent"}
EXPECTED_SCENARIOS = {
    ("walk-hallway-doorway-90cm", "0.1.0"): "PASS",
    ("walk-hallway-watertight-doorway", "0.1.0"): "FAIL",
}
WEBM_MAGIC = b"\x1a\x45\xdf\xa3"
IMAGE_TAG_VERSION = re.compile(r":(\d+\.\d+\.\d+)(?:@|$)")


class _ReportIndexParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.scripts: list[str] = []
        self.stylesheets: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"] or "")
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(attr_map["href"] or "")


def _is_safe_rel(rel: str) -> bool:
    if not rel or rel.startswith("/") or "\\" in rel or any(ord(ch) < 32 for ch in rel):
        return False
    parts = PurePosixPath(rel).parts
    return bool(parts) and all(part not in {"", ".", ".."} for part in parts)


def _has_video_header(data: bytes, path: str) -> bool:
    if path.endswith(".webm"):
        return len(data) >= 4 and data.startswith(WEBM_MAGIC)
    if path.endswith(".mp4"):
        return len(data) >= 12 and data[4:8] == b"ftyp"
    return False


def _expected_image_version(runtime_image: str) -> str | None:
    match = IMAGE_TAG_VERSION.search(runtime_image)
    return match.group(1) if match else None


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
    index_html_path = reports_dir / "index.html"
    if not index_html_path.is_file() or not (reports_dir / "index.json").is_file():
        raise SystemExit(f"Missing assembled report index under {reports_dir}")

    parser = _ReportIndexParser()
    parser.feed(index_html_path.read_text(encoding="utf-8"))
    if not any(src == "app.js" or src.endswith("/app.js") for src in parser.scripts):
        raise SystemExit("Assembled reports index.html does not load app.js")
    if not parser.stylesheets:
        raise SystemExit("Assembled reports index.html does not link a stylesheet")

    index = _read_json(reports_dir / "index.json")
    run_entries = index.get("runs")
    if not isinstance(run_entries, list) or not run_entries:
        raise SystemExit("Assembled report index lists no runs")

    records: list[dict] = []
    seen_scenarios: set[tuple[str, str]] = set()
    detected_health_version = semantic_package_version(health_version) if health_version else ""
    expected_image_version = _expected_image_version(runtime_image)

    for entry in run_entries:
        run_id = entry.get("id", "")
        run_dir = reports_dir / "runs" / run_id
        manifest = _read_json(run_dir / "run.json")
        evaluators = manifest.get("evaluators", [])
        raw_eval_ids = [e.get("id") for e in evaluators]
        if not all(isinstance(eid, str) and eid for eid in raw_eval_ids):
            raise SystemExit(f"Run {run_id} has evaluator entry with invalid id")
        eval_ids = set(raw_eval_ids)

        forbidden = [
            eid
            for eid in eval_ids
            if eid in FORBIDDEN_EVALUATORS or eid.startswith("human-review-")
        ]
        if forbidden:
            raise SystemExit(f"Run {run_id} includes disallowed downstream evaluators: {forbidden}")
        unexpected = [eid for eid in eval_ids if eid not in ALLOWED_EVALUATORS]
        if unexpected:
            raise SystemExit(f"Run {run_id} includes unexpected evaluators: {unexpected}")
        if RUN_INTEGRITY_ID not in eval_ids:
            raise SystemExit(f"Run {run_id} is missing {RUN_INTEGRITY_ID}")
        integrity_entry = next(e for e in evaluators if e.get("id") == RUN_INTEGRITY_ID)
        if not isinstance(integrity_entry.get("version"), str) or not integrity_entry["version"]:
            raise SystemExit(f"Run {run_id} is missing {RUN_INTEGRITY_ID} version")
        integrity_result_path = run_dir / "evaluators" / RUN_INTEGRITY_ID / "result.json"
        if not integrity_result_path.is_file():
            raise SystemExit(f"Run {run_id} is missing {integrity_result_path}")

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
        recorded_image_version = manifest.get("provenance", {}).get("image", {}).get("version")
        if (
            expected_image_version
            and recorded_image_version
            and recorded_image_version != expected_image_version
        ):
            raise SystemExit(
                f"Run {run_id} recorded image version {recorded_image_version!r}, "
                f"expected {expected_image_version!r}"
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

        video_artifacts = [
            a
            for a in manifest.get("artifacts", [])
            if isinstance(a, dict) and str(a.get("path", "")).endswith((".webm", ".mp4"))
        ]
        if not video_artifacts:
            raise SystemExit(f"Run {run_id} is missing recorded video replay media")
        for artifact in video_artifacts:
            rel = str(artifact.get("path", ""))
            if not _is_safe_rel(rel):
                raise SystemExit(f"Run {run_id} has unsafe video replay path {rel!r}")
            video_path = run_dir / rel
            if not video_path.is_file():
                raise SystemExit(f"Run {run_id} is missing recorded video replay media: {rel}")
            raw_video = video_path.read_bytes()
            if not _has_video_header(raw_video, rel):
                raise SystemExit(f"Run {run_id} video replay has invalid container header: {rel}")
            declared_sha = artifact.get("sha256")
            if declared_sha is not None and hashlib.sha256(raw_video).hexdigest() != declared_sha:
                raise SystemExit(f"Run {run_id} video replay SHA-256 mismatch: {rel}")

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
