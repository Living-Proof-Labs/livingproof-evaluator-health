# SPDX-License-Identifier: Apache-2.0
"""Evaluate recorded trials or show the installed version."""

import argparse
import json
import sys
from importlib.metadata import version
from pathlib import Path

from mcap.exceptions import McapError

from .advisory import write_advisory
from .evaluate import evaluate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m livingproof_evaluator_health",
        description=(
            "Deterministic recorded-trial Health observations. "
            "Simulator observations are not physical robot health proof. "
            "Pass an evidence manifest and --out to write a graded Health result for every trial (--advisory opts in to the advisory result with no verdict). "
            "Without media, that command exits 2 and writes nothing. "
            "Pass --evidence, --trial and --output to write one trial."
        ),
        epilog="Example: python -m livingproof_evaluator_health --version",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"livingproof-evaluator-health {version('livingproof-evaluator-health')}",
    )
    parser.add_argument(
        "evidence_manifest",
        nargs="?",
        type=Path,
        help="Evidence manifest.json. An advisory result then covers every trial",
    )
    parser.add_argument("--evidence", type=Path, help="Evidence directory containing manifest.json")
    media = parser.add_mutually_exclusive_group()
    media.add_argument("--media", type=Path, help="Directory containing media.json and MCAP files")
    media.add_argument(
        "--media-disabled",
        action="store_true",
        help="Explicit caller declaration: recording disabled",
    )
    parser.add_argument("--trial", type=int, help="Declared positive trial index")
    parser.add_argument(
        "--output", type=Path, help="New per-trial health.json path (never overwrites)"
    )
    parser.add_argument(
        "--out",
        type=Path,
        help="New result directory. Writes result.json and health.json there and never overwrites",
    )
    parser.add_argument(
        "--advisory",
        action="store_true",
        help=(
            "Opt in to advisory mode: write the advisory result with no Health verdict. "
            "By default Health grades the recorded posture (PASS, FAIL or INCONCLUSIVE)"
        ),
    )
    args = parser.parse_args(argv)
    advisory = args.evidence_manifest is not None or args.out is not None
    legacy = any((args.evidence is not None, args.trial is not None, args.output is not None))
    if not any((advisory, legacy, args.media is not None, args.media_disabled)):
        parser.print_help()
        return 0
    if advisory and legacy:
        parser.error(
            "pass either the evidence manifest and --out, or --evidence, --trial and --output"
        )
    if advisory and (args.evidence_manifest is None or args.out is None):
        parser.error("an advisory result requires the evidence manifest and --out")
    if not advisory and (
        args.evidence is None or args.trial is None or args.trial < 1 or args.output is None
    ):
        parser.error("--evidence, positive --trial and --output are required")
    # Current single-trial manifests read observation/*.mcap or trial.json directly
    # without --media; legacy multi-trial manifests without --media are refused inside
    # write_advisory with the exact same one-line message.
    try:
        if advisory:
            write_advisory(
                args.evidence_manifest, args.media, args.out, args.media_disabled, args.advisory
            )
        else:
            result = evaluate(args.evidence, args.media, args.trial, args.media_disabled)
            content = (
                json.dumps(result, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
            )
            with args.output.open("x", encoding="utf-8") as stream:
                stream.write(content)
    except (ValueError, OSError, KeyError, TypeError, RecursionError, McapError) as error:
        msg = str(error)
        if msg.startswith("Health was not run: "):
            print(msg, file=sys.stderr)
        else:
            print(f"health: {msg}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
