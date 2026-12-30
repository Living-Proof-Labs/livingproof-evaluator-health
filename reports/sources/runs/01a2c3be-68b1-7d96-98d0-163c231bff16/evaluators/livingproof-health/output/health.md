# Health Observations

Advisory observations from recorded telemetry streams. Health does not grade the run or establish physical robot health.

## Trial 1: walk-hallway-doorway-90cm-playground-booster-t1-mujoco-xbf4b8465

- **Source:** Simulator (/sim/observation, MuJoCo)
- **Fall-height threshold:** `fall_base_height` = 0.44 m (`manifest.parameters.fall_base_height`)

[Recorded health timeline for trial 1](health-timeline-trial-1.svg). See evaluator Outputs for the chart.

| Metric | Status | Value | Time | Notes |
| --- | --- | --- | --- | --- |
| Minimum base height | recorded | 0.63687 m | 10.96 s | Above fall_base_height threshold (0.44 m) |
| Minimum upright cosine | recorded | 0.99505 | 10.96 s | Corresponds to 5.70 deg tilt |
| Peak body tilt | recorded | 5.7 deg | 10.96 s | Upright cosine 0.9951 |
| Peak gyro rate | recorded | 1.4368 rad/s | 3.16 s | 3-axis angular velocity norm |
| Peak linear velocity | recorded | 0.7342 m/s | 0.82 s | 3-axis local linear velocity norm |
| Peak joint velocity | recorded | 8.0487 rad/s | 7.82 s | Joint: Right_Knee_Pitch |
| Peak actuator tracking error | recorded | 1.3639 rad | 10.96 s | Joint: Left_Ankle_Pitch (vs actuator_targets) |
| Non-foot contacts | recorded | 0 events | — | No named non-foot contacts observed |
| Sample coverage | recorded | 549 samples | — | Duration 10.96 s; max gap 20.0 ms; all observation signals present |
| Maximum sample gap | recorded | 0.02 s | 0.02 s | 20.0 ms largest step interval |
| End-of-trial base height | recorded | 0.63687 m | 10.96 s | Above fall_base_height threshold (0.44 m) at end of trial |
| End-of-trial body tilt | recorded | 5.7 deg | 10.96 s | Upright cosine 0.9951 |

### Not Recorded (`not_checked`)

- **Joint torque** (`torque`, robot): Not recorded in simulator or robot observation streams
- **Motor current** (`current`, robot): Not recorded in simulator or robot observation streams
- **Actuator temperature** (`temperature`, robot): Not recorded in simulator or robot observation streams
- **Battery state** (`battery`, robot): Not recorded in simulator or robot observation streams
