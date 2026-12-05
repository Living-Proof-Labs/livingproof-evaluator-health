# SPDX-License-Identifier: Apache-2.0
"""Exercise the workflow's actual guard and served-manual verification failures."""

import functools
import hashlib
import json
import os
import subprocess
import tempfile
import threading
import unittest
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

from smoke import check

SHA = "a" * 40


class PublicationTest(unittest.TestCase):
    def test_release_workflow_boundaries(self):
        workflow = yaml.load(Path(".github/workflows/docs.yml").read_text(), Loader=yaml.BaseLoader)
        jobs = workflow["jobs"]
        self.assertEqual(set(workflow["on"]), {"pull_request", "merge_group", "workflow_run"})
        self.assertEqual(jobs["build"]["name"], "Documentation verification")
        self.assertEqual(jobs["release-ready"]["needs"], "build")
        self.assertEqual(jobs["release"]["needs"], "release-ready")
        self.assertEqual(
            jobs["release"]["uses"],
            "Living-Proof-Labs/collaboration-guidelines/.github/workflows/semantic-release.yml@v9.21.1",
        )
        self.assertEqual(jobs["release"]["with"], {"draft-release": "true"})
        self.assertEqual(jobs["package"]["needs"], "release")
        self.assertEqual(jobs["package"]["permissions"], {"contents": "read"})
        self.assertIn("needs.release.outputs.draft-created == 'true'", jobs["package"]["if"])
        self.assertEqual(jobs["assemble"]["needs"], ["release", "package"])
        self.assertEqual(jobs["assemble"]["permissions"], {"contents": "write"})
        self.assertEqual(jobs["assemble"]["steps"][-1]["with"]["asset-policy"], "strict")
        queue = jobs["queue-pypi"]
        self.assertEqual(queue["needs"], ["release", "assemble"])
        self.assertIn("needs.assemble.result == 'success'", queue["if"])
        self.assertEqual(queue["continue-on-error"], "true")
        self.assertEqual(queue["permissions"], {"actions": "write", "contents": "read"})
        self.assertEqual(len(queue["steps"]), 1)
        self.assertIn("/dispatch-pypi@", queue["steps"][0]["uses"])
        self.assertEqual(queue["steps"][0]["with"]["source-event"], "verify-attempt")
        self.assertNotIn("queue-pypi", jobs["production"]["needs"])
        self.assertNotIn("queue-pypi", jobs["deploy"]["needs"])
        self.assertNotIn("SETUPTOOLS_SCM_PRETEND_VERSION", str(jobs["production"]))
        self.assertEqual(jobs["production"]["needs"], ["release", "assemble"])
        self.assertIn("needs.assemble.result == 'success'", jobs["production"]["if"])
        self.assertEqual(jobs["deploy"]["needs"], ["release", "production"])
        for job in ("production", "deploy"):
            self.assertIn("github.event_name == 'workflow_run'", jobs[job]["if"])
            self.assertIn("github.ref == 'refs/heads/main'", jobs[job]["if"])
        self.assertIn("needs.production.result == 'success'", jobs["deploy"]["if"])
        self.assertEqual(len(jobs["deploy"]["steps"]), 2)
        self.assertEqual(jobs["deploy"]["steps"][0]["run"], jobs["production"]["steps"][0]["run"])
        self.assertTrue(jobs["deploy"]["steps"][1]["uses"].startswith("actions/deploy-pages@"))
        self.assertEqual(jobs["smoke"]["permissions"], {"contents": "read"})
        self.assertEqual(
            jobs["smoke"]["steps"][0]["with"]["ref"], "${{ needs.release.outputs.commit }}"
        )
        for job in ("build", "smoke"):
            self.assertEqual(
                jobs[job].get("permissions", workflow["permissions"]), {"contents": "read"}
            )
        self.assertFalse(
            any("upload-pages-artifact" in s.get("uses", "") for s in jobs["build"]["steps"])
        )
        self.assertIn("--version", jobs["smoke"]["steps"][-1]["run"])
        for file, job, name in (
            ("verify.yml", "verify", "CLI verification"),
            ("docs.yml", "build", "Documentation verification"),
        ):
            w = yaml.load((Path(".github/workflows") / file).read_text(), Loader=yaml.BaseLoader)
            self.assertEqual(w["on"]["merge_group"]["types"], ["checks_requested"])
            self.assertEqual(w["jobs"][job]["name"], name)

    def test_main_assembly_and_dispatch_do_not_inherit_skipped_pr_candidate(self):
        workflow = yaml.load(Path(".github/workflows/docs.yml").read_text(), Loader=yaml.BaseLoader)
        jobs = workflow["jobs"]
        self.assertIn("github.event_name == 'pull_request'", jobs["candidate"]["if"])
        self.assertNotIn("workflow_dispatch", workflow["on"])
        for job, required in {
            "assemble": {
                "needs.release.result == 'success'",
                "needs.package.result == 'success'",
                "needs.release.outputs.draft-created == 'true'",
                "needs.release.outputs.version != ''",
                "needs.release.outputs.git-tag == format('v{0}', needs.release.outputs.version)",
                "needs.package.outputs.artifact-id != ''",
            },
            "queue-pypi": {
                "needs.release.result == 'success'",
                "needs.assemble.result == 'success'",
            },
        }.items():
            with self.subTest(job=job):
                condition = jobs[job]["if"]
                self.assertNotIn("||", condition)
                self.assertNotIn("success()", condition)
                # !cancelled() suppresses the implicit success() check over skipped ancestors.
                # Every event/identity/prerequisite gate must remain a required conjunct.
                self.assertLessEqual(
                    required
                    | {
                        "!cancelled()",
                        "github.repository == 'Living-Proof-Labs/livingproof-evaluator-health'",
                        "github.ref == 'refs/heads/main'",
                        "github.ref_protected",
                        "github.event_name == 'workflow_run'",
                        "github.event.action == 'completed'",
                        "github.event.workflow_run.path == '.github/workflows/verify.yml'",
                        "github.event.workflow_run.event == 'push'",
                        "github.event.workflow_run.conclusion == 'success'",
                        "github.event.workflow_run.head_branch == 'main'",
                        "github.event.workflow_run.head_repository.full_name == github.repository",
                        "github.event.workflow_run.head_repository.id == github.event.repository.id",
                        "github.event.workflow_run.head_sha == github.sha",
                        "needs.release.outputs.commit == github.sha",
                    },
                    set(condition.split(" && ")),
                )

    def test_candidate_failure_is_not_a_skipped_required_check(self):
        workflow = yaml.load(Path(".github/workflows/docs.yml").read_text(), Loader=yaml.BaseLoader)
        build = workflow["jobs"]["build"]
        self.assertIn("!cancelled()", build["if"])
        self.assertIn("github.event_name != 'workflow_run'", build["if"])
        guard = build["steps"][0]
        self.assertEqual(guard["if"], "github.event_name == 'pull_request'")
        for outcome, version, expected in (
            ("success", "1.2.3-pr.5.1.1", True),
            ("failure", "", False),
            ("skipped", "", False),
            ("success", "", False),
        ):
            result = subprocess.run(
                ["bash", "-e", "-c", guard["run"]],
                env={
                    **os.environ,
                    "CANDIDATE_RESULT": outcome,
                    "MANUAL_VERSION": version,
                    "CANDIDATE_PACKAGE_VERSION": "1.2.3.dev1",
                    "CANDIDATE_COMMIT": SHA,
                },
            )
            self.assertEqual(result.returncode == 0, expected)

    def test_release_guard(self):
        workflow = yaml.load(Path(".github/workflows/docs.yml").read_text(), Loader=yaml.BaseLoader)
        guard = workflow["jobs"]["deploy"]["steps"][0]
        self.assertEqual(guard["env"]["GH_TOKEN"], "${{ github.token }}")
        release = {
            "tag_name": "v1.2.3",
            "draft": False,
            "prerelease": False,
            "published_at": "2026-11-25",
        }
        base = {
            "branches/main": {"protected": True, "commit": {"sha": SHA}},
            "git/ref/tags/v1.2.3": {
                "ref": "refs/tags/v1.2.3",
                "object": {"type": "commit", "sha": SHA},
            },
            "releases/tags/v1.2.3": release,
        }
        import copy

        cases = [("valid", {}, {}, True)]
        for label, env in (
            ("PR", {"GITHUB_EVENT_NAME": "pull_request"}),
            ("queue", {"GITHUB_EVENT_NAME": "merge_group"}),
            ("branch", {"GITHUB_REF": "refs/heads/feature"}),
            ("unprotected context", {"GITHUB_REF_PROTECTED": "false"}),
            ("missing version", {"RELEASE_VERSION": ""}),
            ("wrong tag", {"RELEASE_TAG": "v2.0.0"}),
            ("wrong commit", {"RELEASE_COMMIT": "b" * 40}),
        ):
            cases.append((label, env, {}, False))
        for label, path, value in (
            ("superseded", "branches/main", {"protected": True, "commit": {"sha": "b" * 40}}),
            ("unprotected", "branches/main", {"protected": False, "commit": {"sha": SHA}}),
            (
                "wrong tag target",
                "git/ref/tags/v1.2.3",
                {"ref": "refs/tags/v1.2.3", "object": {"type": "commit", "sha": "b" * 40}},
            ),
            ("missing release", "releases/tags/v1.2.3", None),
            ("draft", "releases/tags/v1.2.3", {**release, "draft": True}),
            ("prerelease", "releases/tags/v1.2.3", {**release, "prerelease": True}),
            ("unpublished", "releases/tags/v1.2.3", {**release, "published_at": None}),
        ):
            cases.append((label, {}, {path: value}, False))
        for label, overrides, changes, succeeds in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as directory:
                responses = copy.deepcopy(base)
                responses.update(changes)
                data = Path(directory) / "responses.json"
                data.write_text(json.dumps(responses))
                gh = Path(directory) / "gh"
                gh.write_text(
                    '#!/usr/bin/env python3\nimport json, os, sys\nx=json.load(open(os.environ["RESPONSES"])).get(sys.argv[2].removeprefix("repos/example/repo/"))\nif x is None: sys.exit(1)\nprint(json.dumps(x))\n'
                )
                gh.chmod(0o755)
                result = subprocess.run(
                    ["bash", "-c", guard["run"]],
                    capture_output=True,
                    env={
                        **os.environ,
                        "PATH": directory + ":" + os.environ["PATH"],
                        "RESPONSES": str(data),
                        "GITHUB_REF": "refs/heads/main",
                        "GITHUB_EVENT_NAME": "workflow_run",
                        "GITHUB_REF_PROTECTED": "true",
                        "GITHUB_SHA": SHA,
                        "GITHUB_REPOSITORY": "example/repo",
                        "RELEASE_VERSION": "1.2.3",
                        "RELEASE_TAG": "v1.2.3",
                        "RELEASE_COMMIT": SHA,
                        **overrides,
                    },
                )
                self.assertEqual(result.returncode == 0, succeeds, result.stderr)

    def test_served_manual(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "manual"
            (root / "assets").mkdir(parents=True)
            brand = b"/* test brand */"
            (root / "assets/brand.css").write_bytes(brand)
            identity = {
                "source_commit": SHA,
                "source_dirty": False,
                "kind": "release",
                "version": "1.2.3",
                "package_version": "1.2.3",
                "release_tag": "v1.2.3",
                "brand": {"sha256": hashlib.sha256(brand).hexdigest()},
            }
            (root / "build.json").write_text(json.dumps(identity))
            for page, text in [
                ("index", "Health evaluator"),
                ("reference", "--version"),
                ("version", SHA),
            ]:
                (root / f"{page}.html").write_text(
                    '<link rel="stylesheet" href="assets/brand.css">' + text
                )
            handler = functools.partial(SimpleHTTPRequestHandler, directory=directory)
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/manual/"
                check(url, SHA, "1.2.3")
                with self.assertRaisesRegex(ValueError, "reports link"):
                    check(url, SHA, "1.2.3", reports=True)
                landing = root / "index.html"
                landing.write_text(
                    landing.read_text()
                    + '<a href="https://docs.livingprooflabs.com/livingproof-evaluator-health/reports/">Reports</a>'
                )
                detail = root / "reports/g1/hallway/runs/12/index.html"
                detail.parent.mkdir(parents=True)
                detail.write_text("Health Recorded data")
                (root / "reports/index.html").write_text("Reports")
                publication = root / "reports/publication.json"
                publication.write_text(
                    json.dumps(
                        dict(
                            release_commit=SHA,
                            release_tag="v1.2.3",
                            verify_run=12,
                            detail="g1/hallway/runs/12/index.html",
                        )
                    )
                )
                check(url, SHA, "1.2.3", reports=True)
                detail.write_text("Scenario only")
                with self.assertRaisesRegex(ValueError, "report content"):
                    check(url, SHA, "1.2.3", reports=True)
                detail.unlink()
                with self.assertRaises(OSError):
                    check(url, SHA, "1.2.3", reports=True)
                with self.assertRaisesRegex(ValueError, "version identity"):
                    check(url, SHA, "2.0.0")
                with self.assertRaisesRegex(ValueError, "stale or dirty"):
                    check(url, "b" * 40)
                identity["source_dirty"] = True
                (root / "build.json").write_text(json.dumps(identity))
                with self.assertRaisesRegex(ValueError, "stale or dirty"):
                    check(url, SHA)
                identity["source_dirty"] = False
                (root / "build.json").write_text(json.dumps(identity))
                (root / "assets/brand.css").write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                    check(url, SHA)
                (root / "assets/brand.css").unlink()
                with self.assertRaises(OSError):
                    check(url, SHA)
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
