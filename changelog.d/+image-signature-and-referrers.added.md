The release container image is now signed with cosign (keyless, the certificate names
`docker.yml` and the ref it ran on), the signature is verified against that identity,
and the release job requires the signature and both attestations among the image's OCI
referrers, reading GHCR's `sha256-<hex>` fallback tag as the OCI distribution
specification says. The listing is a new release asset,
`synapse-channel-vX.Y.Z-image-referrers.json`, covered by the container SHA256SUMS. A
new `image-signing` job proves the same steps on real `registry:2` and `registry:3`
services (both, like GHCR, without the referrers API) on every change, with an
ephemeral key and nothing published.
