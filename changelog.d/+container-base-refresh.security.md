**The container image is rebased on the current `python:3.13-slim` and takes
Debian's newer fixes from pinned snapshots.** The pinned base digest dated
from October and carried CPython 3.13.15 and OpenSSL 3.5.7, with two
critical and 55 high vulnerabilities that already had fixes, among them in
CPython itself, OpenSSL and glibc. The image now builds on CPython 3.13.18,
and the runtime stage upgrades its Debian packages from the 2026-12-18
snapshots of Debian's archive and security feed, which brings OpenSSL
3.5.10, glibc 2.41-12+deb13u6 and shadow 1:4.17.5. A grype scan of the image
finds no critical or high vulnerability with a fix.
