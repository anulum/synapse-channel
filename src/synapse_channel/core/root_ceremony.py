# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — make the owner's root key offline and certify the role keys
"""Run the ceremony that makes the owner's root of trust.

The owner first sees a plan: the validity of the root and one certificate for
each role key. The digest of the plan is what the owner approves, and nothing is
signed for a plan with another digest. The ceremony makes the root key in memory
and writes it only as three shares. Before it writes a public file it reads the
shares again, and every pair has to give the same key.

A live ceremony needs a machine without a network route and without swap, and a
medium of its own for each share. A trial may run anywhere, and every document
that it signs is marked, so no ordinary verifier accepts it.

The root also signs the list of revoked role keys, first an empty one, because a
verifier refuses a certificate without a list. Later certificates and a longer
list need two of the shares and a plan of their own; see
:mod:`synapse_channel.core.root_revocations`.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from itertools import combinations
from pathlib import Path

from synapse_channel.core.errors import SynapseError
from synapse_channel.core.frame_canonical import frame_canonical_json
from synapse_channel.core.hybrid_keys import ROOT, HybridKey, read_document, verify
from synapse_channel.core.owner_only_output import write_new_owner_only_text
from synapse_channel.core.role_keys import RoleRequest
from synapse_channel.core.root_shares import SHARES, combine, split
from synapse_channel.core.secure_path import SecurePathCreateError

CERTIFICATE_TYPE = "application/vnd.gotm.delegation-certificate.v1+json"
REVOCATIONS_TYPE = "application/vnd.gotm.revocations.v1+json"
REVOCATIONS_FILE = "revocations.v1.json"
ROOT_TYPE = "application/vnd.gotm.root-trust.v1+json"
ROOT_FILE = "root_trust.v1.json"
PLAN_SCHEMA = "gotm-root-plan.v1"
MAX_ROOT_DAYS = 1826
"""Five years, the longest time that the design gives a root key."""

UTC_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_ROOT_STEM = re.compile(r"gotm:key:root:e([1-9][0-9]{0,15}):[0-9a-f]{64}")


class RootCeremonyError(SynapseError, ValueError):
    """Raised when a ceremony must not start or its result is not right."""

    code = "root_ceremony_refused"


def obstacles(media: Sequence[Path], *, proc: Path = Path("/proc")) -> list[str]:
    """Name everything that forbids to have a live root key on this machine.

    Parameters
    ----------
    media : Sequence[Path]
        The folders of the shares, and of the public files if there are any.
    proc : Path, default=Path("/proc")
        Where Linux describes the running system.

    Returns
    -------
    list[str]
        One sentence for each obstacle; empty when the ceremony may start.
    """
    found = []
    try:
        routes = (proc / "net/route").read_text(encoding="ascii").splitlines()[1:]
        links = {line.split()[0] for line in routes}
        links |= {
            line.split()[-1]
            for line in (proc / "net/ipv6_route").read_text(encoding="ascii").splitlines()
        }
        swap = (proc / "swaps").read_text(encoding="utf-8").splitlines()[1:]
    except OSError as error:
        return [f"the state of the machine is not known: {error.strerror} ({error.filename})"]
    if links := links - {"lo"}:
        found.append(f"the machine has a network route: {', '.join(sorted(links))}")
    if swap:
        found.append("the machine may write its memory to a disk: swap is on")
    if len({folder.stat().st_dev for folder in media}) != len(media):
        found.append("the public files and every share need a medium of their own")
    return found


def _certificate(request: RoleRequest, start: datetime, end: datetime) -> dict[str, object]:
    return {
        "schema_version": "delegation_certificate.v1",
        "subject_stem": request.stem,
        "subject_key_bundle": request.bundle,
        "allowed_roles": [request.bundle["role"]],
        "delegation_scope": request.scope,
        "epoch": request.bundle["epoch"],
        "not_before_utc": start.strftime(UTC_FORMAT),
        "not_after_utc": min(end, start + timedelta(days=request.days)).strftime(UTC_FORMAT),
    }


def revocation_list(entries: Sequence[object], start: datetime) -> dict[str, object]:
    """Return the list of revoked keys that the root key signs for every group.

    Parameters
    ----------
    entries : Sequence[object]
        One entry for each revoked key.
    start : datetime
        When the list was made, in UTC.

    Returns
    -------
    dict[str, object]
        The list without the name of its signer.
    """
    return {
        "schema_version": "revocations.v1",
        "delegation_scope": "*",
        "issued_at_utc": start.strftime(UTC_FORMAT),
        "entries": list(entries),
    }


def plan(
    requests: Sequence[RoleRequest], *, epoch: int, start: datetime, days: int, trial: bool
) -> dict[str, object]:
    """Return what a new root key will be and will sign, for the owner to approve.

    Parameters
    ----------
    requests : Sequence[RoleRequest]
        The checked requests of the role keys.
    epoch : int
        Generation of the root key, from 1.
    start : datetime
        Beginning of every validity, in UTC.
    days : int
        Validity of the root key.
    trial : bool
        Plan a rehearsal.

    Returns
    -------
    dict[str, object]
        The plan; :func:`plan_digest` names it.

    Raises
    ------
    RootCeremonyError
        If the validity is out of range or two requests name the same role key.
    """
    if not 1 <= days <= MAX_ROOT_DAYS or epoch < 1:
        raise RootCeremonyError(f"a root key holds from 1 to {MAX_ROOT_DAYS} days, from epoch 1")
    end = start + timedelta(days=days)
    statement: dict[str, object] = {
        "schema_version": "root_trust.v1",
        "not_before_utc": start.strftime(UTC_FORMAT),
        "not_after_utc": end.strftime(UTC_FORMAT),
        "cutover_merkle_seq": 0,
    }
    root = {
        "epoch": epoch,
        "statement": statement,
        "revocations": revocation_list([], start),
    }
    return _plan(root, requests, start, end, trial=trial)


def plan_more(
    statement: dict[str, object],
    requests: Sequence[RoleRequest],
    *,
    start: datetime,
    revocations: dict[str, object] | None = None,
) -> dict[str, object]:
    """Return what an existing root key will sign, for the owner to approve.

    Parameters
    ----------
    statement : dict[str, object]
        The root statement that :func:`perform` wrote.
    requests : Sequence[RoleRequest]
        The checked requests of the role keys.
    start : datetime
        Beginning of every certificate, in UTC.
    revocations : dict[str, object] | None, default=None
        The longer list of revoked keys, when the root signs one.

    Returns
    -------
    dict[str, object]
        The plan; no certificate in it outlives the root key.

    Raises
    ------
    RootCeremonyError
        If the root key does not hold at the start or two requests name the same key.
    """
    try:
        begin, end = (
            datetime.strptime(str(statement[name]), UTC_FORMAT).replace(tzinfo=UTC)
            for name in ("not_before_utc", "not_after_utc")
        )
        stem = str(statement["root_stem"])
    except (KeyError, ValueError) as error:
        raise RootCeremonyError("this is not a root statement") from error
    if not begin <= start < end:
        raise RootCeremonyError("the root key does not hold at the start of the certificates")
    trial = statement.get("dry_run") is True
    root: dict[str, object] = {"root_stem": stem}
    if revocations is not None:
        root["revocations"] = revocations
    return _plan(root, requests, start, end, trial=trial)


def _plan(
    root: dict[str, object],
    requests: Sequence[RoleRequest],
    start: datetime,
    end: datetime,
    *,
    trial: bool,
) -> dict[str, object]:
    ordered = sorted(requests, key=lambda request: request.stem)
    if len({request.stem for request in ordered}) != len(ordered):
        raise RootCeremonyError("two requests name the same role key")
    return {
        "schema": PLAN_SCHEMA,
        "trial": trial,
        **root,
        "certificates": [_certificate(request, start, end) for request in ordered],
    }


def plan_digest(document: dict[str, object]) -> str:
    """Return the digest that the owner compares and approves.

    Parameters
    ----------
    document : dict[str, object]
        The result of :func:`plan` or :func:`plan_more`.

    Returns
    -------
    str
        SHA-256 of the canonical plan.
    """
    return hashlib.sha256(frame_canonical_json(document)).hexdigest()


def approved_plan(file: Path, digest: str) -> dict[str, object]:
    """Read a plan and refuse it unless it is the one that the owner approved.

    Parameters
    ----------
    file : Path
        The written plan.
    digest : str
        What the owner approved.

    Returns
    -------
    dict[str, object]
        The plan.

    Raises
    ------
    RootCeremonyError
        If the file is another plan.
    """
    document = read_document(file)
    if document.get("schema") != PLAN_SCHEMA or plan_digest(document) != digest:
        raise RootCeremonyError("this is not the plan that was approved")
    return document


def _write(folder: Path, name: str, document: dict[str, object], *, secret: bool = False) -> Path:
    file = folder / name
    write_new_owner_only_text(file, json.dumps(document, indent=2) + "\n", secret=secret)
    return file


def _require_private_media(shares: Sequence[Path]) -> None:
    """Refuse a medium that cannot keep a share to this account, before a key exists."""
    for folder in shares:
        trial = folder / ".root-share.trial"
        try:
            write_new_owner_only_text(trial, "", secret=True)
        except SecurePathCreateError as error:
            raise RootCeremonyError(
                f"the medium of {folder} cannot close a file to other accounts; "
                "format it with a file system that has permissions, such as ext4"
            ) from error
        trial.unlink()


def _issue(root: HybridKey, planned: dict[str, object], public: Path) -> None:
    trial, certificates = planned["trial"] is True, planned["certificates"]
    documents = [(REVOCATIONS_TYPE, REVOCATIONS_FILE, planned.get("revocations"))]
    for certificate in certificates if isinstance(certificates, list) else []:
        _, _, role, epoch, name = str(certificate["subject_stem"]).split(":")
        file = f"certificate-{role}-{epoch}-{name[:16]}.json"
        documents.append((CERTIFICATE_TYPE, file, certificate))
    for kind, file, document in documents:
        if isinstance(document, dict):
            signed = {**document, "issuer_stem": root.stem, "dry_run": trial}
            envelope = root.sign(kind, signed, trial=trial)
            verify(envelope, root.bundle, kind, trial=trial)
            _write(public, file, envelope)


def restore(first: Path, second: Path, *, trial: bool) -> HybridKey:
    """Return the root key that two shares hold.

    Parameters
    ----------
    first : Path
        One share.
    second : Path
        Another share.
    trial : bool
        Expect the shares of a rehearsal.

    Returns
    -------
    HybridKey
        The root key; it exists in memory only.

    Raises
    ------
    RootCeremonyError
        If the shares give another key than the one they name, or a live key is
        mixed with a rehearsal.
    """
    share = read_document(first)
    if share.get("trial") is not trial:
        raise RootCeremonyError("the shares of a rehearsal and live ones do not mix")
    seeds = combine(share, read_document(second))
    name = _ROOT_STEM.fullmatch(str(share["root_stem"]))
    root = HybridKey.from_seeds(ROOT, int(name[1]) if name else 1, seeds)
    if name is None or root.stem != name[0]:
        raise RootCeremonyError("the shares give another key than the one they name")
    return root


def perform(planned: dict[str, object], *, public: Path, shares: Sequence[Path]) -> str:
    """Make the root key, its statement, the certificates and the three shares.

    A share is a secret: it goes only into a file that this account alone may read,
    and every medium has to prove that before the key is made. A file that exists or
    cannot be written raises ``OSError``.

    Parameters
    ----------
    planned : dict[str, object]
        The approved result of :func:`plan`.
    public : Path
        Folder for the files that everybody may read.
    shares : Sequence[Path]
        Three folders, one for each share.

    Returns
    -------
    str
        Full name of the root key, which the owner records.

    Raises
    ------
    RootCeremonyError
        If the plan is for an existing root key, or the medium of a share cannot
        close a file to other accounts.
    """
    epoch, planned_root = planned.get("epoch"), planned.get("statement")
    if not isinstance(epoch, int) or not isinstance(planned_root, dict):
        raise RootCeremonyError("the plan is for an existing root key")
    trial = planned["trial"] is True
    _require_private_media(shares)
    root = HybridKey.generate(ROOT, epoch)
    names = {"root_stem": root.stem, "root_key_bundle": root.bundle, "dry_run": trial}
    statement = {**planned_root, **names}
    written = [
        _write(folder, f"root-share-{number}.json", share, secret=True)
        for number, folder, share in zip(
            SHARES, shares, split(root.seeds, root.stem, trial=trial), strict=True
        )
    ]
    for first, second in combinations(written, 2):
        restore(first, second, trial=trial)
    signed = root.sign(ROOT_TYPE, statement, trial=trial)
    verify(signed, root.bundle, ROOT_TYPE, trial=trial)
    _write(public, ROOT_FILE, statement)
    _write(public, "root_trust.v1.signed.json", signed)
    _issue(root, planned, public)
    return root.stem


def certify(planned: dict[str, object], *, public: Path, shares: Sequence[Path]) -> str:
    """Sign the certificates and the list of a plan with an existing root key.

    A file that exists, or cannot be read or written, raises ``OSError``.

    Parameters
    ----------
    planned : dict[str, object]
        The approved result of :func:`plan_more`.
    public : Path
        Folder for the signed files.
    shares : Sequence[Path]
        The files of two shares.

    Returns
    -------
    str
        Full name of the root key.

    Raises
    ------
    RootCeremonyError
        If the shares belong to another root key than the plan.
    """
    first, second = shares
    root = restore(first, second, trial=planned["trial"] is True)
    if root.stem != planned.get("root_stem"):
        raise RootCeremonyError("the shares belong to another root key than the plan")
    _issue(root, planned, public)
    return root.stem
