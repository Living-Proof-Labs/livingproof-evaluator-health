# Health Observations

Advisory observations from recorded telemetry streams. Health does not grade the run or establish physical robot health.

## Trial 1: descend-stairs-straight-playground-unitree-g1-gazebo

- **Source:** Simulator (/sim/observation, Gazebo)
- **Fall-height threshold:** `fall_base_height` = 0.5 m (`manifest.parameters.fall_base_height`)

[Recorded health timeline for trial 1](health-timeline-trial-1.svg). See evaluator Outputs for the chart.

| Metric | Status | Value | Time | Notes |
| --- | --- | --- | --- | --- |
| Minimum base height | recorded | 1.37472 m | 1.48 s | Above fall_base_height threshold (0.5 m) |
| Minimum upright cosine | recorded | 0.99102 | 6.84 s | Corresponds to 7.68 deg tilt |
| Peak body tilt | recorded | 7.68 deg | 6.84 s | Upright cosine 0.9910 |
| Peak gyro rate | recorded | 2.0134 rad/s | 3.48 s | 3-axis angular velocity norm |
| Peak linear velocity | recorded | 0.5866 m/s | 1.44 s | 3-axis local linear velocity norm |
| Peak joint velocity | recorded | 14.7987 rad/s | 3.1 s | Joint: right_ankle_pitch_joint |
| Peak actuator tracking error | recorded | 0.8576 rad | 1.5 s | Joint: left_knee_joint (vs actuator_targets) |
| Non-foot contacts | recorded | 477 events | 0 s | Pairs: landing-top/left_foot, landing-top/left_shin, landing-top/right_foot, landing-top/right_shin, left_hand_collision/wall-right (477 events across 344 ticks) |
| Sample coverage | recorded | 344 samples | — | Duration 6.86 s; max gap 20.0 ms; all observation signals present |
| Maximum sample gap | recorded | 0.02 s | 0.02 s | 20.0 ms largest step interval |
| End-of-trial base height | recorded | 1.38233 m | 6.86 s | Above fall_base_height threshold (0.5 m) at end of trial |
| End-of-trial body tilt | recorded | 7.17 deg | 6.86 s | Upright cosine 0.9922 |

### Not Recorded (`not_checked`)

- **Joint torque** (`torque`, robot): Not recorded in simulator or robot observation streams
- **Motor current** (`current`, robot): Not recorded in simulator or robot observation streams
- **Actuator temperature** (`temperature`, robot): Not recorded in simulator or robot observation streams
- **Battery state** (`battery`, robot): Not recorded in simulator or robot observation streams
