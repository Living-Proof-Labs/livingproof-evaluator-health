# SPDX-License-Identifier: Apache-2.0
"""Build/test the GitHub release pair, or authenticate and stage that same pair for PyPI."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from email.parser import BytesParser
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
REPO = "Living-Proof-Labs/livingproof-evaluator-health"
PROJECT = "livingproof-evaluator-health"
MODULE = "livingproof_evaluator_health"
CANDIDATE_TAG = "v0.0.0"
TAG_RE = r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
SHA_RE = r"[0-9a-f]{40}"
ID_RE = r"[1-9][0-9]*"
TIME_RE = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def run(*args, cwd=ROOT):
    return subprocess.check_output(args, cwd=cwd, text=True).strip()


def names(tag, *, candidate=False):
    if candidate:
        require(tag == CANDIDATE_TAG, "expected the test-only candidate version")
    else:
        require(re.fullmatch(TAG_RE, tag) and tag != CANDIDATE_TAG, "expected a stable release tag")
    version = tag[1:]
    return (f"{MODULE}-{version}-py3-none-any.whl", f"{MODULE}-{version}.tar.gz")


def checksums(directory, filenames):
    return "".join(
        f"{hashlib.sha256((directory / name).read_bytes()).hexdigest()}  {name}\n"
        for name in filenames
    )


def verify_pair(directory, tag, manifest=False, *, candidate=False):
    filenames = names(tag, candidate=candidate)
    expected = set(filenames) | ({"SHA256SUMS"} if manifest else set())
    require({file.name for file in directory.iterdir()} == expected, "wrong release asset set")
    for path in directory.iterdir():
        require(path.is_file() and not path.is_symlink(), f"asset is not a regular file: {path}")
    return checksums(directory, filenames)


def verify_metadata(directory, tag, *, candidate=False):
    wheel, sdist = names(tag, candidate=candidate)
    version = tag[1:]
    root = f"{MODULE}-{version}"
    with ZipFile(directory / wheel) as archive:
        wheel_metadata = archive.read(f"{root}.dist-info/METADATA")
    with tarfile.open(directory / sdist, "r:gz") as archive:
        require(
            not any(name.endswith(".whl") for name in archive.getnames()),
            "source distribution must not contain vendored wheels",
        )
        member = archive.extractfile(f"{root}/PKG-INFO")
        require(member is not None, "source distribution is missing package metadata")
        with member:
            source_metadata = member.read()
    for raw in (wheel_metadata, source_metadata):
        metadata = BytesParser().parsebytes(raw)
        require(
            metadata["Name"] == PROJECT and metadata["Version"] == version,
            "package metadata does not match the release",
        )
        require(
            all(
                "@" not in requirement.partition(";")[0]
                for requirement in metadata.get_all("Requires-Dist", [])
            ),
            "release package declares a direct URL dependency; merge the registry baseline first",
        )


def smoke(directory, tag, *, candidate=False):
    for filename in names(tag, candidate=candidate):
        with tempfile.TemporaryDirectory(prefix="health-release-") as working:
            root = Path(working)
            run(
                "uv", "--no-config", "venv", "--python", sys.executable, str(root / "env"), cwd=root
            )
            python = str(root / "env/bin/python")
            run(
                "uv",
                "--no-config",
                "pip",
                "install",
                "--python",
                python,
                "--index-url",
                "https://pypi.org/simple",
                str(directory / filename),
                cwd=root,
            )
            run("uv", "--no-config", "pip", "check", "--python", python, cwd=root)
            cli = (python, "-I", "-m", MODULE)
            require(run(*cli, "--version", cwd=root) == f"{PROJECT} {tag[1:]}", "wrong CLI version")
            require("--evidence" in run(*cli, "--help", cwd=root), "missing per-trial CLI")
            fixture = ROOT / "tests/fixtures/original-recording"
            run(
                *cli,
                "--evidence",
                str(fixture / "evidence"),
                "--media",
                str(fixture / "media"),
                "--trial",
                "1",
                "--output",
                "health.json",
                cwd=root,
            )
            result = json.loads((root / "health.json").read_bytes())
            require(result["simulator"]["sample_count"] == 614, "wrong recording sample count")
            require(
                result["simulator"]["minimum_recorded_base_height_by_frame"]
                == {"world": {"height_m": 0.74637, "time_ns": "4440000000"}},
                "wrong recorded minimum base height",
            )
            require(
                result["robot"]["status"] == "robot stream not declared by this media version",
                "simulator-only recording gained a robot stream",
            )
            fixture = ROOT / "tests/fixtures/height-criterion"
            output = root / "advisory/result.json"
            command = (
                *cli,
                str(fixture / "manifest.json"),
                "--media",
                str(fixture / "mcap"),
                "--out",
            )
            run(*command, "default/result.json", cwd=root)
            default = json.loads((root / "default/result.json").read_bytes())
            if "advisory" not in default:
                scenario = default.get("scenario")
                require(
                    isinstance(scenario, dict)
                    and scenario.get("verdict") in {"PASS", "FAIL", "INCONCLUSIVE"},
                    "wrong graded Health result",
                )
                health = json.loads((root / "default/health.json").read_bytes())
                require(
                    health["trials"][0]["simulator"]["sample_count"] == 574,
                    "wrong graded recording",
                )
                run(*command, "advisory/result.json", "--advisory", cwd=root)
                advisory = json.loads(output.read_bytes())["advisory"]
            else:
                advisory = default["advisory"]
            require("574 matching samples" in advisory["details"], "wrong advisory recording")
            print(f"Verified clean {tag} install and both Health CLI paths: {filename}", flush=True)


def build_and_smoke(directory, tag, *, candidate=False):
    require(not directory.exists(), "archive output directory must not exist")
    # Scope the sentinel to the non-publishing candidate build. It cannot pass names()
    # on either release path.
    command = ("env", f"SETUPTOOLS_SCM_PRETEND_VERSION={tag[1:]}") if candidate else ()
    run(
        *command, "uv", "--no-config", "build", "--no-create-gitignore", "--out-dir", str(directory)
    )
    manifest = verify_pair(directory, tag, candidate=candidate)
    verify_metadata(directory, tag, candidate=candidate)
    smoke(directory, tag, candidate=candidate)
    require(
        verify_pair(directory, tag, candidate=candidate) == manifest,
        "asset bytes changed during verification",
    )
    return manifest


def package(tag, directory):
    names(tag)
    require(
        run("git", "rev-parse", "HEAD") == run("git", "rev-parse", f"refs/tags/{tag}^{{commit}}"),
        "package checkout must be the exact tagged release",
    )
    manifest = build_and_smoke(directory, tag)
    (directory / "SHA256SUMS").write_text(manifest, encoding="ascii")


def candidate(tag, source, directory):
    names(tag, candidate=True)
    require(
        re.fullmatch(SHA_RE, source) and run("git", "rev-parse", "HEAD") == source,
        "candidate checkout must be the exact requested commit",
    )
    require(not run("git", "status", "--porcelain"), "candidate checkout must be clean")
    print(f"Checking candidate archives built from {source}", flush=True)
    build_and_smoke(directory, tag, candidate=True)


def api(path):
    return json.loads(run("gh", "api", f"repos/{REPO}" + (f"/{path}" if path else "")))


def authenticate(tag, source, run_id, run_attempt, repo_id):
    names(tag)
    require(re.fullmatch(SHA_RE, source), "expected an exact release source commit")
    require(
        all(re.fullmatch(ID_RE, value) for value in (run_id, run_attempt, repo_id)),
        "invalid run, attempt or repository ID",
    )
    repository, branch = api(""), api("branches/main")
    require(
        repository.get("full_name") == REPO
        and str(repository.get("id")) == repo_id
        and repository.get("private") is False
        and repository.get("visibility") == "public"
        and repository.get("fork") is False
        and repository.get("default_branch") == "main",
        "not the same public source repository",
    )
    require(branch.get("protected") is True, "main is not protected")
    attempt_path = f"actions/runs/{run_id}/attempts/{run_attempt}"
    source_run = api(attempt_path)
    require(
        str(source_run.get("id")) == run_id
        and str(source_run.get("run_attempt")) == run_attempt
        and source_run.get("path") == ".github/workflows/docs.yml"
        and source_run.get("event") == "workflow_run"
        and source_run.get("head_branch") == "main"
        and source_run.get("head_sha") == source
        and str(source_run.get("head_repository", {}).get("id")) == repo_id
        and source_run.get("head_repository", {}).get("full_name") == REPO,
        "dispatch is not from the canonical release workflow",
    )
    match = re.fullmatch(
        rf"Release ({SHA_RE}) from Verify ({ID_RE}) attempt ({ID_RE})",
        source_run.get("display_title", ""),
    )
    require(
        match and match[1] == source, "release workflow did not record its exact Verify attempt"
    )
    verify_id, verify_attempt = match[2], match[3]
    verified = api(f"actions/runs/{verify_id}/attempts/{verify_attempt}")
    require(
        str(verified.get("id")) == verify_id
        and str(verified.get("run_attempt")) == verify_attempt
        and verified.get("path") == ".github/workflows/verify.yml"
        and verified.get("event") == "push"
        and verified.get("head_branch") == "main"
        and verified.get("head_sha") == source
        and str(verified.get("head_repository", {}).get("id")) == repo_id
        and verified.get("head_repository", {}).get("full_name") == REPO
        and verified.get("status") == "completed"
        and verified.get("conclusion") == "success",
        "exact source Verify attempt did not succeed",
    )
    release = api(f"releases/tags/{tag}")
    published = release.get("published_at", "")
    require(
        release.get("tag_name") == tag
        and release.get("immutable") is True
        and release.get("draft") is False
        and release.get("prerelease") is False
        and isinstance(published, str)
        and re.fullmatch(TIME_RE, published),
        "expected a public immutable GitHub release",
    )
    jobs = api(f"{attempt_path}/jobs?per_page=100")
    require(jobs["total_count"] == len(jobs["jobs"]), "incomplete release jobs list")
    assembly = [
        job
        for job in jobs["jobs"]
        if job.get("name") == "Assemble and publish Health release"
        and str(job.get("run_id")) == run_id
        and str(job.get("run_attempt")) == run_attempt
        and job.get("head_sha") == source
        and job.get("status") == "completed"
        and job.get("conclusion") == "success"
        and all(
            isinstance(job.get(key), str) and re.fullmatch(TIME_RE, job[key])
            for key in ("started_at", "completed_at")
        )
        and job["started_at"] <= published <= job["completed_at"]
    ]
    require(len(assembly) == 1, "release was not published by an exact successful assembly attempt")
    return release["assets"]


def verify_assets(directory, tag, assets):
    manifest = verify_pair(directory, tag, manifest=True)
    filenames = (*names(tag), "SHA256SUMS")
    require(sorted(asset["name"] for asset in assets) == sorted(filenames), "wrong GitHub assets")
    for asset in assets:
        local_digest = hashlib.sha256((directory / asset["name"]).read_bytes()).hexdigest()
        require(
            asset.get("state") == "uploaded" and asset.get("digest") == f"sha256:{local_digest}",
            f"asset differs from immutable GitHub release: {asset['name']}",
        )
    require(
        (directory / "SHA256SUMS").read_bytes() == manifest.encode("ascii"),
        "release checksum manifest does not match its distributions",
    )
    return manifest


def stage(tag, source, run_id, run_attempt, directory):
    assets = authenticate(tag, source, run_id, run_attempt, os.environ["GITHUB_REPOSITORY_ID"])
    require(
        run("git", "rev-parse", f"refs/tags/{tag}^{{commit}}") == source,
        "release tag does not match source",
    )
    run("git", "merge-base", "--is-ancestor", source, os.environ["GITHUB_SHA"])
    # A historical release must not become eligible merely because a later receiver exists.
    run("git", "cat-file", "-e", f"{source}:.github/workflows/publish-pypi.yml")
    with tempfile.TemporaryDirectory(prefix="health-release-download-") as working:
        original = Path(working)
        run(
            "gh",
            "release",
            "download",
            tag,
            "--repo",
            REPO,
            "--dir",
            working,
            *(arg for name in (*names(tag), "SHA256SUMS") for arg in ("--pattern", name)),
        )
        manifest = verify_assets(original, tag, assets)
        directory.mkdir()
        for name in names(tag):
            shutil.copyfile(original / name, directory / name)
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
        output.write(f"checksums<<PACKAGE_SHA256SUMS\n{manifest}PACKAGE_SHA256SUMS\n")


def verify_staged(tag, directory, expected):
    expected = expected.removesuffix("\n") + "\n"
    require(verify_pair(directory, tag) == expected, "staged bytes differ from the release")
    verify_metadata(directory, tag)
    smoke(directory, tag)
    require(verify_pair(directory, tag) == expected, "asset bytes changed during preparation")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("directory", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("package", help="build and test one exact tagged release")
    proof = commands.add_parser("candidate", help="build and test a non-publishing candidate")
    proof.add_argument("source")
    receiver = commands.add_parser("stage", help="authenticate and stage original release bytes")
    commands.add_parser("verify-staged", help="clean-install the exact staged release archives")
    receiver.add_argument("source")
    receiver.add_argument("run_id")
    receiver.add_argument("run_attempt")
    # Common values precede the operation; only preparation needs extra provenance.
    args = parser.parse_args()
    if args.command == "package":
        package(args.tag, args.directory.resolve())
    elif args.command == "candidate":
        candidate(args.tag, args.source, args.directory.resolve())
    elif args.command == "stage":
        stage(args.tag, args.source, args.run_id, args.run_attempt, args.directory.resolve())
    else:
        verify_staged(args.tag, args.directory.resolve(), os.environ["CHECKSUMS"])


if __name__ == "__main__":
    main()
