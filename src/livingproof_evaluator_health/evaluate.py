# SPDX-License-Identifier: Apache-2.0
"""Recorded observations only: no health policy, scores, or hardware inference."""

import hashlib
import json
import re
import stat
import tempfile
import tomllib
from functools import cached_property
from importlib.metadata import distribution, version
from pathlib import Path

from livingproof_health.bounds import Limits, records
from livingproof_health.recording import read_mcap
from livingproof_health.snapshots import snapshot_to_wire
from mcap.records import Channel, Message, Schema, Statistics

from .identity import PACKAGE
from .observations import validate_observation
from .structure import validate_sections

HEALTH_PACKAGE = "livingproof-health"
LIMITS = Limits()
MAX_DOCUMENT_BYTES = 4 << 20
SIM_OBSERVATION_FILENAME = "sim-observations.mcap"
ROBOT_OBSERVATION_FILENAME = "observations.mcap"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def _health_provenance():
    """Record the installed livingproof-health version and locked wheel digest when available."""
    installed = version(HEALTH_PACKAGE)
    lock = Path(__file__).with_name("runtime-lock.toml")
    if not lock.is_file():
        evaluator = distribution(PACKAGE)
        origin = json.loads(evaluator.read_text("direct_url.json") or "{}")
        if origin.get("dir_info", {}).get("editable") is True:
            lock = Path(__file__).resolve().parents[2] / "uv.lock"
        else:
            return installed, None
    if not lock.is_file():
        return installed, None
    packages = tomllib.loads(lock.read_text(encoding="utf-8"))["package"]
    matches = [pkg for pkg in packages if pkg["name"] == HEALTH_PACKAGE]
    if len(matches) != 1 or matches[0]["version"] != installed:
        return installed, None
    wheels = matches[0].get("wheels", [])
    if len(wheels) != 1:
        return installed, None
    wheel_hash = wheels[0]["hash"].removeprefix("sha256:")
    if wheels[0]["hash"] != f"sha256:{wheel_hash}" or not sha(wheel_hash):
        return installed, None
    return installed, wheel_hash


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path, maximum):
    require(stat.S_ISREG(path.stat().st_mode), f"Not a regular file: {path}")
    with path.open("rb") as stream:
        data = stream.read(maximum + 1)
    require(len(data) <= maximum, f"Input exceeds {maximum} bytes: {path}")
    return data


def pairs(items):
    result = {}
    for key, value in items:
        require(key not in result, f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def invalid_constant(value):
    raise ValueError(f"Non-finite JSON constant: {value}")


def document(path):
    data = read(path, MAX_DOCUMENT_BYTES)
    result = json.loads(data, object_pairs_hook=pairs, parse_constant=invalid_constant)
    require(isinstance(result, dict), f"Expected JSON object: {path}")
    return result, digest(data)


def object_at(value, key):
    result = value.get(key)
    require(isinstance(result, dict), f"Expected object: {key}")
    return result


def text(value):
    return isinstance(value, str) and bool(value.strip())


def sha(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def resolve_safe(path, label=None):
    try:
        return path.resolve()
    except RuntimeError as error:
        if "symlink loop" in str(error).lower():
            target = label if label is not None else path.name
            raise ValueError(f"Symlink loop resolving {target}") from error
        raise


def child(root, relative):
    require(text(relative), "Missing relative evidence path")
    p = Path(relative)
    require(not p.is_absolute() and ".." not in p.parts, "Unsafe evidence path")
    result = resolve_safe(root / p, p.name)
    require(
        result.is_relative_to(resolve_safe(root, root.name)), "Evidence path escapes its directory"
    )
    return result


def index_trials(entries):
    require(isinstance(entries, list) and bool(entries), "Expected nonempty trials array")
    indexed = {}
    for entry in entries:
        require(isinstance(entry, dict), "Invalid trial entry")
        value = entry.get("index")
        require(
            type(value) is int and value > 0 and value not in indexed,
            "Invalid/duplicate trial index",
        )
        indexed[value] = entry
    return indexed


def select(indexed, index):
    require(index in indexed, "Requested trial is not declared")
    return indexed[index]


class ManifestContext:
    """One invocation's bounded, digest-bound manifest documents and trial indexes."""

    def __init__(self, evidence, media, *, manifest_path=None):
        self.evidence = evidence
        self.media = media
        self.manifest_path = (
            manifest_path if manifest_path is not None else evidence / "manifest.json"
        )
        self._verified_files = []

    def record_verified(self, path, expected_sha256, *, link_path=None):
        """Record a digest-bound file read during evaluation to recheck before writing output."""
        entry = (path, expected_sha256, link_path)
        if entry not in self._verified_files:
            self._verified_files.append(entry)

    @cached_property
    def health_provenance(self):
        return _health_provenance()

    @cached_property
    def manifest(self):
        return document(self.manifest_path)

    @cached_property
    def media_manifest(self):
        return document(self.media / "media.json")

    @cached_property
    def run_manifest(self):
        return document(self.evidence / "run-manifest.json")

    @cached_property
    def trials(self):
        return index_trials(object_at(self.manifest[0], "trials").get("results"))

    @cached_property
    def media_trials(self):
        return index_trials(self.media_manifest[0].get("trials"))

    def verify_unchanged(self):
        # Recheck only opened manifests once, without re-parsing them. Never emit
        # reports bound to one snapshot but citations resolved from another.
        paths = {
            "manifest": self.manifest_path,
            "run_manifest": self.evidence / "run-manifest.json",
            "media_manifest": self.media / "media.json" if self.media is not None else None,
        }
        for attribute, path in paths.items():
            if attribute in self.__dict__:
                _, expected = self.__dict__[attribute]
                require(
                    digest(read(path, MAX_DOCUMENT_BYTES)) == expected,
                    f"Manifest changed: {path.name}",
                )
        for path, expected, link_path in self._verified_files:
            if link_path is not None:
                require(
                    resolve_safe(link_path, link_path.name) == path,
                    f"Input changed: {link_path.name}",
                )
            require(
                digest(read(path, MAX_DOCUMENT_BYTES)) == expected,
                f"Input changed: {path.name}",
            )


def inspect_mcap(path):
    """Use Health's bounded framing/CRC reader; validate channel references too."""
    validate_sections(path, LIMITS)
    schemas, channels, counts = {}, {}, {}
    statistics = None
    channel_counts = {}
    with records(path, LIMITS) as (entries, _):
        for record in entries:
            if isinstance(record, Schema):
                require(
                    record.id not in schemas or schemas[record.id] == record, "Conflicting schema"
                )
                schemas[record.id] = record
            elif isinstance(record, Channel):
                require(not record.schema_id or record.schema_id in schemas, "Unknown MCAP schema")
                require(
                    record.id not in channels or channels[record.id] == record,
                    "Conflicting channel",
                )
                channels[record.id] = record
            elif isinstance(record, Message):
                require(record.channel_id in channels, "Unknown MCAP channel")
                topic = channels[record.channel_id].topic
                counts[topic] = counts.get(topic, 0) + 1
                channel_counts[record.channel_id] = channel_counts.get(record.channel_id, 0) + 1
            elif isinstance(record, Statistics):
                require(statistics is None, "Duplicate MCAP Statistics")
                statistics = record
    if statistics is not None:
        require(statistics.message_count == sum(counts.values()), "MCAP message count mismatch")
        if statistics.channel_message_counts:
            require(
                {key: count for key, count in statistics.channel_message_counts.items() if count}
                == channel_counts,
                "MCAP channel message counts mismatch",
            )
    return dict(sorted(counts.items()))


def evaluate(evidence, media, index, disabled=False, *, context=None):
    if context is None:
        context = ManifestContext(evidence, media)
    health_version, health_wheel_sha256 = context.health_provenance
    manifest, manifest_hash = context.manifest
    require(
        manifest.get("format") == "livingproof-hallway-evidence/2.0.0",
        "Unsupported evidence format",
    )
    run_id = manifest.get("run_id")
    configuration = object_at(manifest, "configuration").get("name")
    require(text(run_id) and text(configuration), "Missing run/configuration identity")
    trial = select(context.trials, index)
    require(sha(trial.get("sha256")), "Invalid observation SHA-256")
    observation_path = child(evidence, trial.get("path"))
    observation, observation_hash = document(observation_path)
    require(observation_hash == trial["sha256"], "Observation SHA-256 mismatch")
    validate_observation(observation)
    result = {
        "format": "livingproof-evaluator-health/1",
        "evaluator_version": version("livingproof-evaluator-health"),
        "health_version": health_version,
        "health_wheel_sha256": health_wheel_sha256,
        "trial": {
            "run_id": run_id,
            "configuration": configuration,
            "index": index,
            "observation_sha256": observation_hash,
        },
        "evidence_manifest_sha256": manifest_hash,
        "scope": "Recorded samples only; no between-sample or physical robot health proof.",
        "simulator": {"status": "media disabled" if disabled else "media missing"},
        "robot": {"status": "media disabled" if disabled else "media missing"},
    }
    if media is None:
        return result
    media_doc, media_hash = context.media_manifest
    fmt = media_doc.get("format")
    require(
        fmt in {f"livingproof-hallway-media/{v}" for v in ("2.0.0", "2.1.0", "2.2.0")},
        "Unsupported media format",
    )
    require(
        media_doc.get("run_id") == run_id and media_doc.get("configuration") == configuration,
        "Media run/configuration identity mismatch",
    )
    selected = select(context.media_trials, index)
    require(
        selected.get("observation_sha256") == observation_hash, "Media trial observation mismatch"
    )
    result["media_manifest_sha256"] = media_hash
    result["media_format"] = fmt
    run, run_hash = context.run_manifest
    require(
        run.get("format") == "livingproof-run-manifest/0.1" and run.get("run_id") == run_id,
        "Run manifest identity mismatch",
    )
    require(
        object_at(run, "configuration").get("name") == configuration, "Run configuration mismatch"
    )
    producer = object_at(run, "simulator")
    require(
        all(text(producer.get(k)) for k in ("engine", "version", "adapter", "adapter_commit")),
        "Missing simulator provenance",
    )
    result["run_manifest_sha256"] = run_hash
    result["simulator_producer"] = producer
    # Freeze and authenticate every selected declared stream before any MCAP decoding.
    with tempfile.TemporaryDirectory(prefix="health-trial-") as temporary:
        verified = {}
        keys = ["mcap", "robot_mcap"] if fmt.endswith("2.2.0") else ["mcap"]
        require(
            fmt.endswith("2.2.0") or "robot_mcap" not in selected,
            "Robot stream requires media 2.2.0",
        )
        for key in keys:
            entry = object_at(selected, key)
            require(
                sha(entry.get("sha256"))
                and type(entry.get("bytes")) is int
                and 0 <= entry["bytes"] <= LIMITS.input_bytes,
                "Invalid media digest/size",
            )
            source = child(media, entry.get("path"))
            label = "simulator" if key == "mcap" else "robot"
            result[label] = {"source": dict(entry), "provenance": label}
            if not source.exists():
                result[label]["status"] = "declared media file missing"
                continue
            data = read(source, LIMITS.input_bytes)
            require(
                len(data) == entry["bytes"] and digest(data) == entry["sha256"],
                f"Media SHA-256/size mismatch: {key}",
            )
            frozen = Path(temporary) / key
            frozen.write_bytes(data)
            verified[label] = frozen
        if "robot_mcap" not in keys:
            result["robot"] = {"status": "robot stream not declared by this media version"}
        for label, path in verified.items():
            counts = inspect_mcap(path)
            result[label]["message_counts"] = counts
            if label == "robot":
                result[label]["status"] = (
                    "no robot health telemetry"
                    if not counts
                    else "robot messages present; health interpretation unsupported"
                )
                continue
            if not counts.get("/base_pose"):
                result[label]["status"] = "no recorded base pose"
                continue
            samples = [snapshot_to_wire(s) for s in read_mcap(path, limits=LIMITS)]
            result[label].update(
                status="recorded simulator observations",
                sample_count=len(samples),
                snapshots=samples,
            )
            minima = {}
            unavailable = 0
            for sample in samples:
                pose = sample["items"]["base_pose"]
                if pose is None:
                    unavailable += 1
                    continue
                frame = pose["frame_id"]
                height = pose["position"]["z"]
                if frame not in minima or height < minima[frame]["height_m"]:
                    minima[frame] = {"height_m": height, "time_ns": sample["time_ns"]}
            result[label]["minimum_recorded_base_height_by_frame"] = minima
            result[label]["unavailable_base_pose_samples"] = unavailable
    return result


def is_single_trial_manifest(manifest):
    """Return True for current single-trial evidence manifests ('trial' object)."""
    return isinstance(manifest.get("trial"), dict) and "trials" not in manifest


def _find_observation_mcap(evidence_dir, media_dir, filename):
    """Locate an observation MCAP file without requiring media.json."""
    candidates = [
        evidence_dir / "observation" / filename,
        evidence_dir.parent / "observation" / filename,
    ]
    if media_dir is not None:
        candidates.append(media_dir / filename)
        candidates.append(media_dir / "observation" / filename)
    for candidate in candidates:
        if candidate.is_file():
            resolved = resolve_safe(candidate, candidate.name)
            run_root = resolve_safe(evidence_dir, evidence_dir.name).parent
            if resolved.is_relative_to(run_root) or (
                media_dir is not None
                and resolved.is_relative_to(resolve_safe(media_dir, media_dir.name))
            ):
                return resolved
    return None


def _read_observation_stream(path):
    """Validate and replay an MCAP stream with bounded limits."""
    data = read(path, LIMITS.input_bytes)
    file_sha = digest(data)
    with tempfile.TemporaryDirectory(prefix="health-obs-") as temporary:
        frozen = Path(temporary) / path.name
        frozen.write_bytes(data)
        counts = inspect_mcap(frozen)
        if not counts:
            return None, {
                "status": "empty mcap stream",
                "path": path,
                "sha256": file_sha,
                "bytes": len(data),
                "message_counts": {},
            }
        replay = read_mcap(frozen, topic=None, limits=LIMITS)
    return replay, {
        "status": "recorded observations",
        "path": path,
        "sha256": file_sha,
        "bytes": len(data),
        "message_counts": counts,
    }


def evaluate_current_manifest(context, disabled=False, *, timeline_files=None, world_surfaces=None):
    """Evaluate a current single-trial evidence manifest using MCAP streams or trial.json."""
    from .dynamic import run_context
    from .metrics import compute_trial_health

    manifest, manifest_sha = context.manifest
    require(
        manifest.get("format") == "livingproof-hallway-evidence/2.0.0",
        "Unsupported evidence format",
    )
    trial_entry = object_at(manifest, "trial")
    trial_index = trial_entry.get("index", 1)
    require(type(trial_index) is int and trial_index > 0, "Invalid trial index")
    trial_name = str(trial_entry.get("name") or manifest.get("id") or f"trial-{trial_index}")

    obs_path = child(context.evidence, trial_entry.get("path"))
    obs_bytes = read(obs_path, LIMITS.input_bytes)
    obs_sha = digest(obs_bytes)
    expected_sha = trial_entry.get("sha256")
    if expected_sha is not None:
        require(sha(expected_sha) and obs_sha == expected_sha, "Observation SHA-256 mismatch")

    trial_doc = None
    try:
        parsed = json.loads(obs_bytes, object_pairs_hook=pairs, parse_constant=invalid_constant)
        if isinstance(parsed, dict):
            trial_doc = parsed
    except ValueError:
        trial_doc = None

    sim_replay = None
    rob_replay = None
    sim_meta = None
    rob_meta = None
    stream_paths = {}

    if not disabled:
        sim_path = _find_observation_mcap(context.evidence, context.media, SIM_OBSERVATION_FILENAME)
        if sim_path is not None:
            sim_replay, sim_meta = _read_observation_stream(sim_path)
            stream_paths["recording"] = (sim_path, sim_meta["sha256"])

        rob_path = _find_observation_mcap(
            context.evidence, context.media, ROBOT_OBSERVATION_FILENAME
        )
        if rob_path is not None:
            rob_replay, rob_meta = _read_observation_stream(rob_path)
            stream_paths["robot-recording"] = (rob_path, rob_meta["sha256"])

    health_version, health_wheel_sha = context.health_provenance

    def _public_meta(meta):
        if meta is None:
            return {"status": "recording disabled" if disabled else "not present"}
        return {
            "status": meta["status"],
            "sha256": meta["sha256"],
            "bytes": meta["bytes"],
            "message_counts": meta["message_counts"],
        }

    try:
        robot = run_context(context.evidence, manifest, trial_name).get("robot")
    except Exception:  # noqa: BLE001 - fall back to unknown-robot contact matching
        robot = None

    report = compute_trial_health(
        manifest=manifest,
        trial_index=trial_index,
        trial_name=trial_name,
        observation_sha256=obs_sha,
        sim_replay=sim_replay,
        rob_replay=rob_replay,
        trial_doc=trial_doc,
        sim_stream_meta=_public_meta(sim_meta),
        rob_stream_meta=_public_meta(rob_meta),
        timeline_files=timeline_files,
        world_surfaces=world_surfaces,
        robot=robot,
    )
    report["evidence_manifest_sha256"] = manifest_sha
    report["health_version"] = health_version
    if health_wheel_sha is not None:
        report["health_wheel_sha256"] = health_wheel_sha
    return [report], obs_path, stream_paths
