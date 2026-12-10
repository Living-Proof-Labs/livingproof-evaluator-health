# Health evaluator

This standalone CLI produces deterministic observations for recorded trials.
It validates the evidence/media binding and selected file hashes before using
pinned Health v1.5.9 bounded replay. Simulator base pose remains explicitly
simulator evidence; robot MCAP is examined separately. An advisory result
covers every trial in the evidence manifest and cites `health.json`. Without
media, that command exits 2 and writes no result. The per-trial command
remains for one declared trial. There are no health
verdicts or scores.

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
Scenario through its legacy wrapper; Health was advisory and did not change the
grade. This is not a customer recording or an assessment of a physical robot.

The archive's [publication record](https://docs.livingprooflabs.com/livingproof-evaluator-health/reports/publication.json)
identifies the original release, source run and artifact digests. A newer manual
must preserve that identity and its existing report routes. Current PR previews
do not publish or replace the archive. Archived links are not a promise that a
recording remains downloadable indefinitely.
