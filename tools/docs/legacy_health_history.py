# SPDX-License-Identifier: Apache-2.0
"""Recover the one explicitly pinned Health report baseline into unpublished staging."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
import json
import os
from pathlib import Path, PurePosixPath
import re
from tempfile import TemporaryDirectory
from time import sleep
import urllib.error
import urllib.parse
import urllib.request


REPO = "Living-Proof-Labs/livingproof-evaluator-health"
BASE = "https://docs.livingprooflabs.com/livingproof-evaluator-health/"
SOURCE = "a03164f865e5e170c925dbd2c4c82d7e57536d45"
RUN = 46222733869
LIVE_DEPLOYMENT = 8139991721
LIVE_SUCCESS = 23411356182
DOCS_RUN = 46223378880
BUILD = "b41cbffb582587bff864b3625f7f97c097fe41219cca8c5468f5476f54aad1e5"
RECEIPT = "909275884c5812e272367ab6f96cd5317f355a30efa85636872537f7c0b2ef2e"
RECEIPT_PATH = Path(__file__).with_name("legacy_health_history.json")
CUTOFF = datetime(2026, 12, 6, 4, 6, 47, tzinfo=timezone.utc)
EXPECTED_DEPLOY = (1470971898, DOCS_RUN, 1, SOURCE, LIVE_DEPLOYMENT, LIVE_SUCCESS)
REPORTS = Path("artifacts/reports-site/reports")
PRODUCER = Path("artifacts/published-consumer/publication.json")
SCENARIO = "unitree-g1/stock-mujoco-hallway/"
PREFIX = f"{SCENARIO}runs/{RUN}/"
STATIC = {
    "index.html",
    "open.js",
    "site.json",
    "styles.css",
    SCENARIO + "index.html",
    SCENARIO + "latest/index.html",
}
MEDIA = {
    "evidence/mcap/mcap/trial-01.mcap",
    "evidence/mcap/mcap/trial-01.robot.mcap",
    "evidence/video/trial-01-fail.mp4",
}
SAFE = re.compile(r"^[A-Za-z0-9_.\-/]+$")


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def digest(blob):
    return sha256(blob).hexdigest()


def safe(path):
    require(
        SAFE.fullmatch(path)
        and not path.startswith("/")
        and path == str(PurePosixPath(path))
        and not {"..", "."} & set(PurePosixPath(path).parts),
        "unsafe relative path",
    )
    return path


class NeverRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("redirect forbidden")


def fetch(path, limit, *, opener=None):
    safe(path)
    url = BASE + path
    opener = opener or urllib.request.build_opener(NeverRedirect())
    request = urllib.request.Request(url, headers={"Cache-Control": "no-cache"})
    for attempt in range(3):
        try:
            with opener.open(request, timeout=12) as stream:
                require(stream.status == 200 and stream.geturl() == url, "wrong HTTP response")
                data = stream.read(limit + 1)
            require(len(data) <= limit, "response too large")
            return data
        except (TimeoutError, urllib.error.URLError) as error:
            if attempt == 2 or (
                isinstance(error, urllib.error.URLError)
                and not isinstance(error.reason, TimeoutError)
            ):
                raise
            sleep(attempt + 1)
    raise AssertionError("unreachable")


def current_deployment(token=None):
    from reports_backup import last_deployment

    result = last_deployment(
        REPO, token, "https://api.github.com", "main", None, "deploy", ".github/workflows/docs.yml"
    )
    if result is None:
        return None
    run, repository = result
    return (
        repository,
        run["id"],
        run["run_attempt"],
        run["head_sha"],
        run["_deployment_id"],
        run["_success_id"],
    )


class References(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        self.links.extend(
            value for key, value in attrs if key in {"href", "src", "poster"} and value
        )


def linked_reports(files):
    linked = set()
    for name, data in files.items():
        if not name.endswith(".html"):
            continue
        parser = References()
        parser.feed(data.decode())
        for raw in parser.links:
            u = urllib.parse.urlsplit(urllib.parse.urljoin(BASE + "reports/" + name, raw))
            if (u.scheme, u.netloc) != ("https", "docs.livingprooflabs.com"):
                continue  # Original external advisory/documentation links are not recovery input.
            prefix = "/livingproof-evaluator-health/reports/"
            if not u.path.startswith(prefix):
                continue  # Links back to the enclosing manual are outside this reports subtree.
            require(not u.query, "unexpected queried local report URL")
            path = urllib.parse.unquote(u.path.removeprefix(prefix))
            if not path or path.endswith("/"):
                path += "index.html"
            linked.add(safe(path))
    require(linked <= files.keys(), f"missing local HTML targets {linked - files.keys()}")
    require(
        {PREFIX + "index.html", SCENARIO + "index.html"} <= linked,
        "historical run/index not linked",
    )


def verify_tree_model(files):
    sums = files[PREFIX + "SHA256SUMS"].decode().splitlines()
    observed = {}
    for line in sums:
        match = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        require(match is not None, "malformed original checksum record")
        value, name = match.groups()
        path = PREFIX + safe(name)
        require(
            path not in observed and path in files and digest(files[path]) == value,
            "historical checksum mismatch",
        )
        observed[path] = value
    require(
        len(observed) == 18 and {PREFIX + m for m in MEDIA} <= observed.keys(),
        "historical evidence coverage missing",
    )
    require(
        files.keys() == STATIC | {PREFIX + "SHA256SUMS"} | observed.keys(),
        "historical tree incomplete",
    )
    site = json.loads(files["site.json"])
    require(
        (site.get("robot"), site.get("scenarios"), site.get("runs")) == ("unitree-g1", 1, 1),
        "original site inventory changed",
    )
    doc = json.loads(files[PREFIX + "run.json"])
    require(
        doc["run"]["id"] == str(RUN)
        and doc["run"]["url"] == f"https://github.com/{REPO}/actions/runs/{RUN}",
        "wrong historical report source",
    )
    linked_reports(files)


def unoccupied(destination):
    require(not destination.exists() and not destination.is_symlink(), "output already exists")
    require(
        destination.parent.is_absolute()
        and destination.parent.is_dir()
        and destination.parent.resolve() == destination.parent,
        "output parent may not be a symlink or noncanonical path",
    )


def require_before_cutoff(now=None):
    require(
        (now or datetime.now(timezone.utc)) < CUTOFF,
        "legacy recovery reached the original seven-day media cutoff; leave live history unchanged",
    )


def receipt(path=RECEIPT_PATH):
    data = path.read_bytes()
    require(digest(data) == RECEIPT, "wrong independently verified receipt bytes")
    return json.loads(data)


def stage(destination, *, read=fetch, deployment=current_deployment, now=None):
    require_before_cutoff(now)
    unoccupied(destination)
    wanted = receipt()
    require(deployment() == EXPECTED_DEPLOY, "official deployed Pages tuple changed")
    before = read("build.json", 32_768)
    require(digest(before) == BUILD, "live prior manual identity changed")
    build = json.loads(before)
    require(
        build.get("release_tag") == "v1.5.0"
        and build.get("source_commit") == SOURCE
        and build.get("source_dirty") is False,
        "wrong historical manual",
    )
    files = {}
    for name, expected in wanted["files"].items():
        safe(name)
        payload = read("reports/" + name, 2_000_000)
        require(digest(payload) == expected, f"live report bytes differ: {name}")
        files[name] = payload
    verify_tree_model(files)
    for name in ("site.json", "index.html", PREFIX + "SHA256SUMS"):
        require(read("reports/" + name, 32_768) == files[name], "live report moved during read")
    require(
        read("build.json", 32_768) == before and deployment() == EXPECTED_DEPLOY,
        "live deployment moved during read",
    )
    with TemporaryDirectory(dir=destination.parent) as tmp:
        root = Path(tmp) / "reports"
        for name, data in files.items():
            path = root / safe(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as out:
                out.write(data)
        require_before_cutoff(now)
        unoccupied(destination)
        root.rename(destination)
    print(f"Authenticated {len(files)} legacy report files and {len(MEDIA)} media files locally.")


def require_current_run(env):
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_bytes())
    staged = json.loads(PRODUCER.read_bytes())
    verify = event["workflow_run"]
    commit = env.get("GITHUB_SHA")
    require(
        env.get("GITHUB_REPOSITORY") == REPO
        and env.get("GITHUB_REF") == "refs/heads/main"
        and env.get("GITHUB_REF_PROTECTED") == "true"
        and env.get("GITHUB_EVENT_NAME") == "workflow_run"
        and event["action"] == "completed"
        and staged["release_commit"] == env["RELEASE_COMMIT"] == commit
        and re.fullmatch(r"[0-9a-f]{40}", commit or "")
        and commit != SOURCE
        and staged["release_tag"] == env["RELEASE_TAG"] == "v" + env["RELEASE_VERSION"]
        and re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", staged["release_tag"])
        and verify["path"] == ".github/workflows/verify.yml"
        and verify["event"] == "push"
        and verify["conclusion"] == "success"
        and verify["head_branch"] == "main"
        and verify["head_sha"] == commit
        and event["repository"]["id"] == verify["head_repository"]["id"] == 1470971898
        and verify["id"] == staged["verify_run"] != RUN
        and verify["run_attempt"] == staged["verify_attempt"],
        "legacy recovery requires the exact current protected release and verified source",
    )
    return staged["verify_run"]


def native_history_absent(error):
    """Recognize only v6.2.6's exact absence cases for the approved baseline."""
    return (
        re.fullmatch(
            r"No earlier github-pages artifact on main \([^\r\n)]+\), but "
            + re.escape(BASE + "reports/site.json")
            + r" is live: the artifact probably expired\. Refusing to publish "
            r"a site without its run history; run with reset-history to start anew\.",
            str(error),
        )
        is not None
        or re.fullmatch(
            r"The last successfully deployed Pages artifact \(15294557604, [0-9T:.+Z-]+\) "
            r"has expired; restoring would drop the published run history\.",
            str(error),
        )
        is not None
    )


def prepare(env):
    from reports_restore import SiteError, restore

    token = env["GH_TOKEN"]
    action_options = dict(
        repository=REPO,
        token=token,
        site_url=BASE,
        current_run=int(env["GITHUB_RUN_ID"]),
        dry_run=True,
    )
    with TemporaryDirectory() as tmp:
        try:
            native = restore(Path(tmp), **action_options)
        except SiteError as error:
            if not native_history_absent(error):
                raise
        else:
            if isinstance(native, dict) and type(native.get("id")) is int and native["id"] > 0:
                return "auto"
            require(native is None, "unexpected native history probe result")
            # Two missing markers say nothing about a known successful deployment.
            require(
                current_deployment(token) is None,
                "native history probe returned no history for a previously deployed site",
            )
            return "auto"
    require_current_run(env)
    REPORTS.parent.mkdir(parents=True, exist_ok=True)
    stage(REPORTS.absolute(), deployment=lambda: current_deployment(env["GH_TOKEN"]))
    return "false"


def verify_preserved(env):
    require_before_cutoff()
    new_run = require_current_run(env)
    require(
        current_deployment(env["GH_TOKEN"]) == EXPECTED_DEPLOY, "last live Pages deployment changed"
    )
    require(digest(fetch("build.json", 32_768)) == BUILD, "live prior manual identity changed")
    wanted = receipt()["files"]
    expected = {name: d for name, d in wanted.items() if name.startswith(PREFIX)}
    retained = REPORTS / PREFIX
    actual = {}
    require(retained.is_dir() and not retained.is_symlink(), "old report route disappeared")
    for path in retained.rglob("*"):
        require(not path.is_symlink(), "unexpected symlink in restored history")
        if path.is_file():
            actual[path.relative_to(REPORTS).as_posix()] = digest(path.read_bytes())
    require(actual == expected, "old report/evidence changed during normal site build")
    require(
        len(list(REPORTS.glob(f"*/*/runs/{new_run}/index.html"))) == 1,
        "new verified report is missing or duplicated",
    )
    require_before_cutoff()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "check"))
    a = parser.parse_args()
    if a.command == "prepare":
        mode = prepare(os.environ)
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as f:
            print(f"restore={mode}", file=f)
            if mode == "false":
                print(f"cutoff={int(CUTOFF.timestamp())}", file=f)
    else:
        verify_preserved(os.environ)


if __name__ == "__main__":
    main()
