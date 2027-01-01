# SPDX-License-Identifier: Apache-2.0
"""Honest per-trial Health metrics from recorded simulator and robot observations."""

from __future__ import annotations

import math
import re
from typing import Any

from livingproof_health.recording import (
    OBSERVATION_SIGNALS,
    UNRECORDED_HARDWARE_SIGNALS,
    summarize_availability,
)
from livingproof_health.snapshots import Replay, snapshot_to_wire

HARDWARE_SIGNAL_LABELS: dict[str, str] = {
    "torque": "Joint torque",
    "current": "Motor current",
    "temperature": "Actuator temperature",
    "battery": "Battery state",
}

OBSERVATION_SIGNAL_LABELS: dict[str, str] = {
    "base_pose": "Base pose",
    "joints": "Joint state",
    "sensors": "IMU and range sensors",
    "contacts": "Contact events",
    "actuator_targets": "Actuator targets",
}

_PLAIN_FORBIDDEN = re.compile(
    "["
    "<>"
    "\u0000-\u001f"
    "\u007f-\u009f"
    "\u180e"
    "\u200b"
    "\u200e\u200f"
    "\u2028-\u202e"
    "\u2060-\u2064"
    "\u2066-\u2069"
    "\ud800-\udfff"
    "\ufeff"
    "]"
)


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    return f if math.isfinite(f) else None


def _round_num(value: float, digits: int = 5) -> float:
    return round(float(value), digits)


def _ns_to_s(time_ns: int) -> float:
    return round(time_ns / 1_000_000_000, 4)


def _sanitize_plain(text: str, limit: int) -> str:
    cleaned = " ".join(_PLAIN_FORBIDDEN.sub("", text).split())
    if not cleaned:
        cleaned = "See health.json."
    if len(cleaned) <= limit:
        return cleaned
    if limit <= 3:
        return cleaned[:limit]
    return cleaned[: limit - 1].rstrip() + "…"


def resolve_fall_threshold(
    manifest: dict[str, Any],
    trial_doc: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve fall_base_height / fall_height from recorded manifest or trial parameters."""
    sources: list[tuple[str, Any]] = []
    manifest_params = manifest.get("parameters")
    if isinstance(manifest_params, dict):
        sources.append(("manifest.parameters", manifest_params))
    if isinstance(trial_doc, dict):
        trial_params = trial_doc.get("parameters")
        if isinstance(trial_params, dict):
            sources.append(("trial.parameters", trial_params))

    for prefix, params in sources:
        for key in ("fall_base_height", "fall_height"):
            val = _finite(params.get(key))
            if val is not None and val > 0:
                return {
                    "name": "fall_base_height",
                    "value_m": val,
                    "source": f"{prefix}.{key}",
                }

    return {
        "name": "fall_base_height",
        "value_m": None,
        "source": "not_declared",
    }


def detect_engine(manifest: dict[str, Any], trial_name: str | None = None) -> str:
    """Detect simulator engine name from manifest metadata or trial identifier."""
    sim = manifest.get("simulator")
    if isinstance(sim, dict):
        for key in ("engine", "name", "id"):
            val = sim.get(key)
            if isinstance(val, str) and val.strip():
                low = val.strip().lower()
                if "mujoco" in low:
                    return "mujoco"
                if "gazebo" in low or "gz" in low:
                    return "gazebo"
                return low
    elif isinstance(sim, str) and sim.strip():
        low = sim.strip().lower()
        if "mujoco" in low:
            return "mujoco"
        if "gazebo" in low:
            return "gazebo"
        return low

    for candidate in (manifest.get("id"), trial_name):
        if isinstance(candidate, str):
            low = candidate.lower()
            if "mujoco" in low:
                return "mujoco"
            if "gazebo" in low:
                return "gazebo"
    return "unknown"


def _engine_display(engine: str) -> str:
    if engine == "mujoco":
        return "MuJoCo"
    if engine == "gazebo":
        return "Gazebo"
    return engine.capitalize() if engine and engine != "unknown" else "Unknown simulator"


def _is_floor_geom(name: str, world_surfaces: Any = None) -> bool:
    from .grading import _classify_surface

    return _classify_surface(name, world_surfaces) in ("declared-walkable", "prefix-walkable")


def _is_foot_geom(name: str, robot: str | None = None) -> bool:
    from .grading import is_foot

    return is_foot(name, robot)


def _is_non_foot_contact(
    geom_a: str,
    geom_b: str,
    *,
    world_surfaces: Any = None,
    robot: str | None = None,
) -> bool:
    """Return True if the contact involves a named non-foot robot body part."""
    from .grading import _classify_contact, is_foot

    classified = _classify_contact(geom_a.strip(), geom_b.strip(), robot, world_surfaces)
    if classified is None:
        return False
    body, _surface, _kind = classified
    if not body:
        return False
    return not is_foot(body, robot)


def _upright_cosine_from_quat(quat: Any) -> float | None:
    """Return world-Z component of body-Z axis from a (w, x, y, z) quaternion."""
    if isinstance(quat, dict):
        w = _finite(quat.get("w"))
        x = _finite(quat.get("x"))
        y = _finite(quat.get("y"))
        z = _finite(quat.get("z"))
    elif isinstance(quat, (list, tuple)) and len(quat) == 4:
        w, x, y, z = (_finite(v) for v in quat)
    else:
        return None
    if w is None or x is None or y is None or z is None:
        return None
    norm = math.sqrt(w * w + x * x + y * y + z * z)
    if norm <= 0:
        return None
    x /= norm
    y /= norm
    cos_up = 1.0 - 2.0 * (x * x + y * y)
    return max(-1.0, min(1.0, cos_up))


def _vec3_norm(value: Any) -> float | None:
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        vals = [_finite(v) for v in value[:3]]
        if all(v is not None for v in vals):
            vx, vy, vz = vals[0], vals[1], vals[2]
            assert vx is not None and vy is not None and vz is not None
            return math.sqrt(vx * vx + vy * vy + vz * vz)
    return None


def _pick_sensor(sensors: dict[str, Any], prefix: str) -> Any:
    if prefix in sensors:
        return sensors[prefix]
    pelvis = f"{prefix}_pelvis"
    if pelvis in sensors:
        return sensors[pelvis]
    for key in sorted(sensors):
        if key.startswith(f"{prefix}_"):
            return sensors[key]
    return None


def _snapshots_from_trial_json(
    trial_doc: dict[str, Any], *, chart_only=False
) -> list[dict[str, Any]]:
    """Convert trial.json observations[] into the wire snapshot shape."""
    observations = trial_doc.get("observations")
    if not isinstance(observations, list):
        return []
    snaps: list[dict[str, Any]] = []
    for idx, obs in enumerate(observations):
        if not isinstance(obs, dict):
            continue
        time_s = _finite(obs.get("time_s"))
        if chart_only and (time_s is None or not math.isfinite(time_s * 1e9)):
            continue
        time_ns = round(time_s * 1_000_000_000) if time_s is not None else idx * 20_000_000
        values = obs.get("values")
        if not isinstance(values, dict):
            values = {}

        base_pose = values.get("base_pose")
        if isinstance(base_pose, dict):
            pos = base_pose.get("position")
            ori = base_pose.get("orientation")
            frame_default, unit_default = "world", "m"
            if chart_only:
                # Verifier's simulator trial records have step/time_s/values;
                # livingproof-sim values.schema.json defines base_pose arrays
                # in world metres with scalar-first quaternion, without frame/unit keys.
                # Do not apply those defaults to noncanonical or ambiguous legacy shapes.
                canonical = (
                    type(obs.get("step")) is int
                    and obs["step"] >= 0
                    and isinstance(pos, list)
                    and len(pos) == 3
                    and isinstance(base_pose.get("quaternion"), list)
                    and len(base_pose["quaternion"]) == 4
                    and set(base_pose) == {"position", "quaternion"}
                )
                frame_default = "world" if canonical else None
                unit_default = "m" if canonical else None
                ori = base_pose.get("quaternion", ori)
            if isinstance(pos, (list, tuple)) and len(pos) >= 3:
                pos = {"x": pos[0], "y": pos[1], "z": pos[2]}
            if isinstance(ori, (list, tuple)) and len(ori) == 4:
                ori = {"w": ori[0], "x": ori[1], "y": ori[2], "z": ori[3]}
            base_pose = {
                "frame_id": base_pose.get("frame_id", frame_default),
                "unit": base_pose.get("unit", unit_default),
                "position": pos,
                "orientation": ori,
            }
        else:
            base_pose = None

        items = {
            "base_pose": base_pose,
            "joints": values.get("joints") if isinstance(values.get("joints"), dict) else None,
            "sensors": values.get("sensors") if isinstance(values.get("sensors"), dict) else None,
            "contacts": values.get("contacts")
            if isinstance(values.get("contacts"), list)
            else None,
            "actuator_targets": (
                values.get("actuator_targets")
                if isinstance(values.get("actuator_targets"), dict)
                else None
            ),
        }
        step = obs.get("step")
        snaps.append(
            {
                "time_ns": str(time_ns),
                "items": items,
                "observation": {
                    "kind": "simulator",
                    "step": step if isinstance(step, int) else idx,
                    "time_s": time_s if time_s is not None else time_ns / 1e9,
                },
            }
        )
    return snaps


def _availability_from_wire(snaps: list[dict[str, Any]], origin: str, topic: str) -> dict[str, Any]:
    total = len(snaps)
    signals: dict[str, dict[str, Any]] = {}
    not_checked: list[str] = []
    for sig in OBSERVATION_SIGNALS:
        present = sum(1 for s in snaps if s["items"].get(sig) is not None)
        missing = total - present
        if present == 0:
            status = "not_checked"
            not_checked.append(sig)
        elif missing == 0:
            status = "present"
        else:
            status = "partial"
        signals[sig] = {"status": status, "present": present, "partial": 0, "missing": missing}
    not_checked.extend(UNRECORDED_HARDWARE_SIGNALS)
    return {
        "sample_count": total,
        "origins": [origin] if total else [],
        "topics": [topic] if total else [],
        "signals": signals,
        "not_checked_signals": not_checked,
    }


def _merge_availability(
    sim_avail: dict[str, Any] | None,
    rob_avail: dict[str, Any] | None,
) -> dict[str, Any]:
    signals: dict[str, dict[str, Any]] = {}
    not_checked: list[str] = []
    for sig in OBSERVATION_SIGNALS:
        s_info = (sim_avail or {}).get("signals", {}).get(sig)
        r_info = (rob_avail or {}).get("signals", {}).get(sig)
        s_present = s_info["present"] if isinstance(s_info, dict) else 0
        r_present = r_info["present"] if isinstance(r_info, dict) else 0
        if s_present > 0 and s_present >= r_present:
            signals[sig] = {**s_info, "source": "simulator"}
        elif r_present > 0:
            signals[sig] = {**r_info, "source": "robot"}
        else:
            signals[sig] = {
                "status": "not_checked",
                "present": 0,
                "partial": 0,
                "missing": max(
                    (sim_avail or {}).get("sample_count", 0),
                    (rob_avail or {}).get("sample_count", 0),
                ),
                "source": "none",
            }
            not_checked.append(sig)
    not_checked.extend(UNRECORDED_HARDWARE_SIGNALS)
    return {
        "simulator_sample_count": (sim_avail or {}).get("sample_count", 0),
        "robot_sample_count": (rob_avail or {}).get("sample_count", 0),
        "signals": signals,
        "not_checked_signals": not_checked,
    }


def _match_joint_position(joints: dict[str, Any], target_name: str) -> tuple[str, float] | None:
    candidates = [target_name]
    if not target_name.endswith("_joint"):
        candidates.append(f"{target_name}_joint")
    else:
        candidates.append(target_name.removesuffix("_joint"))
    for name in candidates:
        entry = joints.get(name)
        if isinstance(entry, dict):
            pos = _finite(entry.get("position"))
            if pos is not None:
                return name, pos
    return None


def _build_target_index(
    rob_snaps: list[dict[str, Any]],
) -> tuple[dict[int, dict[str, float]], dict[int, dict[str, float]]]:
    by_tick: dict[int, dict[str, float]] = {}
    by_time_ns: dict[int, dict[str, float]] = {}
    for snap in rob_snaps:
        targets = snap["items"].get("actuator_targets")
        if not isinstance(targets, dict) or not targets:
            continue
        obs = snap.get("observation")
        if isinstance(obs, dict):
            tick = obs.get("tick")
            if isinstance(tick, int):
                by_tick[tick] = targets
        time_ns = int(snap["time_ns"])
        by_time_ns[time_ns] = targets
    return by_tick, by_time_ns


def _metric(
    metric_id: str,
    label: str,
    *,
    status: str,
    value: float | str | None = None,
    unit: str | None = None,
    time_s: float | None = None,
    time_ns: int | None = None,
    source: str = "simulator",
    threshold: dict[str, Any] | None = None,
    comparison: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    return {
        "id": metric_id,
        "label": label,
        "status": status,
        "value": value,
        "unit": unit,
        "time_s": time_s,
        "time_ns": time_ns,
        "source": source,
        "threshold": threshold,
        "comparison": comparison,
        "note": note,
    }


def compute_trial_health(
    *,
    manifest: dict[str, Any],
    trial_index: int,
    trial_name: str,
    observation_sha256: str,
    sim_replay: Replay | None = None,
    rob_replay: Replay | None = None,
    trial_doc: dict[str, Any] | None = None,
    sim_stream_meta: dict[str, Any] | None = None,
    rob_stream_meta: dict[str, Any] | None = None,
    timeline_files: list | None = None,
    world_surfaces: Any = None,
    robot: str | None = None,
) -> dict[str, Any]:
    """Compute honest per-trial health metrics and structured health.json payload."""
    engine = detect_engine(manifest, trial_name)
    threshold = resolve_fall_threshold(manifest, trial_doc)
    threshold_m = threshold["value_m"]

    sim_snaps: list[dict[str, Any]] = []
    rob_snaps: list[dict[str, Any]] = []
    sim_avail: dict[str, Any] | None = None
    rob_avail: dict[str, Any] | None = None
    primary_stream = "none"
    primary_kind = "simulator"

    if sim_replay is not None:
        sim_snaps = [snapshot_to_wire(s) for s in sim_replay]
        sim_avail = summarize_availability(sim_replay)
        if sim_snaps:
            topics = sim_avail.get("topics") or []
            primary_stream = topics[0] if topics else "/sim/observation"
            primary_kind = "simulator"

    if rob_replay is not None:
        rob_snaps = [snapshot_to_wire(s) for s in rob_replay]
        rob_avail = summarize_availability(rob_replay)
        if not sim_snaps and rob_snaps:
            topics = rob_avail.get("topics") or []
            primary_stream = topics[0] if topics else "/robot/observation"
            primary_kind = "robot"

    if not sim_snaps and not rob_snaps and trial_doc is not None:
        sim_snaps = _snapshots_from_trial_json(trial_doc)
        if sim_snaps:
            sim_avail = _availability_from_wire(sim_snaps, "simulator", "trial.json")
            primary_stream = "trial.json"
            primary_kind = "simulator"

    source_label = (
        f"{'Simulator' if primary_kind == 'simulator' else 'Robot'} "
        f"({primary_stream}, {_engine_display(engine)})"
        if primary_stream != "none"
        else "No recorded telemetry stream"
    )
    source = {
        "kind": primary_kind,
        "stream": primary_stream,
        "engine": engine,
        "label": source_label,
    }
    # Aliases read by the released livingproof-reporter 5.15.0 Health panel
    # (source.simulator / source.name and source.topic / source.topics).
    if primary_kind == "simulator" and primary_stream != "none":
        source["simulator"] = _engine_display(engine)
        source["name"] = _engine_display(engine)
    if primary_stream != "none":
        source["topic"] = primary_stream
        source["topics"] = [primary_stream]

    availability = _merge_availability(sim_avail, rob_avail)
    primary_snaps = sim_snaps if sim_snaps else rob_snaps
    primary_source = "simulator" if sim_snaps else "robot"

    if timeline_files is not None:
        from .timeline import filename, render

        chart_snapshots = primary_snaps
        clock = "MCAP log time"
        if primary_stream == "trial.json":
            chart_snapshots = _snapshots_from_trial_json(trial_doc, chart_only=True)
            clock = "trial.json recorded time"
        elif not primary_snaps:
            clock = "no recorded clock"
        chart_source = (
            "Simulator observations"
            if sim_snaps
            else ("Robot observations" if rob_snaps else "No recorded observations")
        )
        timeline_files.append(
            (
                filename(trial_index),
                render(trial_index, chart_snapshots, threshold_m, clock, chart_source),
            )
        )

    min_height: tuple[float, int] | None = None
    min_upright: tuple[float, int] | None = None
    end_height: tuple[float, int] | None = None
    end_upright: tuple[float, int] | None = None
    peak_gyro: tuple[float, int] | None = None
    peak_linvel: tuple[float, int] | None = None
    peak_jvel: tuple[float, int, str] | None = None
    peak_track_err: tuple[float, int, str] | None = None

    contacts_recorded = False
    non_foot_events = 0
    non_foot_ticks = 0
    first_non_foot_ns: int | None = None
    non_foot_pairs: set[str] = set()
    timestamps_ns: list[int] = []

    rob_by_tick, rob_by_time_ns = _build_target_index(rob_snaps)

    for snap in primary_snaps:
        time_ns = int(snap["time_ns"])
        timestamps_ns.append(time_ns)
        items = snap["items"]

        pose = items.get("base_pose")
        sample_cos_up: float | None = None
        if isinstance(pose, dict):
            pos = pose.get("position")
            if isinstance(pos, dict):
                z = _finite(pos.get("z"))
                if z is not None:
                    if min_height is None or z < min_height[0]:
                        min_height = (z, time_ns)
                    end_height = (z, time_ns)
            sample_cos_up = _upright_cosine_from_quat(pose.get("orientation"))

        sensors = items.get("sensors")
        if isinstance(sensors, dict) and sample_cos_up is None:
            ori = _pick_sensor(sensors, "orientation")
            sample_cos_up = _upright_cosine_from_quat(ori)

        if sample_cos_up is not None:
            if min_upright is None or sample_cos_up < min_upright[0]:
                min_upright = (sample_cos_up, time_ns)
            end_upright = (sample_cos_up, time_ns)

        if isinstance(sensors, dict):
            gyro_norm = _vec3_norm(_pick_sensor(sensors, "gyro"))
            if gyro_norm is not None and (peak_gyro is None or gyro_norm > peak_gyro[0]):
                peak_gyro = (gyro_norm, time_ns)

            linvel_norm = _vec3_norm(_pick_sensor(sensors, "local_linvel"))
            if linvel_norm is not None and (peak_linvel is None or linvel_norm > peak_linvel[0]):
                peak_linvel = (linvel_norm, time_ns)

        joints = items.get("joints")
        if isinstance(joints, dict):
            for jname, jval in joints.items():
                if isinstance(jval, dict):
                    vel = _finite(jval.get("velocity"))
                    if vel is not None:
                        avel = abs(vel)
                        if peak_jvel is None or avel > peak_jvel[0]:
                            peak_jvel = (avel, time_ns, jname)

            targets = items.get("actuator_targets")
            if not isinstance(targets, dict):
                obs = snap.get("observation")
                step = obs.get("step") if isinstance(obs, dict) else None
                if isinstance(step, int) and rob_by_tick:
                    targets = rob_by_tick.get(step)
                elif time_ns in rob_by_time_ns:
                    targets = rob_by_time_ns[time_ns]

            if isinstance(targets, dict):
                for tname, tval in targets.items():
                    target_pos = _finite(tval)
                    if target_pos is None:
                        continue
                    matched = _match_joint_position(joints, tname)
                    if matched is None:
                        continue
                    jname, actual_pos = matched
                    err = abs(actual_pos - target_pos)
                    if peak_track_err is None or err > peak_track_err[0]:
                        peak_track_err = (err, time_ns, jname)

        contacts = items.get("contacts")
        if isinstance(contacts, list):
            contacts_recorded = True
            tick_had_non_foot = False
            for ct in contacts:
                if not isinstance(ct, dict):
                    continue
                ga = ct.get("geom_a")
                gb = ct.get("geom_b")
                if not isinstance(ga, str) or not isinstance(gb, str):
                    continue
                if _is_non_foot_contact(ga, gb, world_surfaces=world_surfaces, robot=robot):
                    non_foot_events += 1
                    tick_had_non_foot = True
                    if first_non_foot_ns is None:
                        first_non_foot_ns = time_ns
                    pair = "/".join(sorted((ga.strip() or "unnamed", gb.strip() or "unnamed")))
                    non_foot_pairs.add(pair)
            if tick_had_non_foot:
                non_foot_ticks += 1

    sample_count = len(timestamps_ns)
    duration_s = (
        round((timestamps_ns[-1] - timestamps_ns[0]) / 1e9, 4) if sample_count >= 2 else 0.0
    )
    max_gap_ns = 0
    max_gap_at_ns: int | None = None
    for i in range(1, sample_count):
        gap = timestamps_ns[i] - timestamps_ns[i - 1]
        if gap > max_gap_ns:
            max_gap_ns = gap
            max_gap_at_ns = timestamps_ns[i]

    threshold_obj = {"value": threshold_m, "unit": "m"} if threshold_m is not None else None
    if threshold_m is not None:
        # Alias read by the released livingproof-reporter 5.15.0 Health panel.
        threshold["fall_height_m"] = threshold_m
    metrics: list[dict[str, Any]] = []

    if min_height is not None:
        val, tns = min_height
        comp = None
        note = "No fall_base_height threshold declared"
        if threshold_m is not None:
            comp = "below" if val < threshold_m else "above"
            note = (
                f"Below fall_base_height threshold ({threshold_m:g} m)"
                if comp == "below"
                else f"Above fall_base_height threshold ({threshold_m:g} m)"
            )
        metrics.append(
            _metric(
                "min_base_height",
                "Minimum base height",
                status="below_threshold" if comp == "below" else "recorded",
                value=_round_num(val, 5),
                unit="m",
                time_s=_ns_to_s(tns),
                time_ns=tns,
                source=primary_source,
                threshold=threshold_obj,
                comparison=comp,
                note=note,
            )
        )
    else:
        metrics.append(
            _metric(
                "min_base_height",
                "Minimum base height",
                status="not_recorded",
                unit="m",
                source=primary_source,
                threshold=threshold_obj,
                note="base_pose signal not recorded",
            )
        )

    if min_upright is not None:
        cos_val, tns = min_upright
        tilt_deg = math.degrees(math.acos(cos_val))
        metrics.append(
            _metric(
                "min_upright_cosine",
                "Minimum upright cosine",
                status="recorded",
                value=_round_num(cos_val, 5),
                unit=None,
                time_s=_ns_to_s(tns),
                time_ns=tns,
                source=primary_source,
                note=f"Corresponds to {tilt_deg:.2f} deg tilt",
            )
        )
        metrics.append(
            _metric(
                "peak_tilt_deg",
                "Peak body tilt",
                status="recorded",
                value=round(tilt_deg, 2),
                unit="deg",
                time_s=_ns_to_s(tns),
                time_ns=tns,
                source=primary_source,
                note=f"Upright cosine {cos_val:.4f}",
            )
        )
    else:
        metrics.append(
            _metric(
                "min_upright_cosine",
                "Minimum upright cosine",
                status="not_recorded",
                source=primary_source,
                note="Orientation signal not recorded",
            )
        )
        metrics.append(
            _metric(
                "peak_tilt_deg",
                "Peak body tilt",
                status="not_recorded",
                unit="deg",
                source=primary_source,
                note="Orientation signal not recorded",
            )
        )

    if peak_gyro is not None:
        val, tns = peak_gyro
        metrics.append(
            _metric(
                "peak_gyro_rate",
                "Peak gyro rate",
                status="recorded",
                value=_round_num(val, 4),
                unit="rad/s",
                time_s=_ns_to_s(tns),
                time_ns=tns,
                source=primary_source,
                note="3-axis angular velocity norm",
            )
        )
    else:
        metrics.append(
            _metric(
                "peak_gyro_rate",
                "Peak gyro rate",
                status="not_recorded",
                unit="rad/s",
                source=primary_source,
                note="Gyro sensor signal not recorded",
            )
        )

    if peak_linvel is not None:
        val, tns = peak_linvel
        metrics.append(
            _metric(
                "peak_linear_velocity",
                "Peak linear velocity",
                status="recorded",
                value=_round_num(val, 4),
                unit="m/s",
                time_s=_ns_to_s(tns),
                time_ns=tns,
                source=primary_source,
                note="3-axis local linear velocity norm",
            )
        )
    else:
        metrics.append(
            _metric(
                "peak_linear_velocity",
                "Peak linear velocity",
                status="not_recorded",
                unit="m/s",
                source=primary_source,
                note="Linear velocity sensor signal not recorded",
            )
        )

    if peak_jvel is not None:
        val, tns, jname = peak_jvel
        metrics.append(
            _metric(
                "peak_joint_velocity",
                "Peak joint velocity",
                status="recorded",
                value=_round_num(val, 4),
                unit="rad/s",
                time_s=_ns_to_s(tns),
                time_ns=tns,
                source=primary_source,
                note=f"Joint: {jname}",
            )
        )
    else:
        metrics.append(
            _metric(
                "peak_joint_velocity",
                "Peak joint velocity",
                status="not_recorded",
                unit="rad/s",
                source=primary_source,
                note="Joint velocity signal not recorded",
            )
        )

    if peak_track_err is not None:
        val, tns, jname = peak_track_err
        metrics.append(
            _metric(
                "peak_actuator_tracking_error",
                "Peak actuator tracking error",
                status="recorded",
                value=_round_num(val, 4),
                unit="rad",
                time_s=_ns_to_s(tns),
                time_ns=tns,
                source=primary_source,
                note=f"Joint: {jname} (vs actuator_targets)",
            )
        )
    else:
        metrics.append(
            _metric(
                "peak_actuator_tracking_error",
                "Peak actuator tracking error",
                status="not_recorded",
                unit="rad",
                source=primary_source,
                note="Joint positions or actuator_targets not recorded",
            )
        )

    if contacts_recorded:
        pairs_list = sorted(non_foot_pairs)
        note = (
            f"Pairs: {', '.join(pairs_list[:8])} ({non_foot_events} events across {non_foot_ticks} ticks)"
            if non_foot_events > 0
            else "No named non-foot contacts observed"
        )
        metrics.append(
            _metric(
                "non_foot_contacts",
                "Non-foot contacts",
                status="recorded",
                value=non_foot_events,
                unit="events",
                time_s=_ns_to_s(first_non_foot_ns) if first_non_foot_ns is not None else None,
                time_ns=first_non_foot_ns,
                source=primary_source,
                note=note,
            )
        )
    else:
        metrics.append(
            _metric(
                "non_foot_contacts",
                "Non-foot contacts",
                status="not_recorded",
                unit="events",
                source=primary_source,
                note="Contacts signal not recorded",
            )
        )

    if sample_count > 0:
        missing_obs = [
            sig
            for sig in OBSERVATION_SIGNALS
            if availability["signals"][sig]["status"] == "not_checked"
        ]
        missing_note = (
            f"missing signals: {', '.join(missing_obs)}"
            if missing_obs
            else "all observation signals present"
        )
        metrics.append(
            _metric(
                "sample_coverage",
                "Sample coverage",
                status="recorded",
                value=sample_count,
                unit="samples",
                time_s=duration_s,
                time_ns=timestamps_ns[-1] - timestamps_ns[0] if sample_count >= 2 else 0,
                source=primary_source,
                note=f"Duration {duration_s:g} s; max gap {max_gap_ns / 1e6:.1f} ms; {missing_note}",
            )
        )
        metrics.append(
            _metric(
                "max_sample_gap",
                "Maximum sample gap",
                status="recorded",
                value=round(max_gap_ns / 1e9, 4),
                unit="s",
                time_s=_ns_to_s(max_gap_at_ns) if max_gap_at_ns is not None else None,
                time_ns=max_gap_at_ns,
                source=primary_source,
                note=f"{max_gap_ns / 1e6:.1f} ms largest step interval",
            )
        )
    else:
        metrics.append(
            _metric(
                "sample_coverage",
                "Sample coverage",
                status="not_recorded",
                unit="samples",
                source=primary_source,
                note="No recorded samples available",
            )
        )
        metrics.append(
            _metric(
                "max_sample_gap",
                "Maximum sample gap",
                status="not_recorded",
                unit="s",
                source=primary_source,
                note="No recorded samples available",
            )
        )

    if end_height is not None:
        val, tns = end_height
        comp = None
        note = "End-of-trial base height"
        if threshold_m is not None:
            comp = "below" if val < threshold_m else "above"
            note = (
                f"Below fall_base_height threshold ({threshold_m:g} m) at end of trial"
                if comp == "below"
                else f"Above fall_base_height threshold ({threshold_m:g} m) at end of trial"
            )
        metrics.append(
            _metric(
                "end_base_height",
                "End-of-trial base height",
                status="below_threshold" if comp == "below" else "recorded",
                value=_round_num(val, 5),
                unit="m",
                time_s=_ns_to_s(tns),
                time_ns=tns,
                source=primary_source,
                threshold=threshold_obj,
                comparison=comp,
                note=note,
            )
        )
    else:
        metrics.append(
            _metric(
                "end_base_height",
                "End-of-trial base height",
                status="not_recorded",
                unit="m",
                source=primary_source,
                threshold=threshold_obj,
                note="base_pose signal not recorded",
            )
        )

    if end_upright is not None:
        cos_val, tns = end_upright
        tilt_deg = math.degrees(math.acos(cos_val))
        metrics.append(
            _metric(
                "end_tilt_deg",
                "End-of-trial body tilt",
                status="recorded",
                value=round(tilt_deg, 2),
                unit="deg",
                time_s=_ns_to_s(tns),
                time_ns=tns,
                source=primary_source,
                note=f"Upright cosine {cos_val:.4f}",
            )
        )
    else:
        metrics.append(
            _metric(
                "end_tilt_deg",
                "End-of-trial body tilt",
                status="not_recorded",
                unit="deg",
                source=primary_source,
                note="Orientation signal not recorded",
            )
        )

    not_recorded: list[dict[str, Any]] = []
    for hw in UNRECORDED_HARDWARE_SIGNALS:
        not_recorded.append(
            {
                "id": hw,
                "label": HARDWARE_SIGNAL_LABELS.get(hw, hw),
                "source": "robot",
                "reason": "Not recorded in simulator or robot observation streams",
            }
        )
    for sig in OBSERVATION_SIGNALS:
        if availability["signals"][sig]["status"] == "not_checked":
            not_recorded.append(
                {
                    "id": sig,
                    "label": OBSERVATION_SIGNAL_LABELS.get(sig, sig),
                    "source": primary_source,
                    "reason": "Not recorded in observation streams",
                }
            )

    for m in metrics:
        # Alias read by the released livingproof-reporter 5.15.0 Health panel.
        # sample_coverage stores the trial duration in time_s, not an event time.
        if m["time_s"] is not None and m["id"] != "sample_coverage":
            m["at_s"] = m["time_s"]

    return {
        "trial": {
            "index": trial_index,
            "name": trial_name,
            "observation_sha256": observation_sha256,
        },
        # Alias read by the released livingproof-reporter 5.15.0 Health panel.
        "name": trial_name,
        "source": source,
        "threshold": threshold,
        "metrics": metrics,
        "not_recorded": not_recorded,
        "availability": availability,
        "streams": {
            "simulator": sim_stream_meta or {"status": "not present"},
            "robot": rob_stream_meta or {"status": "not present"},
        },
    }


# Statuses that mean the metric was computed from recorded signals. The released
# livingproof-reporter 5.15.0 Health panel reads only status to show
# "Below threshold", so a below-threshold height carries below_threshold
# while still being a recorded measurement.
RECORDED_STATUSES = frozenset({"recorded", "below_threshold", "above_threshold"})


def _is_recorded(m: dict[str, Any]) -> bool:
    return m.get("status") in RECORDED_STATUSES


def _find_metric(trial_report: dict[str, Any], metric_id: str) -> dict[str, Any] | None:
    for m in trial_report.get("metrics", []):
        if m.get("id") == metric_id:
            return m
    return None


def _fmt_metric_detail(m: dict[str, Any]) -> str:
    if not _is_recorded(m) or m["value"] is None:
        return m.get("note") or "Not recorded"
    val = m["value"]
    unit = f" {m['unit']}" if m.get("unit") else ""
    parts = [f"{val:g}{unit}" if isinstance(val, float) else f"{val}{unit}"]
    if m.get("time_s") is not None and m["id"] != "sample_coverage":
        parts.append(f"at {m['time_s']:g} s")
    if m.get("comparison") and m.get("threshold"):
        t = m["threshold"]
        parts.append(f"({m['comparison']} {t['value']:g} {t['unit']} threshold)")
    elif m.get("note"):
        parts.append(f"({m['note']})")
    return " ".join(parts)


def build_descriptor_and_advisory(
    reports: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build descriptor facts, health_finding findings, success_copy, and advisory text."""
    facts: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    any_fall = False
    any_finding = False

    multi = len(reports) > 1
    for report in reports:
        t_idx = report["trial"]["index"]
        t_prefix = f"Trial {t_idx}: " if multi else ""
        source = report["source"]
        threshold = report["threshold"]

        facts.append(
            {
                "state": "setting",
                "label": _sanitize_plain(f"{t_prefix}Telemetry source", 80),
                "detail": _sanitize_plain(source["label"], 280),
            }
        )
        if threshold["value_m"] is not None:
            facts.append(
                {
                    "state": "setting",
                    "label": _sanitize_plain(f"{t_prefix}Fall height threshold", 80),
                    "detail": _sanitize_plain(
                        f"{threshold['value_m']:g} m ({threshold['source']})", 280
                    ),
                }
            )
        else:
            facts.append(
                {
                    "state": "not_checked",
                    "label": _sanitize_plain(f"{t_prefix}Fall height threshold", 80),
                    "detail": "Not declared in recorded parameters",
                }
            )

        for m in report["metrics"]:
            if _is_recorded(m):
                facts.append(
                    {
                        "state": "setting",
                        "label": _sanitize_plain(f"{t_prefix}{m['label']}", 80),
                        "detail": _sanitize_plain(_fmt_metric_detail(m), 280),
                    }
                )
            else:
                facts.append(
                    {
                        "state": "not_checked",
                        "label": _sanitize_plain(f"{t_prefix}{m['label']}", 80),
                        "detail": "Not recorded",
                    }
                )

        for item in report["not_recorded"]:
            if item["id"] in HARDWARE_SIGNAL_LABELS:
                facts.append(
                    {
                        "state": "not_checked",
                        "label": _sanitize_plain(f"{t_prefix}{item['label']}", 80),
                        "detail": "Not recorded",
                    }
                )

        min_h = _find_metric(report, "min_base_height")
        if min_h and _is_recorded(min_h) and min_h.get("comparison") == "below":
            any_fall = True
            any_finding = True
            t_val = min_h["threshold"]["value"]
            finding: dict[str, Any] = {
                "text": _sanitize_plain(
                    f"Minimum base height {min_h['value']:g} m fell below "
                    f"fall_base_height threshold ({t_val:g} m).",
                    280,
                ),
                "severity": "warning",
                "tier": "health_finding",
            }
            if min_h.get("time_s") is not None:
                finding["time"] = f"{min_h['time_s']:g} s"
            if multi:
                finding["trial"] = t_idx
            findings.append(finding)

        nfc = _find_metric(report, "non_foot_contacts")
        if nfc and _is_recorded(nfc) and isinstance(nfc["value"], int) and nfc["value"] > 0:
            any_finding = True
            finding = {
                "text": _sanitize_plain(
                    f"Observed {nfc['value']} non-foot contact events ({nfc.get('note', '')}).",
                    280,
                ),
                "severity": "notice",
                "tier": "health_finding",
            }
            if nfc.get("time_s") is not None:
                finding["time"] = f"{nfc['time_s']:g} s"
            if multi:
                finding["trial"] = t_idx
            findings.append(finding)

    facts = facts[:50]
    findings = findings[:50]

    summary_parts: list[str] = []
    detail_parts: list[str] = []
    for report in reports:
        t_idx = report["trial"]["index"]
        prefix = f"Trial {t_idx}: " if multi else ""
        min_h = _find_metric(report, "min_base_height")
        tilt = _find_metric(report, "peak_tilt_deg")
        gyro = _find_metric(report, "peak_gyro_rate")
        linvel = _find_metric(report, "peak_linear_velocity")
        jvel = _find_metric(report, "peak_joint_velocity")
        track = _find_metric(report, "peak_actuator_tracking_error")
        nfc = _find_metric(report, "non_foot_contacts")
        cov = _find_metric(report, "sample_coverage")
        end_h = _find_metric(report, "end_base_height")

        s_bits: list[str] = []
        if min_h and _is_recorded(min_h):
            if min_h.get("comparison") == "below":
                t_val = min_h["threshold"]["value"]
                s_bits.append(
                    f"Base height dropped to {min_h['value']:g} m at {min_h['time_s']:g} s "
                    f"(below {t_val:g} m threshold)"
                )
            elif min_h.get("comparison") == "above":
                t_val = min_h["threshold"]["value"]
                s_bits.append(
                    f"Min base height {min_h['value']:g} m at {min_h['time_s']:g} s "
                    f"(above {t_val:g} m threshold)"
                )
            else:
                s_bits.append(f"Min base height {min_h['value']:g} m at {min_h['time_s']:g} s")
        else:
            s_bits.append("Base height not recorded")

        if tilt and _is_recorded(tilt):
            s_bits.append(f"peak tilt {tilt['value']:g} deg")
        if nfc and _is_recorded(nfc) and isinstance(nfc["value"], int) and nfc["value"] > 0:
            s_bits.append(f"{nfc['value']} non-foot contacts")
        s_bits.append("hardware telemetry (torque, current, temperature, battery) not recorded")
        summary_parts.append(prefix + "; ".join(s_bits) + ".")

        d_bits: list[str] = [f"Source: {report['source']['label']}."]
        if cov and _is_recorded(cov):
            d_bits.append(f"Coverage: {cov['value']} samples ({cov.get('note', '')}).")
        for m in (min_h, tilt, gyro, linvel, jvel, track, nfc, end_h):
            if m is not None:
                d_bits.append(f"{m['label']}: {_fmt_metric_detail(m)}.")
        d_bits.append("Not checked (not recorded): torque, current, temperature, battery.")
        detail_parts.append(prefix + " ".join(d_bits))

    summary = _sanitize_plain(" ".join(summary_parts), 400)
    details = _sanitize_plain(" ".join(detail_parts), 2000)

    success_copy: str | None = None
    # Only claim posture stayed above the fall threshold when every trial
    # actually declared one and the recorded minimum was compared against it.
    threshold_checked = bool(reports) and all(
        report["threshold"]["value_m"] is not None
        and (_find_metric(report, "min_base_height") or {}).get("comparison") == "above"
        for report in reports
    )
    if not any_fall and not any_finding and threshold_checked:
        min_h0 = _find_metric(reports[0], "min_base_height")
        if min_h0 and _is_recorded(min_h0):
            success_copy = _sanitize_plain(
                "Recorded simulator posture remained above the fall threshold with no "
                "named non-foot contacts; hardware telemetry (torque, current, temperature, "
                "battery) was not recorded.",
                400,
            )

    return {
        "facts": facts,
        "findings": findings,
        "success_copy": success_copy,
        "summary": summary,
        "details": details,
    }


def render_health_markdown(reports: list[dict[str, Any]], *, advisory_mode: bool = True) -> str:
    """Render health.md summary and relative timeline image links."""
    if advisory_mode:
        intro = (
            "Advisory observations from recorded telemetry streams. "
            "Health does not grade the run or establish physical robot health."
        )
    else:
        intro = (
            "Graded observations from recorded telemetry streams. "
            "Health grades the recorded robot posture and can change the run verdict. "
            "It does not establish physical robot health."
        )
    lines: list[str] = [
        "# Health Observations",
        "",
        intro,
        "",
    ]
    for report in reports:
        trial = report["trial"]
        source = report["source"]
        threshold = report["threshold"]
        heading = f"## Trial {trial['index']}"
        if trial.get("name"):
            heading += f": {trial['name']}"
        lines.append(heading)
        lines.append("")
        lines.append(f"- **Source:** {source['label']}")
        if threshold["value_m"] is not None:
            lines.append(
                f"- **Fall-height threshold:** `{threshold['name']}` = "
                f"{threshold['value_m']:g} m (`{threshold['source']}`)"
            )
        else:
            lines.append(f"- **Fall-height threshold:** not declared (`{threshold['source']}`)")
        lines.append("")
        from .timeline import filename

        lines.append(
            f"[Recorded health timeline for trial {trial['index']}]({filename(trial['index'])}). See evaluator Outputs for the chart."
        )
        lines.append("")
        lines.append("| Metric | Status | Value | Time | Notes |")
        lines.append("| --- | --- | --- | --- | --- |")
        for m in report["metrics"]:
            status = m["status"]
            if status in RECORDED_STATUSES and m["value"] is not None:
                val = m["value"]
                unit = f" {m['unit']}" if m.get("unit") else ""
                val_str = f"{val:g}{unit}" if isinstance(val, float) else f"{val}{unit}"
            else:
                val_str = "not_checked"
            time_str = (
                f"{m['time_s']:g} s"
                if m.get("time_s") is not None and m["id"] != "sample_coverage"
                else "—"
            )
            note = m.get("note") or ""
            lines.append(f"| {m['label']} | {status} | {val_str} | {time_str} | {note} |")
        lines.append("")
        lines.append("### Not Recorded (`not_checked`)")
        lines.append("")
        for item in report["not_recorded"]:
            lines.append(
                f"- **{item['label']}** (`{item['id']}`, {item['source']}): {item['reason']}"
            )
        lines.append("")
    return "\n".join(lines)
