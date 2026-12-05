# SPDX-License-Identifier: Apache-2.0
"""Select the production Site action's exact revision for its history helpers."""

import os
from pathlib import Path
import re
import subprocess

import yaml

WORKFLOW = ".github/workflows/docs.yml"
PROTECTED_WORKFLOW = f"Living-Proof-Labs/livingproof-evaluator-health/{WORKFLOW}@refs/heads/main"
SITE = "Living-Proof-Labs/verification-reports-action/site"
SHA = r"[0-9a-f]{40}"


def production_site_sha(workflow):
    jobs = yaml.safe_load(workflow)["jobs"]
    sites = [
        step.get("uses", "")
        for step in jobs["production"]["steps"]
        if "/site@" in step.get("uses", "")
    ]
    if len(sites) != 1:
        raise ValueError("Expected exactly one production Reports Site action")
    match = re.fullmatch(rf"{re.escape(SITE)}@({SHA})", sites[0])
    if not match:
        raise ValueError("Expected Reports Site action pinned to a full commit SHA")
    return match[1]


def executing_site_sha(env, root=Path(".")):
    """Read the executing workflow's Git object, not files from the release checkout."""
    workflow_sha = env.get("GITHUB_WORKFLOW_SHA", "")
    release_sha = env.get("RELEASE_COMMIT", "")
    if (
        env.get("GITHUB_WORKFLOW_REF") != PROTECTED_WORKFLOW
        or not re.fullmatch(SHA, workflow_sha)
        or not re.fullmatch(SHA, release_sha)
    ):
        raise ValueError("Expected exact protected-main workflow and release commits")

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, text=True)

    if git("rev-parse", "HEAD").strip() != release_sha:
        raise ValueError("Checkout does not match the authenticated release commit")
    if git("rev-parse", "--verify", f"{workflow_sha}^{{commit}}").strip() != workflow_sha:
        raise ValueError("Executing workflow revision is not the exact commit object")
    return production_site_sha(git("show", f"{workflow_sha}:{WORKFLOW}"))


if __name__ == "__main__":
    print(executing_site_sha(os.environ))
