# SPDX-License-Identifier: Apache-2.0
import hashlib
import importlib.util
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("pypi_release", ROOT / "tools/release/pypi.py")
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)
TAG = "v1.6.0"
SHA = "a" * 40
REPO = {"id": 14, "full_name": release.REPO}


@pytest.fixture
def github(monkeypatch):
    run = {"head_branch": "main", "head_sha": SHA, "head_repository": REPO}
    data = {
        "": {
            **REPO,
            "private": False,
            "visibility": "public",
            "fork": False,
            "default_branch": "main",
        },
        "branches/main": {"protected": True},
        "actions/runs/20/attempts/1": {
            **run,
            "id": 20,
            "run_attempt": 1,
            "event": "workflow_run",
            "path": ".github/workflows/docs.yml",
            "display_title": f"Release {SHA} from Verify 19 attempt 2",
        },
        "actions/runs/19/attempts/2": {
            **run,
            "id": 19,
            "run_attempt": 2,
            "event": "push",
            "status": "completed",
            "path": ".github/workflows/verify.yml",
            "conclusion": "success",
        },
        f"releases/tags/{TAG}": {
            "tag_name": TAG,
            "draft": False,
            "prerelease": False,
            "immutable": True,
            "published_at": "2026-12-04T10:00:10Z",
            "assets": [],
        },
        "actions/runs/20/attempts/1/jobs?per_page=100": {
            "total_count": 1,
            "jobs": [
                {
                    "name": "Assemble and publish Health release",
                    "run_id": 20,
                    "run_attempt": 1,
                    "head_sha": SHA,
                    "status": "completed",
                    "conclusion": "success",
                    "started_at": "2026-12-04T10:00:00Z",
                    "completed_at": "2026-12-04T10:00:20Z",
                }
            ],
        },
    }
    monkeypatch.setattr(release, "api", data.__getitem__)
    return data


def test_authenticates_the_exact_verify_attempt_and_release_assembly(github):
    assert release.authenticate(TAG, SHA, "20", "1", "14") == []


@pytest.mark.parametrize(
    ("path", "key", "value"),
    [
        ("", "visibility", "private"),
        ("branches/main", "protected", False),
        ("actions/runs/20/attempts/1", "path", ".github/workflows/unrelated.yml"),
        ("actions/runs/20/attempts/1", "head_sha", "b" * 40),
        ("actions/runs/20/attempts/1", "display_title", "Documentation"),
        ("actions/runs/19/attempts/2", "run_attempt", 3),
        ("actions/runs/19/attempts/2", "conclusion", "failure"),
        (f"releases/tags/{TAG}", "immutable", False),
        (f"releases/tags/{TAG}", "published_at", "2026-12-04T09:59:59Z"),
        ("actions/runs/20/attempts/1/jobs?per_page=100", "total_count", 2),
    ],
)
def test_refuses_foreign_incomplete_and_historical_releases(github, path, key, value):
    github[path][key] = value
    with pytest.raises(ValueError):
        release.authenticate(TAG, SHA, "20", "1", "14")


def test_release_asset_checksums_require_the_original_pair_and_manifest(tmp_path):
    names = release.names(TAG)
    for name in names:
        (tmp_path / name).write_text(name)
    manifest = release.checksums(tmp_path, names)
    (tmp_path / "SHA256SUMS").write_text(manifest)
    assets = [
        {
            "name": path.name,
            "state": "uploaded",
            "digest": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        for path in tmp_path.iterdir()
    ]
    assert release.verify_assets(tmp_path, TAG, assets) == manifest
    with pytest.raises(ValueError, match="wrong GitHub assets"):
        release.verify_assets(tmp_path, TAG, assets[:-1])
    (tmp_path / names[0]).write_text("different bytes")
    with pytest.raises(ValueError, match="differs from immutable"):
        release.verify_assets(tmp_path, TAG, assets)


def test_rejects_a_successful_assembly_from_a_different_attempt(github):
    github["actions/runs/20/attempts/2"] = {
        **github["actions/runs/20/attempts/1"],
        "run_attempt": 2,
    }
    # Even if the exact endpoint returned the old successful job, do not select it.
    github["actions/runs/20/attempts/2/jobs?per_page=100"] = github[
        "actions/runs/20/attempts/1/jobs?per_page=100"
    ]
    with pytest.raises(ValueError, match="exact successful assembly attempt"):
        release.authenticate(TAG, SHA, "20", "2", "14")


@pytest.mark.parametrize("mutation", ["none", "before", "during"])
def test_verify_staged_keeps_the_stage_checksums(tmp_path, monkeypatch, mutation):
    files = [tmp_path / name for name in release.names(TAG)]
    for path in files:
        path.write_bytes(b"original")
    manifest = release.checksums(tmp_path, release.names(TAG))
    monkeypatch.setattr(release, "verify_metadata", lambda *_: None)
    calls = []

    def smoke(directory, tag):
        calls.append((directory, tag))
        if mutation == "during":
            files[0].write_bytes(b"modified")

    monkeypatch.setattr(release, "smoke", smoke)
    if mutation == "before":
        files[0].write_bytes(b"modified")
        with pytest.raises(ValueError, match="staged bytes differ"):
            release.verify_staged(TAG, tmp_path, manifest)
        assert calls == []
    elif mutation == "during":
        with pytest.raises(ValueError, match="asset bytes changed during preparation"):
            release.verify_staged(TAG, tmp_path, manifest)
        assert calls == [(tmp_path, TAG)]
    else:
        release.verify_staged(TAG, tmp_path, manifest.removesuffix("\n"))
        assert calls == [(tmp_path, TAG)]


@pytest.mark.parametrize(
    ("oidc_name", "oidc_value"),
    [
        (None, ""),
        ("ACTIONS_ID_TOKEN_REQUEST_TOKEN", ""),
        ("ACTIONS_ID_TOKEN_REQUEST_URL", ""),
        ("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "fixture"),
        ("ACTIONS_ID_TOKEN_REQUEST_URL", "fixture"),
    ],
)
def test_metadata_checker_uses_the_image_and_refuses_oidc(tmp_path, oidc_name, oidc_value):
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "tooling").write_text('printf "%s\\n" "$@"\n')
    env = {
        key: value for key, value in os.environ.items() if not key.startswith("ACTIONS_ID_TOKEN_")
    }
    if oidc_name:
        env[oidc_name] = oidc_value
    result = subprocess.run(
        ["bash", str(ROOT / "tools/release/check-pypi-metadata.sh")],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if oidc_name:
        assert result.returncode != 0
        assert not result.stdout
        assert "not in a job with OIDC credentials" in result.stderr
    else:
        assert result.returncode == 0
        assert result.stdout.splitlines() == [
            "env",
            "GITHUB_WORKSPACE=/workspace",
            "METADATA_PACKAGES_DIR=pypi-dist",
            "node",
            ".release-checker/.github/actions/check-pypi-metadata/check.mjs",
        ]


@pytest.mark.parametrize("mutation", ["wrong SHA", "dirty tree", "release tag", None])
def test_build_candidate_requires_a_clean_exact_checkout(tmp_path, monkeypatch, mutation):
    checks = {
        ("git", "rev-parse", "HEAD"): ("b" * 40 if mutation == "wrong SHA" else SHA),
        ("git", "status", "--porcelain"): (" M pyproject.toml" if mutation == "dirty tree" else ""),
    }
    monkeypatch.setattr(release, "run", lambda *args: checks[args])
    calls = []

    def build(directory, tag, *, candidate):
        calls.append((directory, tag, candidate))

    monkeypatch.setattr(release, "build_and_smoke", build)
    if mutation:
        with pytest.raises(ValueError):
            release.candidate(
                TAG if mutation == "release tag" else release.CANDIDATE_TAG, SHA, tmp_path
            )
        assert calls == []
    else:
        release.candidate(release.CANDIDATE_TAG, SHA, tmp_path)
        assert calls == [(tmp_path, release.CANDIDATE_TAG, True)]
        assert not (tmp_path / "SHA256SUMS").exists()


@pytest.mark.parametrize("operation", ["package", "stage", "verify-staged"])
def test_candidate_version_is_not_eligible_for_release(tmp_path, monkeypatch, operation):
    def forbidden(*_args):
        pytest.fail("release operation proceeded past sentinel rejection")

    monkeypatch.setattr(release, "run", forbidden)
    monkeypatch.setattr(release, "api", forbidden)
    monkeypatch.setenv("GITHUB_REPOSITORY_ID", "14")
    with pytest.raises(ValueError, match="expected a stable release tag"):
        if operation == "package":
            release.package(release.CANDIDATE_TAG, tmp_path)
        elif operation == "stage":
            release.stage(release.CANDIDATE_TAG, SHA, "20", "1", tmp_path)
        else:
            release.verify_staged(release.CANDIDATE_TAG, tmp_path, "")
