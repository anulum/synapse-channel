The container image has an OpenVEX document, `.github/container-vex.openvex.json`,
that the grype scan reads: the seven CPython 3.13.18 findings in modules nothing in the
image imports (poplib, imaplib, tarfile, zipfile, http.cookies, http.cookiejar,
`ssl.get_server_certificate`) are assessed `not_affected` and set aside with their
justification, while the two in code the image does run (`socket.getaddrinfo` and
`http.client` response parsing) stay reported as `affected` until the base image takes
the CPython release that fixes them. `tests/test_container_vex.py` reads the source of
`synapse_channel` and of every runtime dependency the image installs and fails as soon
as one imports a module a `not_affected` statement names. Each release attaches the
document as `synapse-channel-vX.Y.Z-image-vex.openvex.json`, covered by the container
SHA256SUMS.
