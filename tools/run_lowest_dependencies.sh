#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — installed-wheel checks at the lowest direct dependencies
set -euo pipefail

wheel=$(realpath -e -- "${1:?usage: run_lowest_dependencies.sh WHEEL OUTPUT_DIR [PYTHON]}")
output=${2:?supply a fresh output directory}
target_python=${3:-python}
tooling_site=$(python -I -c 'import sysconfig; print(sysconfig.get_path("purelib"))')

# Start with an empty directory so the resolver cannot reuse earlier pins.
mkdir -- "$output"
output=$(realpath -e -- "$output")
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
pytest_parent=${SYNAPSE_LOWEST_PYTEST_PARENT:-$output}
runtime="$output/runtime"
pytest_base=$(mktemp -d -- "$pytest_parent/synapse-lowest.XXXXXXXX")
trap 'rm -rf -- "$runtime" "$pytest_base"' EXIT

build_constraints=.github/requirements/requirements-dev.txt
# tpm2-pytss 2.3.0, the lowest accepted [tpm2] release, preprocesses the TSS2 headers with the
# host's `cpp` for pycparser. GCC 15 preprocesses as C23 by default, whose <stddef.h> declares
# nullptr_t, which pycparser cannot parse. The C17 dialect that release was written against
# keeps the declaration out, so the build sees a `cpp` that selects it.
real_cpp=$(command -v cpp)
c17_tools="$output/c17-tools"
mkdir -- "$c17_tools"
cat >"$c17_tools/cpp" <<EOF
#!/bin/sh
exec "$real_cpp" -std=gnu17 "\$@"
EOF
chmod 0755 -- "$c17_tools/cpp"
export PATH="$c17_tools:$PATH"
uv venv --no-python-downloads --python "$target_python" "$runtime"
python_bin="$runtime/bin/python"

# The aggregate runtime extra and the separate gRPC extra cover the
# production profiles. The TPM binding requires a hash-pinned source build.
uv pip compile pyproject.toml --extra all --extra a2a-grpc \
    --resolution lowest-direct --generate-hashes --no-header --python "$python_bin" \
    --only-binary=:all: --no-binary=tpm2-pytss --require-build-hashes \
    --build-constraints "$build_constraints" --output-file "$output/lowest-direct.txt"

uv pip install --python "$python_bin" --require-hashes \
    --only-binary=:all: --no-binary=tpm2-pytss --require-build-hashes \
    --build-constraints "$build_constraints" -r "$output/lowest-direct.txt"

python -I - "$wheel" "$output/built-wheel.txt" <<'PY'
import hashlib
from pathlib import Path
import sys

wheel, requirements = map(Path, sys.argv[1:])
with wheel.open("rb") as source:
    digest = hashlib.file_digest(source, "sha256").hexdigest()
requirements.write_text(f"synapse-channel @ {wheel.as_uri()}#sha256={digest}\n")
PY
uv pip install --python "$python_bin" --require-hashes --no-deps -r "$output/built-wheel.txt"
uv pip check --python "$python_bin"
uv pip list --python "$python_bin" --format json >"$output/installed.json"

"$python_bin" -I tools/websockets_compatibility_smoke.py --forbid-package-root "$PWD/src" |
    tee "$output/websocket-smoke.json"

# Keep pytest plugins and their dependencies behind the runtime packages.
# The tests stop at any other package than the one named here: the installed wheel.
runtime_site=$("$python_bin" -I -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
env -u PYTHONPATH -u PYTEST_ADDOPTS PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
    SYNAPSE_TESTED_PACKAGE="$runtime_site/synapse_channel" \
    PATH="$runtime/bin:$PATH" "$python_bin" -I -c '
import sys
sys.path.append(sys.argv.pop(1))
import pytest
raise SystemExit(pytest.main(sys.argv[1:]))
' "$tooling_site" -q -p no:cacheprovider -p pytest_asyncio.plugin \
    --basetemp "$pytest_base" --junitxml "$output/runtime-tests.xml" \
    tests/test_mcp_http_application.py::test_native_identities_mutations_resources_and_reconnect \
    tests/test_a2a_grpc.py::test_native_grpc_exchange_preserves_operation_observation \
    tests/test_persistence_sqlcipher.py::test_encrypted_event_store_round_trip \
    tests/test_at_rest_pkcs11.py::test_generate_wraps_on_token_and_round_trips \
    tests/test_at_rest_tpm2.py::test_generate_wraps_in_tpm_and_round_trips \
    tests/test_at_rest_cloud_hsm.py::test_real_kms_sdk_envelope_round_trip_uses_only_the_loopback_endpoint \
    tests/test_otel_metrics_export.py::test_default_factory_exports_to_a_real_local_collector \
    tests/test_semantic_tree_sitter.py::test_real_local_grammars_extract_qualified_declarations \
    tests/test_wasm_sandbox_exec.py

"$python_bin" -I - "$output/runtime-tests.xml" <<'PY'
import sys
from xml.etree import ElementTree

suite = ElementTree.parse(sys.argv[1]).getroot().find("testsuite")
if suite is None or suite.get("skipped") != "0":
    raise SystemExit("The lowest-dependencies lane requires every selected test to run.")
PY
