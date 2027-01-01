# SPDX-License-Identifier: Apache-2.0
"""Verify the served manual belongs to the expected clean source revision."""

import argparse
import hashlib
import json
import re
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from urllib.request import build_opener, urlopen

from archived_reports import MAX_PAYLOAD, verify_payloads
from legacy_health_history import NeverRedirect


class Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        src = attrs.get("src")
        if tag == "script" and src:
            self.urls.append(src)
        rel = attrs.get("rel") or ""
        href = attrs.get("href")
        if tag == "link" and "stylesheet" in rel.lower().split() and href:
            self.urls.append(href)


def check(base, commit, version=None, reports=False, retained_archive=False):
    base = base.rstrip("/") + "/"
    if reports and retained_archive:
        raise ValueError("Select current reports or the retained archive, not both")

    def fetch(path):
        url = urljoin(base, path)
        if not url.startswith(base):
            raise ValueError(f"Asset leaves manual URL: {path}")
        with urlopen(url, timeout=20) as response:
            return response.read()

    identity = json.loads(fetch("build.json"))
    if identity.get("source_commit") != commit or identity.get("source_dirty") is not False:
        raise ValueError("Published source identity is stale or dirty")
    if version is not None and (
        identity.get("kind") != "release"
        or identity.get("version") != version
        or identity.get("package_version") != version
        or identity.get("release_tag") != "v" + version
    ):
        raise ValueError("Published release version identity mismatch")
    for path, expected in (
        ("index.html", "Health evaluator"),
        ("reference.html", "--version"),
        ("version.html", commit),
    ):
        html = fetch(path).decode()
        if expected not in html or "assets/brand.css" not in html:
            raise ValueError(f"Missing expected content or brand in {path}")
        assets = Assets()
        assets.feed(html)
        for asset in assets.urls:
            if not fetch(asset):
                raise ValueError(f"Empty asset: {asset}")
    brand = fetch("assets/brand.css")
    if hashlib.sha256(brand).hexdigest() != identity["brand"]["sha256"]:
        raise ValueError("Published brand checksum mismatch")
    if reports or retained_archive:
        landing = fetch("index.html").decode()
        if "livingproof-evaluator-health/reports/" not in landing:
            raise ValueError("Missing manual reports link")
    if retained_archive:
        opener = build_opener(NeverRedirect())

        def fetch_archived(name):
            # Names have already been checked against the pinned, safe receipt paths.
            with opener.open(urljoin(base, "reports/" + name), timeout=20) as response:
                return response.read(MAX_PAYLOAD + 1)

        verify_payloads(fetch_archived)
    if reports:
        publication = json.loads(fetch("reports/publication.json"))
        if not isinstance(publication, dict):
            raise ValueError("Reports publication record must be a JSON object")
        if publication.get("release_commit") != commit or (
            version is not None and publication.get("release_tag") != "v" + version
        ):
            raise ValueError("Wrong reports release provenance")
        health_version = publication.get("health_version")
        runtime_image = publication.get("runtime_image")
        if (
            not isinstance(health_version, str)
            or not health_version.strip()
            or not isinstance(runtime_image, str)
            or not runtime_image.strip()
        ):
            raise ValueError(
                "Reports publication record is missing health_version or runtime_image"
            )
        image_match = re.search(r":(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)(?:@|$)", runtime_image)
        expected_image_version = image_match.group(1) if image_match else None
        runs = publication.get("runs")
        if not isinstance(runs, list) or not runs:
            raise ValueError("Reports publication record lists no runs")
        allowed_evaluators = {
            "livingproof-health",
            "livingproof-run-integrity",
            "livingproof-scenario",
        }
        run_id_pattern = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
        sha256_pattern = re.compile(r"[0-9a-f]{64}")

        def is_safe_rel(rel):
            return (
                isinstance(rel, str)
                and bool(rel)
                and not rel.startswith("/")
                and not rel.endswith("/")
                and "\\" not in rel
                and not any(ord(ch) < 32 or ord(ch) == 127 for ch in rel)
                and not any(ch in rel for ch in "?#%")
                and all(part not in {"", ".", ".."} for part in rel.split("/"))
            )

        verdicts = set()
        seen_run_ids = set()
        for entry in runs:
            if not isinstance(entry, dict):
                raise TypeError("Reports publication record contains a non-object run entry")
            run_id = entry.get("id")
            if not isinstance(run_id, str) or run_id_pattern.fullmatch(run_id) is None:
                raise ValueError("Unsafe report run id")
            if run_id in seen_run_ids:
                raise ValueError(f"Duplicate report run id {run_id!r}")
            seen_run_ids.add(run_id)
            expected_detail = f"index.html#run={run_id}&evaluator=livingproof-health"
            if entry.get("detail") != expected_detail:
                raise ValueError(f"Run {run_id} has unexpected detail link {entry.get('detail')!r}")
            verdicts.add(entry.get("health_verdict"))
            manifest = json.loads(fetch(f"reports/runs/{run_id}/run.json"))
            if not isinstance(manifest, dict):
                raise TypeError(f"Run {run_id} manifest must be a JSON object")
            if manifest.get("id") != run_id:
                raise ValueError(f"Run {run_id} manifest id {manifest.get('id')!r} disagrees")
            if expected_image_version:
                provenance = manifest.get("provenance")
                image_meta = provenance.get("image") if isinstance(provenance, dict) else None
                recorded_image_version = (
                    image_meta.get("version") if isinstance(image_meta, dict) else None
                )
                if (
                    not isinstance(recorded_image_version, str)
                    or recorded_image_version != expected_image_version
                ):
                    raise ValueError(
                        f"Run {run_id} recorded image version {recorded_image_version!r}, "
                        f"expected {expected_image_version!r}"
                    )
            evaluators = manifest.get("evaluators")
            if not isinstance(evaluators, list) or not all(isinstance(e, dict) for e in evaluators):
                raise ValueError(f"Run {run_id} has malformed evaluators list")
            eval_ids = [e.get("id") for e in evaluators]
            if not all(isinstance(eid, str) and eid for eid in eval_ids):
                raise ValueError(f"Run {run_id} has invalid evaluator id")
            disallowed = [
                eid for eid in eval_ids if eid == "ai-agent" or eid.startswith("human-review-")
            ]
            if disallowed:
                raise ValueError(f"Run {run_id} includes disallowed evaluators: {disallowed}")
            unexpected = [eid for eid in eval_ids if eid not in allowed_evaluators]
            if unexpected:
                raise ValueError(f"Run {run_id} includes unexpected evaluators: {unexpected}")
            integrity = [e for e in evaluators if e.get("id") == "livingproof-run-integrity"]
            if len(integrity) != 1:
                raise ValueError(f"Run {run_id} must record one livingproof-run-integrity")
            integrity_version = integrity[0].get("version")
            if not isinstance(integrity_version, str) or not integrity_version.strip():
                raise ValueError(f"Run {run_id} is missing livingproof-run-integrity version")
            integrity_result = json.loads(
                fetch(f"reports/runs/{run_id}/evaluators/livingproof-run-integrity/result.json")
            )
            integrity_meta = (
                integrity_result.get("evaluator") if isinstance(integrity_result, dict) else None
            )
            if (
                not isinstance(integrity_meta, dict)
                or integrity_meta.get("id") != "livingproof-run-integrity"
                or integrity_meta.get("version") != integrity_version
            ):
                raise ValueError(f"Run {run_id} Run Integrity result disagrees with manifest")
            health = [e for e in evaluators if e.get("id") == "livingproof-health"]
            if len(health) != 1 or health[0].get("version") != health_version:
                raise ValueError(f"Run {run_id} does not record the published Health version")
            if health[0].get("verdict") != entry.get("health_verdict"):
                raise ValueError(f"Run {run_id} Health verdict differs from the publication record")
            if not fetch(f"reports/runs/{run_id}/evaluators/livingproof-health/result.json"):
                raise ValueError(f"Run {run_id} is missing its Health result")
            artifacts = manifest.get("artifacts")
            if not isinstance(artifacts, list):
                raise TypeError(f"Run {run_id} has malformed artifacts list")
            video_artifacts = [
                a
                for a in artifacts
                if isinstance(a, dict)
                and isinstance(a.get("path"), str)
                and a["path"].endswith((".webm", ".mp4"))
            ]
            if not video_artifacts:
                raise ValueError(f"Run {run_id} is missing recorded video replay media")
            for artifact in video_artifacts:
                rel = artifact["path"]
                if not is_safe_rel(rel):
                    raise ValueError(f"Run {run_id} has unsafe video replay path {rel!r}")
                raw_video = fetch(f"reports/runs/{run_id}/{rel}")
                valid_webm = rel.endswith(".webm") and raw_video.startswith(b"\x1a\x45\xdf\xa3")
                valid_mp4 = (
                    rel.endswith(".mp4") and len(raw_video) >= 12 and raw_video[4:8] == b"ftyp"
                )
                if not (valid_webm or valid_mp4):
                    raise ValueError(f"Run {run_id} video replay has invalid header: {rel}")
                declared_sha = artifact.get("sha256")
                if (
                    not isinstance(declared_sha, str)
                    or sha256_pattern.fullmatch(declared_sha) is None
                    or hashlib.sha256(raw_video).hexdigest() != declared_sha
                ):
                    raise ValueError(f"Run {run_id} video replay SHA-256 mismatch: {rel}")
        if not {"PASS", "FAIL"} <= verdicts:
            raise ValueError("Reports must show a Health PASS and a Health FAIL")
        index = fetch("reports/index.html").decode()
        report_assets = Assets()
        report_assets.feed(index)
        app_assets = [
            url
            for url in report_assets.urls
            if urlsplit(url).path == "app.js" or urlsplit(url).path.endswith("/app.js")
        ]
        css_assets = [url for url in report_assets.urls if urlsplit(url).path.endswith(".css")]
        if not app_assets:
            raise ValueError("Missing interactive reports index")
        if not css_assets:
            raise ValueError("Missing reports stylesheet")
        for asset_ref in [*app_assets, *css_assets]:
            asset_path = urlsplit(asset_ref).path
            if not is_safe_rel(asset_path):
                raise ValueError(f"Unsafe reports asset path {asset_ref!r}")
            if not fetch(f"reports/{asset_path}"):
                raise ValueError(f"Empty reports asset: {asset_ref}")
    print(f"PASS: served manual {commit}; landing, reference, identity and assets")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="Manual base URL, including repository path")
    parser.add_argument("--commit", required=True, help="Expected full source commit SHA")
    parser.add_argument("--version", help="Require the published stable release version")
    report_mode = parser.add_mutually_exclusive_group()
    report_mode.add_argument(
        "--reports", action="store_true", help="Check the released consumer report"
    )
    report_mode.add_argument(
        "--retained-archive",
        action="store_true",
        help="Check the exact archived v1.5.0 report independently of the manual release",
    )
    parser.add_argument("--attempts", type=int, default=1, help="Retry count for Pages propagation")
    args = parser.parse_args()
    if urlsplit(args.url).scheme not in {"http", "https"}:
        parser.error("--url must use HTTP or HTTPS")
    if not re.fullmatch(r"[0-9a-f]{40}", args.commit) or not 1 <= args.attempts <= 6:
        parser.error("Expected a 40-character SHA and 1–6 attempts")
    for attempt in range(args.attempts):
        try:
            check(args.url, args.commit, args.version, args.reports, args.retained_archive)
            return
        except (OSError, TypeError, ValueError, KeyError) as exc:
            if attempt == args.attempts - 1:
                raise SystemExit(f"Published manual verification failed: {exc}") from exc
            time.sleep(10)


if __name__ == "__main__":
    main()
