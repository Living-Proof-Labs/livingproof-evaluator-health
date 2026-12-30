# Health evaluator

This standalone CLI produces deterministic observations for recorded trials.
It validates the evidence/media binding and selected file hashes before using
pinned Health v1.5.9 bounded replay. Simulator base pose remains explicitly
simulator evidence; robot MCAP is examined separately. By default the result
covers every trial in the evidence manifest and grades the recorded posture:
`scenario.verdict` is PASS, FAIL or INCONCLUSIVE, and livingproof-verifier folds
that verdict into the overall run. `--advisory` writes the previous advisory
result, which cites `health.json` and states no verdict. Without media, that
command exits 2 and writes no result. The per-trial command remains for one
declared trial. Health does not produce a score.

## Grading

Health FAIL means the robot fell (base height below the recorded fall base
height), the body tilt exceeded 45 degrees, or a named non-foot body touched a
non-walkable or unknown world surface (such as a wall, watertight-doorway
coaming, threshold, obstacle, or unclassified surface like a door panel).
World surfaces are classified from declared `world.json` geometry metadata
(`floor`, `step`, and `ramp` roles are walkable; all other roles and unknown
surfaces are obstacles), falling back to name prefixes only when no world
metadata is present. A named non-foot contact with a walkable surface (floor,
stair tread, landing, or ramp), normal foot contacts, host vitals, and hardware
telemetry absent in simulation do not fail Health. If no failure is observed but
base height or orientation is missing, partial or stale, or no fall base height
is declared, Health is INCONCLUSIVE rather than PASS. The descriptor keeps
`grading: none` so Scenario remains the only `grading: robot` evaluator; the
verdict is carried in `scenario.verdict`.

Start with the [development and installation guide](guide.md),
[verification evidence](verification.md), and generated
[CLI reference](reference.md). The original G1 corner fixture yields 614
samples and minimum recorded height 0.74637 m at 4.44 seconds in world frame.
This says nothing about between-sample behavior or physical robot health.

The [version and source](version.md) page identifies this build. Current source
and PR previews can be newer than the live manual. To check what is deployed,
read the public [build identity](https://docs.livingprooflabs.com/livingproof-evaluator-health/build.json).
Each release publishes the manual together with the Health reports.

## Reports

[Open the Health reports](https://docs.livingprooflabs.com/livingproof-evaluator-health/reports/).
Each pull request preview and release runs `Living-Proof-Labs/verify-action`
directly in this repository with the Health version under test and
`livingproof-run-integrity` from the pinned `livingproof` runtime image, then
assembles the interactive viewer with `Living-Proof-Labs/report-action`. They
show two fresh MuJoCo Booster T1 runs with video replays: a 90 cm doorway run
that Health grades PASS, and a watertight-doorway fall that Health grades FAIL.
Open a run and select the Health panel to see the graded verdict, the robot
health trial summary, host and runtime vitals, and the recorded health timeline
chart. These are simulator recordings, not customer recordings or an assessment
of a physical robot.

The [publication record](https://docs.livingprooflabs.com/livingproof-evaluator-health/reports/publication.json)
names the release, the runtime image, the Health version, and each run with its
Health verdict. The earlier archived v1.5.0 G1 report stays available at its
original address under [reports/unitree-g1](https://docs.livingprooflabs.com/livingproof-evaluator-health/reports/unitree-g1/stock-mujoco-hallway/runs/46222733869/index.html).
Pull request previews include the reports built from that pull request.
