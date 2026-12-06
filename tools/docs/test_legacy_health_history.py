# SPDX-License-Identifier: Apache-2.0
from datetime import timedelta
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import yaml

import legacy_health_history as history


class LegacyHealthHistoryTest(unittest.TestCase):
    def test_workflow_only_sets_recovery_in_the_protected_normal_path(self):
        workflow = yaml.load(Path(".github/workflows/docs.yml").read_text(), Loader=yaml.BaseLoader)
        jobs = workflow["jobs"]
        steps = jobs["production"]["steps"]
        prepare = next(s for s in steps if s.get("id") == "history")
        shared = next(
            s
            for s in steps
            if s.get("with", {}).get("repository")
            == "Living-Proof-Labs/verification-reports-action"
        )
        site = next(s for s in steps if "/site@" in s.get("uses", ""))
        selected = next(s for s in steps if s.get("id") == "reports-pin")
        self.assertEqual(shared["with"]["ref"], "${{ steps.reports-pin.outputs.sha }}")
        self.assertEqual(shared["with"]["persist-credentials"], "false")
        self.assertIn(
            "-e GITHUB_WORKFLOW_SHA -e GITHUB_WORKFLOW_REF -e RELEASE_COMMIT", selected["run"]
        )
        self.assertIn("tools/docs/reports_pin.py", selected["run"])
        self.assertLess(steps.index(selected), steps.index(shared))
        self.assertLess(steps.index(shared), steps.index(prepare))
        self.assertEqual(site["with"]["restore-history"], "${{ steps.history.outputs.restore }}")
        self.assertNotIn("reset-history", site["with"])
        self.assertNotIn("evidence-retention-days", site["with"])
        self.assertIn("tools/docs/legacy_health_history.py prepare", prepare["run"])
        self.assertEqual(
            jobs["deploy"]["env"]["RECOVERY_CUTOFF"],
            "${{ needs.production.outputs.history-cutoff }}",
        )
        guard = jobs["deploy"]["steps"][0]["run"]
        self.assertGreater(
            guard.index('test "$(date -u +%s)" -lt "$RECOVERY_CUTOFF"'),
            guard.index("Verified published release"),
        )
        self.assertIn("actions/deploy-pages@", jobs["deploy"]["steps"][1]["uses"])
        (check,) = [s for s in steps if "legacy_health_history.py check" in s.get("run", "")]
        self.assertEqual(check["if"], "steps.history.outputs.restore == 'false'")
        self.assertLess(
            steps.index(check),
            next(i for i, s in enumerate(steps) if "upload-pages-artifact@" in s.get("uses", "")),
        )
        self.assertNotIn("workflow_dispatch", workflow["on"])

    def test_pinned_receipt_accounts_for_exact_report_tree(self):
        receipt = history.receipt()
        self.assertEqual(receipt["source"], history.SOURCE)
        self.assertEqual(receipt["historical_producer"], {"run": str(history.RUN), "attempt": 1})
        self.assertEqual(set(receipt["archives"]), {"15294583477", "15295056046"})
        self.assertEqual(set(receipt["verified_media"]), history.MEDIA)
        self.assertEqual(len(receipt["files"]), 25)

    def test_native_restore_remains_automatic_and_unrelated_errors_do_not_fallback(self):
        class SiteError(Exception):
            pass

        env = {"GH_TOKEN": "fixture", "GITHUB_RUN_ID": "1"}
        with patch.dict(
            sys.modules,
            {
                "reports_restore": SimpleNamespace(
                    SiteError=SiteError, restore=lambda *a, **kw: {"id": 121}
                )
            },
        ):
            with patch.object(history, "stage", side_effect=AssertionError("fallback used")):
                self.assertEqual(history.prepare(env), "auto")

        def rate_limit(*args, **kwargs):
            raise SiteError("API unavailable")

        with patch.dict(
            sys.modules,
            {"reports_restore": SimpleNamespace(SiteError=SiteError, restore=rate_limit)},
        ):
            with self.assertRaisesRegex(SiteError, "API unavailable"):
                history.prepare(env)

    def test_expired_listed_artifact_is_the_exact_legacy_fallback(self):
        class SiteError(Exception):
            pass

        expires = (
            "The last successfully deployed Pages artifact (15294557604, "
            "2026-11-29T04:09:13Z) has expired; restoring would drop the published run history."
        )
        env = {"GH_TOKEN": "fixture", "GITHUB_RUN_ID": "42"}
        for identifier, allowed in (("15294557604", True), ("99999999999", False)):

            def restore(*args, **kwargs):
                raise SiteError(expires.replace("15294557604", identifier))

            with patch.dict(
                sys.modules,
                {"reports_restore": SimpleNamespace(SiteError=SiteError, restore=restore)},
            ):
                with tempfile.TemporaryDirectory() as tmp:
                    target = Path(tmp) / "new" / "reports"
                    with (
                        patch.object(history, "REPORTS", target),
                        patch.object(history, "require_current_run") as bind,
                        patch.object(history, "stage") as stage,
                    ):
                        if allowed:
                            self.assertEqual(history.prepare(env), "false")
                            bind.assert_called_once_with(env)
                            stage.assert_called_once()
                        else:
                            with self.assertRaises(SiteError):
                                history.prepare(env)
                            bind.assert_not_called()
                            stage.assert_not_called()

    def test_missing_live_markers_never_mean_no_history_for_an_existing_deployment(self):
        class SiteError(Exception):
            pass

        helpers = SimpleNamespace(SiteError=SiteError, restore=lambda *a, **kw: None)
        env = {"GH_TOKEN": "fixture", "GITHUB_RUN_ID": "42"}
        with patch.dict(sys.modules, {"reports_restore": helpers}):
            with patch.object(history, "stage") as stage:
                with patch.object(
                    history, "current_deployment", return_value=history.EXPECTED_DEPLOY
                ):
                    with self.assertRaisesRegex(ValueError, "previously deployed"):
                        history.prepare(env)
                with patch.object(history, "current_deployment", return_value=None):
                    self.assertEqual(history.prepare(env), "auto")
                stage.assert_not_called()

    def test_expired_recovery_writes_nothing_even_if_old_source_is_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "history"
            with self.assertRaisesRegex(ValueError, "seven-day"):
                history.stage(
                    output,
                    now=history.CUTOFF,
                    deployment=lambda: self.fail("deployment queried after cutoff"),
                )
            self.assertFalse(output.exists())
        history.require_before_cutoff(history.CUTOFF - timedelta(seconds=1))

    def test_wrong_deployment_and_link_refusals(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "history"
            with self.assertRaisesRegex(ValueError, "Pages tuple changed"):
                history.stage(
                    output,
                    now=history.CUTOFF - timedelta(seconds=1),
                    deployment=lambda: None,
                    read=lambda *a: self.fail("untrusted site queried"),
                )
            self.assertFalse(output.exists())
            symlink = Path(tmp) / "broken"
            symlink.symlink_to(output)
            with self.assertRaisesRegex(ValueError, "already exists"):
                history.unoccupied(symlink)
        for path in ("../x", "a//x", "/x", "https://foreign.example/x"):
            with self.assertRaisesRegex(ValueError, "unsafe"):
                history.safe(path)
        with self.assertRaisesRegex(ValueError, "redirect"):
            history.NeverRedirect().redirect_request(
                None, None, 302, "", {}, "https://other.example"
            )

    def test_current_release_binding_rejects_another_verified_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            event = Path(tmp) / "event.json"
            proof = Path(tmp) / "publication.json"
            commit = "1" * 40
            proof.write_text(
                json.dumps(
                    {
                        "release_commit": commit,
                        "release_tag": "v1.7.3",
                        "verify_run": 16,
                        "verify_attempt": 1,
                    }
                )
            )
            snapshot = {
                "action": "completed",
                "repository": {"id": 1470971898},
                "workflow_run": {
                    "id": 16,
                    "run_attempt": 1,
                    "path": ".github/workflows/verify.yml",
                    "event": "push",
                    "conclusion": "success",
                    "head_branch": "main",
                    "head_sha": commit,
                    "head_repository": {"id": 1470971898},
                },
            }
            event.write_text(json.dumps(snapshot))
            env = {
                "GITHUB_EVENT_PATH": str(event),
                "GITHUB_REPOSITORY": history.REPO,
                "GITHUB_REF": "refs/heads/main",
                "GITHUB_REF_PROTECTED": "true",
                "GITHUB_EVENT_NAME": "workflow_run",
                "GITHUB_SHA": commit,
                "RELEASE_COMMIT": commit,
                "RELEASE_TAG": "v1.7.3",
                "RELEASE_VERSION": "1.7.3",
            }
            with patch.object(history, "PRODUCER", proof):
                self.assertEqual(history.require_current_run(env), 16)
                snapshot["workflow_run"]["run_attempt"] = 2
                event.write_text(json.dumps(snapshot))
                with self.assertRaisesRegex(ValueError, "exact current"):
                    history.require_current_run(env)


if __name__ == "__main__":
    unittest.main()
