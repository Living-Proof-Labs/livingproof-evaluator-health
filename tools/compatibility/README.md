# Opt-in registry compatibility probe

This probe compares the historical reader with the approved active registry baseline. It preserves the original recording and its provenance.

Run from the repository root with Python 3.12 and uv (without Python `-O`):

```sh
compat_dir=$(mktemp -d)
uv venv "$compat_dir/baseline" --python 3.12 --no-python-downloads
uv venv "$compat_dir/candidate" --python 3.12 --no-python-downloads
uv pip install --python "$compat_dir/baseline/bin/python" \
  vendor/livingproof_health-1.0.5-py3-none-any.whl \
  'livingproof-common @ https://github.com/Living-Proof-Labs/livingproof-common/releases/download/v1.0.0/livingproof_common-1.0.0-py3-none-any.whl#sha256=8b7795748b54eeb89610f3716245f45db48ac0474465a5abbf974e7075c1476c'
uv pip install --python "$compat_dir/candidate/bin/python" \
  livingproof-health==1.5.9 livingproof-common==1.0.56
uv pip check --python "$compat_dir/baseline/bin/python"
uv pip check --python "$compat_dir/candidate/bin/python"
python tools/compatibility/health_registry.py \
  --baseline-python "$compat_dir/baseline/bin/python" \
  --candidate-python "$compat_dir/candidate/bin/python"
```

The candidate versions are actually published on PyPI. This is an opt-in API
comparison, not a replacement lock or proof of compatibility for every recording.
It checks manifest/media run and configuration identity, observation digest,
original MCAP bytes and digest, strict MCAP structure, and all 614 decoded samples.
Simulator provenance remains simulator; no robot telemetry is inferred.

Recorded local result (Python 3.12.14): both environments passed dependency checks
and produced replay SHA-256
`5796e32436f8415193acd2cb72b8cbe985df636e10783b52526d575442c591ae`.
The 214645-byte input SHA-256 is
`0acbf1037b64f4b3aceaac6a1fcd83fd5b8599943a10c2815a8e09ac636bbef4`.
A copied recording with one modified byte and a copied media manifest with a
different run ID were each rejected before replay.
