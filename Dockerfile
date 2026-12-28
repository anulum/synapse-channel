# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — container image for the coordination hub

# Build the wheel in a throwaway stage so the runtime image carries no build tools.
FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a AS build
ARG SOURCE_DATE_EPOCH=0
ENV SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH}
WORKDIR /src
COPY .github/requirements/requirements-container-build.txt /tmp/requirements-container-build.txt
COPY pyproject.toml README.md ./
COPY LICENSE NOTICE.md ./
COPY LICENSES ./LICENSES
COPY src ./src
RUN python -m pip install --no-cache-dir --no-compile --no-deps \
        --only-binary=:all: --require-hashes \
        -r /tmp/requirements-container-build.txt \
    && python -m build --wheel --no-isolation --outdir /dist

FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a
LABEL org.opencontainers.image.title="synapse-channel" \
      org.opencontainers.image.description="Local-first multi-agent coordination hub" \
      org.opencontainers.image.licenses="AGPL-3.0-or-later" \
      org.opencontainers.image.source="https://github.com/anulum/synapse-channel"

# Debian's fixes published after the base image was built come from pinned
# snapshots of its archive and security feed, so every build of one commit
# installs the same package versions; the upgrade's logs and caches leave.
# The hub starts no program that raises its rights, so none in the image can:
# mount, su, passwd and the like lose their set-user-ID and set-group-ID bits.
RUN sed -i \
        -e 's|URIs: http://deb.debian.org/debian$|URIs: https://snapshot.debian.org/archive/debian/20261223T000000Z|g' \
        -e 's|URIs: http://deb.debian.org/debian-security$|URIs: https://snapshot.debian.org/archive/debian-security/20261223T000000Z|g' \
        /etc/apt/sources.list.d/debian.sources \
    && printf 'Acquire::Check-Valid-Until "false";\n' > /etc/apt/apt.conf.d/99snapshot \
    && apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y \
    && find / -xdev -type f -perm /6000 -exec chmod a-s {} + \
    && rm -rf /var/lib/apt/lists/* \
    && rm -f /var/cache/ldconfig/aux-cache /var/log/apt/history.log \
        /var/log/apt/term.log /var/log/dpkg.log

# Run as an unprivileged user; persist the durable log under /data.
RUN useradd --create-home --uid 10001 synapse && mkdir /data && chown synapse /data
COPY .github/requirements/requirements-container.txt /tmp/requirements-container.txt
COPY --from=build /dist/*.whl /tmp/
RUN python -m pip install --no-cache-dir --no-compile --no-deps \
        --only-binary=:all: --require-hashes \
        -r /tmp/requirements-container.txt \
    && python -m pip install --no-cache-dir --no-compile --no-deps --no-index /tmp/*.whl \
    && rm -f /tmp/*.whl /tmp/requirements-container.txt
USER 10001
WORKDIR /home/synapse
EXPOSE 8876
VOLUME ["/data"]

# A liveness probe so orchestrators can tell whether the hub accepts connections.
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD ["synapse", "health", "--uri", "ws://127.0.0.1:8876"]

# Bind 0.0.0.0 so the port is reachable across the container boundary; an
# in-container loopback bind would leave published ports dead. The bind is
# fail-closed: without --token the exposure guard raises InsecureBindError and
# refuses to start, unless --insecure-off-loopback explicitly accepts a
# host-guarded publish (the shipped docker-compose.yml publishes loopback-only).
# See SECURITY.md "Container image bind posture" and docs/deployment.md.
ENTRYPOINT ["synapse"]
CMD ["hub", "--host", "0.0.0.0", "--port", "8876", \
     "--advertised-host", "127.0.0.1:8876", \
     "--db", "/data/hub.db", "--relay-log", "/data/feed.ndjson"]
