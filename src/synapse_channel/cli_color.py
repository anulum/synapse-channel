# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — when a CLI may write ANSI colour
"""Decide whether a status or cross-repository watch may write ANSI sequences."""

from __future__ import annotations

import os
from collections.abc import Mapping


def terminal_color_allowed(stream_is_tty: bool) -> bool:
    """Return whether ``stream_is_tty`` may carry ANSI colour.

    A pipe never may. A non-empty ``NO_COLOR`` refuses colour, and so does
    ``TERM=dumb``. Any other terminal may. An empty ``NO_COLOR`` does not
    refuse colour.

    Parameters
    ----------
    stream_is_tty : bool
        Whether the output stream is a terminal.

    Returns
    -------
    bool
        ``True`` when the watch may rewrite the display with ANSI sequences.
    """
    if not stream_is_tty:
        return False
    return not _ansi_color_refused(os.environ)


def _ansi_color_refused(environ: Mapping[str, str]) -> bool:
    """Return whether the environment refuses ANSI colour.

    Parameters
    ----------
    environ : Mapping[str, str]
        The process environment the watch inherited.

    Returns
    -------
    bool
        ``True`` when ``NO_COLOR`` is set and not empty, or ``TERM`` is ``dumb``.
    """
    no_color = bool(environ.get("NO_COLOR", ""))
    dumb = environ.get("TERM") == "dumb"
    return no_color or dumb
