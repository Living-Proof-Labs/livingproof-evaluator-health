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
from unittest.mock import patch

import yaml
from legacy_health_history import PREFIX, RUN, SOURCE
from smoke import check

SHA = "a" * 40


class PublicationTest(unittest.TestCase):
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
                check=False,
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
                    check=False,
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

            class ManualHandler(SimpleHTTPRequestHandler):
                def do_GET(self):
                    if (
                        self.path == "/manual/reports/publication.json"
                        and (root / "redirect").is_file()
                    ):
                        self.send_response(302)
                        self.send_header("Location", "/manual/build.json")
                        self.end_headers()
                    else:
                        super().do_GET()

            handler = functools.partial(ManualHandler, directory=directory)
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
                pass_id = "01a2c3be-68b1-7d96-98d0-163c231bff16"
                fail_id = "01a2c2e9-366c-7664-83bc-333c379b46a3"

                valid_webm = b"\x1a\x45\xdf\xa3" + b"\x00" * 16
                webm_sha = hashlib.sha256(valid_webm).hexdigest()

                def write_run(
                    run_id,
                    verdict,
                    evaluators=None,
                    video_bytes=valid_webm,
                    video_sha=webm_sha,
                    video_name="video/trial.webm",
                    image_version="17.9.38",
                ):
                    health = root / f"reports/runs/{run_id}/evaluators/livingproof-health"
                    health.mkdir(parents=True, exist_ok=True)
                    (health / "result.json").write_text("{}")
                    integrity = root / f"reports/runs/{run_id}/evaluators/livingproof-run-integrity"
                    integrity.mkdir(parents=True, exist_ok=True)
                    (integrity / "result.json").write_text(
                        json.dumps(
                            {
                                "evaluator": {
                                    "id": "livingproof-run-integrity",
                                    "version": "3.2.7",
                                }
                            }
                        )
                    )
                    if all(ch not in video_name for ch in "?#%\\") and ".." not in video_name:
                        video = root / f"reports/runs/{run_id}/{video_name}"
                        video.parent.mkdir(parents=True, exist_ok=True)
                        video.write_bytes(video_bytes)
                    if evaluators is None:
                        evaluators = [
                            {
                                "id": "livingproof-health",
                                "version": "2.3.23",
                                "verdict": verdict,
                            },
                            {
                                "id": "livingproof-run-integrity",
                                "version": "3.2.7",
                                "verdict": "PASS",
                            },
                        ]
                    artifact = {"path": video_name, "role": "video"}
                    if video_sha is not None:
                        artifact["sha256"] = video_sha
                    (root / f"reports/runs/{run_id}/run.json").write_text(
                        json.dumps(
                            {
                                "id": run_id,
                                "provenance": {"image": {"version": image_version}},
                                "evaluators": evaluators,
                                "artifacts": [artifact],
                            }
                        )
                    )

                write_run(pass_id, "PASS")
                write_run(fail_id, "FAIL")
                detail = root / f"reports/runs/{fail_id}/evaluators/livingproof-health/result.json"
                (root / "reports/index.html").write_text(
                    '<link rel="stylesheet"><link rel="stylesheet" href="style.css">'
                    '<script src="app.js"></script>'
                )
                (root / "reports/style.css").write_text("body {}")
                (root / "reports/app.js").write_text("// app")
                publication = root / "reports/publication.json"
                valid_publication = {
                    "release_commit": SHA,
                    "release_tag": "v1.2.3",
                    "runtime_image": "ghcr.io/living-proof-labs/livingproof:17.9.38",
                    "health_version": "2.3.23",
                    "runs": [
                        {
                            "id": pass_id,
                            "health_verdict": "PASS",
                            "detail": f"index.html#run={pass_id}&evaluator=livingproof-health",
                        },
                        {
                            "id": fail_id,
                            "health_verdict": "FAIL",
                            "detail": f"index.html#run={fail_id}&evaluator=livingproof-health",
                        },
                    ],
                }
                publication.write_text(json.dumps(valid_publication))
                check(url, SHA, "1.2.3", reports=True)
                for bad_field, bad_val in (
                    ("runtime_image", None),
                    ("runtime_image", "   "),
                    ("runtime_image", 123),
                    ("health_version", "   "),
                ):
                    publication.write_text(json.dumps({**valid_publication, bad_field: bad_val}))
                    with self.assertRaisesRegex(ValueError, "health_version or runtime_image"):
                        check(url, SHA, "1.2.3", reports=True)
                publication.write_text(json.dumps({**valid_publication, "runs": [{"id": 123}]}))
                with self.assertRaisesRegex(ValueError, "Unsafe report run id"):
                    check(url, SHA, "1.2.3", reports=True)
                publication.write_text(
                    json.dumps(
                        {
                            **valid_publication,
                            "runs": [
                                valid_publication["runs"][0],
                                valid_publication["runs"][0],
                            ],
                        }
                    )
                )
                with self.assertRaisesRegex(ValueError, "Duplicate report run id"):
                    check(url, SHA, "1.2.3", reports=True)
                bad_detail = json.loads(json.dumps(valid_publication))
                bad_detail["runs"][0]["detail"] = "runs/other/index.html"
                publication.write_text(json.dumps(bad_detail))
                with self.assertRaisesRegex(ValueError, "detail link"):
                    check(url, SHA, "1.2.3", reports=True)
                publication.write_text(json.dumps(valid_publication))
                write_run(pass_id, "PASS", image_version="17.9.27")
                with self.assertRaisesRegex(ValueError, "recorded image version"):
                    check(url, SHA, "1.2.3", reports=True)
                write_run(pass_id, "PASS", evaluators=["not-a-dict"])
                with self.assertRaisesRegex(ValueError, "malformed evaluators"):
                    check(url, SHA, "1.2.3", reports=True)
                write_run(
                    pass_id,
                    "PASS",
                    evaluators=[
                        {"id": "livingproof-health", "version": "2.3.23", "verdict": "PASS"},
                        {"id": "livingproof-run-integrity", "version": "3.2.7", "verdict": "PASS"},
                        {"id": "ai-agent", "version": "1.0.0", "verdict": "PASS"},
                    ],
                )
                with self.assertRaisesRegex(ValueError, "disallowed evaluators"):
                    check(url, SHA, "1.2.3", reports=True)
                write_run(
                    pass_id,
                    "PASS",
                    evaluators=[
                        {"id": "livingproof-health", "version": "2.3.23", "verdict": "PASS"},
                    ],
                )
                with self.assertRaisesRegex(ValueError, "livingproof-run-integrity"):
                    check(url, SHA, "1.2.3", reports=True)
                write_run(pass_id, "PASS", video_bytes=b"bad")
                with self.assertRaisesRegex(ValueError, "invalid header"):
                    check(url, SHA, "1.2.3", reports=True)
                write_run(pass_id, "PASS", video_sha="0" * 64)
                with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                    check(url, SHA, "1.2.3", reports=True)
                write_run(pass_id, "PASS", video_sha=None)
                with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                    check(url, SHA, "1.2.3", reports=True)
                for bad_video in ("video/a#b.webm", "video/a?x=.webm", "video/%2e.webm"):
                    write_run(pass_id, "PASS", video_name=bad_video)
                    with self.assertRaisesRegex(ValueError, "unsafe video replay path"):
                        check(url, SHA, "1.2.3", reports=True)
                write_run(pass_id, "PASS")
                (root / "reports/index.html").write_text('<script src="app.js"></script>')
                with self.assertRaisesRegex(ValueError, "stylesheet"):
                    check(url, SHA, "1.2.3", reports=True)
                (root / "reports/index.html").write_text(
                    '<link rel="stylesheet" href="style.css"><script src="app.js"></script>'
                )
                (root / "reports/app.js").write_text("")
                with self.assertRaisesRegex(ValueError, "Empty reports asset"):
                    check(url, SHA, "1.2.3", reports=True)
                (root / "reports/app.js").write_text("// app")
                current_publication = publication.read_bytes()
                archived_publication = json.dumps(
                    {
                        "release_commit": SOURCE,
                        "release_tag": "v1.5.0",
                        "verify_run": RUN,
                        "verify_attempt": 1,
                        "detail": PREFIX + "index.html",
                    }
                ).encode()
                publication.write_bytes(archived_publication)
                with (
                    patch(
                        "archived_reports.expected",
                        return_value={
                            "publication.json": hashlib.sha256(archived_publication).hexdigest()
                        },
                    ),
                    patch("archived_reports.verify_tree_model"),
                ):
                    check(url, SHA, "1.2.3", retained_archive=True)
                    (root / "redirect").touch()
                    with self.assertRaisesRegex(ValueError, "redirect forbidden"):
                        check(url, SHA, "1.2.3", retained_archive=True)
                    (root / "redirect").unlink()
                    with self.assertRaisesRegex(ValueError, "not both"):
                        check(url, SHA, "1.2.3", reports=True, retained_archive=True)
                    with self.assertRaisesRegex(ValueError, "Wrong reports release provenance"):
                        check(url, SHA, "1.2.3", reports=True)
                    publication.write_bytes(archived_publication + b" ")
                    with self.assertRaisesRegex(ValueError, "Archived report checksum mismatch"):
                        check(url, SHA, "1.2.3", retained_archive=True)
                publication.write_bytes(current_publication)
                write_run(fail_id, "PASS")
                with self.assertRaisesRegex(ValueError, "Health verdict differs"):
                    check(url, SHA, "1.2.3", reports=True)
                write_run(fail_id, "FAIL")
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
