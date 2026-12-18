**Unreleased changes are towncrier news fragments.** Each change a user or
operator would notice is now one file in `changelog.d/`, named
`+<slug>.<type>.md`, and towncrier writes the fragments into this changelog
at a release. `tools/check_changelog_fragments.py` checks their names and
text as a commit hook and in CI, and the release build checks that the
tagged version's section was built. A public API break may be declared in a
`changed` or `removed` fragment, which `tools/check_api_breaks.py` now
reads.
