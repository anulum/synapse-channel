# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — ClusterFuzzLite build image, pinned by digest (OSS-Fuzz Python builder with Atheris)
FROM gcr.io/oss-fuzz-base/base-builder-python@sha256:6c53ab0a60763cad8ef18ffa800ec052d5418c0321cd7e851ca8e86358bff3b6
COPY . $SRC/synapse-channel
WORKDIR $SRC/synapse-channel
COPY .clusterfuzzlite/build.sh $SRC/
