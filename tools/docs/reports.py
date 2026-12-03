# SPDX-License-Identifier: Apache-2.0
"""Stage exact released-main consumer bytes; attach the released Action's site output."""

import argparse
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

import release_gate
import smoke

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from assert_consumer import verify as verify_consumer, bound_file, verify_manifest  # noqa: E402

REPOSITORY = "Living-Proof-Labs/livingproof-evaluator-health"
REPORT_URL = "https://docs.livingprooflabs.com/livingproof-evaluator-health/reports/"
require = release_gate.require


def select_artifact(artifacts, name, run, repository_id):
    matches = [a for a in artifacts if a.get("name") == name]
    require(len(matches) == 1, f"missing or ambiguous {name}")
    artifact = matches[0]
    source = artifact.get("workflow_run", {})
    require(
        source.get("id") == run["id"] and source.get("head_sha") == run["head_sha"],
        "artifact does not belong to the verified commit/run",
    )
    require(
        source.get("repository_id") == repository_id
        and source.get("head_repository_id") == repository_id
        and source.get("head_branch") == "main",
        "foreign artifact",
    )
    require(artifact.get("expired") is False, "expired artifact")
    require(
        isinstance(artifact.get("digest"), str) and artifact["digest"].startswith("sha256:"),
        "missing archive digest",
    )

    # Artifact metadata has no attempt field. Its creation must fall within the
    # authenticated completed attempt; do not reuse an earlier attempt's artifact.
    def time(value):
        return datetime.fromisoformat(value.replace("Z", "+00:00"))

    require(
        time(run["run_started_at"]) <= time(artifact["created_at"]) <= time(run["updated_at"]),
        "artifact is outside the verified attempt",
    )
    return artifact


def extract_verified(data, artifact, target):
    require(
        "sha256:" + hashlib.sha256(data).hexdigest() == artifact["digest"],
        "archive digest mismatch",
    )
    require(not target.exists(), "staging target already exists")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        names = set()
        require(sum(entry.file_size for entry in entries) <= 100_000_000, "archive too large")
        for entry in entries:
            path = Path(entry.filename)
            require(
                bool(entry.filename)
                and path.as_posix() == entry.filename.removesuffix("/")
                and all(ord(c) >= 32 for c in entry.filename)
                and not path.is_absolute()
                and ".." not in path.parts
                and "\\" not in entry.filename
                and entry.filename not in names,
                "unsafe or duplicate archive path",
            )
            require((entry.external_attr >> 16) & 0o170000 != 0o120000, "archive symlink")
            names.add(entry.filename)
        target.mkdir(parents=True)
        archive.extractall(target)


def stage(target):
    release_gate.main()  # Authentic successful main Verify + proof; no upstream code/artifacts executed.
    env = os.environ
    require(env.get("GITHUB_REPOSITORY") == REPOSITORY, "wrong publishing repository")
    require(env.get("RELEASE_COMMIT") == env["GITHUB_SHA"], "release/source mismatch")
    require(env.get("RELEASE_TAG") == "v" + env.get("RELEASE_VERSION", ""), "release tag mismatch")
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_bytes())
    source = event["workflow_run"]

    def api(path):
        return json.loads(subprocess.check_output(["gh", "api", f"repos/{REPOSITORY}/{path}"]))

    release = api("releases/tags/" + env["RELEASE_TAG"])
    require(
        release.get("immutable") is True
        and release.get("draft") is False
        and release.get("prerelease") is False,
        "expected immutable stable release",
    )
    run = api(f"actions/runs/{source['id']}/attempts/{source['run_attempt']}")
    require(
        run["head_sha"] == env["RELEASE_COMMIT"] and run["conclusion"] == "success",
        "wrong release run attempt",
    )
    artifacts = []
    for page in range(1, 101):
        batch = api(f"actions/runs/{run['id']}/artifacts?per_page=100&page={page}")["artifacts"]
        artifacts.extend(batch)
        if len(batch) < 100:
            break
    else:
        raise ValueError("too many artifacts")
    selected = {}
    for name, folder in [
        ("health-consumer-report", "report"),
        ("health-consumer-report-plan", "plan"),
    ]:
        artifact = select_artifact(artifacts, name, run, event["repository"]["id"])
        data = subprocess.check_output(
            ["gh", "api", f"repos/{REPOSITORY}/actions/artifacts/{artifact['id']}/zip"]
        )
        extract_verified(data, artifact, target / folder)
        selected[name] = {key: artifact[key] for key in ("id", "name", "digest")}
    proof = verify_consumer(target / "plan/plan.json", target / "report", env["RELEASE_COMMIT"])
    records = list((target / "report").rglob("run.json"))
    require(len(records) == 1, "expected one public simulator run")
    record = json.loads(records[0].read_bytes())
    require(record["run"]["id"] == str(run["id"]), "report names another run")
    require(
        record["run"]["url"] == f"https://github.com/{REPOSITORY}/actions/runs/{run['id']}",
        "report names another repository",
    )
    identity = {
        "release_commit": env["RELEASE_COMMIT"],
        "release_tag": env["RELEASE_TAG"],
        "verify_run": run["id"],
        "verify_attempt": source["run_attempt"],
        "artifacts": selected,
        "health_proof": proof,
    }
    (target / "publication.json").write_text(json.dumps(identity, indent=2) + "\n")
    print(json.dumps(identity, indent=2))


def verify_fresh(reports, run, commit=None):
    require(str(run).isdigit() and int(run) > 0, "invalid current run")
    details = list(reports.glob(f"*/*/runs/{run}/index.html"))
    require(len(details) == 1, "missing or ambiguous report detail")
    detail = details[0]
    verify_manifest(detail.parent)
    report = json.loads((detail.parent / "report.json").read_bytes())
    uri, digest = smoke.recording_reference(detail.read_text(), report, commit)
    bound_file(detail.parent, uri, digest)
    return detail


def attach(manual, reports, identity):
    require((manual / "index.html").is_file(), "missing manual")
    require(REPORT_URL in (manual / "index.html").read_text(), "missing manual report link")
    require(
        (reports / "index.html").is_file() and (reports / "site.json").is_file(),
        "missing reports index",
    )
    publication = json.loads(identity.read_bytes())
    details = [verify_fresh(reports, publication["verify_run"], publication["release_commit"])]
    require(not any(p.is_symlink() for p in reports.rglob("*")), "unsafe reports tree")
    target = manual / "reports"
    require(not target.exists(), "manual already contains reports")
    shutil.copytree(reports, target)
    publication["detail"] = str(details[0].relative_to(reports))
    (target / "publication.json").write_text(json.dumps(publication, indent=2) + "\n")
    print(f"Manual reports: {details[0].relative_to(reports)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    fetch = sub.add_parser("stage")
    fetch.add_argument("target", type=Path)
    fresh = sub.add_parser("verify-fresh")
    fresh.add_argument("reports", type=Path)
    fresh.add_argument("run")
    add = sub.add_parser("attach")
    add.add_argument("manual", type=Path)
    add.add_argument("reports", type=Path)
    add.add_argument("identity", type=Path)
    args = parser.parse_args()
    if args.command == "stage":
        stage(args.target)
    elif args.command == "verify-fresh":
        verify_fresh(args.reports, args.run)
    else:
        attach(args.manual, args.reports, args.identity)


if __name__ == "__main__":
    main()
