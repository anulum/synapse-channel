<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — how to record an unreleased change
-->

# News fragments

Every change a user or operator would notice is recorded here as one news
fragment, in the commit that makes it. At a release,
[towncrier](https://towncrier.readthedocs.io/) writes the fragments into
`CHANGELOG.md` as the new version's section and removes them.

## Writing a fragment

Name the file `+<slug>.<type>.md`:

- `+` marks a fragment with no issue number; the changelog cites none.
- `<slug>` is lower-case letters, digits and hyphens, and says what changed,
  for example `+federation-tls-close` or `+topic-summaries`.
- `<type>` is one of `added`, `changed`, `deprecated`, `removed`, `fixed` and
  `security`, the Keep a Changelog sections in that order.

Open the file with the repository's seven-line header, as every other file does.
The template leaves it out of the changelog:

```markdown
<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->
```

Below it, write the entry as the text of one bullet, without the bullet's leading
dash and without a heading: the template adds both. Start with a bold one-line
summary, then say what changed for the reader and why, as the existing
changelog does. Wrap lines at 80 characters; towncrier indents continuation
lines under the bullet.

Write a link with its full address, for a document of this repository as
`https://github.com/anulum/synapse-channel/blob/main/docs/<page>.md`. A
release moves the text into another directory, where a relative link would lead
elsewhere.

A change that breaks the public Python API names the broken object's dotted path
in a `changed` or `removed` fragment, with what a caller must change;
`tools/check_api_breaks.py` reads those fragments.

`python tools/check_changelog_fragments.py` checks every name and entry and the
start marker in `CHANGELOG.md`. It runs as a commit hook and in CI.

## Releasing

From a checkout with the tools lock (`.github/requirements/requirements-tools.txt`)
installed:

```bash
towncrier build --version X.Y.Z --date YYYY-MM-DD --yes
python tools/check_changelog_fragments.py --release X.Y.Z
```

The first command writes `## [X.Y.Z] - YYYY-MM-DD` below the start marker and
removes the fragments; add the release's summary paragraph above its first
heading. The second confirms that no fragment is left and that the section is
the release's. The release build repeats the second check for the pushed tag.
