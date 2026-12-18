**Every built container image is scanned with grype.** The image job of the
`docker` workflow now loads the image it builds for a pull request or a push
to `main` and scans it with grype 0.122.1: every vulnerability that has a
fix is reported to code scanning, and a critical one fails the job, so a
stale base image or package is replaced before it is published.
