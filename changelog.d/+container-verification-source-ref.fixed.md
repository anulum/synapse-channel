The container verification commands in `docs/deployment.md` named `refs/tags/vX.Y.Z` as
the attestations' source ref, so `gh attestation verify` refused a genuine release: the
release workflow publishes the image by dispatching `docker.yml` on `main`, and the
attestations name `refs/heads/main`. The commands now use that ref (and the tag ref for
a release published by hand) and check the tag through the release manifest instead.
