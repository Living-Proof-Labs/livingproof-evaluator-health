# Health Observations

Advisory observations from recorded telemetry streams. Health does not grade the run or establish physical robot health.

## Trial 1: walk-hallway-watertight-doorway-playground-booster-t1-hfb80d0df

- **Source:** Simulator (/sim/observation, Unknown simulator)
- **Fall-height threshold:** `fall_base_height` = 0.44 m (`manifest.parameters.fall_base_height`)

[Recorded health timeline for trial 1](health-timeline-trial-1.svg). See evaluator Outputs for the chart.

| Metric | Status | Value | Time | Notes |
| --- | --- | --- | --- | --- |
| Minimum base height | below_threshold | 0.42081 m | 5.52 s | Below fall_base_height threshold (0.44 m) |
| Minimum upright cosine | recorded | -0.18963 | 5.52 s | Corresponds to 100.93 deg tilt |
| Peak body tilt | recorded | 100.93 deg | 5.52 s | Upright cosine -0.1896 |
| Peak gyro rate | recorded | 5.7399 rad/s | 5.38 s | 3-axis angular velocity norm |
| Peak linear velocity | recorded | 1.3346 m/s | 5.36 s | 3-axis local linear velocity norm |
| Peak joint velocity | recorded | 9.9724 rad/s | 4.92 s | Joint: Left_Knee_Pitch |
| Peak actuator tracking error | recorded | 1.1843 rad | 0.86 s | Joint: Left_Hip_Pitch (vs actuator_targets) |
| Non-foot contacts | recorded | 93 events | 4.48 s | Pairs: coaming/unnamed (93 events across 35 ticks) |
| Sample coverage | recorded | 277 samples | — | Duration 5.52 s; max gap 20.0 ms; all observation signals present |
| Maximum sample gap | recorded | 0.02 s | 0.02 s | 20.0 ms largest step interval |
| End-of-trial base height | below_threshold | 0.42081 m | 5.52 s | Below fall_base_height threshold (0.44 m) at end of trial |
| End-of-trial body tilt | recorded | 100.93 deg | 5.52 s | Upright cosine -0.1896 |

### Not Recorded (`not_checked`)

- **Joint torque** (`torque`, robot): Not recorded in simulator or robot observation streams
- **Motor current** (`current`, robot): Not recorded in simulator or robot observation streams
- **Actuator temperature** (`temperature`, robot): Not recorded in simulator or robot observation streams
- **Battery state** (`battery`, robot): Not recorded in simulator or robot observation streams
