# Living Proof Labs health evaluator

**Start here: [documentation source / preview instructions](docs/index.md).**
Build locally or download the Documentation workflow's PR preview for current
instructions. The [live manual](https://docs.livingprooflabs.com/livingproof-evaluator-health/)
still serves v1.5.0 with its original report history. Updating that site is paused
and tracked in [#45](https://github.com/Living-Proof-Labs/livingproof-evaluator-health/issues/45).

Deterministic standalone recorded-trial Health observations, tracked in
[#4](https://github.com/Living-Proof-Labs/livingproof-evaluator-health/issues/4).
The CLI validates trial bindings and media hashes before bounded replay with
immutable Health v1.5.9. It writes per-trial `health.json`, preserving simulator
and robot streams. It does not grade health or establish physical robot health.

```sh
uv run --locked python -m livingproof_evaluator_health \
  --evidence tests/fixtures/original-recording/evidence \
  --media tests/fixtures/original-recording/media --trial 1 --output health.json
```

Declare this evaluator with one line:
`Living-Proof-Labs/livingproof-evaluator-health@<tag>/livingproof-evaluator.json`.

The implementation descriptor uses `livingproof-evaluator-implementation/2`
with `grading: none`. The advisory command reads every trial in the evidence
manifest and writes a `livingproof-evaluator-result/2.0.0` result. Its advisory
payload cites the adjacent `health.json` by SHA-256:

```sh
uv run --locked python -m livingproof_evaluator_health \
  tests/fixtures/original-recording/evidence/manifest.json \
  --media tests/fixtures/original-recording/media \
  --out result.json
```

`health.json` keeps the format `livingproof-evaluator-health/1`. The advisory
file is an object with that format and a `trials` array, in manifest order.
Each element is the per-trial document written by `--evidence`, `--trial` and
`--output`. Without media, or with `--media-disabled`, the advisory command
writes no result and exits 2. Stderr is `Health was not run: media missing.`
or `Health was not run: media disabled.` About 8000 trials stays within the
loader's 30-minute timeout. A larger manifest is a known limit.

See the [guide](docs/guide.md) for isolated installation, supported input contracts,
missing evidence, and reproduction limits.

## Development

On a Linux host with Docker Compose and Task 3.54.0:

```sh
task setup
task verify
bash tools/tooling uv run --locked --no-sync python -m livingproof_evaluator_health --help
bash tools/tooling uv run --locked --no-sync python -m livingproof_evaluator_health --version
```

Docker supplies Python 3.12, uv, and Task. The checkout is
mounted with your user ID; `.docker-venv` holds container dependencies separately
from a native `.venv`.

In an environment already providing those exact versions:

```sh
task -t Taskfile.runtime.yml setup
task -t Taskfile.runtime.yml verify
uv run --locked --no-sync python -m livingproof_evaluator_health --help
uv run --locked --no-sync python -m livingproof_evaluator_health --version
```

No arguments prints help successfully. Unsupported arguments fail with exit code 2.
Version comes from installed package metadata. The shared release workflow waits
for successful CLI verification on the same protected-main commit. Stable
[GitHub Releases](https://github.com/Living-Proof-Labs/livingproof-evaluator-health/releases)
include a wheel, source archive and checksums. The package also publishes to
[PyPI](https://pypi.org/project/livingproof-evaluator-health/). There is no dedicated
container image release.

The [consumer example](tests/consumer/README.md) is historical. Current verification
exercises the CLI and recorded replay from a clean install, not the retired
Reports Action consumer. See the [release and publication gate](docs/verification.md#publication-gate).

The package and `python -m` naming follow
[livingproof-evaluator-run](https://github.com/Living-Proof-Labs/livingproof-evaluator-run)
and [livingproof-evaluator-scenario](https://github.com/Living-Proof-Labs/livingproof-evaluator-scenario).
`livingproof-evaluator.json` is the implementation descriptor a loader installs
and runs from the one-line declaration above. This package does not grade
health and does not register an Action.

See [CONTRIBUTING.md](CONTRIBUTING.md) for checks and verification limits.

## Documentation preview

Run `task docs:setup`, `task docs:build`, then `task docs:verify` with the Docker
user IDs above. In the prepared environment, add `-t Taskfile.runtime.yml`.
Open `artifacts/site/index.html`, or serve `artifacts/site` locally for search.
The docs workflow uploads PR review artifacts as `docs-SOURCE_SHA` for 14 days. See the
[guide](docs/guide.md) and [publication gate](docs/verification.md#publication-gate).
