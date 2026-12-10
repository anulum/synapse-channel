#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — retain the Vulture report and scanner status
set -euo pipefail

report=${1:?usage: bash tools/run_vulture_report.sh NEW_REPORT_DIRECTORY}
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
mkdir -- "$report"
git -C "$root" rev-parse --verify HEAD > "$report/revision.txt"
git -C "$root" status --short --untracked-files=all -- src > "$report/source-status.txt"
python -I -m vulture --version > "$report/version.txt"

status=0
(
  cd -- "$root"
  python -I -m vulture --config /dev/null --min-confidence 60 src
) > "$report/findings.txt" 2> "$report/stderr.txt" || status=$?
printf '%s\n' "$status" > "$report/exit-code.txt"

case "$status" in
  0|3)
    count=$(wc -l < "$report/findings.txt")
    printf 'Vulture reported %s candidate(s). Review %s/findings.txt.\n' "$count" "$report"
    ;;
  *)
    cat "$report/stderr.txt" >&2
    printf 'Vulture scan failed with status %s.\n' "$status" >&2
    exit "$status"
    ;;
esac
