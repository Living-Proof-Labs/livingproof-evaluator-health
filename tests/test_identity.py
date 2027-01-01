# SPDX-License-Identifier: Apache-2.0
"""Evaluator version identity for released and CI candidate wheels."""

import pytest

from livingproof_evaluator_health import identity


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2.3.40", "2.3.40"),
        ("2.3.33.dev1510+gha.53075477449.1", "2.3.33-dev.1510+gha.53075477449.1"),
        ("2.3.33.dev1510+gha.53075477449.2", "2.3.33-dev.1510+gha.53075477449.2"),
        ("2.3.33.dev4", "2.3.33-dev.4"),
        ("0.1.dev0", "0.1.0-dev.0"),
    ],
)
def test_installed_package_identity(raw, expected, monkeypatch):
    monkeypatch.setattr(identity, "version", lambda _: raw)
    assert identity.package_version() == expected


def test_unsupported_version_cannot_claim_unrelated_release(monkeypatch):
    monkeypatch.setattr(identity, "version", lambda _: "unrecognized")
    with pytest.raises(ValueError, match="Unsupported evaluator package version"):
        identity.package_version()
