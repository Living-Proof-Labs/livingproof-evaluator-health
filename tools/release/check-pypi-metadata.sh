#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail

# Do not hide an OIDC-enabled job from the shared checker's own guard.
if [[ -v ACTIONS_ID_TOKEN_REQUEST_TOKEN || -v ACTIONS_ID_TOKEN_REQUEST_URL ]]; then
  printf '%s\n' 'Run metadata checks in preparation, not in a job with OIDC credentials.' >&2
  exit 1
fi

# Compose mounts this checkout at /workspace and disables Python downloads.
exec bash tools/tooling env GITHUB_WORKSPACE=/workspace METADATA_PACKAGES_DIR=pypi-dist \
  node .release-checker/.github/actions/check-pypi-metadata/check.mjs
