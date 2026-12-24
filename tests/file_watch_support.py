# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — let a test look at a file in the moment before it is used
"""Call a test back before Python opens a file, changes its mode or opens a database.

The interpreter reports these acts to its audit hooks before it carries them out. A
hook cannot be removed, so there is one for the whole run, and it rests while no test
watches.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

Look = Callable[[str, tuple[object, ...]], None]

_EVENTS = frozenset({"open", "os.chmod", "sqlite3.connect"})
_WATCH: list[Look] = []


def _observe(event: str, args: tuple[object, ...]) -> None:
    """Call the watching test before an act, never for its own acts."""
    if _WATCH and event in _EVENTS:
        look = _WATCH.pop()
        try:
            look(event, args)
        finally:
            _WATCH.append(look)


sys.addaudithook(_observe)


def database_file(name: object) -> Path:
    """Return the file behind what SQLite is asked to open, a path or a ``file:`` address.

    Parameters
    ----------
    name : object
        The first argument of the ``sqlite3.connect`` event.

    Returns
    -------
    pathlib.Path
        The database file.
    """
    text = str(name)
    return Path(url2pathname(urlsplit(text).path) if text.startswith("file:") else text)


@contextmanager
def watched(look: Look) -> Iterator[None]:
    """Call ``look`` with the name and the arguments of every watched act of the block.

    Parameters
    ----------
    look : Look
        The callback of the test. An error that it raises ends the act, which the
        caller then sees as refused.
    """
    _WATCH.append(look)
    try:
        yield
    finally:
        _WATCH.clear()
