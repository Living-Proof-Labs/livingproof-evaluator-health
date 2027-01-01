# Verification

The subprocess tests reproduce the retained original G1 corner MCAP independently
through the installed CLI: 614 simulator base-pose samples, minimum 0.74637 m at
4440000000 ns in world frame, byte-identical results on repetition. Fixture
provenance and hashes are retained under `tests/fixtures/original-recording` and
verified in tests. The rounded observation summary is not used to compute this.

A separate synthetic media 2.2 case pairs the original simulator fixture with a
valid empty robot MCAP. It reports `no robot health telemetry` while retaining
simulator observations separately. Refusal tests cover malformed MCAP even when
its declared hash matches, identity/hash/size mismatches, unsafe paths, unknown
formats and duplicate trials. Missing/disabled evidence is explicit. Tests also
verify that all selected declared hashes are checked before any MCAP decoding.
Installed-CLI regressions reject a hash-matching robot file with no mandatory
DataEnd, duplicate/misordered records and contradictory Statistics, leaving no new
output. Valid empty files with and without optional summary remain accepted.
The clean-wheel check separately repeats missing-DataEnd refusal and genuine
empty telemetry alongside the unchanged original known answer.
These are recorded-observation tests, not robot quality or safety conclusions.

The 21,917-byte immutable Health v1.0.5 wheel is retained unchanged under `vendor/`
and checked against the upstream GitHub asset digest and SHA-256
`d1ce13c2b68e31855ac81a83b478f174182bf0ab4894d917b7e0dd406ba2857c`.
The guide retains the original v1.1.0 source installation for historical
reproduction. That procedure does not verify a current package release.

The candidate is clean-installed from its built wheel into a separate environment
with the registry baseline, Health 1.5.9 and Common 1.0.56. The actual immutable evaluator release installation
and fixture replay remain a post-review/post-merge gate; a draft PR cannot prove
that future release. No coverage percentage or hardware claim is made.

Documentation generation runs the installed command's help and Task information.
CI stages the shared brand through the pinned documentation action. The render
check verifies local links and fragments, branding, generated references and
source identity without fetching public pages.

Run `task verify`, then `task docs:setup`, `task docs:build`, and
`task docs:verify`. Native equivalents use `-t Taskfile.runtime.yml`.
Linux amd64 is the initial supported verification environment. Arm64, macOS,
Windows and hosted development containers need separate verification.

## Publication gate

**Preview.** The read-only PR jobs in Documentation build the exact PR head,
checks the manual and uploads `docs-SOURCE_SHA` for 14 days. The preview's
Version and source page records its candidate version and commit. Merge-queue
and main verification builds are not stable releases. A preview can never
deploy to Pages.

**Release.** After successful Verify on protected main, Documentation checks the
exact commit and run attempt, including its completed **CLI verification** job.
The release workflow selects the stable tag; the package jobs build and
clean-install the wheel and source archive from that tag. The immutable GitHub
Release carries both files and their checksums. The PyPI workflow separately
publishes the verified package. These jobs do not depend on Pages.

**Live manual and reports.** After the immutable release is published, the
Documentation workflow builds the released manual and runs
`Living-Proof-Labs/verify-action` with the released Health wheel inside the
pinned `livingproof` runtime image (`reports/verify/`), assembles the static
viewer with `Living-Proof-Labs/report-action`, and deploys the combined site to
Pages from protected main. It also stores the release Pages bundle that pull
request previews restore, so previews keep the released manual and reports.
The post-deploy smoke checks the manual identity and that the published reports
record the release and show a Health PASS and a Health FAIL.

The archived v1.5.0 G1 report remains byte-for-byte at its original address under
`reports/unitree-g1/`: `docs:test` checks the preserved source subtree under
`reports/legacy/unitree-g1/` against `tools/docs/legacy_health_history.json`
before `tools/docs/origin_reports.py` copies it unchanged into the assembled
report. The former manual **Retained Health manual** workflow and its legacy
full-site recovery helpers have been retired; use the Documentation workflow for
all manual and origin-report publications.

The [live build identity](https://docs.livingprooflabs.com/livingproof-evaluator-health/build.json)
identifies the deployed manual release. The reports
[publication record](https://docs.livingprooflabs.com/livingproof-evaluator-health/reports/publication.json)
identifies the release, runtime image, and Health version that built the
published reports.

## Merge queue checks

Require **CLI verification** and **Documentation verification**, GitHub Actions
integration ID `15368`, through the central policy process. Queue runs use the
combined `github.sha`; actual queue execution must show both checks passing on
that SHA, enforcement of missing/failing checks, and skipped release/publication.
Do not require release, production, deploy or Published documentation smoke for
queue admission. Repository settings and queue admission are managed separately.

## Hallway compatibility and the remaining hosted replay gate

Issue #8 accepts hallway/2.0.0 through a separate producer-shape validator; the
route fixture and all existing MCAP validity boundaries remain covered. Installed
CLI tests reject malformed observations even when their declared hashes match,
and reject mismatched run/configuration/trial/hash bindings. Valid empty robot
telemetry remains separate from simulator pose.

The historical G1 playground fixture in `tests/fixtures/historical-hallway`
retains unchanged observation/MCAP bytes from Scenario v1.5.18; its explicitly
synthetic manifest wrappers are described in `HARNESS.md`. Clean-wheel checks
reproduce 481 samples, minimum 0.70652 m at 2.9 s, with identical repeated output.
This is not a replay of the current stock baseline. No simulation was run.

The official producer definition is
[observations.py at sim v3.9.7](https://github.com/Living-Proof-Labs/livingproof-sim-mujoco/blob/v3.9.7/src/livingproof_sim_mujoco/observations.py).
The [successful stock baseline check](https://github.com/Living-Proof-Labs/verification-reports-action/actions/runs/45572701070/job/139066491761)
records hallway/2.0.0. Ordinary artifact downloads returned HTTP 403 from Azure
blob storage. After review and release, an authorized verifier must install the
new immutable evaluator tag/commit in isolation and replay the **unchanged**
evidence artifact 15002333477 with MCAP artifact 15002428847 from that run,
checking identity, hashes, simulator/robot separation and repeated observations.
The corresponding portable report is artifact 15002234798. Do not transplant the
historical fixture's or corner fixture's numeric expectations onto that run.
