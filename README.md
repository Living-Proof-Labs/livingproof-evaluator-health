# Living Proof Labs health evaluator

Deterministic standalone recorded-trial Health observations for Living Proof Labs
verification runs.

Health reads recorded simulator and robot observation streams and emits advisory
telemetry metrics without grading the run or establishing physical robot health.

## Usage

Declare this evaluator in a verifier config with one line:
`Living-Proof-Labs/livingproof-evaluator-health@<tag>/livingproof-evaluator.json`.

The implementation descriptor uses `livingproof-evaluator-implementation/2`
with `grading: none` and invokes:

```sh
uv run --locked python -m livingproof_evaluator_health \
  <run>/evidence-manifest/manifest.json \
  --out <result_dir>
```

### Inputs

- **Current single-`trial` evidence manifests:** reads `manifest.json` and
  automatically locates `observation/sim-observations.mcap` (`/sim/observation`)
  and `observation/observations.mcap` (`/robot/observation`), with
  `trial.json` as a fallback. No `media.json` or `--media` flag is required.
- **Fall-height threshold:** resolved from recorded `parameters.fall_base_height`
  (or `parameters.fall_height`), with the resolved value and source recorded in
  `health.json`.
- **Legacy multi-`trials` manifests:** still supported when passed with
  `--media <media_dir>` or via the legacy per-trial CLI
  (`--evidence`, `--media`, `--trial`, `--output`).

### Outputs (written into `{result_dir}`)

- `result.json` (`livingproof-evaluator-result/2.0.0`, collected as
  `evaluator-result`): advisory summary, details, `details_file` SHA-256 citation
  to `health.json`, `descriptor.facts` (`setting` / `not_checked`),
  `health_finding`-tier findings when a fall or non-foot contact is observed,
  and no `verdict` or `grade`.
- `health.json` (collected as `evaluator-output`): structured per-trial
  telemetry source, threshold, recorded metrics with timestamps (minimum base
  height, minimum upright cosine, peak body tilt, peak gyro rate, peak linear
  velocity, peak joint velocity, peak actuator tracking error, non-foot
  contacts, sample coverage and maximum gap, and end-of-trial posture), and
  explicit `not_recorded` entries.
- `health.md` (collected as `evaluator-output`): Markdown summary
  of the metrics and unrecorded signals with links to per-trial timeline charts.
- `health-timeline-trial-<index>.svg` (collected as `evaluator-output`):
  accessible static base-height and body-tilt plots of timed observations only,
  with the recorded fall threshold if declared. Missing measurements remain
  not recorded, and marks are not interpolated across gaps.

### Honest reporting of unrecorded signals

Any metric whose underlying signal was not recorded is reported as
`not_recorded` / `not_checked` — never as healthy or passed. Hardware
telemetry signals (`torque`, `current`, `temperature`, `battery`) are
always explicitly reported as `not_checked` when absent from the recording.

## Development

```sh
uv sync --locked --group dev
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest
uv run --locked python tools/verify_install.py
```

See [docs/index.md](docs/index.md) for documentation source and preview instructions.
