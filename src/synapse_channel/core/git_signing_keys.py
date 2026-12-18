# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — git commit signing keys issued to seats, and git's allowed_signers
"""Git commit signing keys that Synapse issues to seats.

A seat signs its commits with an SSH key (``gpg.format=ssh``), and a repository verifies
them against git's ``allowed_signers`` file. This module issues those keys and keeps
their record: it writes a fresh Ed25519 private key in OpenSSH format to an owner-only
file, records the public half in a registry, renders the registry as an
``allowed_signers`` file, and ends a key in one of two ways.

* **Retire** (rotation): the key's line keeps a ``valid-before`` at the moment it was
  retired, so commits it signed before then still verify and later ones do not.
* **Revoke** (compromise): the key leaves ``allowed_signers`` entirely. A signer chooses
  its commit dates, so a stolen key could sign a commit dated inside the window; after a
  compromise nothing it signed is trusted.

A git signing key is deliberately not the seat's hub identity key
(:mod:`synapse_channel.core.identity_keys`): proving who a connection is and signing
commits are different credentials, so each keeps its own key file.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from synapse_channel.core.errors import SynapseError
from synapse_channel.core.protocol import loads_document

REGISTRY_SCHEMA = "synapse.git_signing_keys.v1"
"""Schema name every registry document carries."""

MAX_REGISTRY_BYTES = 1 << 20
"""Largest registry file read (1 MiB)."""

ACTIVE = "active"
RETIRED = "retired"
REVOKED = "revoked"
_STATES = frozenset({ACTIVE, RETIRED, REVOKED})
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@/+-]{0,199}")
_FIELDS = (
    "ended_at",
    "issued_at",
    "key_id",
    "principal",
    "public_key",
    "seat",
    "state",
    "valid_before",
)


class GitSigningKeyError(SynapseError, ValueError):
    """Raised when a git signing key cannot be issued, recorded, ended or rendered."""

    code = "git_signing_key"


@dataclass(frozen=True)
class GitSigningKey:
    """One issued key as the registry records it.

    Attributes
    ----------
    key_id : str
        Unique name of the key in the registry.
    seat : str
        Seat the key was issued to, such as ``GROUP/vendor-id``.
    principal : str
        Name ``allowed_signers`` gives the signer; git reports it for a good signature.
    public_key : str
        OpenSSH public key line, ``ssh-ed25519 <base64>``.
    issued_at : int
        Issue time in seconds since the epoch; the key is valid from then on.
    valid_before : int | None
        End of validity in seconds since the epoch, or ``None`` for no end.
    state : str
        ``active``, ``retired`` or ``revoked``.
    ended_at : int | None
        When the key was retired or revoked, or ``None`` while it is active.
    """

    key_id: str
    seat: str
    principal: str
    public_key: str
    issued_at: int
    valid_before: int | None
    state: str
    ended_at: int | None


def _checked_name(value: object, field: str) -> str:
    """Return ``value`` if it is a name ``allowed_signers`` can carry unquoted."""
    if not isinstance(value, str) or _NAME.fullmatch(value) is None:
        raise GitSigningKeyError(
            f"{field} must be 1-200 characters of letters, digits and ._@/+- "
            f"starting with a letter or digit, got {value!r}"
        )
    return value


def _checked_time(value: object, field: str) -> int:
    """Return ``value`` if it is a non-negative whole number of epoch seconds."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise GitSigningKeyError(f"{field} must be non-negative epoch seconds, got {value!r}")
    return value


def _optional_time(value: object, field: str) -> int | None:
    """Return ``value`` as epoch seconds, or ``None`` when it is absent."""
    return None if value is None else _checked_time(value, field)


def _checked_public_key(value: object) -> str:
    """Return ``value`` if it is an OpenSSH Ed25519 public key line."""
    from cryptography.hazmat.primitives import serialization

    if not isinstance(value, str) or not value.startswith("ssh-ed25519 "):
        raise GitSigningKeyError("public_key must be an 'ssh-ed25519 <base64>' line")
    # cryptography refuses a blob whose key type differs from the ``ssh-ed25519`` prefix,
    # so a key that loads here is Ed25519.
    try:
        serialization.load_ssh_public_key(value.encode("ascii"))
    except (UnicodeEncodeError, ValueError) as exc:
        raise GitSigningKeyError(f"public_key is not a valid OpenSSH key: {exc}") from exc
    if len(value.split()) != 2:
        raise GitSigningKeyError("public_key must be exactly 'ssh-ed25519 <base64>'")
    return value


def _key_from_entry(entry: object, index: int) -> GitSigningKey:
    """Validate one registry entry and return it as a key."""
    if not isinstance(entry, Mapping) or set(entry) != set(_FIELDS):
        raise GitSigningKeyError(
            f"registry entry {index} must have exactly the fields {', '.join(_FIELDS)}"
        )
    state = entry["state"]
    if state not in _STATES:
        raise GitSigningKeyError(f"registry entry {index} has unknown state {state!r}")
    ended_at = _optional_time(entry["ended_at"], "ended_at")
    if (state == ACTIVE) != (ended_at is None):
        raise GitSigningKeyError(f"registry entry {index}: only an active key has no ended_at")
    return GitSigningKey(
        key_id=_checked_name(entry["key_id"], "key_id"),
        seat=_checked_name(entry["seat"], "seat"),
        principal=_checked_name(entry["principal"], "principal"),
        public_key=_checked_public_key(entry["public_key"]),
        issued_at=_checked_time(entry["issued_at"], "issued_at"),
        valid_before=_optional_time(entry["valid_before"], "valid_before"),
        state=state,
        ended_at=ended_at,
    )


def _refuse_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Build a JSON object, refusing a key that appears twice."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise GitSigningKeyError(f"duplicate JSON key {key!r} in the registry")
        result[key] = value
    return result


def load_registry(path: str | Path, *, missing_ok: bool = False) -> list[GitSigningKey]:
    """Read and validate a git signing key registry.

    Parameters
    ----------
    path : str | Path
        Registry file; ``~`` is expanded.
    missing_ok : bool, default=False
        Return an empty registry when the file does not exist.

    Returns
    -------
    list[GitSigningKey]
        The keys in file order.

    Raises
    ------
    GitSigningKeyError
        When the file is missing (unless ``missing_ok``), too large, not JSON, not a
        registry, or holds an invalid entry or a key id twice.
    """
    file = Path(path).expanduser()
    try:
        with file.open("rb") as handle:
            raw = handle.read(MAX_REGISTRY_BYTES + 1)
    except FileNotFoundError:
        if missing_ok:
            return []
        raise GitSigningKeyError(f"git signing key registry does not exist: {file}") from None
    except OSError as exc:
        raise GitSigningKeyError(f"cannot read git signing key registry {file}: {exc}") from exc
    if len(raw) > MAX_REGISTRY_BYTES:
        raise GitSigningKeyError(
            f"git signing key registry {file} exceeds {MAX_REGISTRY_BYTES} bytes"
        )
    try:
        document = loads_document(raw, object_pairs_hook=_refuse_duplicate_keys)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise GitSigningKeyError(f"git signing key registry {file} is not JSON: {exc}") from exc
    if (
        not isinstance(document, Mapping)
        or document.get("schema") != REGISTRY_SCHEMA
        or not isinstance(document.get("keys"), list)
        or set(document) != {"schema", "keys"}
    ):
        raise GitSigningKeyError(
            f"git signing key registry {file} must hold exactly 'schema' "
            f"({REGISTRY_SCHEMA!r}) and a 'keys' list"
        )
    keys = [_key_from_entry(entry, index) for index, entry in enumerate(document["keys"])]
    seen: set[str] = set()
    for key in keys:
        if key.key_id in seen:
            raise GitSigningKeyError(f"key id {key.key_id!r} appears twice in the registry")
        seen.add(key.key_id)
    return keys


def _write_atomic(file: Path, text: str, *, owner_only: bool) -> None:
    """Replace ``file`` with ``text`` atomically, owner-only when asked."""
    from synapse_channel.core.secure_path import SecurePathError, apply_owner_only_file

    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=file.parent, prefix=f".{file.name}.", suffix=".tmp")
    except OSError as exc:
        raise GitSigningKeyError(f"cannot write {file}: {exc}") from exc
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if not owner_only:
            os.chmod(tmp, 0o644)
        os.replace(tmp, file)
        if owner_only:
            apply_owner_only_file(file)
    except (OSError, SecurePathError) as exc:
        tmp.unlink(missing_ok=True)
        raise GitSigningKeyError(f"cannot write {file}: {exc}") from exc


def save_registry(path: str | Path, keys: Iterable[GitSigningKey]) -> None:
    """Write ``keys`` as the registry at ``path``, atomically and owner-only.

    Parameters
    ----------
    path : str | Path
        Registry file; ``~`` is expanded.
    keys : Iterable[GitSigningKey]
        The keys to record, in order.
    """
    document = {"schema": REGISTRY_SCHEMA, "keys": [asdict(key) for key in keys]}
    text = json.dumps(document, indent=2, sort_keys=True, allow_nan=False) + "\n"
    _write_atomic(Path(path).expanduser(), text, owner_only=True)


def _write_private_key(path: Path, private_key: Any) -> None:
    """Write ``private_key`` to ``path`` in OpenSSH format, owner-only, never overwriting.

    The file is created exclusively and owner-only from birth by the shared
    :func:`~synapse_channel.core.secure_path.create_owner_only_file`, then filled.
    """
    from cryptography.hazmat.primitives import serialization

    from synapse_channel.core.secure_path import SecurePathError, create_owner_only_file

    data = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.OpenSSH,
        encryption_algorithm=serialization.NoEncryption(),
    )
    try:
        created = create_owner_only_file(path)
    except (OSError, SecurePathError) as exc:
        raise GitSigningKeyError(f"cannot create git signing key {path}: {exc}") from exc
    if not created:
        raise GitSigningKeyError(f"git signing key {path} already exists; it is never overwritten")
    with path.open("r+b") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def issue_key(
    registry: str | Path,
    *,
    seat: str,
    key_id: str,
    private_out: str | Path,
    principal: str | None = None,
    valid_days: int | None = None,
    now: int | None = None,
) -> GitSigningKey:
    """Issue a fresh signing key to ``seat`` and record it in ``registry``.

    Parameters
    ----------
    registry : str | Path
        Registry file; created when it does not exist.
    seat : str
        Seat the key is issued to.
    key_id : str
        Unique name for the key in the registry.
    private_out : str | Path
        Where to write the private key (OpenSSH format, owner-only, never overwritten).
    principal : str | None, default=None
        Signer name for ``allowed_signers``; the seat when not given.
    valid_days : int | None, default=None
        Days the key stays valid; no end when not given.
    now : int | None, default=None
        Issue time in epoch seconds; the current time when not given.

    Returns
    -------
    GitSigningKey
        The recorded key.

    Raises
    ------
    GitSigningKeyError
        When a name is invalid, the key id is taken, the seat already holds an active
        key, ``valid_days`` is not positive, or a file cannot be written.
    """
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    _checked_name(seat, "seat")
    _checked_name(key_id, "key_id")
    signer = _checked_name(seat if principal is None else principal, "principal")
    if valid_days is not None and (isinstance(valid_days, bool) or valid_days < 1):
        raise GitSigningKeyError(
            f"valid_days must be a positive number of days, got {valid_days!r}"
        )
    keys = load_registry(registry, missing_ok=True)
    if any(key.key_id == key_id for key in keys):
        raise GitSigningKeyError(f"key id {key_id!r} is already in the registry")
    if any(key.seat == seat and key.state == ACTIVE for key in keys):
        raise GitSigningKeyError(f"seat {seat!r} already holds an active key; retire it first")
    issued_at = int(time.time()) if now is None else now
    private_key = Ed25519PrivateKey.generate()
    public_key = (
        private_key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.OpenSSH, format=serialization.PublicFormat.OpenSSH
        )
        .decode("ascii")
    )
    key = GitSigningKey(
        key_id=key_id,
        seat=seat,
        principal=signer,
        public_key=public_key,
        issued_at=issued_at,
        valid_before=None if valid_days is None else issued_at + valid_days * 86400,
        state=ACTIVE,
        ended_at=None,
    )
    target = Path(private_out).expanduser()
    _write_private_key(target, private_key)
    try:
        save_registry(registry, [*keys, key])
    except GitSigningKeyError:
        target.unlink(missing_ok=True)
        raise
    return key


def end_key(
    registry: str | Path, key_id: str, *, state: str, now: int | None = None
) -> GitSigningKey:
    """Retire or revoke the key ``key_id`` in ``registry``.

    Parameters
    ----------
    registry : str | Path
        Registry file.
    key_id : str
        The key to end.
    state : str
        ``retired`` (rotation: earlier signatures stay valid) or ``revoked``
        (compromise: the key leaves ``allowed_signers``).
    now : int | None, default=None
        End time in epoch seconds; the current time when not given.

    Returns
    -------
    GitSigningKey
        The key as now recorded.

    Raises
    ------
    GitSigningKeyError
        When the state is not an end state, the key is unknown, the change would not
        end it further (retiring a retired or revoked key, revoking a revoked one), or
        the registry cannot be read or written.
    """
    if state not in {RETIRED, REVOKED}:
        raise GitSigningKeyError(f"a key ends as 'retired' or 'revoked', not {state!r}")
    keys = load_registry(registry)
    matches = [index for index, key in enumerate(keys) if key.key_id == key_id]
    if not matches:
        raise GitSigningKeyError(f"no key {key_id!r} in the registry")
    index = matches[0]
    current = keys[index]
    if current.state == REVOKED or (current.state == RETIRED and state == RETIRED):
        raise GitSigningKeyError(f"key {key_id!r} is already {current.state}")
    ended_at = int(time.time()) if now is None else now
    valid_before = current.valid_before
    if state == RETIRED:
        valid_before = ended_at if valid_before is None else min(valid_before, ended_at)
    keys[index] = replace(
        current,
        state=state,
        ended_at=current.ended_at if current.ended_at is not None else ended_at,
        valid_before=valid_before,
    )
    save_registry(registry, keys)
    return keys[index]


def _utc_stamp(seconds: int) -> str:
    """Return ``seconds`` in the ``YYYYMMDDHHMMSSZ`` form ``allowed_signers`` reads as UTC."""
    return time.strftime("%Y%m%d%H%M%SZ", time.gmtime(seconds))


def render_allowed_signers(keys: Iterable[GitSigningKey]) -> str:
    """Return git's ``allowed_signers`` text for every key that is not revoked.

    Each key gets a comment line naming its key id and seat, then
    ``principal namespaces="git",valid-after="...",[valid-before="...",] ssh-ed25519 ...``
    with UTC times; keys are sorted by key id so the file is stable.

    Parameters
    ----------
    keys : Iterable[GitSigningKey]
        The registry's keys.

    Returns
    -------
    str
        The file text, ending with a newline.
    """
    lines = [
        "# Git allowed signers, generated by `synapse identity git-key allowed-signers`.",
        "# Do not edit: issue, retire or revoke keys through the registry instead.",
    ]
    for key in sorted(keys, key=lambda item: item.key_id):
        if key.state == REVOKED:
            continue
        options = f'namespaces="git",valid-after="{_utc_stamp(key.issued_at)}"'
        if key.valid_before is not None:
            options += f',valid-before="{_utc_stamp(key.valid_before)}"'
        lines.append(f"# {key.key_id} issued to {key.seat}")
        lines.append(f"{key.principal} {options} {key.public_key}")
    return "\n".join(lines) + "\n"


def write_allowed_signers(path: str | Path, keys: Iterable[GitSigningKey]) -> str:
    """Write the ``allowed_signers`` file for ``keys`` to ``path`` atomically.

    The file holds only public keys, so it is written world-readable; a repository
    commits it and points ``gpg.ssh.allowedSignersFile`` at it.

    Parameters
    ----------
    path : str | Path
        Output file; ``~`` is expanded.
    keys : Iterable[GitSigningKey]
        The registry's keys.

    Returns
    -------
    str
        The text written.
    """
    text = render_allowed_signers(keys)
    _write_atomic(Path(path).expanduser(), text, owner_only=False)
    return text
