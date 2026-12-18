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

## Current Health-only evidence smoke

This optional check runs the saved height-criterion recording through the installed
Health evaluator and the released Verifier. It does not simulate, grade, rewrite
the recording, publish a report, or run in CI.

Run from the repository root in a Python 3.12 tooling environment:

```sh
uv sync --locked --group verifier-smoke --no-editable
uv run --locked --no-sync --group verifier-smoke python tools/health_verifier_smoke.py \
  --output artifacts/health-verifier-smoke
```

Choose a new output directory each time. It retains the direct evaluator output
and the Results folder from Verifier. Exit 0 requires both a valid Health-only
Results inventory and the exact digest-bound `health.json` in that inventory.
Exit 2 means the run and advisory verified, but the detail file was not retained
at its declared location. Verifier 11.6.0 currently returns this incomplete
outcome; a successful Results inventory check by itself does not make the
report portable. Other failures exit 1.
