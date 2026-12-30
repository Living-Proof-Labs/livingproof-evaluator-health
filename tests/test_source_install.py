# SPDX-License-Identifier: Apache-2.0
"""Run the documented released-source install verbatim, not a wheel approximation."""

import json
import os
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

_TRANSIENT_NETWORK_MARKERS = (
    "failed to connect",
    "could not resolve host",
    "temporary failure in name resolution",
    "timed out",
    "operation too slow",
    "connection reset",
    "connection refused",
    "network is unreachable",
    "unexpected disconnect",
    "early eof",
    "recv failure",
    "error sending request for url",
    "tls handshake",
    "ssl connect",
    "500 internal server error",
    "502 bad gateway",
    "503 service unavailable",
    "504 gateway timeout",
    "http 500",
    "http 502",
    "http 503",
    "http 504",
)


def _is_transient_network_error(output: str) -> bool:
    lowered = output.lower()
    return any(marker in lowered for marker in _TRANSIENT_NETWORK_MARKERS)


def _run_released_source_install(
    script: str,
    base_dir: Path,
    env: dict[str, str],
    *,
    max_attempts: int = 3,
    attempt_timeout: int = 120,
    retry_delay_s: float = 2.0,
) -> tuple[subprocess.CompletedProcess[str], Path]:
    attempt_env = {
        **env,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_HTTP_LOW_SPEED_LIMIT": "1000",
        "GIT_HTTP_LOW_SPEED_TIME": "30",
        "UV_HTTP_TIMEOUT": "30",
    }
    last_result: subprocess.CompletedProcess[str] | None = None
    last_work_dir = base_dir
    for attempt in range(1, max_attempts + 1):
        work_dir = base_dir / f"attempt-{attempt}"
        work_dir.mkdir(parents=True, exist_ok=True)
        last_work_dir = work_dir
        try:
            result = subprocess.run(
                ["bash", "-eu", "-c", script],
                cwd=work_dir,
                env=attempt_env,
                capture_output=True,
                text=True,
                timeout=attempt_timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            if attempt == max_attempts:
                raise
            time.sleep(retry_delay_s * attempt)
            continue
        last_result = result
        if result.returncode == 0:
            return result, work_dir
        if (
            not _is_transient_network_error(result.stdout + result.stderr)
            or attempt == max_attempts
        ):
            return result, work_dir
        time.sleep(retry_delay_s * attempt)
    assert last_result is not None
    return last_result, last_work_dir


def test_released_source_install_retries_transient_network_failure(monkeypatch, tmp_path):
    calls: list[Path] = []
    sleeps: list[float] = []

    def fake_run(cmd, *, cwd, env, capture_output, text, timeout, check):
        calls.append(cwd)
        if len(calls) == 1:
            return subprocess.CompletedProcess(
                cmd,
                1,
                stdout="",
                stderr="fatal: unable to access 'https://github.com/...': "
                "Failed to connect to github.com port 443 after 136185 ms: Couldn't connect to server",
            )
        if len(calls) == 2:
            return subprocess.CompletedProcess(
                cmd,
                128,
                stdout="",
                stderr="error: RPC failed; curl 28 Operation too slow. "
                "Less than 1000 bytes/sec transferred the last 30 seconds",
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(time, "sleep", sleeps.append)

    result, work_dir = _run_released_source_install("echo hi", tmp_path, {}, retry_delay_s=1.5)
    assert result.returncode == 0
    assert len(calls) == 3
    assert len(set(calls)) == 3
    assert work_dir == calls[2]
    assert sleeps == [1.5, 3.0]


def test_released_source_install_retries_timeout_then_succeeds(monkeypatch, tmp_path):
    calls: list[Path] = []
    sleeps: list[float] = []

    def fake_run(cmd, *, cwd, env, capture_output, text, timeout, check):
        calls.append(cwd)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(cmd, timeout)
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(time, "sleep", sleeps.append)

    result, work_dir = _run_released_source_install("echo hi", tmp_path, {}, retry_delay_s=1.0)
    assert result.returncode == 0
    assert len(calls) == 2
    assert work_dir == calls[1]
    assert sleeps == [1.0]


def test_released_source_install_exhausts_transient_network_retries(monkeypatch, tmp_path):
    calls: list[Path] = []
    sleeps: list[float] = []

    def fake_run(cmd, *, cwd, env, capture_output, text, timeout, check):
        calls.append(cwd)
        return subprocess.CompletedProcess(
            cmd,
            1,
            stdout="",
            stderr="Operation too slow. Less than 1000 bytes/sec transferred the last 30 seconds",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(time, "sleep", sleeps.append)

    result, work_dir = _run_released_source_install(
        "echo hi", tmp_path, {}, max_attempts=3, retry_delay_s=1.0
    )
    assert result.returncode == 1
    assert len(calls) == 3
    assert work_dir == calls[-1]
    assert sleeps == [1.0, 2.0]


def test_released_source_install_reraises_timeout_after_max_attempts(monkeypatch, tmp_path):
    calls: list[Path] = []
    sleeps: list[float] = []

    def fake_run(cmd, *, cwd, env, capture_output, text, timeout, check):
        calls.append(cwd)
        raise subprocess.TimeoutExpired(cmd, timeout)

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(time, "sleep", sleeps.append)

    import pytest

    with pytest.raises(subprocess.TimeoutExpired):
        _run_released_source_install(
            "echo hi", tmp_path, {}, max_attempts=3, attempt_timeout=15, retry_delay_s=1.0
        )
    assert len(calls) == 3
    assert sleeps == [1.0, 2.0]


def test_released_source_install_does_not_retry_non_network_failure(monkeypatch, tmp_path):
    calls: list[Path] = []
    sleeps: list[float] = []

    def fake_run(cmd, *, cwd, env, capture_output, text, timeout, check):
        calls.append(cwd)
        return subprocess.CompletedProcess(cmd, 2, stdout="", stderr="AssertionError: bad version")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(time, "sleep", sleeps.append)

    result, _ = _run_released_source_install("echo hi", tmp_path, {}, retry_delay_s=1.0)
    assert result.returncode == 2
    assert len(calls) == 1
    assert sleeps == []


def test_documented_released_source_install_and_replay(tmp_path):
    guide = (ROOT / "docs/guide.md").read_text()
    example = guide.split("<!-- released-source-install:start -->", 1)[1].split(
        "<!-- released-source-install:end -->", 1
    )[0]
    script = example.strip().removeprefix("```sh\n").removesuffix("```")
    fixture = ROOT / "tests/fixtures/original-recording"
    env = {
        **os.environ,
        "HEALTH_EVIDENCE": str(fixture / "evidence"),
        "HEALTH_MEDIA": str(fixture / "media"),
    }
    # These variables select only the caller's input directories. The release
    # URL, venv, installation and CLI commands come unchanged from the manual.
    result, work_dir = _run_released_source_install(script, tmp_path, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "livingproof-evaluator-health 1.1.0" in result.stdout.splitlines()
    data = (work_dir / "health.json").read_bytes()
    report = json.loads(data)
    assert report["evaluator_version"] == "1.1.0"
    assert report["health_version"] == "1.0.5"
    assert report["simulator"]["sample_count"] == 614
    assert report["simulator"]["minimum_recorded_base_height_by_frame"] == {
        "world": {"height_m": 0.74637, "time_ns": "4440000000"}
    }
    assert report["robot"]["status"] == "robot stream not declared by this media version"
    repeat = subprocess.run(
        [
            str(work_dir / ".health-env/bin/python"),
            "-m",
            "livingproof_evaluator_health",
            "--evidence",
            env["HEALTH_EVIDENCE"],
            "--media",
            env["HEALTH_MEDIA"],
            "--trial",
            "1",
            "--output",
            "repeat.json",
        ],
        cwd=work_dir,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert repeat.returncode == 0, repeat.stderr
    assert data == (work_dir / "repeat.json").read_bytes()
