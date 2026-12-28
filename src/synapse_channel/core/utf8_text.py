# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — size of a text in UTF-8, or that it has none
"""The size of a text in UTF-8, or that it has none, and bytes to compare any text by.

A JSON frame may hold half of a UTF-16 pair as an escape. Python decodes it to a string
that no UTF-8 file, socket or database column takes. Content keeps such a character,
because the journal stores it escaped; a name that is looked up cannot. A secret or an
identifier that is only compared or hashed needs bytes and no valid UTF-8.
"""

from __future__ import annotations


def utf8_size(value: str) -> int | None:
    """Return the size of ``value`` in UTF-8 bytes.

    Parameters
    ----------
    value : str
        A text of a frame.

    Returns
    -------
    int | None
        The size, or ``None`` when ``value`` holds an unpaired surrogate.
    """
    try:
        return len(value.encode("utf-8"))
    except UnicodeEncodeError:
        return None


def text_bytes(value: str) -> bytes:
    """Return the bytes that ``value`` is compared or hashed by, for every text there is.

    Parameters
    ----------
    value : str
        A text of a frame, also one that holds an unpaired surrogate.

    Returns
    -------
    bytes
        The UTF-8 bytes of ``value``. An unpaired surrogate becomes three bytes that no
        valid UTF-8 text contains, so two different texts never give the same bytes.
    """
    return value.encode("utf-8", errors="surrogatepass")
