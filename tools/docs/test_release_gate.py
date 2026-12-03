# SPDX-License-Identifier: Apache-2.0
"""Exercise release authorization separately from the write-capable release job."""

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

import release_gate

SHA = "a" * 40
REPO = "example/health"
RUN = {
    "id": 42,
    "run_attempt": 2,
    "event": "push",
    "head_branch": "main",
    "head_sha": SHA,
    "head_repository": {"full_name": REPO},
    "status": "completed",
    "conclusion": "success",
    "path": ".github/workflows/verify.yml",
    "name": "Verify",
}
JOB = {
    "name": "Health consumer provenance",
    "run_id": 42,
    "run_attempt": 2,
    "head_sha": SHA,
    "status": "completed",
    "conclusion": "success",
}
BRANCH = {"protected": True, "commit": {"sha": SHA}}


class ReleaseGateTest(unittest.TestCase):
    def fixture(self):
        return tuple(
            copy.deepcopy(item)
            for item in (
                {"repository": {"full_name": REPO}, "workflow_run": RUN},
                RUN,
                [JOB],
                BRANCH,
            )
        )

    def test_success(self):
        release_gate.verify(*self.fixture(), REPO, SHA)

    def test_refusals(self):
        cases = [
            (0, "repository", {"full_name": "foreign/repo"}),
            (1, "event", "pull_request"),
            (1, "event", "merge_group"),
            (1, "head_branch", "feature"),
            (1, "head_sha", "b" * 40),
            (1, "head_repository", {"full_name": "fork/health"}),
            (1, "status", "in_progress"),
            (1, "path", ".github/workflows/docs.yml"),
            (1, "name", "Another Verify"),
            (1, "id", 43),
            (1, "run_attempt", 3),
            (3, "protected", False),
            (3, "commit", {"sha": "b" * 40}),
        ]
        for outcome in ("failure", "skipped", "cancelled", None):
            cases.append((1, "conclusion", outcome))
        for index, field, value in cases:
            with self.subTest(index=index, field=field, value=value):
                fixture = self.fixture()
                fixture[index][field] = value
                with self.assertRaises(ValueError):
                    release_gate.verify(*fixture, REPO, SHA)
        for field, value in [
            ("conclusion", x) for x in ("failure", "skipped", "cancelled", None)
        ] + [
            ("head_sha", "b" * 40),
            ("status", "in_progress"),
            ("run_id", 43),
            ("run_attempt", 1),
            ("run_attempt", None),
        ]:
            with self.subTest(job_field=field, value=value):
                fixture = self.fixture()
                fixture[2][0][field] = value
                with self.assertRaises(ValueError):
                    release_gate.verify(*fixture, REPO, SHA)
        for jobs in ([], [JOB, JOB]):
            fixture = list(self.fixture())
            fixture[2] = jobs
            with self.assertRaises(ValueError):
                release_gate.verify(*fixture, REPO, SHA)
        fixture = self.fixture()
        fixture[0]["workflow_run"]["conclusion"] = "failure"
        with self.assertRaises(ValueError):
            release_gate.verify(*fixture, REPO, SHA)

    def test_actual_entrypoint_fetches_exact_attempt_and_all_job_pages(self):
        with tempfile.TemporaryDirectory() as tmp:
            event, run, jobs, branch = self.fixture()
            event_path = Path(tmp) / "event.json"
            event_path.write_text(json.dumps(event))
            env = {
                "GITHUB_EVENT_NAME": "workflow_run",
                "GITHUB_REF": "refs/heads/main",
                "GITHUB_REF_PROTECTED": "true",
                "GITHUB_EVENT_PATH": str(event_path),
                "GITHUB_REPOSITORY": REPO,
                "GITHUB_SHA": SHA,
            }
            with (
                patch.dict(os.environ, env),
                patch.object(
                    release_gate.subprocess,
                    "check_output",
                    side_effect=[
                        json.dumps(run),
                        json.dumps({"name": "other job"}) + "\n" + json.dumps(jobs[0]),
                        json.dumps(branch),
                    ],
                ) as api,
            ):
                release_gate.main()
                self.assertEqual(
                    api.call_args_list[0].args[0],
                    ["gh", "api", f"repos/{REPO}/actions/runs/42/attempts/2"],
                )
                self.assertEqual(
                    api.call_args_list[1].args[0],
                    [
                        "gh",
                        "api",
                        f"repos/{REPO}/actions/runs/42/attempts/2/jobs?per_page=100",
                        "--paginate",
                        "--jq",
                        ".jobs[] | @json",
                    ],
                )
            for key, value in [
                ("GITHUB_EVENT_NAME", "push"),
                ("GITHUB_REF", "refs/heads/feature"),
                ("GITHUB_REF_PROTECTED", "false"),
            ]:
                with patch.dict(os.environ, {**env, key: value}), self.assertRaises(ValueError):
                    release_gate.main()

    def test_workflow_release_is_downstream_of_proof(self):
        workflow = yaml.load(Path(".github/workflows/docs.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(
            workflow["on"]["workflow_run"],
            {"workflows": ["Verify"], "types": ["completed"], "branches": ["main"]},
        )
        self.assertNotIn("push", workflow["on"])
        self.assertNotIn("workflow_dispatch", workflow["on"])
        jobs = workflow["jobs"]
        guard = jobs["release-ready"]
        self.assertEqual(guard["needs"], "build")
        self.assertEqual(guard["permissions"], {"contents": "read", "actions": "read"})
        self.assertEqual(guard["steps"][-1]["run"], "python3 tools/docs/release_gate.py")
        self.assertEqual(guard["steps"][0]["with"]["ref"], "${{ github.sha }}")
        self.assertIn("needs.release-ready.result == 'success'", jobs["release"]["if"])
        self.assertIn("head_sha == github.sha", jobs["build"]["if"])
        self.assertIn("head_repository.full_name == github.repository", jobs["build"]["if"])
        self.assertEqual(
            jobs["production"]["steps"][1]["with"]["ref"], "${{ needs.release.outputs.commit }}"
        )
