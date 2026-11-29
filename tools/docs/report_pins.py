# SPDX-License-Identifier: Apache-2.0
"""Test support for release-pin shape/agreement, not release authenticity proof."""

import re

REPOSITORY = "Living-Proof-Labs/verification-reports-action"


def job(workflow, name):
    body = workflow.split(f"\n  {name}:\n", 1)[1]
    return re.split(r"^  (?=[\w-]+:\s*$)", body, flags=re.MULTILINE)[0]


def pin(body, path, *, site=False):
    uses = re.findall(r"^\s*(?:- )?uses: (.*)$", body, re.MULTILINE)
    if site:
        uses = [line for line in uses if "/site@" in line]
    assert len(uses) == 1, "missing or duplicate Reports Action call"
    match = re.fullmatch(
        re.escape(REPOSITORY + "/" + path)
        + r"@([0-9a-f]{40}) # (v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*))\s*",
        uses[0],
    )
    assert match, "expected exact Reports Action path, full SHA and stable release comment"
    return match.groups()


def check(verify, docs):
    expected = pin(job(verify, "consumer"), ".github/workflows/report.yml")
    assert pin(job(verify, "consumer-proof"), "site", site=True) == expected, "PR site pin differs"
    assert pin(job(docs, "production"), "site", site=True) == expected, (
        "production site pin differs"
    )
    return expected
