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

Documentation is published only after verified protected-main release.
The [version and source](version.md) page identifies each build.

## Reports

[Open the Health consumer reports](https://docs.livingprooflabs.com/livingproof-evaluator-health/reports/),
then select a scenario and run to inspect its Health detail and Recorded data.
These are public deterministic G1 simulator examples, not customer or physical
robot recordings. Health is the only **declared** evaluator; the pinned Reports
Action v4.0.0 / Verifier v4.1.0 displays only Health on fresh runs. Older retained
reports may still include the legacy Scenario card; those pages are not rewritten.
Health remains advisory and does not change the report grade.

Publication uses only the successful same-repository main Verify run and attempt
for the immutable manual release. The reports' `publication.json` records that
release commit, source run and artifact ZIP digests. PR artifacts are review-only
and never copied into the public manual. The shared site action retains previous
published runs; bulky evidence follows its seven-day retention policy. If recorded
data has expired, the retained report does not imply that its download is available.
