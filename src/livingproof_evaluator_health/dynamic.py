# SPDX-License-Identifier: Apache-2.0
"""Dynamic robot-adapter health items and host vitals (livingproof-evaluator-health#319).

Phase 2 of the Health epic. The evaluator discovers the health adapter registered
by the robot recorded in the run under the livingproof.health_adapters
entry-point group, and always runs the built-in host-vitals adapter, both
through livingproof-health>=1.8.0. Every recorded observation is replayed
through the same adapter path, and the replayable livingproof-health/1
snapshots are written to {result_dir}.

health.json gains one additive top-level object, dynamic_health. Every field
the released livingproof-reporter 5.15.0 Health panel reads (format, trials and
each trial's source, threshold, metrics, not_recorded ...) is left unchanged.

Health stays advisory: grading "none", participation "advisory". Nothing here
produces or changes a Scenario or Run verdict. Missing data is never healthy: a
missing robot adapter is reported as no robot-specific coverage, and absent,
stale or partial signals keep the adapter statuses unknown, not_checked, stale
or partial.
"""

from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy
from pathlib import Path
from typing import Any

from livingproof_health.adapters import (
    ADAPTER_CONTRACT,
    ENTRY_POINT_GROUP,
    HOST_VITALS_ADAPTER,
    HealthObservation,
    available_health_adapters,
    health_snapshot,
    load_health_adapter,
    snapshot_clock,
)
from livingproof_health.host_vitals import host_health_path, read_host_health
from livingproof_health.recording import read_mcap
from livingproof_health.snapshots import Replay, snapshot_from_wire

DYNAMIC_FORMAT = "livingproof-evaluator-health-dynamic/1"
SNAPSHOT_FORMAT = "livingproof-health/1"
GRADING = "none"
PARTICIPATION = "advisory"
# Default since #419: Health grades the recorded robot posture. grading stays
# "none" because grading "robot" is reserved for the run's single Scenario
# evaluator; the verdict itself is stated in the result (scenario.verdict).
GRADED_PARTICIPATION = "grading"
ADVISORY_MODE = False


def participation_fields(advisory_mode: bool) -> dict:
    if advisory_mode:
        return {"advisory": True, "grading": GRADING, "participation": PARTICIPATION}
    return {"advisory": False, "grading": GRADING, "participation": GRADED_PARTICIPATION}


MAX_CONTEXT_BYTES = 4 << 20

# Robot identity -> health adapter entry-point name. The reference Unitree G1
# adapter (livingproof-unitree-g1#267) registers as lpl_g1; Go1 and T1 follow the
# same lpl_<robot> convention. A robot package that registers under its plain
# robot name (g1) is also found.
ROBOT_ADAPTER_NAMES = {
    "g1": "lpl_g1",
    "unitree-g1": "lpl_g1",
    "unitree_g1": "lpl_g1",
    "go1": "lpl_go1",
    "unitree-go1": "lpl_go1",
    "unitree_go1": "lpl_go1",
    "t1": "lpl_t1",
    "booster-t1": "lpl_t1",
    "booster_t1": "lpl_t1",
}
DISTRIBUTION_ROBOTS = {
    "livingproof-unitree-g1": "g1",
    "livingproof-unitree-go1": "go1",
    "livingproof-booster-t1": "t1",
}
_ROBOT_TOKEN = re.compile(r"(?:^|[-_\s/])(g1|go1|t1)(?:[-_\s/]|$)")
_SOURCE_LABEL = {
    "run.json": "run.json provenance.robot",
    "run-manifest.json": "run-manifest.json robot",
    "evidence-manifest": "evidence manifest",
    "trial": "trial name",
}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_json(path: Path) -> Any:
    try:
        if not path.is_file() or path.stat().st_size > MAX_CONTEXT_BYTES:
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _run_root(evidence: Path) -> Path:
    """The run directory: the parent of evidence-manifest in current runs."""
    return evidence.resolve().parent


def _cite(role: str, path: Path, root: Path) -> dict[str, str] | None:
    try:
        if not path.is_file():
            return None
        data = path.read_bytes()
    except OSError:
        return None
    try:
        uri = path.resolve().relative_to(root).as_posix()
    except ValueError:
        uri = path.name
    return {"role": role, "uri": uri, "sha256": _sha256(data)}


def _robot_from_text(value: str | None) -> str | None:
    if value is None:
        return None
    match = _ROBOT_TOKEN.search(value.lower())
    return match.group(1) if match else None


def _named(value: Any) -> str | None:
    if isinstance(value, dict):
        return _text(value.get("name")) or _text(value.get("id"))
    return _text(value)


def run_context(evidence: Path, manifest: dict[str, Any], trial_name: str | None) -> dict[str, Any]:
    """Collect robot identity and scenario/behavior context for the recorded run.

    Sources, in priority order: run.json beside the evidence manifest directory,
    run-manifest.json inside it, the evidence manifest, and the trial name.
    """
    root = _run_root(evidence)
    run_json_path = root / "run.json"
    run_manifest_path = evidence / "run-manifest.json"
    run_json = _read_json(run_json_path)
    run_manifest = _read_json(run_manifest_path)
    run_json = run_json if isinstance(run_json, dict) else None
    run_manifest = run_manifest if isinstance(run_manifest, dict) else None
    provenance = run_json.get("provenance") if run_json else None
    provenance = provenance if isinstance(provenance, dict) else {}

    robot: str | None = None
    robot_source: str | None = None
    distribution: str | None = None
    recorded = provenance.get("robot")
    if isinstance(recorded, dict):
        distribution = _text(recorded.get("distribution"))
    robot = _named(recorded)
    if robot is None and distribution in DISTRIBUTION_ROBOTS:
        robot = DISTRIBUTION_ROBOTS[distribution]
    if robot is None and run_json is not None:
        robot = _named(run_json.get("robot"))
    if robot is not None:
        robot_source = "run.json"
    if robot is None and run_manifest is not None:
        robot = _named(run_manifest.get("robot"))
        if robot is not None:
            robot_source = "run-manifest.json"
    if robot is None:
        robot = _named(manifest.get("robot")) or _robot_from_text(_text(manifest.get("run_id")))
        if robot is not None:
            robot_source = "evidence-manifest"
    if robot is None:
        robot = _robot_from_text(trial_name) or _robot_from_text(_text(manifest.get("id")))
        if robot is not None:
            robot_source = "trial"

    behavior: dict[str, Any] = {}
    scenario = run_json.get("scenario") if run_json else None
    if isinstance(scenario, dict) and _text(scenario.get("id")):
        sid, version = _text(scenario.get("id")), _text(scenario.get("version"))
        behavior["scenario"] = f"{sid}@{version}" if version else sid
    if "scenario" not in behavior and _text(manifest.get("scenario")):
        behavior["scenario"] = _text(manifest.get("scenario"))
    if "scenario" not in behavior and run_manifest and _text(run_manifest.get("scenario")):
        behavior["scenario"] = _text(run_manifest.get("scenario"))

    for source in (
        manifest.get("configuration"),
        run_manifest.get("configuration") if run_manifest else None,
        run_json.get("configuration") if run_json else None,
    ):
        configuration = _named(source)
        if configuration:
            behavior["configuration"] = configuration
            break

    trial = manifest.get("trial")
    if isinstance(trial, dict):
        if _text(trial.get("name")):
            behavior["trial"] = _text(trial.get("name"))
        if _text(trial.get("outcome")):
            behavior["trial_outcome"] = _text(trial.get("outcome"))
    if "trial" not in behavior and run_json and isinstance(run_json.get("trial"), dict):
        name = _text(run_json["trial"].get("name"))
        if name:
            behavior["trial"] = name
    if "trial" not in behavior and trial_name:
        behavior["trial"] = trial_name

    world = manifest.get("world")
    if not isinstance(world, dict) and run_json is not None:
        world = run_json.get("world")
    if isinstance(world, dict) and _text(world.get("id")):
        behavior["world"] = _text(world.get("id"))

    simulator = _named(provenance.get("simulator"))
    if simulator is None and run_manifest is not None:
        simulator = _named(run_manifest.get("simulator")) or (
            _text(run_manifest["simulator"].get("engine"))
            if isinstance(run_manifest.get("simulator"), dict)
            else None
        )
    if simulator is None:
        sim = manifest.get("simulator")
        simulator = _text(sim.get("engine")) if isinstance(sim, dict) else _text(sim)
    if simulator is None:
        for candidate in (trial_name, manifest.get("id"), manifest.get("run_id")):
            low = candidate.lower() if isinstance(candidate, str) else ""
            if "mujoco" in low or "gazebo" in low:
                simulator = "mujoco" if "mujoco" in low else "gazebo"
                break
    if simulator:
        behavior["simulator"] = simulator
    if robot:
        behavior["robot"] = robot

    sources = []
    for role, path in (
        ("run-record", run_json_path),
        ("run-manifest", run_manifest_path),
        ("evidence-manifest", evidence / "manifest.json"),
    ):
        cite = _cite(role, path, root)
        if cite is not None:
            sources.append(cite)

    return {
        "robot": robot,
        "robot_source": robot_source,
        "robot_distribution": distribution,
        "behavior": behavior or None,
        "context_sources": sources,
    }


def adapter_candidates(robot: str | None) -> list[str]:
    if robot is None:
        return []
    key = robot.strip().lower()
    names = []
    mapped = ROBOT_ADAPTER_NAMES.get(key)
    if mapped:
        names.append(mapped)
    if key not in names:
        names.append(key)
    short = _robot_from_text(key)
    if short and f"lpl_{short}" not in names:
        names.append(f"lpl_{short}")
    return names


class _RunCache:
    """Per-run memo of discovery and file reads shared by every trial.

    Entry-point discovery scans installed distribution metadata, which is far
    too expensive to repeat for every trial of a large multi-trial manifest.
    """

    def __init__(self):
        registered_all = available_health_adapters()
        self.registered = [name for name in registered_all if name != HOST_VITALS_ADAPTER]
        self._registered_set = set(registered_all)
        self._lookups: dict[str, Any] = {}
        self._contexts: dict[str | None, dict[str, Any]] = {}

    def lookup(self, name: str):
        if name not in self._lookups:
            self._lookups[name] = load_health_adapter(name)
        return self._lookups[name]

    def select(self, robot: str | None) -> tuple[str | None, Any]:
        candidates = adapter_candidates(robot)
        if not candidates:
            return None, None
        for name in candidates:
            if name in self._registered_set:
                return name, self.lookup(name)
        return candidates[0], self.lookup(candidates[0])

    def context(self, evidence, manifest, trial_name):
        if trial_name not in self._contexts:
            self._contexts[trial_name] = run_context(evidence, manifest, trial_name)
        return self._contexts[trial_name]


def _observation_dir(evidence: Path, media: Path | None) -> Path | None:
    root = _run_root(evidence)
    for candidate in (root / "observation", evidence / "observation"):
        if candidate.is_dir():
            return candidate
    if media is not None and media.is_dir():
        return media
    # Point at the expected location so a missing file is reported as not found.
    return root / "observation"


def _find_stream(evidence: Path, media: Path | None, filename: str) -> Path | None:
    from .evaluate import _find_observation_mcap

    found = _find_observation_mcap(evidence, media, filename)
    if found is not None:
        return found
    if media is not None:
        # Legacy media layout: media/mcap/trial-01.mcap (+ trial-01.robot.mcap).
        name = "trial-01.mcap" if filename == "sim-observations.mcap" else "trial-01.robot.mcap"
        legacy = media / "mcap" / name
        if legacy.is_file():
            return legacy.resolve()
    return None


def _replay_samples(evidence: Path, media: Path | None, trial_doc, disabled: bool):
    """Return (samples, origin, stream evidence citations, missing reason)."""
    root = _run_root(evidence)
    if disabled:
        return [], None, [], "recording disabled"
    sim = _find_stream(evidence, media, "sim-observations.mcap")
    rob = _find_stream(evidence, media, "observations.mcap")
    cites = []
    for role, path in (("recording", sim), ("robot-recording", rob)):
        if path is not None:
            cite = _cite(role, path, root)
            if cite is not None:
                cites.append(cite)
    errors = []
    for origin, path in (("simulator", sim), ("robot", rob)):
        if path is None:
            continue
        try:
            samples = list(read_mcap(path, topic=None))
        except Exception as exc:  # noqa: BLE001 - unreadable stream: missing data, not health
            errors.append(f"{path.name} unreadable: {type(exc).__name__}")
            continue
        if samples:
            return samples, origin, cites, None
    if isinstance(trial_doc, dict):
        from .metrics import _snapshots_from_trial_json

        samples = []
        for wire in _snapshots_from_trial_json(trial_doc):
            try:
                samples.append(snapshot_from_wire(wire))
            except (ValueError, KeyError, TypeError):
                continue
        if samples:
            return samples, "simulator", cites, None
    reason = "; ".join(errors) if errors else "no recorded observation snapshots"
    return [], None, cites, reason


def _host_evidence(observation_dir: Path | None, root: Path) -> dict[str, Any]:
    if observation_dir is None:
        return {"status": "unknown", "reason": "no observation directory", "evidence": None}
    path = host_health_path(observation_dir)
    doc, error = read_host_health(path)
    cite = _cite("host-health", path, root)
    try:
        uri = path.resolve().relative_to(root).as_posix()
    except ValueError:
        uri = path.name
    if error is not None:
        return {"status": "unknown", "reason": error, "path": uri, "evidence": cite}
    samples = doc.get("samples") or []
    return {
        "status": "recorded" if samples else "unknown",
        "reason": None if samples else "host-health.json contains no samples",
        "path": uri,
        "format": doc.get("format"),
        "clock": doc.get("clock"),
        "sample_count": len(samples),
        "evidence": cite,
    }


def _attach_evidence(snapshot: dict[str, Any], evidence_by_adapter: dict[str, list]) -> None:
    items = snapshot.get("items")
    if not isinstance(items, dict):
        return
    for name, refs in evidence_by_adapter.items():
        group = items.get(f"health/{name}")
        if isinstance(group, dict):
            for item in group.values():
                if isinstance(item, dict):
                    item["evidence"] = [dict(ref) for ref in refs]


def _named_items(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    named = []
    items = snapshot.get("items") if isinstance(snapshot.get("items"), dict) else {}
    for key in sorted(items):
        if not key.startswith("health/") or not isinstance(items[key], dict):
            continue
        adapter = key[len("health/") :]
        for item_id in sorted(items[key]):
            item = items[key][item_id]
            if isinstance(item, dict):
                named.append({"adapter": adapter, **item})
    return named


def _status_counts(named: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in named:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    return dict(sorted(counts.items()))


def evaluate_dynamic(
    *,
    evidence: Path,
    media: Path | None,
    manifest: dict[str, Any],
    reports: list[dict[str, Any]],
    trial_doc: Any = None,
    disabled: bool = False,
) -> tuple[dict[str, Any], list[tuple[str, bytes]]]:
    """Evaluate robot and host-vitals adapters over the recorded observations.

    Returns the dynamic_health object for health.json and the replayable
    snapshot files [(filename, bytes)] to write into {result_dir}.
    """
    root = _run_root(evidence)
    observation_dir = _observation_dir(evidence, media)
    samples, origin, stream_cites, missing_reason = _replay_samples(
        evidence, media, trial_doc, disabled
    )
    host = _host_evidence(observation_dir, root)
    host_refs = [host["evidence"]] if host.get("evidence") else []

    trials = []
    files: list[tuple[str, bytes]] = []
    multi = len(reports) > 1
    cache = _RunCache()
    host_lookup = cache.lookup(HOST_VITALS_ADAPTER)
    # Trials that share a trial name share the run context, adapters, samples
    # and host vitals, so their dynamic result and snapshot bytes are identical.
    # Compute each distinct trial name once and reuse it (large multi-trial
    # manifests repeat the same recording thousands of times).
    computed: dict[str | None, tuple[dict[str, Any], bytes, int]] = {}
    for report in reports:
        trial = report.get("trial") if isinstance(report.get("trial"), dict) else {}
        index = trial.get("index", 1)
        trial_name = _text(trial.get("name")) or _text(report.get("name"))
        filename = f"health-snapshots-trial-{index}.json" if multi else "health-snapshots.json"
        if trial_name in computed:
            template, snapshot_bytes, _snapshot_count = computed[trial_name]
            files.append((filename, snapshot_bytes))
            # Only the trial index and snapshot file name differ between trials
            # with the same name; share the remaining read-only values.
            entry = dict(template)
            entry["trial"] = index
            entry["snapshots"] = dict(template["snapshots"], uri=filename)
            trials.append(entry)
            continue
        context = cache.context(evidence, manifest, trial_name)
        behavior = context["behavior"]
        robot = context["robot"]
        adapter_name, lookup = cache.select(robot)

        lookups: dict[str, Any] = {}
        evidence_by_adapter: dict[str, list] = {}
        if adapter_name is not None:
            lookups[adapter_name] = lookup
            evidence_by_adapter[adapter_name] = list(stream_cites)
        lookups[HOST_VITALS_ADAPTER] = host_lookup
        evidence_by_adapter[HOST_VITALS_ADAPTER] = host_refs

        evaluated = []
        replay_samples = samples if samples else [{"time_ns": 0}]
        for sample in replay_samples:
            observation = HealthObservation(
                time_ns=sample["time_ns"],
                snapshot=sample if samples else None,
                observation_dir=observation_dir,
                behavior=behavior,
                origin=origin,
                clock=snapshot_clock(sample) if samples else None,
            )
            snap = health_snapshot(observation, lookups)
            _attach_evidence(snap, evidence_by_adapter)
            evaluated.append(snap)

        snapshot_bytes = Replay(evaluated).to_json().encode("utf-8")
        filename = f"health-snapshots-trial-{index}.json" if multi else "health-snapshots.json"
        files.append((filename, snapshot_bytes))

        latest = evaluated[-1]
        named = _named_items(latest)
        summary = latest.get("health_adapters", {}).get("adapters", {})

        if robot is None:
            robot_coverage: dict[str, Any] = {
                "adapter": None,
                "coverage": "none",
                "status": "not_checked",
                "reason": (
                    "robot recorded in the run could not be identified; "
                    "no robot-specific coverage (not healthy)"
                ),
            }
        elif lookup is None or lookup.adapter is None:
            reason = lookup.reason if lookup is not None else f"no health adapter for {robot!r}"
            robot_coverage = {
                "adapter": adapter_name,
                "coverage": "none",
                "status": "not_checked",
                "reason": f"{reason}; no robot-specific coverage (not healthy)",
                "candidates": adapter_candidates(robot),
            }
        else:
            entry = summary.get(adapter_name, {})
            declared = list(lookup.declared_items)
            robot_coverage = {
                "adapter": adapter_name,
                "coverage": entry.get("coverage", "none"),
                "status": "checked",
                "reason": entry.get("reason"),
                "declared_items": [item.id for item in declared],
                "real_robot_only_items": [item.id for item in declared if item.real_robot_only],
            }
            if lookup.distribution:
                robot_coverage["distribution"] = lookup.distribution
        robot_coverage["robot"] = robot
        robot_coverage["robot_source"] = _SOURCE_LABEL.get(context["robot_source"] or "")
        if context["robot_distribution"]:
            robot_coverage["robot_distribution"] = context["robot_distribution"]
        robot_coverage["registered_adapters"] = list(cache.registered)

        host_entry = summary.get(HOST_VITALS_ADAPTER, {})
        adapters = {
            "robot": robot_coverage,
            HOST_VITALS_ADAPTER: {
                "adapter": HOST_VITALS_ADAPTER,
                "coverage": host_entry.get("coverage", "none"),
                "reason": host_entry.get("reason") or host.get("reason"),
                "host_health": host,
            },
        }

        if samples:
            observation_status: dict[str, Any] = {
                "status": "replayed",
                "origin": origin,
                "snapshot_count": len(evaluated),
            }
        else:
            observation_status = {
                "status": "not_checked",
                "reason": missing_reason,
                "snapshot_count": 0,
            }

        trials.append(
            {
                "trial": index,
                "behavior": behavior,
                "context_sources": context["context_sources"],
                "observations": observation_status,
                "adapters": adapters,
                "items": named,
                "status_counts": _status_counts(named),
                "evaluated_at_ns": str(latest["time_ns"]),
                "snapshots": {
                    "uri": filename,
                    "format": SNAPSHOT_FORMAT,
                    "sha256": _sha256(snapshot_bytes),
                    "count": len(evaluated),
                },
            }
        )

        computed[trial_name] = (
            deepcopy(trials[-1]),
            snapshot_bytes,
            len(evaluated),
        )

    dynamic = {
        "format": DYNAMIC_FORMAT,
        "contract": ADAPTER_CONTRACT,
        "entry_point_group": ENTRY_POINT_GROUP,
        **participation_fields(ADVISORY_MODE),
        "trials": trials,
    }
    return dynamic, files


def unavailable_dynamic(reports: list[dict[str, Any]], reason: str) -> dict[str, Any]:
    """dynamic_health when adapter evaluation itself failed: everything not checked."""
    return {
        "format": DYNAMIC_FORMAT,
        "contract": ADAPTER_CONTRACT,
        "entry_point_group": ENTRY_POINT_GROUP,
        **participation_fields(ADVISORY_MODE),
        "trials": [
            {
                "trial": (r.get("trial") or {}).get("index", 1) if isinstance(r, dict) else 1,
                "behavior": None,
                "observations": {"status": "not_checked", "reason": reason, "snapshot_count": 0},
                "adapters": {
                    "robot": {
                        "coverage": "none",
                        "status": "not_checked",
                        "reason": f"dynamic health evaluation failed: {reason}; not healthy",
                    },
                    HOST_VITALS_ADAPTER: {
                        "adapter": HOST_VITALS_ADAPTER,
                        "coverage": "none",
                        "reason": f"dynamic health evaluation failed: {reason}",
                    },
                },
                "items": [],
                "status_counts": {},
            }
            for r in reports
        ],
    }
