# Health native grading wiring candidate

This opt-in entry point emits a real native grading result under the existing
`livingproof-health` identity and **Health** title. Its sole step is visibly
**Wiring-only default PASS** after existing observation digest/shape and exact
scenario/configuration provenance validation. It evaluates no Health condition,
upright criterion, tilt, or physical robot health. Unknown or malformed input is
refused, not passed. A low base height does not fail this wiring check.

For a reviewed commit containing this candidate, declare only:

```text
Living-Proof-Labs/livingproof-evaluator-health@<exact-reviewed-commit>/livingproof-grading.json
```

This uses the existing native scenario grading contract (v1.12.1 or later), not a
second Scenario evaluator or an advisory PASS fact. Direct installed CLI:

```sh
python -m livingproof_evaluator_health.grading path/to/evidence/manifest.json --out new-results
```

The current default `livingproof-evaluator.json`, recording generator, exact-commit
consumer smoke and production manual remain unchanged. Do not activate this
candidate for publication yet: released player composition and recording copying
are restricted to advisory results. Native grading cannot yet carry the existing
recording citation through that path. Full delivery requires the **same Health
card** to retain the trusted player and Recorded data fallback, without changing
sandbox, executable approval or history validation. No existing report is regraded.
