# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — platform-capability guards for cross-OS test runs
"""Skip guards for tests that need a platform capability SYNAPSE only has on Linux.

The MCP sealed-executable launch copies executable bytes into a Linux ``memfd``
and binds them through a ``/proc/self/fd`` procfd path so a later pathname change
cannot authorise different code. Both primitives are Linux-only: macOS has no
``os.memfd_create`` and no ``/proc``, Windows has neither. On those platforms the
launch guard correctly reports "secure executable validation is unavailable on
this platform", so the tests that exercise the *working* mechanism cannot pass
there. A Linux interpreter must also expose the file-seal constants in ``fcntl``.
The tests run when all required capabilities are present, matching the guard in
:func:`synapse_channel.core.mcp_config_launch.bind_mcp_server_launch`.
"""

from __future__ import annotations

import os
import platform
import shutil
import sys
from pathlib import Path

import pytest

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX platform boundary.
    SEALED_LAUNCH_AVAILABLE = False
else:
    SEALED_LAUNCH_AVAILABLE = (
        os.name == "posix"
        and hasattr(os, "O_NOFOLLOW")
        and hasattr(os, "geteuid")
        and hasattr(os, "memfd_create")
        and Path("/proc/self/fd").is_dir()
        and all(
            hasattr(fcntl, name)
            for name in (
                "F_ADD_SEALS",
                "F_SEAL_WRITE",
                "F_SEAL_GROW",
                "F_SEAL_SHRINK",
                "F_SEAL_SEAL",
            )
        )
    )
"""Whether the interpreter and OS support file seals, ``memfd`` and procfs for MCP launch."""

requires_sealed_launch = pytest.mark.skipif(
    not SEALED_LAUNCH_AVAILABLE,
    reason="MCP sealed launch needs Linux memfd, /proc/self/fd and fcntl file-seal constants",
)
"""Skip marker for tests that need the sealed-launch mechanism to actually run."""

PROC_AVAILABLE = sys.platform.startswith("linux") and Path("/proc/self/status").is_file()
"""Whether Linux ``/proc/<pid>/status`` lineage inspection is available.

Some non-Linux runners expose a partial compatibility ``/proc`` tree.  The
shell identity guard needs Linux ``PPid`` status records, not merely a readable
``/proc/self/cmdline`` file, so those partial trees must remain unsupported.
"""

requires_proc = pytest.mark.skipif(
    not PROC_AVAILABLE,
    reason="needs the Linux /proc filesystem (absent on macOS/Windows)",
)
"""Skip marker for tests that read ``/proc`` (e.g. ``/proc/<pid>/cmdline``)."""

requires_windows = pytest.mark.skipif(
    os.name != "nt",
    reason="this act of Windows has no counterpart on this platform",
)
"""Skip where the system under test is Windows itself, such as its volumes and access lists."""

requires_linux = pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="exercises a Linux-only platform feature (systemd user services)",
)
"""Skip marker for tests of Linux-only platform features such as systemd units."""

requires_unread_reset = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows reports the reset of a connection that nobody reads from at once",
)
"""Skip marker for tests that need a reset the hub has not seen, as it is still behind."""

requires_linux_tmux = pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("tmux") is None,
    reason="runs programs in a real tmux and finds what is left of them through Linux procfs",
)
"""Skip marker for tests that start programs in panes of a private tmux server."""

OWNER_ONLY_SECRETS_AVAILABLE = (
    os.name == "posix" and hasattr(os, "O_NOFOLLOW") and hasattr(os, "geteuid")
) or os.name == "nt"
"""Whether the portable owner-only secret/directory floor works on this OS."""

requires_owner_only_secrets = pytest.mark.skipif(
    not OWNER_ONLY_SECRETS_AVAILABLE,
    reason="owner-only secret floor needs POSIX modes or Windows NT ACLs",
)
"""Skip marker for tests that need the portable owner-only floor to run."""

LOADAVG_AVAILABLE = hasattr(os, "getloadavg")
"""Whether ``os.getloadavg`` is present (POSIX; absent on Windows)."""

requires_loadavg = pytest.mark.skipif(
    not LOADAVG_AVAILABLE,
    reason="os.getloadavg is unavailable on this platform",
)
"""Skip marker for tests that require host load averages."""

POSIX_MODE_BITS_MEANINGFUL = os.name == "posix"
"""Whether ``st_mode`` permission bits are the ownership floor (POSIX only).

On Windows, Python ``chmod`` and ``st_mode`` do not prove owner-only access;
the portable floor is the NT DACL (see :mod:`synapse_channel.core.secure_path`).
"""

requires_posix_mode_bits = pytest.mark.skipif(
    not POSIX_MODE_BITS_MEANINGFUL,
    reason="POSIX st_mode bits are not the owner-only floor on Windows",
)
"""Skip marker for tests that loosen or assert secrets via POSIX mode bits only."""

ATTACHMENT_STORE_AVAILABLE = all(
    hasattr(os, name) for name in ("O_NOFOLLOW", "O_DIRECTORY", "getuid")
)
"""Whether the attachment store's no-follow opens and owner ids exist (not on Windows)."""

requires_attachment_store = pytest.mark.skipif(
    not ATTACHMENT_STORE_AVAILABLE,
    reason="the attachment store refuses a platform without no-follow opens and owner ids",
)
"""Skip marker for tests that open a real attachment store."""

GETEUID_AVAILABLE = hasattr(os, "geteuid")
"""Whether ``os.geteuid`` exists (POSIX; absent on Windows)."""

requires_geteuid = pytest.mark.skipif(
    not GETEUID_AVAILABLE,
    reason="os.geteuid is unavailable on this platform",
)
"""Skip marker for tests that monkeypatch or call ``os.geteuid``."""

#: The test starts a script file directly, through its interpreter line.
#: Windows does not execute such a file as a program ("not a valid Win32
#: application"), so there the test could only fail for a reason that is not
#: the behaviour under test.
requires_script_launch = pytest.mark.skipif(
    sys.platform == "win32",
    reason="starts a script file by its interpreter line, which Windows does not execute",
)

requires_posix_process_group = pytest.mark.skipif(
    sys.platform == "win32",
    reason=(
        "the lock signals a process group and a child can ignore SIGTERM; "
        "Windows terminates the direct child once"
    ),
)
"""Skip marker for tests of POSIX process-group termination."""

requires_posix_process_launch = pytest.mark.skipif(
    os.name != "posix",
    reason=(
        "starts a child in a new session or process group, passes it extra descriptors, "
        "or shares descriptor 0 through dup2; these are POSIX process-launch features"
    ),
)
"""Skip marker for process-launch tests of POSIX sessions, groups and descriptors."""

requires_child_subreaper = pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason=(
        "adopts a descendant whose parent has exited with prctl(PR_SET_CHILD_SUBREAPER), "
        "which only Linux has"
    ),
)
"""Skip marker for tests that reap a descendant after its process-group leader exits."""


PACKAGED_PYTHON312_AVAILABLE = Path("/usr/bin/python3.12").is_file() and os.access(
    "/usr/bin/python3.12", os.X_OK
)
"""Whether the fixed packaged interpreter for the native probe exists and can execute."""

requires_packaged_python312 = pytest.mark.skipif(
    sys.platform == "linux"
    and platform.machine() == "x86_64"
    and sys.version_info[:2] == (3, 12)
    and not PACKAGED_PYTHON312_AVAILABLE,
    reason="native probe needs fixed packaged CPython3.12 at /usr/bin/python3.12",
)
"""Skip native positives when their fixed interpreter is absent; ABI refusals still run."""


def create_link_or_skip(link: Path, target: Path) -> None:
    """Create ``link`` pointing at ``target``, or skip when this process cannot.

    A missing privilege is a property of the process. A caller that must prove
    the refusal catches ``pytest.skip.Exception`` and lets its own test pass.

    Parameters
    ----------
    link :
        Path of the link to create.
    target :
        Path the link names.
    """
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError as exc:
        pytest.skip(f"this process cannot create a symlink: {exc}")
