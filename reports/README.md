# Published Health origin reports

Origin Health reports are produced directly in this repository by running
`Living-Proof-Labs/verify-action` against the Health package under test inside
the pinned `livingproof` runtime image, then assembled with
`Living-Proof-Labs/report-action` and validated by `tools/docs/origin_reports.py`:

| Configuration | Scenario | Expected Health verdict |
|---|---|---|
| `verify/nominal-doorway-90cm.json` | `walk-hallway-doorway-90cm@0.1.0` | PASS |
| `verify/fall-watertight-doorway.json` | `walk-hallway-watertight-doorway@0.1.0` | FAIL |

Each run executes only `livingproof-health` (from the candidate or released
wheel under test) and `livingproof-run-integrity` (from the pinned `livingproof`
image, registered by package name in `verify/evaluators/run-integrity.json`),
with video replays enabled.

`legacy/unitree-g1/` is the archived v1.5.0 G1 report exactly as it was served
(26 files including the old index and publication record are checked by
`tools/docs/retained-site.sha256`; the `unitree-g1/` subtree is kept byte-for-byte).
It is published unchanged under `reports/unitree-g1/` so existing archived links keep
working.
