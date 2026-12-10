#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — record and compare independently built package digests
set -euo pipefail
shopt -s nullglob

canonical=${1:?usage: bash tools/compare_release_payloads.sh CANONICAL REBUILT NEW_REPORT_DIR}
rebuilt=${2:?provide the independently rebuilt package directory}
report=${3:?provide a new comparison report directory}
mkdir -- "$report"

payload_sums() (
  cd -- "$1"
  wheels=(*.whl)
  sources=(*.tar.gz)
  if [[ ${#wheels[@]} -ne 1 || ${#sources[@]} -ne 1 ]]; then
    printf '%s contains %s wheel(s) and %s source archive(s); expected one of each.\n' \
      "$1" "${#wheels[@]}" "${#sources[@]}" >&2
    exit 2
  fi
  if [[ ! -f "${wheels[0]}" || -L "${wheels[0]}" || ! -f "${sources[0]}" || -L "${sources[0]}" ]]; then
    printf '%s contains a package that is not a regular file.\n' "$1" >&2
    exit 2
  fi
  sha256sum -- "${wheels[0]}" "${sources[0]}"
)

payload_sums "$canonical" > "$report/canonical.sha256"
payload_sums "$rebuilt" > "$report/rebuilt.sha256"
diff -u --label canonical --label rebuilt "$report/canonical.sha256" "$report/rebuilt.sha256" \
  | tee "$report/comparison.txt"
