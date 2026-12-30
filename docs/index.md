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
world surface other than a walking surface (`floor*` or `ground*`), such as the
watertight-doorway coaming. A named non-foot contact with a walking surface,
normal foot contacts, host vitals, and hardware telemetry absent in simulation
do not fail Health. If no failure is observed but base height or orientation is
missing, partial or stale, or no fall base height is declared, Health is
INCONCLUSIVE rather than PASS. The descriptor keeps `grading: none` so Scenario
remains the only `grading: robot` evaluator; the verdict is carried in
`scenario.verdict`.

Start with the [development and installation guide](guide.md),
[verification evidence](verification.md), and generated
[CLI reference](reference.md). The original G1 corner fixture yields 614
samples and minimum recorded height 0.74637 m at 4.44 seconds in world frame.
This says nothing about between-sample behavior or physical robot health.

The [version and source](version.md) page identifies this build. Current source
and PR previews can be newer than the live manual. To check what is deployed,
read the public [build identity](https://docs.livingprooflabs.com/livingproof-evaluator-health/build.json).
See [#45](https://github.com/Living-Proof-Labs/livingproof-evaluator-health/issues/45)
for the publication pause.

## Reports

[Open the archived Health report](https://docs.livingprooflabs.com/livingproof-evaluator-health/reports/).
It shows one public G1 simulator run. The older Reports Action also displayed
Scenario through its legacy wrapper; that archived Health result was advisory
and did not change the grade. Current graded results do change the run verdict. This is not a customer recording or an assessment of a physical robot.

The archive's [publication record](https://docs.livingprooflabs.com/livingproof-evaluator-health/reports/publication.json)
identifies the original release, source run and artifact digests. A newer manual
must preserve that identity and its existing report routes. Current PR previews
do not publish or replace the archive. Archived links are not a promise that a
recording remains downloadable indefinitely.
