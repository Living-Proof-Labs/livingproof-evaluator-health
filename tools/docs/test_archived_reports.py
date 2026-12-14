# SPDX-License-Identifier: Apache-2.0
"""Verify the retained report guard using synthetic bytes, not historical media."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import archived_reports as archive
from legacy_health_history import (
    MEDIA,
    PREFIX,
    REPO,
    RUN,
    SCENARIO,
    SOURCE,
    STATIC,
    digest,
    receipt,
)


def fixture():
    report = {name: b"fixture" for name in STATIC}
    report["index.html"] = (
        f'<a href="{SCENARIO}index.html">Scenario</a><a href="{PREFIX}index.html">Run</a>'.encode()
    )
    report["site.json"] = json.dumps({"robot": "unitree-g1", "scenarios": 1, "runs": 1}).encode()
    evidence = {
        "index.html": b"run",
        "run.json": json.dumps(
            {"run": {"id": str(RUN), "url": f"https://github.com/{REPO}/actions/runs/{RUN}"}}
        ).encode(),
        **{path: b"synthetic media marker" for path in MEDIA},
        **{f"test-{n}.json": b"{}" for n in range(13)},
    }
    report.update({PREFIX + name: payload for name, payload in evidence.items()})
    report[PREFIX + "SHA256SUMS"] = "".join(
        f"{digest(payload)}  {name}\n" for name, payload in sorted(evidence.items())
    ).encode()
    report[archive.PUBLICATION] = json.dumps(
        {
            "release_tag": "v1.5.0",
            "release_commit": SOURCE,
            "verify_run": RUN,
            "verify_attempt": 1,
            "detail": PREFIX + "index.html",
        }
    ).encode()
    return report


class ArchivedReportsTest(unittest.TestCase):
    def test_inventory_reuses_the_exact_legacy_receipt(self):
        checksums = archive.expected()
        self.assertEqual(len(checksums), 26)
        self.assertEqual(checksums.pop(archive.PUBLICATION), archive.PUBLICATION_SHA256)
        self.assertEqual(checksums, receipt()["files"])

    def test_tree_requires_exact_inventory_and_all_bytes(self):
        files = fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "reports"
            for name, payload in files.items():
                path = root / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_bytes(payload)
            with patch.object(
                archive, "expected", return_value={n: digest(b) for n, b in files.items()}
            ):
                self.assertEqual(archive.verify_tree(root)["release_tag"], "v1.5.0")

                old_run = root / PREFIX / "run.json"
                old_run.unlink()
                with self.assertRaisesRegex(ValueError, "missing.*run.json"):
                    archive.verify_tree(root)
                old_run.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                    archive.verify_tree(root)
                old_run.write_bytes(files[PREFIX + "run.json"])

                unexpected = root / "unexpected.json"
                unexpected.write_bytes(b"unexpected")
                with self.assertRaisesRegex(ValueError, "extra.*unexpected.json"):
                    archive.verify_tree(root)
                unexpected.unlink()
                unexpected.symlink_to(old_run)
                with self.assertRaisesRegex(ValueError, "Unsafe archived report path"):
                    archive.verify_tree(root)
                unexpected.unlink()
                old_run.unlink()
                old_run.symlink_to(root / archive.PUBLICATION)
                with self.assertRaisesRegex(ValueError, "Unsafe archived report path"):
                    archive.verify_tree(root)
                alias = Path(tmp) / "alias"
                alias.symlink_to(root, target_is_directory=True)
                with self.assertRaisesRegex(ValueError, "Archive root must be a directory"):
                    archive.verify_tree(alias)

    def test_wrong_provenance_or_oversized_response_is_rejected(self):
        files = fixture()
        publication = json.loads(files[archive.PUBLICATION])
        publication["verify_attempt"] += 1
        files[archive.PUBLICATION] = json.dumps(publication).encode()
        with (
            patch.object(
                archive, "expected", return_value={n: digest(b) for n, b in files.items()}
            ),
            self.assertRaisesRegex(ValueError, "Wrong archived Health report provenance"),
        ):
            archive.verify_payloads(files.__getitem__)
        files["index.html"] = b"0" * (archive.MAX_PAYLOAD + 1)
        with (
            patch.object(
                archive, "expected", return_value={n: digest(b) for n, b in files.items()}
            ),
            self.assertRaisesRegex(ValueError, "payload too large: index.html"),
        ):
            archive.verify_payloads(files.__getitem__)
