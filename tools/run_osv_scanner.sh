#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — scan the committed lock files with OSV-Scanner
#
# Usage: tools/run_osv_scanner.sh OSV_SCANNER
#
# OSV_SCANNER is the executable tools/install_osv_scanner.py installed. Every
# tracked hash-locked requirement profile, PEP 751 and npm lock file is scanned, except
# Semgrep's own lock, which tools/pip_audit_gate.py audits against OSV under
# its expiring exceptions. The scanner's exit status is the result (non-zero
# on a known vulnerability).
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."

scanner=${1:?usage: tools/run_osv_scanner.sh OSV_SCANNER}
locks=()
while IFS= read -r lock; do
  case "$lock" in
    # Semgrep's own lock carries advisories under expiring exceptions; ci.yml
    # audits it against OSV through tools/pip_audit_gate.py instead.
    .github/requirements/requirements-semgrep.txt) continue ;;
    *.txt) locks+=("--lockfile=requirements.txt:$lock") ;;
    *) locks+=("--lockfile=$lock") ;;
  esac
done < <(git ls-files -- '.github/requirements/*.txt' '*package-lock.json' 'pylock.toml')
if [ "${#locks[@]}" -eq 0 ]; then
  printf 'no committed lock file to scan\n' >&2
  exit 2
fi
exec "$scanner" scan source "${locks[@]}"
