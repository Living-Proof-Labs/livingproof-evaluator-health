# SPDX-License-Identifier: Apache-2.0
"""The release checkout and executing workflow may legitimately differ."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from reports_pin import PROTECTED_WORKFLOW, SITE, WORKFLOW, executing_site_sha, production_site_sha

SHA_OLD = "a" * 40
SHA_NEW = "b" * 40


def workflow(*uses):
    return "jobs:\n  production:\n    steps:\n" + "".join(f"      - uses: {pin}\n" for pin in uses)


class ReportsPinTest(unittest.TestCase):
    def test_requires_one_exact_trusted_site_pin(self):
        good = f"{SITE}@{SHA_NEW}"
        self.assertEqual(production_site_sha(workflow(good)), SHA_NEW)
        for pins in [
            ("actions/checkout@v4",),
            (good, good),
            (good, f'"{SITE}@{SHA_OLD}"'),
            (good, f"Other/project/site@{SHA_OLD}"),
            (f"{SITE}@main",),
            (f"{SITE}@v6.2.9",),
            (f"Other/project/site@{SHA_NEW}",),
        ]:
            with self.subTest(pins=pins), self.assertRaises(ValueError):
                production_site_sha(workflow(*pins))

    def test_verifies_release_checkout_but_reads_the_immutable_workflow_object(self):
        with TemporaryDirectory() as work:
            root = Path(work)

            def git(*args):
                return subprocess.check_output(
                    [
                        "git",
                        "-c",
                        "user.name=Fixture",
                        "-c",
                        "user.email=fixture@example.invalid",
                        *args,
                    ],
                    cwd=root,
                    text=True,
                    stderr=subprocess.PIPE,
                ).strip()

            git("init", "--initial-branch=main")
            doc = root / WORKFLOW
            doc.parent.mkdir(parents=True)
            doc.write_text(workflow(f"{SITE}@{SHA_OLD}"))
            git("add", WORKFLOW)
            git("commit", "-m", "release")
            release = git("rev-parse", "HEAD")
            doc.write_text(workflow(f"{SITE}@{SHA_NEW}"))
            git("add", WORKFLOW)
            git("commit", "-m", "executing workflow")
            executing = git("rev-parse", "HEAD")
            git("checkout", "--detach", release)
            env = {
                "GITHUB_WORKFLOW_REF": PROTECTED_WORKFLOW,
                "GITHUB_WORKFLOW_SHA": executing,
                "RELEASE_COMMIT": release,
            }
            self.assertEqual(executing_site_sha(env, root), SHA_NEW)
            for change in [
                {"GITHUB_WORKFLOW_REF": PROTECTED_WORKFLOW.replace("heads/main", "pull/1/merge")},
                {"GITHUB_WORKFLOW_SHA": "main"},
                {"GITHUB_WORKFLOW_SHA": ""},
                {"RELEASE_COMMIT": executing},
            ]:
                with self.subTest(change=change), self.assertRaises(ValueError):
                    executing_site_sha(env | change, root)
