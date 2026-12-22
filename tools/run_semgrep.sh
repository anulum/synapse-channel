#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — run the Semgrep policy: its rule cases first, then the scan
#
# Usage: tools/run_semgrep.sh [SEMGREP]
#
# SEMGREP is the semgrep executable (default: semgrep on PATH). Install it from
# .github/requirements/requirements-semgrep.txt, with --no-deps, into its own
# virtual environment;
# the CI lint job does exactly that and then runs this script.
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."

semgrep=${1:-semgrep}
if ! command -v "$semgrep" >/dev/null 2>&1; then
  printf 'semgrep not found (%s): install .github/requirements/requirements-semgrep.txt with --no-deps into its own virtual environment\n' "$semgrep" >&2
  exit 127
fi
export SEMGREP_SEND_METRICS=off SEMGREP_ENABLE_VERSION_CHECK=0

# Every rule must report each `ruleid:` case and no `ok:` case.
"$semgrep" --test --config tools/semgrep/ tests/semgrep/
# Production code: the package, the tools, the benchmarks and the examples.
"$semgrep" scan --metrics=off --disable-version-check --error \
  --config tools/semgrep/ src tools benchmarks examples
