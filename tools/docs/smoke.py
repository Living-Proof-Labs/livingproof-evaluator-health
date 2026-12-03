# SPDX-License-Identifier: Apache-2.0
"""Verify the served manual belongs to the expected clean source revision."""

import argparse
import hashlib
import json
import re
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from urllib.request import urlopen


class Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "script" and attrs.get("src"):
            self.urls.append(attrs["src"])
        if tag == "link" and attrs.get("rel") == "stylesheet":
            self.urls.append(attrs["href"])


class EvaluatorPanels(HTMLParser):
    """Read native Reporter panel headings, not Scenario mentions in prose/JSON."""

    def __init__(self):
        super().__init__()
        self.depth = 0
        self.panels = 0
        self.heading = None
        self.titles = []
        self.links = []
        self.link = None

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "div":
            if self.depth:
                self.depth += 1
            if "eval-tabpanel" in attrs.get("class", "").split():
                self.panels += 1
                if attrs.get("role") != "tabpanel" or self.depth:
                    raise ValueError("Unexpected evaluator panel structure")
                self.depth = 1
        if self.depth and tag == "a":
            self.link = [attrs.get("href"), []]
        if self.depth and tag == "h4":
            self.heading = []

    def handle_data(self, data):
        if self.link is not None:
            self.link[1].append(data)
        if self.heading is not None:
            self.heading.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.link is not None:
            self.links.append((self.link[0], " ".join("".join(self.link[1]).split())))
            self.link = None
        if tag == "h4" and self.heading is not None:
            self.titles.append(" ".join("".join(self.heading).split()))
            self.heading = None
        if tag == "div" and self.depth:
            self.depth -= 1


def require_health_only(html):
    panels = EvaluatorPanels()
    panels.feed(html)
    if panels.depth or panels.panels != 1 or panels.titles != ["Health"]:
        raise ValueError("Expected exactly one evaluator panel: Health")


def recording_reference(html, report, commit=None):
    require_health_only(html)
    panels = EvaluatorPanels()
    panels.feed(html)
    assessment = report["source_bundle"]["assessment"]
    if set(assessment["advisory_results"]) != {"livingproof-health"}:
        raise ValueError("Expected only Health advisory results")
    if (
        commit is not None
        and assessment["advisory_provenance"]["livingproof-health"]["commit"] != commit
    ):
        raise ValueError("Wrong published Health source commit")
    citation = assessment["advisory_results"]["livingproof-health"]["advisory"]["details_file"]
    uri, digest = citation["uri"], citation["sha256"]
    if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*\.json", uri) or not re.fullmatch(
        r"[0-9a-f]{64}", digest
    ):
        raise ValueError("Unsafe or incomplete Recorded data citation")
    if [link for link in panels.links if link[1] == "Recorded data"] != [(uri, "Recorded data")]:
        raise ValueError("Missing or mismatched Recorded data link")
    return uri, digest


def check(base, commit, version=None, reports=False, health_only=False):
    if health_only and not reports:
        raise ValueError("Health-only proof requires release-bound reports")
    base = base.rstrip("/") + "/"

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
    if reports:
        landing = fetch("index.html").decode()
        if "livingproof-evaluator-health/reports/" not in landing:
            raise ValueError("Missing manual reports link")
        publication = json.loads(fetch("reports/publication.json"))
        if publication.get("release_commit") != commit or (
            version is not None and publication.get("release_tag") != "v" + version
        ):
            raise ValueError("Wrong reports release provenance")
        detail = publication["detail"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_-]+/runs/[0-9]+/index\.html", detail):
            raise ValueError("Unsafe report detail link")
        if detail.split("/")[3] != str(publication["verify_run"]):
            raise ValueError("Wrong report run")
        for path in ("reports/index.html", "reports/" + detail):
            html = fetch(path).decode()
            if not html or (path.endswith(detail) and "Health" not in html):
                raise ValueError("Missing published report content")
            if health_only and path == "reports/" + detail:
                directory = "reports/" + detail.removesuffix("index.html")
                report = json.loads(fetch(directory + "report.json"))
                uri, digest = recording_reference(html, report, commit)
                if hashlib.sha256(fetch(directory + uri)).hexdigest() != digest:
                    raise ValueError("Published Recorded data digest mismatch")
    print(f"PASS: served manual {commit}; landing, reference, identity and assets")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="Manual base URL, including repository path")
    parser.add_argument("--commit", required=True, help="Expected full source commit SHA")
    parser.add_argument("--version", help="Require the published stable release version")
    parser.add_argument("--reports", action="store_true", help="Check the released consumer report")
    parser.add_argument(
        "--health-only",
        action="store_true",
        help="Require only Health on the exact published detail (requires --reports)",
    )
    parser.add_argument("--attempts", type=int, default=1, help="Retry count for Pages propagation")
    args = parser.parse_args()
    if urlsplit(args.url).scheme not in {"http", "https"}:
        parser.error("--url must use HTTP or HTTPS")
    if not re.fullmatch(r"[0-9a-f]{40}", args.commit) or not 1 <= args.attempts <= 6:
        parser.error("Expected a 40-character SHA and 1–6 attempts")
    for attempt in range(args.attempts):
        try:
            check(args.url, args.commit, args.version, args.reports, args.health_only)
            return
        except (OSError, ValueError, KeyError) as exc:
            if attempt == args.attempts - 1:
                raise SystemExit(f"Published manual verification failed: {exc}") from exc
            time.sleep(10)


if __name__ == "__main__":
    main()
