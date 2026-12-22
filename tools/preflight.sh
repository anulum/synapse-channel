#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — exhaustive verification for explicitly reserved runs.
#
# This is intentionally not the ordinary pre-push hook. Use it when the CEO asks
# for a local exhaustive run in the current turn, resources are explicitly
# reserved, or an owner-authorised release needs local verification. Ordinary
# pushes run seconds-scale metadata/history checks and let CI own the exhaustive
# suite. The one residual gap is the matrix: CI tests Python 3.11–3.15, while this
# script uses only the local interpreter.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 2
V=.venv/bin
fails=()

run() {
  local name="$1"
  shift
  printf '\n== %s ==\n' "$name"
  if "$@"; then
    echo "  ok"
  else
    echo "  FAIL"
    fails+=("$name")
  fi
}

# ci.yml: lint
run "ruff format"          "$V/ruff" format --check src tests benchmarks examples
run "ruff lint"            "$V/ruff" check src tests benchmarks examples
run "import layer contracts" env PYTHONPATH=src "$V/lint-imports" --no-cache --no-logo .importlinter
run "dependency declarations" "$V/deptry" src
run "shellcheck"           bash -o pipefail -c 'git ls-files -z -- "*.sh" "*.bash" "*.zsh" | xargs -0 shellcheck --'
run "hadolint"             tools/run_hadolint.sh
run "capability manifest"  "$V/python" tools/capability_manifest.py --check
run "invariant conformance" "$V/python" tools/invariant_conformance.py --check
run "Linux sealed-launch capabilities" "$V/python" tools/check_platform_security_caps.py
run "dev dependency drift" "$V/python" tools/check_dev_dependency_drift.py --check
run "dependency/tooling audit" "$V/python" tools/audit_dependency_tooling.py --check
run "cockpit CI contract"  "$V/python" tools/check_cockpit_ci.py --check
run "version sync"         "$V/python" tools/check_version_sync.py
run "MCP surface audit"    "$V/python" tools/audit_mcp_surface.py --check
run "release claim hygiene" "$V/python" tools/check_release_claim_hygiene.py --check
run "commercial claim hygiene" "$V/python" tools/check_commercial_claim_hygiene.py --check
run "commit trailer history" "$V/python" tools/check_commit_trailers.py
run "bandit tooling audit" "$V/python" -m bandit -q tools/audit_dependency_tooling.py \
  tools/check_dev_dependency_drift.py
# ci.yml: typecheck
# Semgrep has its own environment (.github/requirements/requirements-semgrep.txt),
# as in the CI lint job; set SEMGREP when its executable is not on PATH.
if command -v "${SEMGREP:-semgrep}" >/dev/null 2>&1; then
  run "semgrep policy"     tools/run_semgrep.sh "${SEMGREP:-semgrep}"
else
  printf '\n== semgrep policy ==\n  FAIL — semgrep not found; install .github/requirements/requirements-semgrep.txt with --no-deps into its own venv and set SEMGREP (mirrors the CI lint job)\n'
  fails+=("semgrep policy")
fi

run "mypy (strict)"        "$V/mypy"
run "pyright"              .github/pyright/node_modules/.bin/pyright --pythonpath "$V/python"
# ci.yml: test (single-version; CI runs the 3.11-3.15 matrix)
run "pytest + coverage"    "$V/python" -m pytest --cov=synapse_channel \
  --cov-report=term-missing --cov-report=xml -q
# ci.yml: reuse
run "reuse lint"           "$V/python" -m reuse lint
# ci.yml: audit (identical flags to .github/workflows/ci.yml)
run "pip-audit"            "$V/python" -m pip_audit --skip-editable --desc --progress-spinner=off
# docs.yml
run "mkdocs (strict)"      "$V/python" -m mkdocs build --strict
rm -rf site coverage.xml

# Replay the configuration and prose lint hooks on the same tracked files as CI.
for hook in yamllint markdownlint taplo vale; do
  run "$hook" env "PATH=$PWD/$V:$PATH" "$V/python" -m pre_commit run "$hook" --all-files
done

# Check spelling before the separate pre-commit workflow runs.
if command -v typos >/dev/null 2>&1; then
  run "typos"              typos --config _typos.toml
else
  printf '\n== typos ==\n  FAIL — typos not installed; run cargo install typos-cli (mirrors the pre-commit gate)\n'
  fails+=("typos")
fi

# scorecard.yml: every action must be pinned to a full commit SHA (PinnedDependencies).
printf '\n== action pinning ==\n'
if grep -rEn 'uses: [^@]+@v[0-9]' .github/workflows/ >/dev/null 2>&1; then
  echo "  FAIL — these actions are pinned to a tag, not a SHA:"
  grep -rEn 'uses: [^@]+@v[0-9]' .github/workflows/ | sed 's/^/    /'
  fails+=("action pinning")
else
  echo "  ok"
fi

echo
if [ ${#fails[@]} -ne 0 ]; then
  printf 'PREFLIGHT FAILED (%d): %s\nDO NOT PUSH.\n' "${#fails[@]}" "${fails[*]}"
  exit 1
fi
printf 'PREFLIGHT GREEN — safe to push.\n'
