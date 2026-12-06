# SPDX-License-Identifier: Apache-2.0
"""Publication boundary tests: only exact released-main, digest-bound report bytes."""

import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import reports
import yaml


class ReportsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.run = dict(
            id=12,
            head_sha="a" * 40,
            run_started_at="2026-11-28T12:00:00Z",
            updated_at="2026-11-28T12:10:00Z",
        )
        self.artifact = dict(
            id=34,
            name="health-consumer-report",
            expired=False,
            digest="sha256:" + "b" * 64,
            created_at="2026-11-28T12:05:00Z",
            workflow_run=dict(
                id=12, head_sha="a" * 40, head_branch="main", repository_id=1, head_repository_id=1
            ),
        )

    def test_exact_artifact(self):
        self.assertEqual(
            reports.select_artifact([self.artifact], self.artifact["name"], self.run, 1),
            self.artifact,
        )

    def test_missing_duplicate_wrong_expired_or_prior_attempt(self):
        for artifacts in ([], [self.artifact, self.artifact]):
            with self.assertRaises(ValueError):
                reports.select_artifact(artifacts, self.artifact["name"], self.run, 1)
        for field, value in (
            ("id", 13),
            ("head_sha", "c" * 40),
            ("head_branch", "feature"),
            ("head_repository_id", 2),
        ):
            artifact = copy.deepcopy(self.artifact)
            artifact["workflow_run"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                reports.select_artifact([artifact], artifact["name"], self.run, 1)
        for field, value in (
            ("expired", True),
            ("digest", None),
            ("created_at", "2026-11-28T11:00:00Z"),
        ):
            artifact = dict(self.artifact, **{field: value})
            with self.subTest(field=field), self.assertRaises(ValueError):
                reports.select_artifact([artifact], artifact["name"], self.run, 1)

    def archive(self, filename):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr(filename, "original")
        data = buffer.getvalue()
        return data, dict(digest="sha256:" + hashlib.sha256(data).hexdigest())

    def test_digest_before_extract(self):
        data, artifact = self.archive("report.json")
        reports.extract_verified(data, artifact, self.root / "valid")
        self.assertEqual((self.root / "valid/report.json").read_text(), "original")
        with self.assertRaisesRegex(ValueError, "digest"):
            reports.extract_verified(data + b"tamper", artifact, self.root / "invalid")
        self.assertFalse((self.root / "invalid").exists())

    def test_unsafe_archive_refused_before_extract(self):
        for name in ("../outside", "/absolute", "a\\b", "a//b", "a/./b", "a\nb"):
            data, artifact = self.archive(name)
            with self.subTest(name=name), self.assertRaises(ValueError):
                reports.extract_verified(data, artifact, self.root / "invalid")
            self.assertFalse((self.root / "invalid").exists())

    def test_unsafe_context_refuses_before_any_artifact_request(self):
        with (
            patch.dict("os.environ", {"GITHUB_EVENT_NAME": "pull_request"}, clear=True),
            patch("subprocess.check_output") as api,
        ):
            with self.assertRaisesRegex(ValueError, "workflow_run"):
                reports.stage(self.root / "stage")
            api.assert_not_called()

    def test_manual_entry_requires_current_report_and_health(self):
        manual, site = self.root / "manual", self.root / "site"
        manual.mkdir()
        site.mkdir()
        identity = self.root / "identity.json"
        identity.write_text(json.dumps(dict(verify_run=12)))
        (manual / "index.html").write_text("missing link")
        with self.assertRaisesRegex(ValueError, "link"):
            reports.attach(manual, site, identity)
        (manual / "index.html").write_text(reports.REPORT_URL)
        with self.assertRaisesRegex(ValueError, "index"):
            reports.attach(manual, site, identity)
        (site / "index.html").write_text("Reports")
        (site / "site.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "detail"):
            reports.attach(manual, site, identity)
        detail = site / "g1/hallway/runs/12/index.html"
        detail.parent.mkdir(parents=True)
        detail.write_text("Scenario")
        with self.assertRaisesRegex(ValueError, "Health"):
            reports.attach(manual, site, identity)
        self.assertFalse((manual / "reports").exists())
        detail.write_text("Health Recorded data")
        reports.attach(manual, site, identity)
        self.assertEqual(
            (manual / "reports/g1/hallway/runs/12/index.html").read_bytes(), detail.read_bytes()
        )

    def test_workflow_uses_shared_renderer_after_release_guard(self):
        root = Path(__file__).resolve().parents[2]
        docs = yaml.safe_load((root / ".github/workflows/docs.yml").read_text())
        production = docs["jobs"]["production"]
        self.assertEqual(production["permissions"], {"contents": "read", "actions": "read"})
        self.assertIn("needs.assemble.result == 'success'", production["if"])
        self.assertIn("workflow_run", production["if"])
        steps = production["steps"]
        stage = next(i for i, s in enumerate(steps) if "reports.py stage" in s.get("run", ""))
        render = next(i for i, s in enumerate(steps) if "/site@" in s.get("uses", ""))
        attach = next(i for i, s in enumerate(steps) if "reports.py attach" in s.get("run", ""))
        upload = next(
            i for i, s in enumerate(steps) if "upload-pages-artifact@" in s.get("uses", "")
        )
        self.assertLess(stage, render)
        self.assertLess(render, attach)
        self.assertLess(attach, upload)
        self.assertEqual(
            steps[render]["with"]["restore-history"], "${{ steps.history.outputs.restore }}"
        )
        self.assertEqual(
            steps[render]["with"]["evaluators"],
            "Living-Proof-Labs/livingproof-evaluator-health@${{ needs.release.outputs.commit }}/livingproof-evaluator.json",
        )
        verify = yaml.safe_load((root / ".github/workflows/verify.yml").read_text())
        report = verify["jobs"]["consumer"]["uses"]
        self.assertEqual(
            steps[render]["uses"],
            f"Living-Proof-Labs/verification-reports-action/site@{report.partition('@')[2]}",
        )
