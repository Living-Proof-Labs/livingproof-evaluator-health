# Retired Reports Action fixtures

These fixtures document the historical one-trial G1 consumer check. They no longer
run in CI or gate a release. Current CI verifies the evaluator CLI, installed
wheel and recorded-trial replay without Reporter or a Results storage backend.

To inspect a previously saved report locally, put its plan at
`artifacts/consumer-plan/plan.json` and its report files under
`artifacts/consumer-report`, then use the existing read-only assertion:

```sh
GITHUB_SHA=<commit-from-the-run> task -t Taskfile.runtime.yml consumer:assert
```

The assertion checks exact-commit provenance and evidence hashes. It does not
grade the robot or publish a report.
