# SPDX-License-Identifier: Apache-2.0
"""One advisory result for every trial in an evidence manifest.

The details file next to that result is health.json. Its format stays
livingproof-evaluator-health/1. The file is an object with that format and a
trials array, in manifest order. Each element is the per-trial document the
--evidence/--trial/--output command writes.
"""

import json
import re
from datetime import UTC, datetime
from pathlib import Path

from .evaluate import (
    ManifestContext,
    child,
    digest,
    evaluate,
    evaluate_current_manifest,
    is_single_trial_manifest,
    require,
    sha,
)
from .identity import (
    DISPLAY_NAME,
    EVALUATOR_ID,
    EXECUTION,
    ICON,
    PUBLISHER,
    PURPOSE,
    RESULT_FORMAT,
    TIER,
    package_version,
)
from .metrics import build_descriptor_and_advisory, render_health_markdown

# Evaluator result contract (checked against the installed schema):
# advisory.summary maxLength, advisory.details maxLength, and advisory_text.
SUMMARY_LIMIT = 400
DETAILS_LIMIT = 2000
_ADVISORY_TEXT = re.compile(
    "^(?=.*[^\\s\\u200C\\u200D])"
    "[^<>\\u0000-\\u001F\\u007F-\\u009F\\u180E\\u200B\\u200E\\u200F"
    "\\u2028-\\u202E\\u2060-\\u2064\\u2066-\\u2069\\uD800-\\uDFFF\\uFEFF]*"
    "(?!\\n)$"
)
_MORE = " … and {count} more; see health.json"
# Characters the advisory_text pattern rejects inside a sentence. ZWJ, ZWNJ,
# and NBSP are allowed by that pattern and are not in this set.
_FORBIDDEN = re.compile(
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


def action_details(report):
    """Sentences previously built in verification-reports-action.

    Source tag, commit, and provenance are not known here, so that action-only
    sentence is not included.
    """
    parts = []
    simulator = report["simulator"]
    if simulator.get("status") == "recorded simulator observations":
        parts.append(f"Simulator: {simulator['sample_count']} recorded samples.")
        minima = simulator.get("minimum_recorded_base_height_by_frame") or {}
        for frame, minimum in sorted(minima.items()):
            seconds = int(minimum["time_ns"]) / 1_000_000_000
            parts.append(
                f"Minimum recorded base height ({frame}): {minimum['height_m']:g} m "
                f"at {seconds:g} s."
            )
    else:
        parts.append("Simulator base-height measurements unavailable.")
    robot_status = report["robot"]["status"]
    if robot_status == "no robot health telemetry":
        parts.append(
            "No robot health telemetry. The robot stream is valid and empty; "
            "this is not a healthy verdict."
        )
    elif _FORBIDDEN.sub("", robot_status).strip():
        parts.append(f"Robot health assessment unavailable: {robot_status}.")
    else:
        parts.append("Robot health assessment unavailable.")
    if report.get("_height_details"):
        parts.append(report["_height_details"])
    return " ".join(parts)


def _plain_text(value):
    """Drop characters the advisory text pattern rejects, keeping the sentence."""
    cleaned = _FORBIDDEN.sub("", value)
    if _ADVISORY_TEXT.fullmatch(cleaned):
        return cleaned
    return "See health.json."


def _summary_primary(reports):
    return " ".join(
        f"Trial {report['trial']['index']}: "
        + (
            report["_height_summary"] + " " + _short(report)
            if "_height_summary" in report
            else action_details(report)
        )
        for report in reports
    )


def _details_primary(reports):
    if len(reports) == 1:
        return action_details(reports[0])
    return " ".join(f"Trial {r['trial']['index']}: {action_details(r)}" for r in reports)


def _short(report):
    robot_status = report["robot"]["status"]
    if not _FORBIDDEN.sub("", robot_status).strip():
        robot_status = "robot health assessment unavailable"
    return f"{report['simulator']['status']}; {robot_status}"


def _grouped(reports, body):
    groups = []
    for report in reports:
        text = body(report)
        if groups and groups[-1][0] == text:
            groups[-1][1].append(report["trial"]["index"])
        else:
            groups.append((text, [report["trial"]["index"]]))
    parts = []
    for text, indexes in groups:
        noun = "Trial" if len(indexes) == 1 else "Trials"
        if len(indexes) > 2 and all(
            index == indexes[0] + offset for offset, index in enumerate(indexes)
        ):
            listed = f"{indexes[0]}–{indexes[-1]}"
        else:
            listed = ", ".join(str(index) for index in indexes)
        parts.append(f"{noun} {listed}: {text}")
    return " ".join(parts)


def _guaranteed(reports, limit):
    first = reports[0]["trial"]["index"]
    hidden = len(reports) - 1
    if hidden:
        text = f"Trial {first} and {hidden} more; see health.json"
    else:
        text = f"Trial {first}: see health.json"
    text = _plain_text(text)
    if 1 <= len(text) <= limit:
        return text
    # "See health.json." is 16 characters. The schema limits are 400 and 2000,
    # so this fallback is never sliced.
    return "See health.json."


def _first_few(reports, limit):
    chosen = []
    for offset, report in enumerate(reports):
        hidden = len(reports) - offset - 1
        block = f"Trial {report['trial']['index']}: {_short(report)}"
        suffix = _MORE.format(count=hidden) if hidden else ""
        candidate = _plain_text((" ".join([*chosen, block]) + suffix).strip())
        if 1 <= len(candidate) <= limit:
            chosen.append(block)
            continue
        hidden = len(reports) - len(chosen)
        if chosen and hidden:
            text = _plain_text((" ".join(chosen) + _MORE.format(count=hidden)).strip())
            if 1 <= len(text) <= limit:
                return text
        return _guaranteed(reports, limit)
    text = _plain_text(" ".join(chosen))
    if 1 <= len(text) <= limit:
        return text
    return _guaranteed(reports, limit)


def _bound(primary, limit, reports):
    text = _plain_text(primary)
    if 1 <= len(text) <= limit:
        return text
    for body in (action_details, _short):
        text = _plain_text(_grouped(reports, body))
        if 1 <= len(text) <= limit:
            return text
    return _first_few(reports, limit)


def _fit_summary(reports):
    return _bound(_summary_primary(reports), SUMMARY_LIMIT, reports)


def _fit_details(reports):
    return _bound(_details_primary(reports), DETAILS_LIMIT, reports)


def _cover(reports):
    return _fit_summary(reports), _fit_details(reports)


def _root(evidence, media):
    evidence_root = evidence.resolve().parent
    if media is None:
        return evidence_root
    media_root = media.resolve()
    if media_root.is_relative_to(evidence_root):
        return evidence_root
    if evidence.resolve().is_relative_to(media_root.parent):
        return media_root.parent
    return evidence_root


def _uri(path, root):
    try:
        uri = path.resolve().relative_to(root).as_posix()
    except ValueError:
        uri = path.name
    require(bool(uri) and ".." not in Path(uri).parts, "Unsafe result input path")
    return uri


def _cite(role, path, root, digest_hex):
    return {"role": role, "uri": _uri(path, root), "sha256": digest_hex}


def _stream(role, section, media, root):
    source = section.get("source")
    if not isinstance(source, dict) or section.get("status") == "declared media file missing":
        return None
    if not sha(source.get("sha256")):
        return None
    path = child(media, source.get("path"))
    if not path.is_file():
        return None
    return _cite(role, path, root, source["sha256"])


def collect(context, disabled):
    manifest, _ = context.manifest
    require(
        manifest.get("format") == "livingproof-hallway-evidence/2.0.0",
        "Unsupported evidence format",
    )
    reports = []
    for index in context.trials:
        report = evaluate(context.evidence, context.media, index, disabled, context=context)
        require(report["trial"]["index"] == index, "Trial index mismatch")
        reports.append(report)
    return reports


def _inputs(context, reports):
    manifest_path, media, evidence = context.manifest_path, context.media, context.evidence
    root = _root(evidence, media)
    inputs = [
        _cite(
            "evidence-manifest",
            manifest_path,
            root,
            reports[0]["evidence_manifest_sha256"],
        )
    ]
    entries = context.trials.values()
    for entry, report in zip(entries, reports, strict=True):
        inputs.append(
            _cite(
                "observation",
                child(evidence, entry.get("path")),
                root,
                report["trial"]["observation_sha256"],
            )
        )
    if media is None:
        return inputs
    inputs.append(
        _cite(
            "media-manifest",
            media / "media.json",
            root,
            reports[0]["media_manifest_sha256"],
        )
    )
    for report in reports:
        recording = _stream("recording", report["simulator"], media, root)
        if recording is not None:
            inputs.append(recording)
        robot = _stream("robot-recording", report["robot"], media, root)
        if robot is not None:
            inputs.append(robot)
    return inputs


def health_document(reports, dynamic=None):
    document = {"format": "livingproof-evaluator-health/1", "trials": reports}
    if dynamic is not None:
        # Additive Phase 2 section (#319). Existing keys stay unchanged.
        document["dynamic_health"] = dynamic
    return document


def _dynamic(context, reports, disabled):
    """Robot-adapter and host-vitals health items for the advisory details file."""
    from .dynamic import evaluate_dynamic

    manifest, _ = context.manifest
    trial_doc = None
    if is_single_trial_manifest(manifest):
        try:
            trial_entry = manifest.get("trial") or {}
            trial_doc = json.loads(child(context.evidence, trial_entry.get("path")).read_bytes())
        except (OSError, ValueError, TypeError):
            trial_doc = None
    try:
        return evaluate_dynamic(
            evidence=context.evidence,
            media=context.media,
            manifest=manifest,
            reports=reports,
            trial_doc=trial_doc,
            disabled=disabled,
        )
    except Exception as error:  # noqa: BLE001 - dynamic items are advisory; never refuse
        from .dynamic import unavailable_dynamic

        return unavailable_dynamic(reports, f"{type(error).__name__}: {error}"), []


def _write_snapshots(out_dir, files):
    for name, _ in files:
        target = out_dir / name
        if _occupied(target):
            raise FileExistsError(f"Refusing to overwrite {target}")
    written = []
    for name, data in files:
        target = out_dir / name
        _create(target, data)
        written.append(target)
    return written


def result_document(
    reports,
    inputs,
    summary,
    details,
    health_sha,
    started,
    completed,
    *,
    facts=None,
    findings=None,
    success_copy=None,
):
    version = package_version()
    descriptor = {
        "title": DISPLAY_NAME,
        "purpose": PURPOSE,
        "version": version,
        "tier": TIER,
        "icon": ICON,
        "icon_accessible_name": DISPLAY_NAME,
    }
    if facts:
        descriptor["facts"] = facts
    if findings:
        descriptor["findings"] = findings
    if success_copy:
        descriptor["success_copy"] = success_copy
    return {
        "format": RESULT_FORMAT,
        "evaluator": {
            "id": EVALUATOR_ID,
            "version": version,
            "execution": EXECUTION,
            "display_name": DISPLAY_NAME,
            "publisher": PUBLISHER,
            "icon": ICON,
        },
        "inputs": inputs,
        "timestamps": {
            "started_at": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "completed_at": completed.strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        "descriptor": descriptor,
        "advisory": {
            "summary": summary,
            "details": details,
            "details_file": {"uri": "health.json", "sha256": health_sha},
            "trials": [
                {
                    "index": report["trial"]["index"],
                    "observation_sha256": report["trial"]["observation_sha256"],
                }
                for report in reports
            ],
        },
    }


_UNSET = object()


def _grade(context, reports, dynamic, disabled, *, world_surfaces=_UNSET):
    """Graded Health verdicts (#419, #425) from the recorded observation samples."""
    from .dynamic import _replay_samples, run_context
    from .grading import POLICY, grade_trial, load_world_surfaces, overall

    manifest, _ = context.manifest
    if world_surfaces is _UNSET:
        world_surfaces = load_world_surfaces(context.evidence, manifest, context=context)
    is_single = is_single_trial_manifest(manifest)
    trial_doc = None
    wire = []
    if is_single:
        try:
            trial_entry = manifest.get("trial") or {}
            trial_doc = json.loads(child(context.evidence, trial_entry.get("path")).read_bytes())
        except (OSError, ValueError, TypeError):
            trial_doc = None
        try:
            samples, _origin, _cites, _reason = _replay_samples(
                context.evidence, context.media, trial_doc, disabled
            )
        except Exception:  # noqa: BLE001 - unreadable samples are missing posture, not health
            samples = []
        wire = [sample for sample in samples if isinstance(sample, dict)]
    graded = []
    dyn_trials = (dynamic or {}).get("trials") or []
    for offset, report in enumerate(reports):
        robot = None
        if offset < len(dyn_trials):
            robot = ((dyn_trials[offset].get("adapters") or {}).get("robot") or {}).get("robot")
        if robot is None:
            trial = report.get("trial") if isinstance(report.get("trial"), dict) else {}
            try:
                robot = run_context(context.evidence, manifest, trial.get("name")).get("robot")
            except Exception:  # noqa: BLE001
                robot = None
        if is_single:
            trial_wire = wire
        else:
            sim_snaps = (report.get("simulator") or {}).get("snapshots")
            trial_wire = (
                [sample for sample in sim_snaps if isinstance(sample, dict)]
                if isinstance(sim_snaps, list)
                else []
            )
        graded.append(grade_trial(report, trial_wire, robot, world_surfaces=world_surfaces))
    return {
        "format": "livingproof-evaluator-health-grading/1",
        "policy": POLICY,
        "verdict": overall(graded),
        "trials": graded,
    }


def _mark_mode(grading, advisory_mode):
    grading["mode"] = "advisory" if advisory_mode else "graded"
    grading["participation"] = "advisory" if advisory_mode else "grading"


def _finish_result(result, grading, advisory_mode):
    from .grading import apply_grading

    if advisory_mode:
        return
    apply_grading(result, grading)


def dump(document):
    text = json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return text.encode("utf-8") + b"\n"


def _occupied(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _create(path, data):
    with path.open("xb") as stream:
        stream.write(data)


def _resolve_output_paths(output):
    """Support both --out {result_dir} (directory) and --out path/to/result.json (file)."""
    if (output.exists() and output.is_dir()) or output.suffix != ".json":
        result_path = output / "result.json"
        out_dir = output
    else:
        result_path = output
        out_dir = output.parent
    details_path = out_dir / "health.json"
    markdown_path = out_dir / "health.md"
    require(
        details_path.resolve() != result_path.resolve(),
        "The result path cannot be named health.json",
    )
    return out_dir, result_path, details_path, markdown_path


def _current_inputs(context, reports, obs_path, stream_paths):
    root = _root(context.evidence, context.media)
    inputs = [
        _cite(
            "evidence-manifest",
            context.manifest_path,
            root,
            reports[0]["evidence_manifest_sha256"],
        ),
        _cite(
            "observation",
            obs_path,
            root,
            reports[0]["trial"]["observation_sha256"],
        ),
    ]
    for role in ("recording", "robot-recording"):
        if role in stream_paths:
            path, file_sha = stream_paths[role]
            inputs.append(_cite(role, path, root, file_sha))
    return inputs


def write_advisory(manifest_path, media, output, disabled=False, advisory_mode=False):
    started = datetime.now(UTC)
    require(
        manifest_path.name == "manifest.json",
        "Evidence manifest path must be named manifest.json",
    )
    context = ManifestContext(manifest_path.parent, media)
    manifest, _ = context.manifest
    from . import dynamic as dynamic_module

    dynamic_module.ADVISORY_MODE = advisory_mode

    if is_single_trial_manifest(manifest):
        from .grading import load_world_surfaces

        world_surfaces = load_world_surfaces(context.evidence, manifest, context=context)
        timeline_files = []
        reports, obs_path, stream_paths = evaluate_current_manifest(
            context,
            disabled,
            timeline_files=timeline_files,
            world_surfaces=world_surfaces,
        )
        dynamic, snapshot_files = _dynamic(context, reports, disabled)
        grading = _grade(
            context,
            reports,
            dynamic,
            disabled,
            world_surfaces=world_surfaces,
        )
        _mark_mode(grading, advisory_mode)
        health = health_document(reports, dynamic)
        health["grading"] = grading
        health_bytes = dump(health)
        markdown_bytes = render_health_markdown(reports, advisory_mode=advisory_mode).encode(
            "utf-8"
        )
        presentation = build_descriptor_and_advisory(reports)
        completed = datetime.now(UTC)
        result = result_document(
            reports,
            _current_inputs(context, reports, obs_path, stream_paths),
            presentation["summary"],
            presentation["details"],
            digest(health_bytes),
            started,
            completed,
            facts=presentation["facts"],
            findings=presentation["findings"],
            success_copy=presentation["success_copy"],
        )
        _finish_result(result, grading, advisory_mode)
        context.verify_unchanged()
        result_bytes = dump(result)
        out_dir, result_path, details_path, markdown_path = _resolve_output_paths(output)
        out_dir.mkdir(parents=True, exist_ok=True)
        for target in (result_path, details_path, markdown_path):
            if _occupied(target):
                raise FileExistsError(f"Refusing to overwrite {target}")
        snapshots = _write_snapshots(out_dir, [*snapshot_files, *timeline_files])
        _create(details_path, health_bytes)
        try:
            _create(markdown_path, markdown_bytes)
            _create(result_path, result_bytes)
        except Exception:
            details_path.unlink(missing_ok=True)
            markdown_path.unlink(missing_ok=True)
            for path in snapshots:
                path.unlink(missing_ok=True)
            raise
        return

    # Legacy multi-trial manifest path (requires --media / media.json)
    if media is None:
        reason = "media disabled" if disabled else "media missing"
        raise ValueError(f"Health was not run: {reason}.")

    reports = collect(context, disabled)
    dynamic, snapshot_files = _dynamic(context, reports, disabled)
    grading = _grade(context, reports, dynamic, disabled)
    _mark_mode(grading, advisory_mode)
    health = health_document(reports, dynamic)
    health["grading"] = grading
    health_bytes = dump(health)
    from .criterion import text_for

    presented = []
    for report in reports:
        height_summary, height_details = text_for(manifest_path, report, context)
        presented.append(
            dict(report, _height_summary=height_summary, _height_details=height_details)
        )
    summary, details = _cover(presented)
    completed = datetime.now(UTC)
    result = result_document(
        reports,
        _inputs(context, reports),
        summary,
        details,
        digest(health_bytes),
        started,
        completed,
    )
    _finish_result(result, grading, advisory_mode)
    context.verify_unchanged()
    result_bytes = dump(result)
    out_dir, result_path, details_path, _markdown_path = _resolve_output_paths(output)
    out_dir.mkdir(parents=True, exist_ok=True)
    if _occupied(result_path) or _occupied(details_path):
        occupied = result_path if _occupied(result_path) else details_path
        raise FileExistsError(f"Refusing to overwrite {occupied}")
    from .criterion import resolve
    from .metrics import resolve_fall_threshold
    from .timeline import filename, render

    timeline_files = []
    markdown_lines = ["# Health Observations", ""]
    for report in reports:
        index = report["trial"]["index"]
        threshold = resolve_fall_threshold(manifest)["value_m"]
        if threshold is None:
            try:
                threshold = resolve(manifest_path, report, context)
            except (KeyError, TypeError, ValueError, OSError):
                pass
        snaps = report["simulator"].get("snapshots", [])
        timeline_files.append(
            (
                filename(index),
                render(
                    index,
                    snaps,
                    threshold,
                    "MCAP log time" if snaps else "no recorded clock",
                    "Simulator observations" if snaps else "No recorded observations",
                ),
            )
        )
        markdown_lines.append(
            f"[Recorded health timeline for trial {index}]({filename(index)}). See evaluator Outputs for the chart."
        )
        markdown_lines.append("")
    if _occupied(_markdown_path):
        raise FileExistsError(f"Refusing to overwrite {_markdown_path}")
    snapshots = _write_snapshots(out_dir, [*snapshot_files, *timeline_files])
    _create(details_path, health_bytes)
    try:
        _create(_markdown_path, "\n".join(markdown_lines).encode("utf-8"))
        _create(result_path, result_bytes)
    except Exception:
        details_path.unlink(missing_ok=True)
        _markdown_path.unlink(missing_ok=True)
        for path in snapshots:
            path.unlink(missing_ok=True)
        raise
