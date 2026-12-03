# Health-only downstream consumer

After CLI verification succeeds on a protected `main` push or a trusted
same-repository PR, Verify calls Reports
Action v4.0.0 at `ce268f5892e53b9f7b211bae3745efc2c2daf2bd` and then checks its
uploaded report. Download `health-consumer-report` from that run (30 days) and
open its `report.html`, or download `health-reports-preview` for the shared site
view. These Verify artifacts never deploy to Pages. After an immutable release,
the separate protected Documentation workflow publishes only the matching
successful main run in the [manual reports](https://docs.livingprooflabs.com/livingproof-evaluator-health/reports/).

The one-trial stock G1 definition and lock come from that Action release's
`tests/smoke/g1`. The unused legacy lock `evaluators` field is removed; the only
caller declaration is Health at the exact `github.sha` being verified, not the
latest Health release. The reusable workflow separately receives explicit robot
`repository` and `ref` inputs for G1 v2.3.34, matching the lock. Without those
inputs the Action defaults to testing the caller repository as a robot; the
definition alone does not select the robot checkout. Fixture execution cannot exercise the evaluator loader,
so this stage records one real pinned G1 simulation with MCAP.

The released Verifier v4.1.0 loader installs the full Git commit and records its
installed version, descriptor digest, exit code and outcome. The read-only
assertion checks the declaration, successful exact-commit provenance, sole
Health advisory result, absence of Run Integrity results, and digest-bound
recording and original evidence. It verifies every final file against the collected
`SHA256SUMS`, then maps the known original artifact-relative input names to the
collector’s `evidence/` and `evidence/mcap/` layout without changing their digests.
Unknown mappings, missing files, symlinks and unlisted files refuse the proof.
Health is the only **declared** evaluator. Pinned Verifier v4.1.0 does not run an undeclared Scenario evaluator. Fresh
report pages must contain exactly one Health evaluator panel and a working,
digest-bound Recorded data link. Historical pages retain their original cards.

## Security boundary

The standard nested workflow requires job-scoped `contents: read` and
`pull-requests: write`. It is explicitly authorized for trusted same-repository
PRs and main. The loader inherits its process environment rather than explicitly
stripping credentials; this is not a sandbox for untrusted contributions. Fork
PRs and merge groups skip the privileged consumer and explain why; they retain
the ordinary verification and assertion regression tests. No
`pull_request_target`, inherited secrets, persisted checkout credentials, or
repository permission changes are used. The assertion job remains read-only.

On PRs, checkout and the Health declaration both use `github.sha`, GitHub's
synthetic merge revision tested by CLI verification. This is deliberately not
the source-branch head. On main, that SHA is the integrated main commit. The
artifact assertion requires the exact corresponding immutable source revision.
No Reports Action version bump is needed for each Health commit.

`comment` is requested only on PRs. There is a released upstream limitation:
Verifier v4.1.0 `scenario.yml` permits its comment job only when the robot
repository equals the caller (or is unspecified). G1 differs from Health, so
this standard call cannot currently post the report comment. If that job were
eligible, its destination is `github.repository` and the caller PR number, not
the robot repository. Do not omit the robot input to bypass this guard: that
would test Health as the robot again. The downloadable report and provenance
assertion still demonstrate the consumer. Comment routing needs a separate
released upstream change; this example does not reimplement it.

To check downloaded artifacts locally, place the plan at
`artifacts/consumer-plan/plan.json` and the collected report under
`artifacts/consumer-report`, then run:

```sh
GITHUB_SHA=<exact-main-commit-from-the-run> task -t Taskfile.runtime.yml consumer:assert
```

This check does not assign a Health grade or require a robot PASS.

## Release ordering

Documentation previews keep their PR and merge-group checks. On main, the
Documentation workflow starts only when Verify completes. Before the release
writer, a read-only API guard requires a successful same-SHA main push Verify
run and a successful `Health consumer provenance` job from that run attempt.
Missing, skipped, failed, cancelled, stale-main and foreign-repository evidence
refuses publication. Documentation is verified before release; production still
builds the actual published tag/commit and verifies the live manual afterward.
There is no manual publication trigger.
