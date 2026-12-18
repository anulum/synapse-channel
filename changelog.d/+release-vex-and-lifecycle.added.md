**Every release carries a VEX and a lifecycle document beside its SBOM.**
The release build now audits the base runtime lock with pip-audit and writes
`synapse-channel-vX.Y.Z-vex.cdx.json`, a CycloneDX 1.6 VEX document whose
vulnerabilities each need a reviewed analysis in
`.github/vex-analyses.json`, and `synapse-channel-vX.Y.Z-cle.json`, an
ECMA-428 lifecycle document that records the release and ends support of
every earlier version, as `SECURITY.md` states. The SBOM's root is now
`pkg:pypi/synapse-channel@X.Y.Z` with a serial number derived from it, every
component must carry its own package URL, and pip no longer appears in it,
since it is not installed with the wheel. All three are listed in
`SHA256SUMS`, covered by the release provenance and checked against their
schemas. `SECURITY.md` also states the advisory format: CVSS v4.0, an SSVC
decision and a CSAF document beside the VEX.
