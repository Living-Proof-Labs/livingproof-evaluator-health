# SPDX-License-Identifier: Apache-2.0
"""Verify an already assembled copy of the exact published Health archive."""

import argparse
import json
from pathlib import Path

from legacy_health_history import PREFIX, RUN, SOURCE, digest, receipt, safe, verify_tree_model

# Independently reproduced from the original released-main Verify artifacts.
PUBLICATION_SHA256 = "49fac2e372b48d6f35b6763a3710158ae4a88533cb2239f00db3558515ba0518"
PUBLICATION = "publication.json"
# Apply the same per-file ceiling as the original offline recovery.
MAX_PAYLOAD = 2_000_000


def expected():
    return {**receipt()["files"], PUBLICATION: PUBLICATION_SHA256}


def verify_payloads(read):
    """Verify bytes without recovering, changing, or publishing any report."""
    result = {}
    for name, checksum in expected().items():
        payload = read(safe(name))
        if len(payload) > MAX_PAYLOAD:
            raise ValueError(f"Archived report payload too large: {name}")
        if digest(payload) != checksum:
            raise ValueError(f"Archived report checksum mismatch: {name}")
        result[name] = payload
    publication = json.loads(result.pop(PUBLICATION))
    if (
        publication.get("release_tag") != "v1.5.0"
        or publication.get("release_commit") != SOURCE
        or publication.get("verify_run") != RUN
        or publication.get("verify_attempt") != 1
        or publication.get("detail") != PREFIX + "index.html"
    ):
        raise ValueError("Wrong archived Health report provenance")
    verify_tree_model(result)
    return publication


def verify_tree(root: Path):
    """Verify the complete local Pages report subtree, refusing extra files and symlinks."""
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Archive root must be a directory")
    actual = set()
    for path in root.rglob("*"):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError(f"Unsafe archived report path: {path.relative_to(root)}")
        if path.is_file():
            actual.add(path.relative_to(root).as_posix())
    wanted = set(expected())
    if actual != wanted:
        raise ValueError(
            f"Wrong archive inventory: missing {sorted(wanted - actual)}, extra {sorted(actual - wanted)}"
        )

    def read(name):
        with (root / name).open("rb") as stream:
            return stream.read(MAX_PAYLOAD + 1)

    return verify_payloads(read)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, help="Locally staged reports directory")
    args = parser.parse_args()
    try:
        publication = verify_tree(args.reports)
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, f"Archived report verification failed: {exc}\n")
    print(f"PASS: exact archived Health report {publication['release_tag']} (run {RUN})")


if __name__ == "__main__":
    main()
