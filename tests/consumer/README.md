# Health-only downstream consumer

After CLI verification succeeds on a protected `main` push, Verify calls Reports
Action v3.12.5 at `41ff7d6f9b5ea9901c51724d1ec995f5e868abc9` and then checks its
uploaded report. Download `health-consumer-report` from that run (30 days) and
open its `report.html`. Nothing is deployed to Pages.

The one-trial stock G1 definition and lock come from that Action release's
`tests/smoke/g1`. The unused legacy lock `evaluators` field is removed; the only
caller declaration is Health at the exact `github.sha` being verified, not the
latest Health release. The reusable workflow separately receives explicit robot
`repository` and `ref` inputs for G1 v2.3.34, matching the lock. Without those
inputs the Action defaults to testing the caller repository as a robot; the
definition alone does not select the robot checkout. Fixture execution cannot exercise the evaluator loader,
so this stage records one real pinned G1 simulation with MCAP.

The released Verifier v3.1.5 loader installs the full Git commit and records its
installed version, descriptor digest, exit code and outcome. The read-only
assertion checks the declaration, successful exact-commit provenance, sole
Health advisory result, absence of Run Integrity results, and digest-bound
recording and original evidence. Health is the only **declared** evaluator. Pinned Verifier v3.1.5 still
evaluates Scenario through its legacy wrapper; this is not a claim that Health
is the sole evaluator process. Those standard report sections are not removed.

## Security boundary

The nested workflow requires job-scoped `contents: read` and
`pull-requests: write` even with `comment: false`. The loader inherits its
process environment rather than explicitly stripping credentials. For that
reason this integration installs only protected-main source. PRs (including
same-repository PRs) and merge groups explicitly skip the consumer stage; they
still test the assertion code. No synthetic PR merge SHA is represented as a
source-branch head. On main, checkout, evaluator declaration and asserted SHA
are identical. No `pull_request_target`, inherited secrets, persisted checkout
credentials, or repository permission changes are used.

A future released read-only loader/workflow boundary can enable candidate PR
execution separately. This example needs no Reports Action release per Health
commit. See Health #20.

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
