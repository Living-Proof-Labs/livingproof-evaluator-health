# Published Health demonstration reports

`sources/runs/` holds two recorded release-qualification runs, copied from the
[release qualification reports](https://docs.livingprooflabs.com/release-qualification/docs/reports/):

| Run | Trial | Recorded run verdict |
|---|---|---|
| `01a2c3be-68b1-7d96-98d0-163c231bff16` | `walk-hallway-doorway-90cm-playground-booster-t1-mujoco-xbf4b8465` | PASS |
| `01a2c2e9-366c-7664-83bc-333c379b46a3` | `walk-hallway-watertight-doorway-playground-booster-t1-hfb80d0df` | FAIL |

Every file is the published run's bytes, except that the large raw
`evaluators/livingproof-health/output/health-snapshots.json` output (about 5 MB per
run) is left out and its entry removed from each `run.json`. The Health panel reads
`health.json`, which is unchanged. Both runs were originally recorded with an older,
advisory Health version (2.3.21 and 2.3.18).

The Documentation workflow builds the published reports from these runs with
`tools/docs/demo_reports.py`: it replays the released Health evaluator, which grades
recorded robot posture by default, records that graded result as a new revision with
`livingproof-verifier grade-revision`, and renders the interactive report with the
current `livingproof-reporter`. The passing run is graded Health PASS and the
watertight-doorway fall is graded Health FAIL.

`legacy/unitree-g1/` is the archived v1.5.0 G1 report exactly as it was served
(26 files including the old index and publication record are checked by
`tools/docs/retained-site.sha256`; the `unitree-g1/` subtree is kept byte-for-byte).
It is published unchanged under `reports/unitree-g1/` so existing archived links keep
working.
