# SPDX-License-Identifier: Apache-2.0
"""Tests for origin report validation and publication metadata generation."""

import hashlib
import json
import stat
import tempfile
import unittest
from pathlib import Path

from origin_reports import finalize

VALID_WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 16
VALID_MP4 = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 8


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def _seed_run(
    reports_dir: Path,
    run_id: str,
    *,
    health_verdict: str,
    health_version: str = "2.3.31",
    commit: str = "a" * 40,
    image_version: str = "17.9.28",
    evaluators: list[dict] | None = None,
    with_video: bool = True,
    video_name: str = "video/trial.webm",
    video_bytes: bytes = VALID_WEBM,
    video_sha256: str | None = None,
    with_integrity_result: bool = True,
    scenario_id: str | None = None,
) -> None:
    run_dir = reports_dir / "runs" / run_id
    _write_json(
        run_dir / "evaluators" / "livingproof-health" / "result.json",
        {
            "format": "livingproof-evaluator-result/2.0.0",
            "evaluator": {"id": "livingproof-health", "version": health_version},
            "scenario": {"verdict": health_verdict, "summary": f"Health {health_verdict}"},
        },
    )
    if with_integrity_result:
        _write_json(
            run_dir / "evaluators" / "livingproof-run-integrity" / "result.json",
            {
                "format": "livingproof-evaluator-result/2.0.0",
                "evaluator": {"id": "livingproof-run-integrity", "version": "3.2.7"},
                "scenario": {"verdict": "PASS"},
            },
        )
    artifacts = []
    if with_video:
        if ".." not in video_name and not video_name.startswith("/"):
            video = run_dir / video_name
            video.parent.mkdir(parents=True, exist_ok=True)
            video.write_bytes(video_bytes)
        artifacts.append(
            {
                "path": video_name,
                "role": "video",
                "sha256": (
                    video_sha256
                    if video_sha256 is not None
                    else hashlib.sha256(video_bytes).hexdigest()
                ),
            }
        )
    if evaluators is None:
        evaluators = [
            {"id": "livingproof-health", "version": health_version, "verdict": health_verdict},
            {"id": "livingproof-run-integrity", "version": "3.2.7", "verdict": "PASS"},
        ]
    _write_json(
        run_dir / "run.json",
        {
            "id": run_id,
            "verdict": health_verdict,
            "revision": 1,
            "trial": {"name": f"trial-{health_verdict.lower()}"},
            "scenario": {
                "id": scenario_id
                or (
                    "walk-hallway-doorway-90cm"
                    if health_verdict == "PASS"
                    else "walk-hallway-watertight-doorway"
                ),
                "version": "0.1.0",
            },
            "provenance": {"commit": commit, "image": {"version": image_version}},
            "evaluators": evaluators,
            "artifacts": artifacts,
        },
    )


class OriginReportsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.reports = Path(self.temp.name) / "reports"
        self.reports.mkdir()
        (self.reports / "index.html").write_text(
            '<link rel="stylesheet" href="style.css"><script src="app.js"></script>'
        )
        (self.reports / "style.css").write_text("body {}")
        (self.reports / "app.js").write_text("// app")
        self.pass_id = "01a2c5f3-61eb-769b-9a52-f762894ad6d7"
        self.fail_id = "01a2c5f5-4275-719d-9714-dafface194f3"
        _write_json(
            self.reports / "index.json",
            {"runs": [{"id": self.pass_id}, {"id": self.fail_id}]},
        )

    def test_finalize_valid_origin_reports(self) -> None:
        _seed_run(self.reports, self.pass_id, health_verdict="PASS")
        _seed_run(
            self.reports,
            self.fail_id,
            health_verdict="FAIL",
            video_name="video/trial.mp4",
            video_bytes=VALID_MP4,
        )
        pub = finalize(
            self.reports,
            health_version="2.3.31",
            release_tag="v2.3.31",
            release_commit="a" * 40,
            runtime_image="ghcr.io/living-proof-labs/livingproof:17.9.28@sha256:" + "0" * 64,
        )
        self.assertEqual(pub["health_version"], "2.3.31")
        self.assertEqual({r["health_verdict"] for r in pub["runs"]}, {"PASS", "FAIL"})
        self.assertTrue((self.reports / "publication.json").is_file())
        self.assertTrue((self.reports / "unitree-g1").is_dir())

    def test_candidate_package_version_requires_exact_semver_identity(self) -> None:
        raw = "2.3.33.dev1510+gha.53075477449.1"
        semver = "2.3.33-dev.1510+gha.53075477449.1"
        _seed_run(self.reports, self.pass_id, health_verdict="PASS", health_version=semver)
        _seed_run(self.reports, self.fail_id, health_verdict="FAIL", health_version=semver)
        with self.assertRaises(SystemExit):
            finalize(self.reports, health_version="2.3.33.dev1510+gha.53075477449.2")
        pub = finalize(self.reports, health_version=raw, release_commit="a" * 40)
        self.assertEqual(pub["health_version"], semver)

    def test_candidate_result_must_match_manifest_version(self) -> None:
        _seed_run(self.reports, self.pass_id, health_verdict="PASS")
        _seed_run(self.reports, self.fail_id, health_verdict="FAIL")
        path = (
            self.reports
            / "runs"
            / self.pass_id
            / "evaluators"
            / "livingproof-health"
            / "result.json"
        )
        result = json.loads(path.read_text())
        result["evaluator"]["version"] = "0.1.0"
        _write_json(path, result)
        with self.assertRaises(SystemExit):
            finalize(self.reports, health_version="2.3.31")

    def test_rejects_run_id_traversal_and_duplicates(self) -> None:
        _write_json(self.reports / "index.json", {"runs": [{"id": "../escape"}]})
        with self.assertRaisesRegex(SystemExit, "unsafe run id"):
            finalize(self.reports, health_version="2.3.31")
        _seed_run(self.reports, self.pass_id, health_verdict="PASS")
        _write_json(
            self.reports / "index.json",
            {"runs": [{"id": self.pass_id}, {"id": self.pass_id}]},
        )
        with self.assertRaisesRegex(SystemExit, "duplicate run id"):
            finalize(self.reports, health_version="2.3.31")

    def test_rejects_malformed_json_shapes(self) -> None:
        _seed_run(self.reports, self.pass_id, health_verdict="PASS")
        _seed_run(self.reports, self.fail_id, health_verdict="FAIL")
        manifest_path = self.reports / "runs" / self.pass_id / "run.json"
        base_manifest = json.loads(manifest_path.read_text())
        for field, value, pattern in (
            ("evaluators", ["livingproof-health"], "malformed evaluators"),
            ("evaluators", "bad", "malformed evaluators"),
            ("provenance", None, "malformed provenance"),
            ("artifacts", "bad", "malformed artifacts"),
            ("scenario", None, "malformed scenario"),
        ):
            with self.subTest(field=field, value=value):
                _write_json(manifest_path, {**base_manifest, field: value})
                with self.assertRaisesRegex(SystemExit, pattern):
                    finalize(self.reports, health_version="2.3.31")

    def test_rejects_downstream_ai_or_human_evaluators(self) -> None:
        for extra in (
            {"id": "ai-agent", "version": "1.0.0", "verdict": "PASS"},
            {"id": "human-review-aaron", "version": "1.0.0", "verdict": "PASS"},
        ):
            with self.subTest(extra=extra["id"]):
                _seed_run(
                    self.reports,
                    self.pass_id,
                    health_verdict="PASS",
                    evaluators=[
                        {"id": "livingproof-health", "version": "2.3.31", "verdict": "PASS"},
                        {"id": "livingproof-run-integrity", "version": "3.2.7", "verdict": "PASS"},
                        extra,
                    ],
                )
                _seed_run(self.reports, self.fail_id, health_verdict="FAIL")
                with self.assertRaisesRegex(SystemExit, "disallowed downstream evaluators"):
                    finalize(self.reports, health_version="2.3.31", release_commit="a" * 40)

    def test_rejects_missing_duplicate_or_mismatched_integrity(self) -> None:
        _seed_run(self.reports, self.pass_id, health_verdict="PASS", with_integrity_result=False)
        _seed_run(self.reports, self.fail_id, health_verdict="FAIL")
        with self.assertRaisesRegex(SystemExit, "livingproof-run-integrity/result.json"):
            finalize(self.reports, health_version="2.3.31", release_commit="a" * 40)

        _seed_run(
            self.reports,
            self.pass_id,
            health_verdict="PASS",
            evaluators=[
                {"id": "livingproof-health", "version": "2.3.31", "verdict": "PASS"},
                {"id": "livingproof-run-integrity", "version": "", "verdict": "PASS"},
            ],
        )
        with self.assertRaisesRegex(SystemExit, "missing livingproof-run-integrity version"):
            finalize(self.reports, health_version="2.3.31", release_commit="a" * 40)

        _seed_run(
            self.reports,
            self.pass_id,
            health_verdict="PASS",
            evaluators=[
                {"id": "livingproof-health", "version": "2.3.31", "verdict": "PASS"},
                {"id": "livingproof-run-integrity", "version": "3.2.7", "verdict": "PASS"},
                {"id": "livingproof-run-integrity", "version": "3.2.8", "verdict": "PASS"},
            ],
        )
        with self.assertRaisesRegex(SystemExit, "exactly one livingproof-run-integrity"):
            finalize(self.reports, health_version="2.3.31", release_commit="a" * 40)

        _seed_run(self.reports, self.pass_id, health_verdict="PASS")
        integrity_path = (
            self.reports
            / "runs"
            / self.pass_id
            / "evaluators"
            / "livingproof-run-integrity"
            / "result.json"
        )
        _write_json(
            integrity_path,
            {"evaluator": {"id": "livingproof-run-integrity", "version": "9.9.9"}},
        )
        with self.assertRaisesRegex(SystemExit, "result disagrees with manifest"):
            finalize(self.reports, health_version="2.3.31", release_commit="a" * 40)

    def test_rejects_mismatched_or_missing_image_version(self) -> None:
        _seed_run(self.reports, self.pass_id, health_verdict="PASS", image_version="17.9.27")
        _seed_run(self.reports, self.fail_id, health_verdict="FAIL", image_version="17.9.28")
        with self.assertRaisesRegex(SystemExit, "recorded image version"):
            finalize(
                self.reports,
                health_version="2.3.31",
                runtime_image="ghcr.io/living-proof-labs/livingproof:17.9.28",
            )
        _seed_run(self.reports, self.pass_id, health_verdict="PASS", image_version="")
        with self.assertRaisesRegex(SystemExit, "recorded image version"):
            finalize(
                self.reports,
                health_version="2.3.31",
                runtime_image="ghcr.io/living-proof-labs/livingproof:17.9.28",
            )

    def test_rejects_missing_stylesheet_or_app_js(self) -> None:
        _seed_run(self.reports, self.pass_id, health_verdict="PASS")
        _seed_run(self.reports, self.fail_id, health_verdict="FAIL")
        (self.reports / "index.html").write_text('<script src="app.js"></script>')
        with self.assertRaisesRegex(SystemExit, "stylesheet"):
            finalize(self.reports, health_version="2.3.31")
        (self.reports / "index.html").write_text('<link rel="stylesheet" href="style.css">')
        with self.assertRaisesRegex(SystemExit, "app.js"):
            finalize(self.reports, health_version="2.3.31")
        (self.reports / "index.html").write_text(
            '<link rel="stylesheet" href="missing.css"><script src="app.js"></script>'
        )
        with self.assertRaisesRegex(SystemExit, "missing asset"):
            finalize(self.reports, health_version="2.3.31")

    def test_rejects_missing_corrupt_unsafe_or_tampered_video(self) -> None:
        _seed_run(self.reports, self.fail_id, health_verdict="FAIL")

        _seed_run(self.reports, self.pass_id, health_verdict="PASS", with_video=False)
        with self.assertRaisesRegex(SystemExit, "missing recorded video"):
            finalize(self.reports, health_version="2.3.31", release_commit="a" * 40)

        _seed_run(self.reports, self.pass_id, health_verdict="PASS", video_bytes=b"not-a-webm")
        with self.assertRaisesRegex(SystemExit, "invalid container header"):
            finalize(self.reports, health_version="2.3.31", release_commit="a" * 40)

        _seed_run(self.reports, self.pass_id, health_verdict="PASS", video_sha256="0" * 64)
        with self.assertRaisesRegex(SystemExit, "SHA-256 mismatch"):
            finalize(self.reports, health_version="2.3.31", release_commit="a" * 40)

        manifest_path = self.reports / "runs" / self.pass_id / "run.json"
        _seed_run(self.reports, self.pass_id, health_verdict="PASS")
        manifest = json.loads(manifest_path.read_text())
        del manifest["artifacts"][0]["sha256"]
        _write_json(manifest_path, manifest)
        with self.assertRaisesRegex(SystemExit, "SHA-256 mismatch"):
            finalize(self.reports, health_version="2.3.31", release_commit="a" * 40)

        for bad_name in ("../outside.webm", "video/a#b.webm", "video/a?x=1.webm", "video/%2e.webm"):
            with self.subTest(bad_name=bad_name):
                _seed_run(self.reports, self.pass_id, health_verdict="PASS", video_name=bad_name)
                with self.assertRaisesRegex(SystemExit, "unsafe video replay path"):
                    finalize(self.reports, health_version="2.3.31", release_commit="a" * 40)

    def test_rejects_swapped_scenario_verdicts(self) -> None:
        _seed_run(
            self.reports,
            self.pass_id,
            health_verdict="FAIL",
            scenario_id="walk-hallway-doorway-90cm",
        )
        _seed_run(
            self.reports,
            self.fail_id,
            health_verdict="PASS",
            scenario_id="walk-hallway-watertight-doorway",
        )
        with self.assertRaisesRegex(SystemExit, "graded FAIL, expected PASS"):
            finalize(self.reports, health_version="2.3.31")

    def test_rejects_missing_fail_run(self) -> None:
        _seed_run(self.reports, self.pass_id, health_verdict="PASS")
        _seed_run(self.reports, self.fail_id, health_verdict="PASS")
        with self.assertRaises(SystemExit):
            finalize(self.reports, health_version="2.3.31", release_commit="a" * 40)

    def test_legacy_unitree_g1_matches_preserved_receipt(self) -> None:
        receipt_bytes = Path(__file__).with_name("legacy_health_history.json").read_bytes()
        self.assertEqual(
            hashlib.sha256(receipt_bytes).hexdigest(),
            "909275884c5812e272367ab6f96cd5317f355a30efa85636872537f7c0b2ef2e",
        )
        receipt = json.loads(receipt_bytes)
        expected = {
            name: digest
            for name, digest in receipt["files"].items()
            if name.startswith("unitree-g1/")
        }
        self.assertEqual(len(expected), 21)
        reports_parent = Path(__file__).resolve().parents[2] / "reports"
        self.assertTrue(reports_parent.is_dir() and not reports_parent.is_symlink())
        legacy_root = reports_parent / "legacy"
        self.assertTrue(legacy_root.is_dir() and not legacy_root.is_symlink())
        actual = {}
        for path in legacy_root.rglob("*"):
            mode = path.lstat().st_mode
            self.assertFalse(stat.S_ISLNK(mode), f"Unexpected symlink: {path}")
            if stat.S_ISREG(mode):
                rel = path.relative_to(legacy_root).as_posix()
                actual[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
            elif not stat.S_ISDIR(mode):
                self.fail(f"Unexpected non-regular, non-directory entry: {path}")
        self.assertEqual(actual, expected)

    def test_rejects_broken_symlink_at_legacy_target(self) -> None:
        _seed_run(self.reports, self.pass_id, health_verdict="PASS")
        _seed_run(self.reports, self.fail_id, health_verdict="FAIL")
        (self.reports / "unitree-g1").symlink_to(self.reports / "missing-target")
        with self.assertRaisesRegex(SystemExit, "already contains the archived route"):
            finalize(self.reports, health_version="2.3.31", release_commit="a" * 40)

    def test_verify_configs_use_unversioned_run_integrity_package(self) -> None:
        verify_dir = Path(__file__).resolve().parents[2] / "reports" / "verify"
        configs = sorted(verify_dir.glob("*.json"))
        self.assertEqual(
            [cfg.name for cfg in configs],
            ["fall-watertight-doorway.json", "nominal-doorway-90cm.json"],
        )
        self.assertFalse((verify_dir / "evaluators").exists())
        for cfg in configs:
            data = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(
                data["evaluators"],
                [
                    {"descriptor": "../../livingproof-evaluator.json"},
                    {"package": "livingproof-evaluator-run"},
                ],
                msg=cfg.name,
            )
