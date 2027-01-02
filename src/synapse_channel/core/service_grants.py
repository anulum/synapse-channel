# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the operator's file of the programs that may serve a prefix
"""Read which program may answer ``service.call`` for a prefix, and with which key.

The owner-only document names each service once with its public key and its
prefixes, so a prefix is never granted to a name without the key that proves it::

    {"version": 1, "services": [{
        "name": "PLANNER/service", "key_id": "planner", "public_key": "<base64>",
        "prefixes": ["work"], "expires_at": 1830000000}]}

``expires_at`` is optional POSIX time. The hub looks at the file with every
service frame and reads it again when it has changed, so a grant can be given
or withdrawn while the hub runs. A file that is gone, open to others or not
valid grants nothing until it is repaired: a program answers for a prefix only
while the operator's word can be read.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from synapse_channel.core.errors import SynapseError
from synapse_channel.core.identity_binding import (
    IdentityBindingError,
    parse_identity_trust_document,
)
from synapse_channel.core.message_auth import (
    DEFAULT_MESSAGE_AUTH_WINDOW_SECONDS,
    EventSignatureTrustBundle,
    MessageReplayCache,
)
from synapse_channel.core.protocol import loads_document
from synapse_channel.core.secret_files import SecretFileError, file_status, read_secret_file

SERVICE_GRANTS_FLAG = "--service-grants"
"""The hub option that names the file."""
SERVICE_GRANTS_LIMIT = 65_536
"""Largest accepted file, in bytes."""
PREFIX = re.compile(r"[a-z][a-z0-9_]{0,47}")
"""The form of a service prefix."""

_LOG = logging.getLogger("synapse.hub.services")
_REQUIRED = {"name", "key_id", "public_key", "prefixes"}


class ServiceGrantsError(SynapseError, ValueError):
    """The document of service grants is not valid."""

    code = "service_grants_invalid"


@dataclass(frozen=True)
class ServiceGrants:
    """The keys of the granted services and each prefix with its name and key.

    Attributes
    ----------
    bundle : EventSignatureTrustBundle | None
        The public keys, each bound to the one name that it proves.
    grants : frozenset[tuple[str, str, str]]
        Prefix, name and key id of every grant.
    """

    bundle: EventSignatureTrustBundle | None
    grants: frozenset[tuple[str, str, str]]


NO_SERVICE_GRANTS = ServiceGrants(None, frozenset())
"""What a hub grants while the operator's file cannot be used."""


def _members(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Build an object and refuse a member that appears twice."""
    members = dict(pairs)
    if len(members) != len(pairs):
        raise ServiceGrantsError("a member appears twice in the service grants")
    return members


def _service(entry: object, position: int) -> tuple[dict[str, object], list[tuple[str, str, str]]]:
    """Return the key entry and the grants of one service."""
    where = f"service {position}"
    if not isinstance(entry, dict) or not _REQUIRED <= entry.keys() <= _REQUIRED | {"expires_at"}:
        raise ServiceGrantsError(
            f"{where} needs exactly name, key_id, public_key and prefixes, and may have expires_at"
        )
    name, key_id, prefixes = entry["name"], entry["key_id"], entry["prefixes"]
    for label in ("name", "key_id", "public_key"):
        value = entry[label]
        if not isinstance(value, str) or not value or value != value.strip():
            raise ServiceGrantsError(f"{where}: {label} must be text without outer spaces")
    if not isinstance(prefixes, list) or not prefixes:
        raise ServiceGrantsError(f"{where}: prefixes must be a list with at least one prefix")
    for prefix in prefixes:
        if not isinstance(prefix, str) or not PREFIX.fullmatch(prefix):
            raise ServiceGrantsError(
                f"{where}: a prefix has a small letter first, then small letters, digits or _"
            )
    key = {**entry, "senders": [name]}
    del key["prefixes"]
    return key, [(prefix, str(name), str(key_id)) for prefix in prefixes]


def parse_service_grants(text: str) -> ServiceGrants:
    """Parse the whole document; one fault refuses all of it.

    Parameters
    ----------
    text : str
        The JSON document.

    Returns
    -------
    ServiceGrants
        The keys and grants. A document without services grants nothing.

    Raises
    ------
    ServiceGrantsError
        When the JSON, a member, a key or an expiry is not valid, or when two
        services share a name, a key id or a prefix.
    """
    try:
        document = loads_document(text, object_pairs_hook=_members)
    except json.JSONDecodeError as exc:
        raise ServiceGrantsError(f"service grants are not valid JSON (line {exc.lineno})") from None
    if not isinstance(document, dict) or document.keys() != {"version", "services"}:
        raise ServiceGrantsError("service grants must hold exactly version and services")
    if type(document["version"]) is not int or document["version"] != 1:
        raise ServiceGrantsError("the version of the service grants must be 1")
    if not isinstance(document["services"], list):
        raise ServiceGrantsError("services must be a list")
    services = [_service(entry, at) for at, entry in enumerate(document["services"])]
    grants = [grant for _, granted in services for grant in granted]
    if len({key["name"] for key, _ in services}) != len(services):
        raise ServiceGrantsError("two services share one name")
    if len({prefix for prefix, _, _ in grants}) != len(grants):
        raise ServiceGrantsError("a prefix may be granted once")
    try:
        keys = parse_identity_trust_document({"keys": [key for key, _ in services]})
    except IdentityBindingError as exc:
        raise ServiceGrantsError(str(exc)) from None
    # The bundle only answers which key proves a name; no frame is verified against it.
    unused = MessageReplayCache(window_seconds=DEFAULT_MESSAGE_AUTH_WINDOW_SECONDS, max_entries=1)
    return ServiceGrants(EventSignatureTrustBundle(keys, unused), frozenset(grants))


@dataclass(frozen=True)
class GrantsLook:
    """What one look at the file found; nothing counts before it is accepted.

    Attributes
    ----------
    status : tuple[int, ...] | None
        The state of the file, taken before it was read.
    grants : ServiceGrants
        What it grants in this state.
    problem : str | None
        Why it grants nothing, when it cannot be used.
    """

    status: tuple[int, ...] | None
    grants: ServiceGrants
    problem: str | None


class ServiceGrantFile:
    """The operator's file, looked at before each use and read after each change.

    Parameters
    ----------
    path : str | Path
        The owner-only file with a single link. ``~`` is expanded.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()
        self._accepted: tuple[int, ...] | None = ()

    def load(self) -> ServiceGrants:
        """Read and validate the file as it is now.

        A missing file, a link, or one that is too large or open to others ends
        with ``SecretFileError``, content that is not valid with
        ``ServiceGrantsError``.

        Returns
        -------
        ServiceGrants
            What the file grants.
        """
        return parse_service_grants(
            read_secret_file(
                self.path,
                flag=SERVICE_GRANTS_FLAG,
                require_single_link=True,
                limit=SERVICE_GRANTS_LIMIT,
            )
        )

    def look(self) -> GrantsLook | None:
        """Read the file when it is not in the accepted state, and change nothing here.

        A look may run in another thread and its result may be lost: the next one
        finds the same again until :meth:`accept` takes it.

        Returns
        -------
        GrantsLook | None
            What the file grants, or ``None`` when its state is the accepted one.
        """
        status = file_status(self.path)
        if status == self._accepted:
            return None
        try:
            return GrantsLook(status, self.load(), None)
        except (SecretFileError, ServiceGrantsError) as exc:
            return GrantsLook(status, NO_SERVICE_GRANTS, str(exc))

    def accept(self, look: GrantsLook) -> None:
        """Note the state whose grants are put in force now, and tell the operator.

        Parameters
        ----------
        look : GrantsLook
            The result to accept, in one step with its grants.
        """
        self._accepted = look.status
        if look.problem is None:
            _LOG.info("service grants in force: %s", sorted(look.grants.grants))
        else:
            _LOG.error("no service is granted until %s can be read: %s", self.path, look.problem)
