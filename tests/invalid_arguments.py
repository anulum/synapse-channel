# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — negative input checks under runtime instrumentation
"""Assert both the annotation failure and the original application response."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from threading import get_ident

import pytest
from typeguard import TypeCheckError, TypeCheckMemo, config


@contextmanager
def invalid_arguments(pytestconfig: pytest.Config, module: str, *arguments: str) -> Iterator[None]:
    """Require the named argument violations in order during one synchronous call.

    An intentional bad input should reach the application's own validator as
    well. The callback records only the specified module and parameter pairs.
    Unexpected checks, including return type errors, still raise immediately.
    The ordinary run exercises the same call without instrumentation.
    """
    if not arguments or not pytestconfig.getoption("typeguard_packages", default=None):
        yield
        return
    remaining = [arg if ":" in arg else f"{module}:{arg}" for arg in arguments]
    unexpected = False
    thread = get_ident()
    previous = config.typecheck_fail_callback

    def require_expected(error: TypeCheckError, memo: TypeCheckMemo) -> None:
        """Match only the next expected argument on this test's synchronous stack."""
        nonlocal unexpected
        current = remaining[0] if remaining else ""
        expected_module, _, name = current.partition(":")
        if (
            get_ident() != thread
            or not current
            or memo.globals["__name__"] != f"synapse_channel.{expected_module}"
            or f'argument "{name}" (' not in str(error).partition("\n")[0]
        ):
            unexpected = True
            raise error
        remaining.pop(0)

    config.typecheck_fail_callback = require_expected
    try:
        yield
    finally:
        config.typecheck_fail_callback = previous
        if not unexpected:
            assert not remaining, f"Missing runtime argument errors for {module}: {remaining}"


@contextmanager
def missing_return(pytestconfig: pytest.Config) -> Iterator[None]:
    """Only a declaration whose return type excludes None should fail the runtime check."""
    if pytestconfig.getoption("typeguard_packages", default=None):
        with pytest.raises(TypeCheckError, match=r"^the return value \(None\) "):
            yield
    else:
        yield
