# SPDX-License-Identifier: Apache-2.0
"""Stage or verify only the already public v1.5.0 Pages backup."""

import argparse
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import sleep
from urllib.request import Request, build_opener

from archived_reports import MAX_PAYLOAD, digest, expected, verify_tree
from legacy_health_history import NeverRedirect

LIVE = "https://docs.livingprooflabs.com/livingproof-evaluator-health/"
MANIFEST = Path(__file__).with_name("retained-site.sha256")


def load_manifest():
    files = {}
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(
            r"([0-9a-f]{64})  \./([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*)", line
        )
        if not match:
            raise ValueError("Invalid backup manifest line")
        checksum, name = match.groups()
        if name in files or set(name.split("/")) & {".", ".."}:
            raise ValueError(f"Unsafe or repeated backup path: {name}")
        files[name] = checksum
    archive = {
        name[8:]: checksum
        for name, checksum in files.items()
        if name.startswith("reports/")
    }
    if len(files) != 46 or archive != expected():
        raise ValueError("Backup manifest differs from the verified 46-file site")
    return files


def check_payload(name, checksum, payload):
    if len(payload) > MAX_PAYLOAD or digest(payload) != checksum:
        raise ValueError(f"Backup checksum or size mismatch: {name}")
    return payload


def on_disk(root, files):
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Backup root must be a directory")
    actual = set()
    for path in root.rglob("*"):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError(f"Unsafe backup entry: {path}")
        if path.is_file():
            actual.add(path.relative_to(root).as_posix())
    if actual != set(files):
        raise ValueError("Backup file inventory differs from the manifest")
    for name, checksum in files.items():
        with (root / name).open("rb") as stream:
            check_payload(name, checksum, stream.read(MAX_PAYLOAD + 1))
    verify_tree(root / "reports")


def fetch_live(root, files):
    if root.exists() or root.is_symlink():
        raise ValueError("Refusing to overwrite existing backup")
    root.mkdir(parents=True)

    def fetch(entry):
        name, checksum = entry
        request = Request(LIVE + name, headers={"Cache-Control": "no-cache"})
        for attempt in range(3):
            try:
                with build_opener(NeverRedirect()).open(request, timeout=8) as response:
                    payload = check_payload(
                        name, checksum, response.read(MAX_PAYLOAD + 1)
                    )
                break
            except OSError:
                if attempt == 2:
                    raise
                sleep(attempt + 1)
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as output:
            output.write(payload)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(fetch, files.items()))
    on_disk(root, files)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("fetch", "verify"))
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    files = load_manifest()
    if args.mode == "fetch":
        fetch_live(args.path, files)
    else:
        on_disk(args.path, files)
    print(f"PASS: all {len(files)} original site files and the report receipt match")


if __name__ == "__main__":
    main()
