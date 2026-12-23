# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the shared headless execution kernel
"""The headless kernel owns common process behaviour for the CLI providers."""

import json
import subprocess
import sys

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.participants import headless_kernel


def test_kernel_module_states_the_behaviour_it_owns() -> None:
    """The shipped kernel states that it owns the behaviour that must be identical."""
    text = headless_kernel.__doc__ or ""
    assert "This kernel owns only the behaviour that must be identical" in text
    assert "behavior" not in text


def test_production_runner_preserves_input_modes_and_captured_streams() -> None:
    """Run real children with inherited, empty, and uncaptured standard streams."""
    script = """\
import json
import sys
from synapse_channel.participants.headless_kernel import DEFAULT_COMMAND_RUNNER

leaf = [
    sys.executable, "-c",
    "import sys; sys.stdout.write(sys.stdin.read()); sys.stderr.write('diagnostic')",
]
options = dict(text=True, check=True, timeout=float(sys.argv[1]))
inherited = DEFAULT_COMMAND_RUNNER(leaf, capture_output=True, **options)
empty = DEFAULT_COMMAND_RUNNER(leaf, capture_output=True, input="", **options)
shared = DEFAULT_COMMAND_RUNNER(
    [sys.executable, "-c", "pass"], capture_output=False, input="", **options
)
print(json.dumps([inherited.stdout, inherited.stderr, empty.stdout, empty.stderr,
                  shared.stdout, shared.stderr]))
"""
    completed = subprocess.run(
        [sys.executable, "-c", script, str(HANG_GUARD_SECONDS)],
        input="operator input",
        capture_output=True,
        text=True,
        check=True,
        timeout=HANG_GUARD_SECONDS,
    )

    assert json.loads(completed.stdout) == [
        "operator input",
        "diagnostic",
        "",
        "diagnostic",
        None,
        None,
    ]
