#!/bin/bash -eu
# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — compile the Atheris fuzzers for ClusterFuzzLite
#
# The protocol decoder harness imports only the standard library and the
# synapse_channel package, so it builds from src/ with no install step. It
# loads Atheris through importlib (so the module imports without it), which
# PyInstaller cannot see; --hidden-import bundles it.
compile_python_fuzzer tools/fuzz_protocol_decode.py --paths=src --hidden-import=atheris
