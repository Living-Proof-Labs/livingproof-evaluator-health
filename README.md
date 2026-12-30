# Living Proof Labs health evaluator

Deterministic standalone recorded-trial Health observations for Living Proof Labs
verification runs.

Health reads recorded simulator and robot observation streams and grades the
recorded robot posture. By default it writes a Health verdict (PASS, FAIL or
INCONCLUSIVE) that livingproof-verifier folds into the overall run verdict.
Pass `--advisory` to keep the previous advisory result, which states no verdict.
Neither mode establishes physical robot health.

## Usage

Declare this evaluator in a verifier config with one line:
`Living-Proof-Labs/livingproof-evaluator-health@<tag>/livingproof-evaluator.json`.

The implementation descriptor uses `livingproof-evaluator-implementation/2`
with `grading: none` and invokes the command below. `grading: none` stays so
Scenario remains the single `grading: robot` evaluator of a run. A graded Health
result still states its verdict, in `scenario.verdict`, which is the marker
livingproof-verifier reads when a `grading: none` evaluator states a verdict.
The shared result schema does not allow a top-level `verdict`.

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
  `evaluator-result`): by default a graded result with `scenario.verdict`
  (`PASS`, `FAIL` or `INCONCLUSIVE`) and `scenario.summary` naming the triggering
  item, threshold and timestamp, `descriptor.facts` (`setting` / `not_checked`),
  and `verdict`-tier findings for each failure. It has no top-level `verdict` or
  `grade` and no `advisory` payload. With `--advisory`, `result.json` is the
  previous advisory result: advisory summary, details, `details_file` SHA-256
  citation to `health.json`, `health_finding`-tier findings, and no verdict.
- `health.json` (collected as `evaluator-output`): structured per-trial
  telemetry source, threshold, recorded metrics with timestamps (minimum base
  height, minimum upright cosine, peak body tilt, peak gyro rate, peak linear
  velocity, peak joint velocity, peak actuator tracking error, non-foot
  contacts, sample coverage and maximum gap, and end-of-trial posture), and
  explicit `not_recorded` entries, and a `grading` section with the policy,
  mode (`graded` or `advisory`), per-trial verdict, failures, attention items
  and reasons a trial could not be graded.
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

## Grading policy

Health grades the recorded posture of each trial:

- **FAIL** when, at any recorded point, the base height drops below the robot's
  recorded fall base height, the body tilt exceeds the 45 degree upright tilt
  limit, or a named non-foot body touches a non-walkable or unknown world surface
  (such as a wall, doorway coaming, threshold, obstacle, or an unclassified
  surface like a door panel).
  An unnamed MuJoCo contact with a non-walkable or unknown surface counts only
  while the body is tipped past 45 degrees, matching the robot adapters.
- **INCONCLUSIVE** when no failure is observed but base height or orientation is
  missing or partial, posture samples are more than 1 second apart, or no fall
  base height is declared. Missing posture is never a healthy PASS.
- **PASS** when the required posture data is present and none of the failures
  above is observed.

World surfaces are classified from declared `world.json` geometry metadata
(`floor`, `step`, and `ramp` roles are walkable; `wall`, `obstacle`, `coaming`,
`threshold`, and any other role are obstacles). Name prefixes
(`floor*`, `ground*`, `stair*`, `step*`, `landing*`, `ramp*`, `bump*`) are used
only when no world geometry metadata is present. Any surface that is neither
declared walkable nor matched by a walkable fallback prefix is treated as an
obstacle by default.

Named non-foot contact with a walkable surface, such as a shin or calf brushing
the floor, a stair tread, a landing, or a ramp, stays an attention item and does
not fail Health. Normal foot contacts, host vitals, and hardware telemetry that
simulation does not record (torque, current, temperature, battery) do not fail
robot Health.

A Health FAIL makes the overall run FAIL even when Scenario passes. Advisory
mode is an explicit opt-in (`--advisory`) and does not change the run verdict.

## Development

```sh
uv sync --locked --group dev
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest
uv run --locked python tools/verify_install.py
```

See [docs/index.md](docs/index.md) for documentation source and preview instructions.
