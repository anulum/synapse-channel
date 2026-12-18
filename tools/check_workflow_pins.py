#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — workflow action, image and checkout pin check
"""Check a directory of workflow files for pinned remote references.

A remote step action must name a 40-character lowercase commit, or a
``docker://`` image ending in a lowercase sha256 digest. A reusable workflow
must name that same commit form. A job container and each service image must
end in a lowercase sha256 digest. A local ``./`` reference is already pinned
by the tree. A checkout step must set ``persist-credentials`` to false unless
that workflow and job are named in an allowlist entry that carries a reason.

The check fails closed: a reference must have exactly one ``@`` after a
non-empty ``owner/repository`` path, the checkout action is recognised in any
letter case, as GitHub resolves it, and every job, image and service whose shape
cannot be read is a finding. Files are read with YAML 1.2 booleans, as GitHub
reads them, so a job named ``on``, ``off``, ``yes`` or ``no`` stays a job.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

_SHA40 = re.compile(r"[0-9a-f]{40}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_REMOTE_PATH = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*\Z")
_IMAGE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]*\Z")
_MATRIX_IMAGE = re.compile(r"\$\{\{\s*matrix\.([A-Za-z_][A-Za-z0-9_-]*)\s*\}\}\Z")
_CHECKOUT = "actions/checkout"


_BOOL_TAG = "tag:yaml.org,2002:bool"
_GITHUB_RESOLVERS: dict[str, list[tuple[str, re.Pattern[str]]]] = {
    first: [(tag, regexp) for tag, regexp in resolvers if tag != _BOOL_TAG]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
"""The safe loader's implicit resolvers with YAML 1.2 booleans, as GitHub reads workflows.

YAML 1.1 also reads ``on``, ``off``, ``yes`` and ``no`` as booleans, which would turn a
job of that name into a key the check could not name.
"""
for _first in "tTfF":
    _GITHUB_RESOLVERS.setdefault(_first, []).insert(
        0, (_BOOL_TAG, re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"))
    )


@dataclass(frozen=True)
class PinFinding:
    """One workflow pin or credential failure."""

    path: str
    detail: str


def _commit_pinned(uses: str) -> bool:
    """Return whether ``uses`` is exactly ``owner/repository[/path]@<40 lowercase hex>``."""
    path, mark, pin = uses.partition("@")
    return (
        bool(mark)
        and _REMOTE_PATH.fullmatch(path) is not None
        and _SHA40.fullmatch(pin) is not None
    )


def _reusable_pinned(uses: str) -> bool:
    """Return whether a reusable workflow is local or pinned to a commit."""
    return uses.startswith("./") or _commit_pinned(uses)


def _image_pinned(image: str) -> bool:
    """Return whether an image is exactly ``<name>@sha256:<64 lowercase hex>``."""
    name, mark, digest = image.partition("@sha256:")
    return (
        bool(mark)
        and _IMAGE_NAME.fullmatch(name) is not None
        and _SHA256.fullmatch(digest) is not None
    )


def _action_pinned(uses: str) -> bool:
    """Return whether a step action is local, commit-pinned, or digest-pinned."""
    if uses.startswith("./"):
        return True
    if uses.startswith("docker://"):
        return _image_pinned(uses.removeprefix("docker://"))
    return _commit_pinned(uses)


def _is_checkout(uses: str) -> bool:
    """Return whether a step reference is the checkout action, in any letter case."""
    return uses.partition("@")[0].lower() == _CHECKOUT


def parse_allow(entries: Sequence[str]) -> tuple[dict[tuple[str, str], str], list[PinFinding]]:
    """Parse ``workflow:job:reason`` entries.

    Parameters
    ----------
    entries : sequence of str
        Allowlist items. The reason is everything after the second colon.

    Returns
    -------
    tuple
        Accepted reasons keyed by workflow file name and job, then findings
        for entries that do not name a reason.
    """
    allowed: dict[tuple[str, str], str] = {}
    findings: list[PinFinding] = []
    for entry in entries:
        workflow, mark, rest = entry.partition(":")
        job, mark_two, reason = rest.partition(":")
        if not mark or not mark_two or not workflow or not job or not reason.strip():
            findings.append(PinFinding(entry, "allowlist entry needs a non-empty reason"))
            continue
        allowed[(workflow, job)] = reason.strip()
    return allowed, findings


def _jobs(
    name: str, document: Mapping[str, Any]
) -> tuple[list[tuple[str, Mapping[str, Any]]], list[PinFinding]]:
    """Return each job in file order, and a finding for each shape that cannot be read."""
    raw = document.get("jobs")
    if raw is None:
        return [], []
    if not isinstance(raw, Mapping):
        return [], [PinFinding(name, "jobs are not a mapping")]
    pairs: list[tuple[str, Mapping[str, Any]]] = []
    findings: list[PinFinding] = []
    for job_name, job in raw.items():
        if isinstance(job, Mapping):
            pairs.append((str(job_name), job))
        else:
            findings.append(PinFinding(name, f"{job_name} job is not a mapping"))
    return pairs, findings


def _step_findings(name: str, job_name: str, steps: object) -> list[PinFinding]:
    """Return findings for unpinned or unreadable step actions."""
    if steps is None:
        return []
    if not isinstance(steps, list):
        return [PinFinding(name, f"{job_name} steps are not a list")]
    findings: list[PinFinding] = []
    for step in steps:
        if not isinstance(step, Mapping):
            findings.append(PinFinding(name, f"{job_name} step is not a mapping"))
            continue
        uses = step.get("uses")
        if uses is None:
            continue
        if not isinstance(uses, str):
            findings.append(PinFinding(name, f"{job_name} action reference is not text"))
            continue
        if not _action_pinned(uses):
            findings.append(PinFinding(name, f"{job_name} action is not pinned: {uses}"))
    return findings


def _matrix_images(image: str, job: Mapping[str, Any]) -> list[str]:
    """Return the values a ``${{ matrix.<key> }}`` image takes, or the image itself.

    Only a literal ``strategy.matrix.<key>`` list of strings is read; any other shape
    (a missing key, ``fromJSON``, ``include`` rows) leaves the expression unresolved, so
    it is reported as an unpinned image rather than trusted.
    """
    reference = _MATRIX_IMAGE.fullmatch(image)
    strategy = job.get("strategy")
    matrix = strategy.get("matrix") if isinstance(strategy, Mapping) else None
    values = matrix.get(reference.group(1)) if reference and isinstance(matrix, Mapping) else None
    if isinstance(values, list) and values and all(isinstance(value, str) for value in values):
        return list(values)
    return [image]


def _images(job_name: str, job: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """Return the job's container and service images, and problems with their shapes."""
    found: list[str] = []
    problems: list[str] = []
    container = job.get("container")
    if isinstance(container, str):
        found.append(container)
    elif isinstance(container, Mapping):
        image = container.get("image")
        if isinstance(image, str):
            found.append(image)
        elif image is not None:
            problems.append(f"{job_name} container image is not text")
    elif container is not None:
        problems.append(f"{job_name} container is not text or a mapping")
    services = job.get("services")
    if services is not None and not isinstance(services, Mapping):
        problems.append(f"{job_name} services are not a mapping")
    elif isinstance(services, Mapping):
        for service, spec in services.items():
            image = spec.get("image") if isinstance(spec, Mapping) else None
            if isinstance(image, str):
                found.extend(_matrix_images(image, job))
            elif not isinstance(spec, Mapping):
                problems.append(f"{job_name} service {service} is not a mapping")
            elif image is not None:
                problems.append(f"{job_name} service {service} image is not text")
    return found, problems


def _image_findings(name: str, job_name: str, job: Mapping[str, Any]) -> list[PinFinding]:
    """Return findings for container and service images that lack a digest or a readable shape."""
    images, problems = _images(job_name, job)
    findings = [PinFinding(name, problem) for problem in problems]
    for image in images:
        if not _image_pinned(image):
            findings.append(PinFinding(name, f"{job_name} image is not pinned: {image}"))
    return findings


def _pin_findings(name: str, pairs: Sequence[tuple[str, Mapping[str, Any]]]) -> list[PinFinding]:
    """Return pin findings for reusable workflows, steps and images."""
    findings: list[PinFinding] = []
    for job_name, job in pairs:
        reusable = job.get("uses")
        if isinstance(reusable, str):
            if not _reusable_pinned(reusable):
                findings.append(PinFinding(name, f"{job_name} reusable workflow is not pinned"))
        elif reusable is not None:
            findings.append(PinFinding(name, f"{job_name} reusable workflow is not text"))
        findings.extend(_step_findings(name, job_name, job.get("steps")))
        findings.extend(_image_findings(name, job_name, job))
    return findings


def _credential_findings(
    name: str,
    pairs: Sequence[tuple[str, Mapping[str, Any]]],
    allow: Mapping[tuple[str, str], str],
) -> list[PinFinding]:
    """Return findings for checkout steps that keep credentials."""
    findings: list[PinFinding] = []
    for job_name, job in pairs:
        steps = job.get("steps")
        if not isinstance(steps, list):
            continue
        for step in steps:
            if not isinstance(step, Mapping):
                continue
            uses = step.get("uses")
            if not isinstance(uses, str) or not _is_checkout(uses):
                continue
            options = step.get("with")
            kept = isinstance(options, Mapping) and options.get("persist-credentials") is False
            if kept or allow.get((name, job_name)):
                continue
            findings.append(PinFinding(name, f"{job_name} checkout persists credentials"))
    return findings


def _check_file(path: Path, allow: Mapping[tuple[str, str], str]) -> list[PinFinding]:
    """Return every pin and credential finding in one workflow file."""
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return [PinFinding(path.name, "workflow file is not UTF-8")]
    loader = yaml.SafeLoader(text)
    loader.yaml_implicit_resolvers = _GITHUB_RESOLVERS
    try:
        document = loader.get_single_data()
    except yaml.YAMLError:
        return [PinFinding(path.name, "workflow YAML could not be read")]
    finally:
        loader.dispose()
    if not isinstance(document, Mapping):
        return [PinFinding(path.name, "workflow file has no mapping")]
    pairs, findings = _jobs(path.name, document)
    findings.extend(_pin_findings(path.name, pairs))
    findings.extend(_credential_findings(path.name, pairs, allow))
    return findings


def check_directory(
    directory: Path, allow: Mapping[tuple[str, str], str] | None = None
) -> list[PinFinding]:
    """Check every workflow file in ``directory``.

    Parameters
    ----------
    directory : pathlib.Path
        Directory of ``.yml`` and ``.yaml`` workflow files.
    allow : mapping or None
        Checkout exemptions keyed by file name and job, each with a reason.

    Returns
    -------
    list of PinFinding
        Failures in file order. An empty list means the directory passes.
    """
    granted = {} if allow is None else dict(allow)
    findings: list[PinFinding] = []
    paths = sorted([*directory.glob("*.yml"), *directory.glob("*.yaml")])
    for path in paths:
        findings.extend(_check_file(path, granted))
    return findings


def main(argv: Sequence[str] | None = None) -> int:
    """Check a workflow directory and return 0 when every pin holds.

    Parameters
    ----------
    argv : sequence of str or None
        Command arguments, excluding the program name. ``None`` reads the
        process arguments.

    Returns
    -------
    int
        ``0`` when the directory passes, ``1`` when a pin or allowlist entry
        fails, and ``2`` when the directory is missing.
    """
    parser = argparse.ArgumentParser(description="Check workflow action and image pins.")
    parser.add_argument("directory", nargs="?", default=".github/workflows")
    parser.add_argument("--allow", action="append", default=[])
    args = parser.parse_args(list(argv) if argv is not None else None)
    allow, errors = parse_allow(args.allow)
    if errors:
        for finding in errors:
            print(f"{finding.path}: {finding.detail}", file=sys.stderr)
        return 1
    directory = Path(args.directory)
    if not directory.is_dir():
        print(f"workflow directory is missing: {directory}", file=sys.stderr)
        return 2
    findings = check_directory(directory, allow)
    for finding in findings:
        print(f"{finding.path}: {finding.detail}", file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
