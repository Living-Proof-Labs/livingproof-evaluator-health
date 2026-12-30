# SPDX-License-Identifier: Apache-2.0
"""Graded robot Health verdicts (livingproof-evaluator-health#419, #425).

Health grades the recorded robot posture by default:

- FAIL when, at any point in a trial, the base height drops below the robot's
  recorded fall base height, the body tilt exceeds the 45 degree upright tilt
  limit, or a named non-foot robot body touches a non-walkable or unknown world
  surface (such as a wall, doorway coaming, threshold, obstacle, or an
  unclassified surface like a door panel).
- INCONCLUSIVE when no failure is observed but the required posture data (base
  height and orientation) is missing, partial, stale, or has no declared fall
  threshold. Missing data is never a healthy PASS.
- PASS otherwise.

World surfaces are classified from declared `world.json` geometry metadata
(`floor`, `step`, and `ramp` roles are walkable; `wall`, `obstacle`, `coaming`,
`threshold`, and any other role are obstacles). Name prefixes are used only when
no world geometry metadata is present. Any surface that is neither declared
walkable nor matched by a walkable fallback prefix is treated as an obstacle by
default so new obstacle geometry cannot be skipped silently.

Named non-foot contact with a walkable surface (for example a shin or calf
brushing the floor, a stair tread, a landing, or a ramp) stays an attention item
and does not fail Health, and neither do normal foot contacts or hardware
telemetry that simulation does not record (torque, current, temperature,
battery). Host vitals never fail robot Health.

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
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .dynamic import ROBOT_ADAPTER_NAMES, _robot_from_text
from .evaluate import (
    MAX_DOCUMENT_BYTES,
    ManifestContext,
    child,
    digest,
    invalid_constant,
    pairs,
    read,
    require,
    resolve_safe,
    sha,
)
from .metrics import _finite, _pick_sensor
from .timeline import _tilt_degrees

MAX_TILT_DEG = 45.0
_TILT_TOLERANCE_DEG = 1e-9
# Posture samples are recorded every 20 ms. A gap longer than this leaves the
# posture between samples unobserved, so the trial cannot be graded PASS.
STALE_GAP_NS = 1_000_000_000

WALKABLE_ROLES = frozenset({"floor", "step", "ramp"})
_MAX_STEPPED_RAMP_STEPS = 10_000

WALKING_SURFACE_PREFIXES = ("floor", "ground", "stair", "step", "landing", "ramp", "bump")
_WALKING_PREFIX_FORMS = WALKING_SURFACE_PREFIXES + tuple(
    f"{prefix}s" for prefix in WALKING_SURFACE_PREFIXES
)
_OBSTACLE_TOKENS = frozenset(
    {
        "barrier",
        "beam",
        "bollard",
        "coaming",
        "column",
        "curb",
        "debris",
        "door",
        "fence",
        "frame",
        "gate",
        "guard",
        "guardrail",
        "handrail",
        "jamb",
        "obstacle",
        "panel",
        "pillar",
        "post",
        "rail",
        "railing",
        "threshold",
        "wall",
    }
)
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
_TOKEN_SPLIT = re.compile(r"[_-]+")
_ROBOT_BODY_TOKENS = frozenset(
    {
        "arm",
        "back",
        "base",
        "body",
        "calf",
        "chassis",
        "chest",
        "collar",
        "elbow",
        "fl",
        "forearm",
        "fr",
        "hand",
        "head",
        "hip",
        "knee",
        "leg",
        "link",
        "neck",
        "pelvis",
        "rl",
        "rr",
        "shank",
        "shin",
        "shoulder",
        "thigh",
        "torso",
        "trunk",
        "upperarm",
        "waist",
        "wrist",
    }
)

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
    f"{MAX_TILT_DEG:g} deg, or a named non-foot body touching a non-walkable or unknown "
    "world surface (any surface not classified as floor, step or ramp), at any point in "
    "the trial. Non-foot contact with a walkable surface, foot contacts, host vitals and "
    "unrecorded hardware telemetry do not fail Health. Missing, partial or stale posture "
    "data is INCONCLUSIVE."
)


@dataclass(frozen=True)
class WorldSurfaces:
    """Walkable and obstacle surface names declared by a trial's world.json."""

    walkable: frozenset[str]
    obstacles: frozenset[str]
    source: str | None = None
    sha256: str | None = None


def world_surfaces_from_document(
    world_doc: dict[str, Any],
    *,
    source: str | None = None,
    sha256: str | None = None,
) -> WorldSurfaces | None:
    """Extract walkable and obstacle surface names from a parsed world.json object."""
    geometry = world_doc.get("geometry")
    if not isinstance(geometry, list) or not geometry:
        return None
    walkable: set[str] = set()
    obstacles: set[str] = set()
    total_steps = 0
    for item in geometry:
        if not isinstance(item, dict):
            continue
        raw_name = item.get("name")
        raw_role = item.get("role")
        if not isinstance(raw_name, str) or not isinstance(raw_role, str):
            continue
        name = raw_name.strip().lower()
        role = raw_role.strip().lower()
        if not name or not role:
            continue
        names = [name]
        if item.get("type") == "steps":
            steps = item.get("steps")
            if type(steps) is int and steps > 0:
                require(
                    steps <= _MAX_STEPPED_RAMP_STEPS,
                    f"World geometry {raw_name!r} exceeds maximum stepped-ramp step count",
                )
                total_steps += steps
                require(
                    total_steps <= _MAX_STEPPED_RAMP_STEPS,
                    "World geometry exceeds maximum stepped-ramp total step count",
                )
                names.extend(f"{name}-step-{idx}" for idx in range(1, steps + 1))
        if role in WALKABLE_ROLES:
            walkable.update(names)
        else:
            obstacles.update(names)
    if not walkable and not obstacles:
        return None
    # Fail safe if a geometry name is declared with both walkable and non-walkable roles.
    walkable.difference_update(obstacles)
    return WorldSurfaces(
        walkable=frozenset(walkable),
        obstacles=frozenset(obstacles),
        source=source,
        sha256=sha256,
    )


def _normalize_digest(value: Any, label: str) -> str | None:
    if value is None:
        return None
    require(isinstance(value, str), f"Invalid {label} SHA-256")
    normalized = value.strip().lower().removeprefix("sha256:").strip()
    require(sha(normalized), f"Invalid {label} SHA-256")
    return normalized


def _present(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


_ADAPTER_TO_ROBOT = {"lpl_go1": "go1", "lpl_g1": "g1", "lpl_t1": "t1"}
_KNOWN_ROBOTS = frozenset(_ADAPTER_TO_ROBOT.values())


def _normalize_robot(robot: str | None) -> str | None:
    if not isinstance(robot, str):
        return None
    key = robot.strip().lower()
    if not key:
        return None
    adapter = ROBOT_ADAPTER_NAMES.get(key)
    if adapter is not None:
        return _ADAPTER_TO_ROBOT.get(adapter, key)
    return _robot_from_text(key) or key


def load_world_surfaces(
    evidence: Path,
    manifest: dict[str, Any],
    *,
    context: ManifestContext | None = None,
) -> WorldSurfaces | None:
    """Load declared world surface metadata from the run directory beside evidence."""
    run_root = resolve_safe(evidence, evidence.name).parent
    rel_path = "world/world.json"
    expected_digests: list[tuple[str, str]] = []
    has_x_world = False

    manifest_world = manifest.get("world")
    if isinstance(manifest_world, dict):
        digest_hex = _normalize_digest(manifest_world.get("sha256"), "manifest world")
        if digest_hex is not None:
            expected_digests.append(("evidence manifest", digest_hex))

    run_candidate = run_root / "run.json"
    if _present(run_candidate):
        run_json_path = child(run_root, "run.json")
        run_bytes = read(run_json_path, MAX_DOCUMENT_BYTES)
        run_sha = digest(run_bytes)
        run_doc = json.loads(run_bytes, object_pairs_hook=pairs, parse_constant=invalid_constant)
        require(isinstance(run_doc, dict), "Expected JSON object: run.json")
        if context is not None:
            context.record_verified(run_json_path, run_sha, link_path=run_candidate)
        run_world = run_doc.get("world")
        if isinstance(run_world, dict):
            digest_hex = _normalize_digest(run_world.get("sha256"), "run.json world")
            if digest_hex is not None:
                expected_digests.append(("run.json", digest_hex))
        artifacts = run_doc.get("artifacts")
        if isinstance(artifacts, list):
            world_entries = [
                entry
                for entry in artifacts
                if isinstance(entry, dict) and entry.get("role") == "x-world"
            ]
            require(len(world_entries) <= 1, "Multiple x-world artifacts declared in run.json")
            if world_entries:
                has_x_world = True
                declared_path = world_entries[0].get("path")
                require(
                    isinstance(declared_path, str) and bool(declared_path.strip()),
                    "Invalid x-world artifact path in run.json",
                )
                rel_path = declared_path.strip()
                digest_hex = _normalize_digest(world_entries[0].get("sha256"), "x-world artifact")
                if digest_hex is not None:
                    expected_digests.append(("run.json x-world artifact", digest_hex))

    require(
        len({hex_digest for _, hex_digest in expected_digests}) <= 1,
        "World document SHA-256 mismatch between declarations",
    )
    world_declared = has_x_world or bool(expected_digests)
    world_candidate = run_root / rel_path
    world_path = child(run_root, rel_path)
    world_source = Path(rel_path).as_posix()
    if not _present(world_candidate):
        require(not world_declared, f"Declared world document is missing: {world_source}")
        return None
    world_bytes = read(world_path, MAX_DOCUMENT_BYTES)
    actual_sha = digest(world_bytes)
    for label, expected in expected_digests:
        require(
            actual_sha == expected,
            f"World document SHA-256 mismatch against {label}",
        )
    world_doc = json.loads(world_bytes, object_pairs_hook=pairs, parse_constant=invalid_constant)
    require(isinstance(world_doc, dict), f"Expected JSON object: {world_path.name}")
    if context is not None:
        context.record_verified(world_path, actual_sha, link_path=world_candidate)
    return world_surfaces_from_document(world_doc, source=world_source, sha256=actual_sha)


def _gazebo_base(name: str) -> str | None:
    base, sep, index = name.rpartition(_GAZEBO_GEOM_SUFFIX)
    return base if sep and index.isdigit() else None


def _has_obstacle_token(tokens: list[str]) -> bool:
    for tok in tokens:
        base = tok.rstrip("0123456789")
        if tok in _OBSTACLE_TOKENS or base in _OBSTACLE_TOKENS:
            return True
        if base.endswith("s") and base[:-1] in _OBSTACLE_TOKENS:
            return True
    return False


def is_foot(name: str, robot: str | None) -> bool:
    base = _gazebo_base(name)
    normalized = _normalize_robot(robot)
    if normalized == "go1":
        return name in _GO1_FEET or (base is not None and base in _GO1_FEET)
    if normalized == "g1":
        return name in _G1_FEET or (base is not None and base in _G1_FEET | _G1_FOOT_LINKS)
    if normalized == "t1":
        return name in _T1_FEET | _T1_FOOT_LINKS or (base is not None and base in _T1_FOOT_LINKS)
    low = name.strip().lower()
    if low in {f.lower() for f in _GO1_FEET}:
        return True
    tokens = [tok for tok in _TOKEN_SPLIT.split(low) if tok]
    if _has_obstacle_token(tokens):
        return False
    return any(tok in _FOOT_TOKENS for tok in tokens)


def _looks_like_robot_body(name: str) -> bool:
    if _gazebo_base(name) is not None:
        return True
    tokens = [tok for tok in _TOKEN_SPLIT.split(name.strip().lower()) if tok]
    if _has_obstacle_token(tokens):
        return False
    return any(tok in _ROBOT_BODY_TOKENS for tok in tokens)


def _matches_prefix(name: str, prefixes: tuple[str, ...]) -> bool:
    for prefix in prefixes:
        if name == prefix:
            return True
        if name.startswith(prefix):
            nxt = name[len(prefix)]
            if nxt in ("-", "_") or nxt.isdigit():
                return True
    return False


def _classify_surface(name: str, world_surfaces: WorldSurfaces | None) -> str | None:
    low = name.strip().lower()
    if not low:
        return None
    if world_surfaces is not None:
        if low in world_surfaces.walkable:
            return "declared-walkable"
        if low in world_surfaces.obstacles:
            return "declared-obstacle"
        return None
    if _matches_prefix(low, _WALKING_PREFIX_FORMS):
        tokens = [tok for tok in _TOKEN_SPLIT.split(low) if tok]
        if _has_obstacle_token(tokens):
            return "prefix-obstacle"
        return "prefix-walkable"
    if _matches_prefix(low, WORLD_PREFIXES):
        return "prefix-obstacle"
    return None


def _classify_contact(
    a: str,
    b: str,
    robot: str | None,
    world_surfaces: WorldSurfaces | None,
) -> tuple[str, str, str] | None:
    """Return (robot geom, world surface, classification) or None when not a robot-world contact."""
    a_kind = _classify_surface(a, world_surfaces)
    b_kind = _classify_surface(b, world_surfaces)
    if a_kind is not None and b_kind is None:
        return b, a, a_kind
    if b_kind is not None and a_kind is None:
        return a, b, b_kind
    if a_kind is not None and b_kind is not None:
        return None
    # Neither side matches declared world metadata or fallback prefixes. Simulators
    # emit only robot-world pairs, so treat unclassified surfaces as obstacles by default.
    if not a and not b:
        return None
    if not a:
        return "", b, "unknown"
    if not b:
        return "", a, "unknown"
    a_foot = is_foot(a, robot)
    b_foot = is_foot(b, robot)
    if a_foot and b_foot:
        return None
    known_robot = _normalize_robot(robot) in _KNOWN_ROBOTS
    a_robot = _looks_like_robot_body(a)
    b_robot = _looks_like_robot_body(b)
    # For unknown robots, a token-matched surface such as toe-rail touching a known
    # non-foot body (e.g. left_shin) must not be skipped as a foot contact.
    if a_foot and (known_robot or not b_robot):
        return a, b, "unknown"
    if b_foot and (known_robot or not a_robot):
        return b, a, "unknown"
    a_gz = _gazebo_base(a) is not None
    b_gz = _gazebo_base(b) is not None
    if b_gz and not a_gz:
        return b, a, "unknown"
    if a_gz and not b_gz:
        return a, b, "unknown"
    if b_robot and not a_robot:
        return b, a, "unknown"
    return a, b, "unknown"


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
    report: dict[str, Any],
    samples: list[dict[str, Any]],
    robot: str | None,
    *,
    world_surfaces: WorldSurfaces | None = None,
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
        unnamed_obstacle: list[tuple[str, str]] = []
        for contact in contacts:
            if not isinstance(contact, dict):
                continue
            a, b = contact.get("geom_a"), contact.get("geom_b")
            if not isinstance(a, str) or not isinstance(b, str):
                continue
            classified = _classify_contact(a.strip(), b.strip(), robot, world_surfaces)
            if classified is None:
                continue
            body, surface, kind = classified
            if is_foot(body, robot):
                continue
            if kind in ("declared-walkable", "prefix-walkable"):
                if body:
                    walking_contacts.setdefault(
                        body,
                        {
                            "body": body,
                            "surface": surface,
                            "time_s": _seconds(time_ns),
                            "classification": kind,
                        },
                    )
                continue
            if body == "":
                unnamed_obstacle.append((surface, kind))
                continue
            if first_obstacle is None:
                surface_label = (
                    "unclassified world surface" if kind == "unknown" else "world surface"
                )
                first_obstacle = {
                    "item": "contacts",
                    "body": body,
                    "surface": surface,
                    "time_s": _seconds(time_ns),
                    "classification": kind,
                    "reason": f"non-foot body {body} touching {surface_label} {surface}",
                }
        # MuJoCo records unnamed robot geoms as "": visual meshes included. As in the
        # robot adapters, an unnamed contact with a non-walkable surface counts as a
        # non-foot contact only while the body is tipped past the upright tilt limit.
        if unnamed_obstacle and first_obstacle is None and _exceeds_tilt(tilt):
            surface, kind = unnamed_obstacle[0]
            surface_label = "unclassified world surface" if kind == "unknown" else "world surface"
            first_obstacle = {
                "item": "contacts",
                "body": "unnamed",
                "surface": surface,
                "time_s": _seconds(time_ns),
                "classification": kind,
                "reason": (
                    f"unnamed body touching {surface_label} {surface} while tipped "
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
    surface_classification: dict[str, Any] = {
        "source": "world-metadata" if world_surfaces is not None else "prefix-fallback",
    }
    if world_surfaces is not None:
        if world_surfaces.source:
            surface_classification["world_path"] = world_surfaces.source
        if world_surfaces.sha256:
            surface_classification["world_sha256"] = world_surfaces.sha256
    return {
        "trial": index,
        "verdict": verdict,
        "robot": robot,
        "failures": failures,
        "attention": attention,
        "checks": checks,
        "not_graded_reasons": missing if verdict != "FAIL" else [],
        "sample_count": len(samples),
        "surface_classification": surface_classification,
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
            f"{MAX_TILT_DEG:g} deg tilt limit, with no non-foot body touching a non-walkable "
            "or unknown world surface."
        )
    else:
        descriptor.pop("success_copy", None)
    return advisory
