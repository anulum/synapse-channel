**The container image is rebased on the current `python:3.13-slim`.** The
pinned base digest dated from October and carried CPython 3.13.15 and
OpenSSL 3.5.7, with two critical and 55 high vulnerabilities that already
had fixes, among them in CPython itself, OpenSSL and glibc. The image now
builds on CPython 3.13.18 and OpenSSL 3.5.9. Debian has fixed some of the
remaining OpenSSL, glibc and shadow findings after that base image was
built; they leave with the next base image.
