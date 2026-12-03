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
import report_pins
import smoke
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
        identity.write_text(json.dumps(dict(verify_run=12, release_commit="a" * 40)))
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

        def fixture(title):
            detail.write_text(
                f'<div class="eval-tabpanel" role="tabpanel"><h4>{title}</h4><a href="health.json">Recorded data</a></div>'
            )
            (detail.parent / "health.json").write_text("{}")
            (detail.parent / "report.json").write_text(
                json.dumps(
                    {
                        "source_bundle": {
                            "assessment": {
                                "advisory_provenance": {"livingproof-health": {"commit": "a" * 40}},
                                "advisory_results": {
                                    "livingproof-health": {
                                        "advisory": {
                                            "details_file": {
                                                "uri": "health.json",
                                                "sha256": hashlib.sha256(b"{}").hexdigest(),
                                            }
                                        }
                                    }
                                },
                            }
                        }
                    }
                )
            )
            (detail.parent / "SHA256SUMS").write_text(
                "".join(
                    hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name + "\n"
                    for p in detail.parent.iterdir()
                    if p.name != "SHA256SUMS"
                )
            )

        fixture("Scenario")
        with self.assertRaisesRegex(ValueError, "Health"):
            reports.attach(manual, site, identity)
        self.assertFalse((manual / "reports").exists())
        fixture("Health")
        (detail.parent / "health.json").write_text("tampered")
        with self.assertRaisesRegex(ValueError, "digest"):
            reports.attach(manual, site, identity)
        fixture("Health")
        reports.attach(manual, site, identity)
        self.assertEqual(
            (manual / "reports/g1/hallway/runs/12/index.html").read_bytes(), detail.read_bytes()
        )

    def test_workflow_uses_shared_renderer_after_release_guard(self):
        root = Path(__file__).resolve().parents[2]
        docs = yaml.safe_load((root / ".github/workflows/docs.yml").read_text())
        production = docs["jobs"]["production"]
        self.assertEqual(production["permissions"], {"contents": "read", "actions": "read"})
        self.assertIn("needs.release.outputs.published == 'true'", production["if"])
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
        self.assertEqual(steps[render]["with"]["restore-history"], "auto")
        self.assertEqual(
            steps[render]["with"]["evaluators"],
            "Living-Proof-Labs/livingproof-evaluator-health@${{ needs.release.outputs.commit }}/livingproof-evaluator.json",
        )
        report_pins.check(
            (root / ".github/workflows/verify.yml").read_text(),
            (root / ".github/workflows/docs.yml").read_text(),
        )


class ReportPinTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[2]
        self.verify = (root / ".github/workflows/verify.yml").read_text()
        self.docs = (root / ".github/workflows/docs.yml").read_text()
        sha, tag = report_pins.check(self.verify, self.docs)
        self.old = sha + " # " + tag

    def test_coordinated_future_release_needs_no_new_literal(self):
        pin = "a" * 40 + " # v4.5.6"
        self.assertEqual(
            report_pins.check(self.verify.replace(self.old, pin), self.docs.replace(self.old, pin)),
            ("a" * 40, "v4.5.6"),
        )

    def test_refuses_bad_shape_and_disagreement(self):
        for pin in (
            "main # v4.5.6",
            "v4.5.6 # v4.5.6",
            "a" * 39 + " # v4.5.6",
            "a" * 40,
            "a" * 40 + " # v4.5.6-rc.1",
        ):
            with self.subTest(pin=pin), self.assertRaises(AssertionError):
                report_pins.check(
                    self.verify.replace(self.old, pin), self.docs.replace(self.old, pin)
                )
        for pin in ("a" * 40 + " # v4.5.6", self.old.split(" # ")[0] + " # v99.0.0"):
            with self.subTest(pin=pin), self.assertRaises(AssertionError):
                report_pins.check(self.verify, self.docs.replace(self.old, pin))
            with self.subTest(pin=pin), self.assertRaises(AssertionError):
                report_pins.check(self.verify.replace(self.old, pin, 1), self.docs)

    def test_refuses_wrong_missing_or_duplicate_production_site(self):
        line = next(line for line in self.docs.splitlines() if "/site@" in line)
        for replacement in (
            "",
            line + "\n" + line,
            line.replace("Living-Proof-Labs/", "other/"),
            line.replace("/site@", "/other@"),
        ):
            with self.subTest(replacement=replacement), self.assertRaises(AssertionError):
                report_pins.check(self.verify, self.docs.replace(line, replacement))

    def test_refuses_wrong_owner_path_missing_or_duplicate_call(self):
        body = report_pins.job(self.verify, "consumer")
        line = next(x for x in body.splitlines() if x.strip().startswith("uses:"))
        for bad in (
            body.replace("Living-Proof-Labs/", "other/"),
            body.replace("workflows/report.yml", "workflows/other.yml"),
            body.replace(line, ""),
            body.replace(line, line + "\n" + line),
        ):
            with self.subTest(body=bad), self.assertRaises(AssertionError):
                report_pins.pin(bad, ".github/workflows/report.yml")


class HealthOnlyDetailTests(unittest.TestCase):
    def panel(self, title):
        return f'<div class="eval-tabpanel" role="tabpanel"><div><h4>{title}</h4></div></div>'

    def test_health_only_and_non_panel_scenario_mentions(self):
        smoke.require_health_only(
            self.panel("Health")
            + '<p>Scenario provenance remains raw.</p><script>{"title":"Scenario"}</script>'
        )

    def test_missing_duplicate_and_other_panels_refused(self):
        for html in (
            "Health",
            self.panel("Scenario"),
            self.panel("Health") * 2,
            self.panel("Health") + self.panel("Scenario"),
            self.panel("Health") + self.panel("Run Integrity"),
        ):
            with self.subTest(html=html), self.assertRaises(ValueError):
                smoke.require_health_only(html)

    def test_recorded_data_link_digest_and_source_are_required(self):
        html = self.panel("Health").replace("</h4>", '</h4><a href="health.json">Recorded data</a>')
        report = {
            "source_bundle": {
                "assessment": {
                    "advisory_provenance": {"livingproof-health": {"commit": "a" * 40}},
                    "advisory_results": {
                        "livingproof-health": {
                            "advisory": {"details_file": {"uri": "health.json", "sha256": "b" * 64}}
                        }
                    },
                }
            }
        }
        self.assertEqual(
            smoke.recording_reference(html, report, "a" * 40), ("health.json", "b" * 64)
        )
        with self.assertRaisesRegex(ValueError, "source commit"):
            smoke.recording_reference(html, report, "c" * 40)
        for changed in (
            html.replace("Recorded data", "Other"),
            html.replace('href="health.json"', 'href="other.json"'),
        ):
            with self.assertRaisesRegex(ValueError, "Recorded data"):
                smoke.recording_reference(changed, report)
        report["source_bundle"]["assessment"]["advisory_results"]["livingproof-health"]["advisory"][
            "details_file"
        ]["uri"] = "../health.json"
        with self.assertRaisesRegex(ValueError, "Unsafe"):
            smoke.recording_reference(html, report)

    def test_opt_in_requires_bound_reports(self):
        with self.assertRaisesRegex(ValueError, "release-bound"):
            smoke.check("https://example.invalid", "a" * 40, health_only=True)

    def test_current_workflow_enables_exact_fresh_assertion(self):
        root = Path(__file__).resolve().parents[2]
        self.assertIn("--health-only", (root / ".github/workflows/docs.yml").read_text())
