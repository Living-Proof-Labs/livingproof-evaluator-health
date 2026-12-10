# SPDX-License-Identifier: Apache-2.0
"""Recorded observations only: no health policy, scores, or hardware inference."""

from functools import cached_property
import hashlib
from importlib.metadata import distribution, version
import json
from pathlib import Path
import re
import stat
import tempfile
import tomllib

from livingproof_health.bounds import Limits, records
from livingproof_health.recording import read_mcap
from livingproof_health.snapshots import snapshot_to_wire
from mcap.records import Channel, Message, Schema, Statistics

from .identity import PACKAGE
from .structure import validate_sections
from .observations import validate_observation

HEALTH_PACKAGE = "livingproof-health"
HEALTH_PIN = re.compile(r"livingproof-health==([0-9]+\.[0-9]+\.[0-9]+)")
LIMITS = Limits()
MAX_DOCUMENT_BYTES = 4 << 20


def require(condition, message):
    if not condition:
        raise ValueError(message)


def _health_provenance():
    """Record the installed version and the corresponding locked PyPI wheel digest."""
    evaluator = distribution(PACKAGE)
    pins = [
        match[1]
        for requirement in evaluator.requires or ()
        if (match := HEALTH_PIN.fullmatch(requirement))
    ]
    require(len(pins) == 1, "Evaluator must declare one exact Health version")
    installed = version(HEALTH_PACKAGE)
    require(
        installed == pins[0], f"Installed Health {installed} does not match pinned Health {pins[0]}"
    )

    lock = Path(__file__).with_name("runtime-lock.toml")
    if not lock.is_file():
        # Normal wheels (including those built from the source archive) must
        # carry their lock. Only a confirmed editable install uses the checkout.
        origin = json.loads(evaluator.read_text("direct_url.json") or "{}")
        require(
            origin.get("dir_info", {}).get("editable") is True,
            "Evaluator wheel is missing its runtime dependency lock",
        )
        lock = Path(__file__).resolve().parents[2] / "uv.lock"
    packages = tomllib.loads(lock.read_text(encoding="utf-8"))["package"]
    matches = [pkg for pkg in packages if pkg["name"] == HEALTH_PACKAGE]
    require(
        len(matches) == 1 and matches[0]["version"] == installed,
        f"Health {installed} does not match the evaluator runtime lock",
    )
    wheels = matches[0].get("wheels", [])
    require(len(wheels) == 1, "Expected one locked Health wheel")
    wheel_hash = wheels[0]["hash"].removeprefix("sha256:")
    require(
        wheels[0]["hash"] == f"sha256:{wheel_hash}" and sha(wheel_hash),
        "Invalid Health wheel SHA-256",
    )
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


def child(root, relative):
    require(text(relative), "Missing relative evidence path")
    p = Path(relative)
    require(not p.is_absolute() and ".." not in p.parts, "Unsafe evidence path")
    result = (root / p).resolve()
    require(result.is_relative_to(root.resolve()), "Evidence path escapes its directory")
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
