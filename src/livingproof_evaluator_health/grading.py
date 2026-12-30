# SPDX-License-Identifier: Apache-2.0
"""Graded robot Health verdicts (livingproof-evaluator-health#419).

Health grades the recorded robot posture by default:

- FAIL when, at any point in a trial, the base height drops below the robot's
  recorded fall base height, the body tilt exceeds the 45 degree upright tilt
  limit, or a named non-foot robot body touches a world surface that is not a
  walking surface (floor or ground), such as the coaming of the watertight
  doorway.
- INCONCLUSIVE when no failure is observed but the required posture data (base
  height and orientation) is missing, partial, stale, or has no declared fall
  threshold. Missing data is never a healthy PASS.
- PASS otherwise.

Named non-foot contact with a walking surface (for example a shin or calf
brushing the floor) stays an attention item and does not fail Health, and
neither do normal foot contacts or hardware telemetry that simulation does not
record (torque, current, temperature, battery). Host vitals never fail robot
Health.

The verdict travels in the result as scenario.verdict. That is the marker
livingproof-verifier reads for a grading: none evaluator that states a verdict:
such a result is recorded with its verdict and folded into the overall run
verdict, while a grading: none result that states no verdict stays advisory.
The shared result schema rejects a top-level verdict, and grading: robot is
reserved for the single Scenario evaluator of a run. Advisory mode is an
explicit opt-in (--advisory) that writes the previous advisory result.
"""

from __future__ import annotations

import itertools
from typing import Any

from .metrics import _finite, _pick_sensor
from .timeline import _tilt_degrees

MAX_TILT_DEG = 45.0
_TILT_TOLERANCE_DEG = 1e-9
# Posture samples are recorded every 20 ms. A gap longer than this leaves the
# posture between samples unobserved, so the trial cannot be graded PASS.
STALE_GAP_NS = 1_000_000_000

WALKING_SURFACE_PREFIXES = ("floor", "ground")
WORLD_PREFIXES = (
    "floor",
    "ground",
    "stair",
    "step",
    "ramp",
    "landing",
    "threshold",
    "coaming",
    "wall",
    "bump",
    "debris",
    "obstacle",
    "jamb",
    "platform",
)
_GAZEBO_GEOM_SUFFIX = "_geom_"
_FOOT_TOKENS = ("foot", "toe", "sole", "heel")

_GO1_FEET = frozenset({"FL", "FR", "RL", "RR"})
_G1_FEET = frozenset({"left_foot", "right_foot"})
_G1_FOOT_LINKS = frozenset({"left_ankle_roll_link", "right_ankle_roll_link"})
_T1_FEET = frozenset(
    {"left_foot", "right_foot"}
    | {f"{side}_foot_{n}" for side in ("left", "right") for n in range(1, 5)}
)
_T1_FOOT_LINKS = frozenset({"left_foot_link", "right_foot_link"})

POLICY = (
    "Health FAIL: base height below the recorded fall base height, body tilt above "
    f"{MAX_TILT_DEG:g} deg, or a named non-foot body touching a world surface other than "
    "a walking surface (floor or ground), at any point in the trial. Non-foot contact "
    "with a walking surface, foot contacts, host vitals and unrecorded hardware "
    "telemetry do not fail Health. Missing, partial or stale posture data is INCONCLUSIVE."
)


def _gazebo_base(name: str) -> str | None:
    base, sep, index = name.rpartition(_GAZEBO_GEOM_SUFFIX)
    return base if sep and index.isdigit() else None


def is_foot(name: str, robot: str | None) -> bool:
    base = _gazebo_base(name)
    if robot == "go1":
        return name in _GO1_FEET or (base is not None and base in _GO1_FEET)
    if robot == "g1":
        return name in _G1_FEET or (base is not None and base in _G1_FEET | _G1_FOOT_LINKS)
    if robot == "t1":
        return name in _T1_FEET or (base is not None and base in _T1_FOOT_LINKS)
    low = name.strip().lower()
    if low in {f.lower() for f in _GO1_FEET}:
        return True
    return any(token in low for token in _FOOT_TOKENS)


def _is_world(name: str) -> bool:
    low = name.strip().lower()
    return bool(low) and low.startswith(WORLD_PREFIXES)


def _robot_world_pair(a: str, b: str) -> tuple[str, str] | None:
    """(robot geom, world geom) for a robot-world contact, as the adapters pair them."""
    a_world, b_world = _is_world(a), _is_world(b)
    if a_world and not b_world:
        return b, a
    if b_world and not a_world:
        return a, b
    return None


def _is_walking_surface(surface: str) -> bool:
    return surface.strip().lower().startswith(WALKING_SURFACE_PREFIXES)


def _exceeds_tilt(tilt: float | None) -> bool:
    return tilt is not None and tilt > MAX_TILT_DEG + _TILT_TOLERANCE_DEG


def _pose(items: dict[str, Any]) -> tuple[float | None, float | None]:
    pose = items.get("base_pose")
    height = None
    tilt = None
    if isinstance(pose, dict):
        position = pose.get("position")
        if isinstance(position, dict):
            height = _finite(position.get("z"))
        tilt = _tilt_degrees(pose.get("orientation"))
    if tilt is None:
        sensors = items.get("sensors")
        if isinstance(sensors, dict):
            tilt = _tilt_degrees(_pick_sensor(sensors, "orientation"))
    return height, tilt


def _time_ns(snap: dict[str, Any]) -> int | None:
    value = snap.get("time_ns")
    if isinstance(value, str) and value.isdigit():
        return int(value)
    if type(value) is int:
        return value
    return None


def _seconds(time_ns: int | None) -> float | None:
    return None if time_ns is None else round(time_ns / 1e9, 3)


def grade_trial(
    report: dict[str, Any], samples: list[dict[str, Any]], robot: str | None
) -> dict[str, Any]:
    """Grade one trial from its health report and the recorded observation samples."""
    index = (report.get("trial") or {}).get("index", 1)
    threshold = (report.get("threshold") or {}).get("value_m")
    failures: list[dict[str, Any]] = []
    attention: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []

    heights: list[tuple[float, int | None]] = []
    tilts: list[tuple[float, int | None]] = []
    times: list[int] = []
    contacts_seen = False
    first_obstacle: dict[str, Any] | None = None
    walking_contacts: dict[str, dict[str, Any]] = {}

    for snap in samples:
        items = snap.get("items") if isinstance(snap.get("items"), dict) else {}
        time_ns = _time_ns(snap)
        if time_ns is not None:
            times.append(time_ns)
        height, tilt = _pose(items)
        if height is not None:
            heights.append((height, time_ns))
        if tilt is not None:
            tilts.append((tilt, time_ns))
        contacts = items.get("contacts")
        if not isinstance(contacts, list):
            continue
        contacts_seen = True
        unnamed_obstacle: list[str] = []
        for contact in contacts:
            if not isinstance(contact, dict):
                continue
            a, b = contact.get("geom_a"), contact.get("geom_b")
            if not isinstance(a, str) or not isinstance(b, str):
                continue
            pair = _robot_world_pair(a.strip(), b.strip())
            if pair is None:
                continue
            body, surface = pair
            if is_foot(body, robot):
                continue
            if _is_walking_surface(surface):
                if body:
                    walking_contacts.setdefault(
                        body, {"body": body, "surface": surface, "time_s": _seconds(time_ns)}
                    )
                continue
            if body == "":
                unnamed_obstacle.append(surface)
                continue
            if first_obstacle is None:
                first_obstacle = {
                    "item": "contacts",
                    "body": body,
                    "surface": surface,
                    "time_s": _seconds(time_ns),
                    "reason": f"non-foot body {body} touching world surface {surface}",
                }
        # MuJoCo records unnamed robot geoms as "": visual meshes included. As in the
        # robot adapters, an unnamed contact with a non-walking surface counts as a
        # non-foot contact only while the body is tipped past the upright tilt limit.
        if unnamed_obstacle and first_obstacle is None and _exceeds_tilt(tilt):
            first_obstacle = {
                "item": "contacts",
                "body": "unnamed",
                "surface": unnamed_obstacle[0],
                "time_s": _seconds(time_ns),
                "reason": (
                    f"unnamed body touching world surface {unnamed_obstacle[0]} while tipped "
                    f"past {MAX_TILT_DEG:g} deg"
                ),
            }

    if heights and threshold is not None:
        low, low_t = min(heights, key=lambda h: h[0])
        first = next(((h, t) for h, t in heights if h < threshold), None)
        if first is not None:
            failures.append(
                {
                    "item": "upright",
                    "kind": "fallen",
                    "value": round(first[0], 5),
                    "unit": "m",
                    "threshold": threshold,
                    "threshold_unit": "m",
                    "time_s": _seconds(first[1]),
                    "minimum": round(low, 5),
                    "minimum_time_s": _seconds(low_t),
                    "reason": (
                        f"base height {first[0]:.3f} m below the fall base height "
                        f"{threshold:g} m (fallen)"
                    ),
                }
            )
            checks.append(
                {
                    "item": "upright.fall",
                    "outcome": "failed",
                    "value_m": round(low, 5),
                    "threshold_m": threshold,
                }
            )
        else:
            checks.append(
                {
                    "item": "upright.fall",
                    "outcome": "passed",
                    "value_m": round(low, 5),
                    "threshold_m": threshold,
                }
            )
    else:
        checks.append(
            {
                "item": "upright.fall",
                "outcome": "not_checked",
                "reason": (
                    "base height not recorded" if not heights else "fall base height not declared"
                ),
            }
        )

    if tilts:
        peak, peak_t = max(tilts, key=lambda t: t[0])
        first = next(((v, t) for v, t in tilts if _exceeds_tilt(v)), None)
        if first is not None:
            failures.append(
                {
                    "item": "upright",
                    "kind": "tilted",
                    "value": round(first[0], 2),
                    "unit": "deg",
                    "threshold": MAX_TILT_DEG,
                    "threshold_unit": "deg",
                    "time_s": _seconds(first[1]),
                    "peak": round(peak, 2),
                    "peak_time_s": _seconds(peak_t),
                    "reason": (
                        f"body tilt {first[0]:.2f} deg above the maximum upright tilt "
                        f"{MAX_TILT_DEG:g} deg (tipped or fallen)"
                    ),
                }
            )
            checks.append(
                {
                    "item": "upright.tilt",
                    "outcome": "failed",
                    "peak_deg": round(peak, 2),
                    "limit_deg": MAX_TILT_DEG,
                }
            )
        else:
            checks.append(
                {
                    "item": "upright.tilt",
                    "outcome": "passed",
                    "peak_deg": round(peak, 2),
                    "limit_deg": MAX_TILT_DEG,
                }
            )
    else:
        checks.append(
            {"item": "upright.tilt", "outcome": "not_checked", "reason": "orientation not recorded"}
        )

    if first_obstacle is not None:
        failures.append({**first_obstacle, "kind": "non_foot_obstacle_contact"})
        checks.append(
            {
                "item": "contacts.non_foot_obstacle",
                "outcome": "failed",
                "body": first_obstacle["body"],
                "surface": first_obstacle["surface"],
                "time_s": first_obstacle["time_s"],
            }
        )
    elif contacts_seen:
        checks.append({"item": "contacts.non_foot_obstacle", "outcome": "passed"})
    else:
        checks.append(
            {
                "item": "contacts.non_foot_obstacle",
                "outcome": "not_checked",
                "reason": "contacts not recorded",
            }
        )
    for entry in walking_contacts.values():
        attention.append(
            {
                "item": "contacts",
                "kind": "non_foot_walking_surface_contact",
                **entry,
                "reason": (
                    f"non-foot body {entry['body']} touching walking surface {entry['surface']} "
                    "(attention, does not fail Health)"
                ),
            }
        )

    gaps = [b - a for a, b in itertools.pairwise(times)]
    max_gap = max(gaps) if gaps else 0
    missing: list[str] = []
    if not heights:
        missing.append("base height not recorded")
    elif threshold is None:
        missing.append("fall base height not declared")
    if not tilts:
        missing.append("orientation (tilt) not recorded")
    if max_gap > STALE_GAP_NS:
        missing.append(f"posture samples stale: largest gap {max_gap / 1e9:g} s")
    availability = report.get("availability") or {}
    signals = availability.get("signals") if isinstance(availability, dict) else None
    if isinstance(signals, dict):
        base = signals.get("base_pose")
        if isinstance(base, dict) and base.get("status") == "partial" and heights:
            missing.append("base height only partially recorded")

    if failures:
        verdict = "FAIL"
    elif missing:
        verdict = "INCONCLUSIVE"
    else:
        verdict = "PASS"
    failures.sort(key=lambda f: (f["time_s"] is None, f["time_s"] or 0))
    return {
        "trial": index,
        "verdict": verdict,
        "robot": robot,
        "failures": failures,
        "attention": attention,
        "checks": checks,
        "not_graded_reasons": missing if verdict != "FAIL" else [],
        "sample_count": len(samples),
    }


def overall(trials: list[dict[str, Any]]) -> str:
    verdicts = [t["verdict"] for t in trials]
    if not verdicts:
        return "INCONCLUSIVE"
    if "FAIL" in verdicts:
        return "FAIL"
    if "INCONCLUSIVE" in verdicts:
        return "INCONCLUSIVE"
    return "PASS"


def _fmt_time(time_s: float | None) -> str:
    return "an unrecorded time" if time_s is None else f"{time_s:g} s"


def summary_text(trials: list[dict[str, Any]], verdict: str) -> str:
    multi = len(trials) > 1
    parts = []
    for t in trials:
        prefix = f"Trial {t['trial']}: " if multi else ""
        if t["verdict"] == "FAIL":
            first = t["failures"][0]
            parts.append(f"{prefix}Health FAIL: {first['reason']} at {_fmt_time(first['time_s'])}.")
        elif t["verdict"] == "INCONCLUSIVE":
            parts.append(
                f"{prefix}Health INCONCLUSIVE: " + "; ".join(t["not_graded_reasons"]) + "."
            )
        else:
            parts.append(f"{prefix}Health PASS: recorded posture stayed upright.")
    text = " ".join(parts) or f"Health {verdict}."
    return text[:2000]


def apply_grading(result: dict[str, Any], grading: dict[str, Any]) -> dict[str, Any]:
    """Turn the advisory result into a graded result. Returns the advisory payload."""
    advisory = result.pop("advisory", None) or {}
    verdict = grading["verdict"]
    result["scenario"] = {"verdict": verdict, "summary": summary_text(grading["trials"], verdict)}
    descriptor = result.setdefault("descriptor", {})
    previous = list(descriptor.get("findings") or [])
    findings: list[dict[str, Any]] = []
    for t in grading["trials"]:
        for failure in t["failures"]:
            finding: dict[str, Any] = {
                "text": (f"Health FAIL: {failure['reason']}.")[:280],
                "severity": "failure",
                "tier": "verdict",
            }
            if failure.get("time_s") is not None:
                finding["time"] = f"{failure['time_s']:g} s"
            if len(grading["trials"]) > 1:
                finding["trial"] = t["trial"]
            findings.append(finding)
    if verdict == "INCONCLUSIVE":
        reasons = []
        multi = len(grading["trials"]) > 1
        for t in grading["trials"]:
            if t["verdict"] == "INCONCLUSIVE":
                prefix = f"Trial {t['trial']}: " if multi else ""
                detail = "; ".join(t["not_graded_reasons"]) or "required posture data not recorded"
                reasons.append(prefix + detail)
        findings.append(
            {
                "text": (
                    "Health INCONCLUSIVE: "
                    + ("; ".join(reasons) or "required posture data not recorded")
                    + "."
                )[:280],
                "severity": "warning",
                "tier": "verdict",
            }
        )
    findings.extend(previous)
    findings.sort(key=lambda f: f.get("tier") != "verdict")
    if findings:
        descriptor["findings"] = findings[:50]
    if verdict == "PASS":
        descriptor["success_copy"] = (
            "Recorded robot posture stayed above the fall base height and within the "
            f"{MAX_TILT_DEG:g} deg tilt limit, with no non-foot body touching a non-walking "
            "world surface."
        )
    else:
        descriptor.pop("success_copy", None)
    return advisory
