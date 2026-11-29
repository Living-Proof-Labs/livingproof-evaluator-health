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
        self.assertTrue(jobs["release"]["uses"].endswith("semantic-release.yml@v9.9.12"))
        self.assertNotIn("with", jobs["release"])
        self.assertNotIn("SETUPTOOLS_SCM_PRETEND_VERSION", str(jobs["production"]))
        self.assertEqual(jobs["production"]["needs"], "release")
        self.assertEqual(jobs["deploy"]["needs"], ["release", "production"])
        for job in ("production", "deploy"):
            self.assertIn("needs.release.outputs.published == 'true'", jobs[job]["if"])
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
                # Opt-in applies only to publication.json's exact current detail.
                history = root / "reports/g1/hallway/runs/11/index.html"
                history.parent.mkdir(parents=True)
                historical_bytes = (
                    b'<div class="eval-tabpanel" role="tabpanel"><h4>Scenario</h4></div>'
                )
                history.write_bytes(historical_bytes)
                detail.write_text(
                    '<div class="eval-tabpanel" role="tabpanel"><h4>Health</h4><a href="health.json">Recorded data</a></div>'
                )
                (detail.parent / "health.json").write_text("{}")
                (detail.parent / "report.json").write_text(
                    json.dumps(
                        {
                            "source_bundle": {
                                "assessment": {
                                    "advisory_provenance": {"livingproof-health": {"commit": SHA}},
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
                check(url, SHA, "1.2.3", reports=True, health_only=True)
                self.assertEqual(history.read_bytes(), historical_bytes)
                (detail.parent / "health.json").write_text("tampered")
                with self.assertRaisesRegex(ValueError, "Recorded data digest"):
                    check(url, SHA, "1.2.3", reports=True, health_only=True)
                (detail.parent / "health.json").unlink()
                with self.assertRaises(OSError):
                    check(url, SHA, "1.2.3", reports=True, health_only=True)
                (detail.parent / "health.json").write_text("{}")
                detail.write_bytes(detail.read_bytes() + historical_bytes)
                with self.assertRaisesRegex(ValueError, "exactly one evaluator"):
                    check(url, SHA, "1.2.3", reports=True, health_only=True)
                # Existing released behavior remains accepted without the opt-in.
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
