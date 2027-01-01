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
from urllib.parse import urlsplit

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
IMAGE_TAG_VERSION = re.compile(r":(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)(?:@|$)")
RUN_ID_PATTERN = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")


class _ReportIndexParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.scripts: list[str] = []
        self.stylesheets: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        src = attr_map.get("src")
        if tag == "script" and src:
            self.scripts.append(src)
        rel = attr_map.get("rel") or ""
        href = attr_map.get("href")
        if tag == "link" and "stylesheet" in rel.lower().split() and href:
            self.stylesheets.append(href)


def _is_safe_rel(rel: str) -> bool:
    if (
        not rel
        or rel.startswith("/")
        or rel.endswith("/")
        or "\\" in rel
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in rel)
        or any(ch in rel for ch in "?#%")
    ):
        return False
    parts = PurePosixPath(rel).parts
    return bool(parts) and all(part not in {"", ".", ".."} for part in parts)


def _is_within(child: Path, parent: Path) -> bool:
    return child.resolve().is_relative_to(parent.resolve())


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
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise SystemExit(f"Expected JSON object in {path}")
    return value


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
    app_scripts = [
        src
        for src in parser.scripts
        if urlsplit(src).path == "app.js" or urlsplit(src).path.endswith("/app.js")
    ]
    if not app_scripts:
        raise SystemExit("Assembled reports index.html does not load app.js")
    if not parser.stylesheets:
        raise SystemExit("Assembled reports index.html does not link a stylesheet")
    for asset_ref in [*app_scripts, *parser.stylesheets]:
        asset_path = urlsplit(asset_ref).path
        if not _is_safe_rel(asset_path):
            raise SystemExit(f"Assembled reports index.html references unsafe asset {asset_ref!r}")
        resolved_asset = reports_dir / asset_path
        if not _is_within(resolved_asset, reports_dir) or not resolved_asset.is_file():
            raise SystemExit(f"Assembled reports index.html is missing asset {asset_ref!r}")

    index = _read_json(reports_dir / "index.json")
    run_entries = index.get("runs")
    if not isinstance(run_entries, list) or not run_entries:
        raise SystemExit("Assembled report index lists no runs")

    runs_root = reports_dir / "runs"
    records: list[dict] = []
    seen_run_ids: set[str] = set()
    seen_scenarios: set[tuple[str, str]] = set()
    detected_health_version = semantic_package_version(health_version) if health_version else ""
    expected_image_version = _expected_image_version(runtime_image)

    for entry in run_entries:
        if not isinstance(entry, dict):
            raise SystemExit("Assembled report index contains a non-object run entry")
        run_id = entry.get("id")
        if not isinstance(run_id, str) or RUN_ID_PATTERN.fullmatch(run_id) is None:
            raise SystemExit(f"Assembled report index has unsafe run id {run_id!r}")
        if run_id in seen_run_ids:
            raise SystemExit(f"Assembled report index lists duplicate run id {run_id!r}")
        seen_run_ids.add(run_id)

        run_dir = runs_root / run_id
        if not _is_within(run_dir, runs_root) or not run_dir.is_dir():
            raise SystemExit(f"Run directory escapes reports root or is missing: {run_id!r}")
        manifest = _read_json(run_dir / "run.json")
        if manifest.get("id") != run_id:
            raise SystemExit(f"Run {run_id} manifest id {manifest.get('id')!r} disagrees")

        evaluators = manifest.get("evaluators")
        if not isinstance(evaluators, list) or not all(isinstance(e, dict) for e in evaluators):
            raise SystemExit(f"Run {run_id} has malformed evaluators list")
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

        integrity_entries = [e for e in evaluators if e.get("id") == RUN_INTEGRITY_ID]
        if len(integrity_entries) != 1:
            raise SystemExit(f"Run {run_id} must record exactly one {RUN_INTEGRITY_ID} evaluator")
        integrity_entry = integrity_entries[0]
        integrity_version = integrity_entry.get("version")
        if not isinstance(integrity_version, str) or not integrity_version.strip():
            raise SystemExit(f"Run {run_id} is missing {RUN_INTEGRITY_ID} version")
        integrity_result_path = run_dir / "evaluators" / RUN_INTEGRITY_ID / "result.json"
        if not integrity_result_path.is_file():
            raise SystemExit(f"Run {run_id} is missing {integrity_result_path}")
        integrity_result = _read_json(integrity_result_path)
        integrity_meta = integrity_result.get("evaluator")
        if (
            not isinstance(integrity_meta, dict)
            or integrity_meta.get("id") != RUN_INTEGRITY_ID
            or integrity_meta.get("version") != integrity_version
        ):
            raise SystemExit(f"Run {run_id} {RUN_INTEGRITY_ID} result disagrees with manifest")

        health_entries = [e for e in evaluators if e.get("id") == HEALTH_ID]
        if len(health_entries) != 1:
            raise SystemExit(f"Run {run_id} must record exactly one {HEALTH_ID} evaluator")
        health_entry = health_entries[0]
        recorded_version = health_entry.get("version")
        if not isinstance(recorded_version, str) or not recorded_version.strip():
            raise SystemExit(f"Run {run_id} is missing {HEALTH_ID} version")
        if not detected_health_version:
            detected_health_version = recorded_version
        if recorded_version != detected_health_version:
            raise SystemExit(
                f"Run {run_id} recorded Health version {recorded_version!r}, "
                f"expected {detected_health_version!r}"
            )

        provenance = manifest.get("provenance")
        if not isinstance(provenance, dict):
            raise SystemExit(f"Run {run_id} has malformed provenance")
        if release_commit:
            recorded_commit = provenance.get("commit")
            if recorded_commit != release_commit:
                raise SystemExit(
                    f"Run {run_id} recorded commit {recorded_commit!r}, expected {release_commit!r}"
                )
        if expected_image_version:
            image_meta = provenance.get("image")
            recorded_image_version = (
                image_meta.get("version") if isinstance(image_meta, dict) else None
            )
            if (
                not isinstance(recorded_image_version, str)
                or recorded_image_version != expected_image_version
            ):
                raise SystemExit(
                    f"Run {run_id} recorded image version {recorded_image_version!r}, "
                    f"expected {expected_image_version!r}"
                )

        health_result_path = run_dir / "evaluators" / HEALTH_ID / "result.json"
        if not health_result_path.is_file():
            raise SystemExit(f"Run {run_id} is missing {health_result_path}")
        health_result = _read_json(health_result_path)
        health_meta = health_result.get("evaluator")
        if not isinstance(health_meta, dict) or health_meta.get("version") != recorded_version:
            raise SystemExit(f"Run {run_id} result version disagrees with manifest")
        verdict = health_entry.get("verdict")
        if verdict not in {"PASS", "FAIL", "INCONCLUSIVE"}:
            raise SystemExit(f"Run {run_id} has invalid Health verdict {verdict!r}")
        health_scenario = health_result.get("scenario")
        if not isinstance(health_scenario, dict) or health_scenario.get("verdict") != verdict:
            raise SystemExit(f"Run {run_id} manifest verdict disagrees with Health result.json")

        artifacts = manifest.get("artifacts")
        if not isinstance(artifacts, list):
            raise SystemExit(f"Run {run_id} has malformed artifacts list")
        video_artifacts = [
            a
            for a in artifacts
            if isinstance(a, dict)
            and isinstance(a.get("path"), str)
            and a["path"].endswith((".webm", ".mp4"))
        ]
        if not video_artifacts:
            raise SystemExit(f"Run {run_id} is missing recorded video replay media")
        for artifact in video_artifacts:
            rel = artifact["path"]
            if not _is_safe_rel(rel):
                raise SystemExit(f"Run {run_id} has unsafe video replay path {rel!r}")
            video_path = run_dir / rel
            if not _is_within(video_path, run_dir) or not video_path.is_file():
                raise SystemExit(f"Run {run_id} is missing recorded video replay media: {rel}")
            raw_video = video_path.read_bytes()
            if not _has_video_header(raw_video, rel):
                raise SystemExit(f"Run {run_id} video replay has invalid container header: {rel}")
            declared_sha = artifact.get("sha256")
            if (
                not isinstance(declared_sha, str)
                or SHA256_PATTERN.fullmatch(declared_sha) is None
                or hashlib.sha256(raw_video).hexdigest() != declared_sha
            ):
                raise SystemExit(f"Run {run_id} video replay SHA-256 mismatch: {rel}")

        scenario = manifest.get("scenario")
        if not isinstance(scenario, dict):
            raise SystemExit(f"Run {run_id} has malformed scenario metadata")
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
                "health_summary": health_scenario.get("summary"),
                "revision": manifest.get("revision"),
                "detail": f"index.html#run={run_id}&evaluator={HEALTH_ID}",
            }
        )

    if seen_scenarios != set(EXPECTED_SCENARIOS):
        raise SystemExit(
            f"Origin reports missing scenarios: {set(EXPECTED_SCENARIOS) - seen_scenarios}"
        )

    legacy_target = reports_dir / "unitree-g1"
    if legacy_target.exists() or legacy_target.is_symlink():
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
