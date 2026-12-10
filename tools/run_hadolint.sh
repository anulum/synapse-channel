#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — lint the repository's tracked Docker and Container build recipes.
set -euo pipefail

hadolint_bin="${1:-hadolint}"
if ! command -v "$hadolint_bin" >/dev/null 2>&1; then
  printf 'Hadolint executable not found: %s\n' "$hadolint_bin" >&2
  exit 1
fi
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

git ls-files -z -- \
  ':(icase,glob)**/Dockerfile' ':(icase,glob)**/Dockerfile.*' ':(icase,glob)**/*.Dockerfile' \
  ':(icase,glob)**/Containerfile' ':(icase,glob)**/Containerfile.*' ':(icase,glob)**/*.Containerfile' |
  xargs -0 "$hadolint_bin" --failure-threshold style --
