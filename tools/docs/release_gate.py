# SPDX-License-Identifier: Apache-2.0
"""Require completed Health CLI verification on main before the release writer."""

import json
import os
import re
import subprocess
from pathlib import Path


def require(value, message):
    if not value:
        raise ValueError(message)


def verify(event, run, jobs, branch, repository, sha):
    trigger = event.get("workflow_run", {})
    require(re.fullmatch(r"[0-9a-f]{40}", sha), "invalid triggering commit")
    require(event.get("repository", {}).get("full_name") == repository, "wrong event repository")
    for item in (trigger, run):
        require(item.get("event") == "push", "Verify must originate from push")
        require(item.get("head_branch") == "main", "Verify must originate from main")
        require(item.get("head_sha") == sha, "Verify is not the release commit")
        require(item.get("head_repository", {}).get("full_name") == repository, "foreign source")
        require(item.get("status") == "completed", "Verify has not completed")
        require(item.get("conclusion") == "success", "Verify did not succeed")
        require(item.get("path") == ".github/workflows/verify.yml", "wrong Verify workflow")
        require(item.get("name") == "Verify", "wrong workflow name")
    require(run.get("id") == trigger.get("id"), "wrong run")
    require(run.get("run_attempt") == trigger.get("run_attempt"), "wrong run attempt")
    matches = [job for job in jobs if job.get("name") == "CLI verification"]
    require(len(matches) == 1, "missing or duplicate Health CLI verification")
    job = matches[0]
    require(job.get("run_id") == run["id"], "proof belongs to another run")
    require(job.get("run_attempt") == run["run_attempt"], "proof belongs to another run attempt")
    require(job.get("head_sha") == sha, "proof belongs to another commit")
    require(
        job.get("status") == "completed" and job.get("conclusion") == "success",
        "Health CLI verification did not succeed",
    )
    require(branch.get("protected") is True, "main is not protected")
    require(branch.get("commit", {}).get("sha") == sha, "Verify was superseded on main")


def main():
    require(os.environ.get("GITHUB_EVENT_NAME") == "workflow_run", "expected workflow_run")
    require(os.environ.get("GITHUB_REF") == "refs/heads/main", "expected main context")
    require(os.environ.get("GITHUB_REF_PROTECTED") == "true", "expected protected context")
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    repository, sha = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_SHA"]
    trigger = event["workflow_run"]
    run_id, attempt = trigger["id"], trigger["run_attempt"]
    require(
        type(run_id) is int and run_id > 0 and type(attempt) is int and attempt > 0,
        "invalid run identity",
    )

    def api(path, paginate=False):
        command = ["gh", "api", f"repos/{repository}/{path}"]
        if paginate:
            command += ["--paginate", "--jq", ".jobs[] | @json"]
        output = subprocess.check_output(command, text=True)
        return (
            [json.loads(line) for line in output.splitlines()] if paginate else json.loads(output)
        )

    attempt_path = f"actions/runs/{run_id}/attempts/{attempt}"
    run = api(attempt_path)
    jobs = api(f"{attempt_path}/jobs?per_page=100", True)
    verify(event, run, jobs, api("branches/main"), repository, sha)
    print(
        f"Release authorized by Verify {run_id} attempt {attempt} and Health CLI verification at {sha}"
    )


if __name__ == "__main__":
    main()
