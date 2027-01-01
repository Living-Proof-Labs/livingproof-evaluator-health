# Published Health origin reports

Origin Health reports are produced directly in this repository by running
`Living-Proof-Labs/verify-action` against the Health package under test inside
the pinned `livingproof` runtime image, then assembled with
`Living-Proof-Labs/report-action` and validated by `tools/docs/origin_reports.py`:

| Configuration | Scenario | Expected Health verdict |
|---|---|---|
| `reports/verify/nominal-doorway-90cm.json` | `walk-hallway-doorway-90cm@0.1.0` | PASS |
| `reports/verify/fall-watertight-doorway.json` | `walk-hallway-watertight-doorway@0.1.0` | FAIL |

Each run executes only `livingproof-health` (from the candidate or released
wheel under test) and `livingproof-run-integrity` (from the pinned `livingproof`
image, referenced without a version pin in `reports/verify/evaluators/run-integrity.json`
because `livingproof-verifier` currently requires a version string for bare
`{"package": "..."}` entries), with video replays enabled.

`tools/docs/origin_reports.py` and `tools/docs/smoke.py --reports` enforce the
allowed evaluator set, matching Health and image versions, interactive viewer
assets (`app.js` and stylesheet), `index.html#run=` detail links, and video
replay container headers and declared SHA-256 digests. The retired downstream
consumer-report republisher (`tools/docs/reports.py`) has been removed.

`reports/legacy/unitree-g1/` is the archived v1.5.0 G1 report subtree exactly as
it was served (21 files verified against the preserved
`tools/docs/legacy_health_history.json` receipt by
`tools/docs/test_origin_reports.py`). It is published unchanged under
`reports/unitree-g1/` so existing archived links keep working. The retired
`retained-manual.yml` workflow and its legacy full-site recovery helpers have
been removed.
