# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — one build identity for version, doctor, A2A and MCP
"""Report the installed artefact, its declared profile, and unreleased features.

``synapse --version`` and ``synapse doctor`` print the full identity. The
public A2A Agent Card carries the version and the development marks only.
Commit, wheel digest and declared profile stay off that unauthenticated
card. Authenticated MCP instructions carry the full text. The declared
profile is the package default or ``SYNAPSE_QUALIFIED_PROFILE`` when that
variable names a known profile. It is not qualification evidence.
"""

from __future__ import annotations

import importlib.metadata
import json
import os
import re
from collections.abc import Mapping
from pathlib import Path

from synapse_channel import __version__
from synapse_channel.core import process_launch
from synapse_channel.core.protocol import loads_document

PACKAGE_DEFAULT_PROFILE = "loopback"
PROFILE_ENV = "SYNAPSE_QUALIFIED_PROFILE"
PROFILE_SOURCE_ENVIRONMENT = "environment"
PROFILE_SOURCE_PACKAGE_DEFAULT = "package default"
KNOWN_PROFILES = frozenset({"loopback", "team-secure", "paranoid", "secure"})
DEVELOPMENT_MARK = "development branch, not yet released"
DISTRIBUTION = "synapse-channel"
WHEEL_NOT_RECORDED = "installed from a wheel (digest not recorded)"
WHEEL_NOT_A_WHEEL = "not a wheel"
_GIT_TIMEOUT_SECONDS = 2.0
_PROJECT_NAME = re.compile(r'^name\s*=\s*"synapse-channel"\s*$')
_RELEASE_HEADING = re.compile(r"^## \[(\d+(?:\.\d+)*)\]")


def _version_key(value: str) -> tuple[int, ...]:
    """Return the numeric prefix of each dot-separated version component."""
    parts: list[int] = []
    for piece in value.split("."):
        digits = ""
        for character in piece:
            if not character.isdigit():
                break
            digits += character
        if not digits:
            raise ValueError(f"version is not numeric: {value}")
        parts.append(int(digits))
    return tuple(parts)


def changelog_release(text: str) -> tuple[str, bool]:
    """Return the latest dated release and whether ``[Unreleased]`` has notes.

    Parameters
    ----------
    text : str
        ``CHANGELOG.md`` text. The first ``## [x.y.z]`` heading is the
        published release. ``## [Unreleased]`` notes above it are unpublished.

    Returns
    -------
    tuple[str, bool]
        The release version, and whether the unreleased section has a body.

    Raises
    ------
    ValueError
        If the changelog names no dated release.
    """
    latest = ""
    unreleased = False
    in_unreleased = False
    for line in text.splitlines():
        if line.startswith("## ["):
            if line.startswith("## [Unreleased]"):
                in_unreleased = True
                continue
            in_unreleased = False
            match = _RELEASE_HEADING.match(line)
            if match and not latest:
                latest = match.group(1)
            continue
        if in_unreleased and line.strip() and not line.startswith("#"):
            unreleased = True
    if not latest:
        raise ValueError("changelog has no dated release")
    return latest, unreleased


def _changelog_text(root: Path) -> str | None:
    """Return ``CHANGELOG.md`` when ``root`` is this source checkout."""
    if not _is_this_source_checkout(root):
        return None
    try:
        return (root / "CHANGELOG.md").read_text(encoding="utf-8")
    except OSError:
        return None


def published_release(root: Path | None = None) -> str | None:
    """Return the changelog's latest dated release for this source checkout.

    Parameters
    ----------
    root : Path | None, default=None
        Candidate source root. An install prefix returns ``None``.

    Returns
    -------
    str | None
        The published release, or ``None`` when the changelog cannot be read.
    """
    if root is None:
        root = Path(__file__).resolve().parents[2]
    text = _changelog_text(root)
    if text is None:
        return None
    return changelog_release(text)[0]


def _pyproject_names_synapse_channel(text: str) -> bool:
    """Return whether the ``[project]`` table names this distribution."""
    in_project = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            in_project = stripped == "[project]"
            continue
        if in_project and _PROJECT_NAME.fullmatch(stripped):
            return True
    return False


def _is_this_source_checkout(root: Path) -> bool:
    """Return whether ``root`` is the source tree that contains this module."""
    module = Path(__file__).resolve()
    package = (root / "src" / "synapse_channel").resolve()
    try:
        module.relative_to(package)
    except ValueError:
        return False
    try:
        text = (root / "pyproject.toml").read_text(encoding="utf-8")
    except OSError:
        return False
    return _pyproject_names_synapse_channel(text)


def source_commit(root: Path | None = None) -> str:
    """Return this module's source commit, or ``unknown`` outside that checkout.

    An installed copy whose prefix sits inside some other git repository is
    not that repository. Git is asked only when ``root/pyproject.toml`` names
    ``synapse-channel`` and ``root/src/synapse_channel`` contains this file.

    Parameters
    ----------
    root : Path | None, default=None
        Candidate source root. Defaults to the directory two levels above
        this module, which is the repository root in a source checkout and
        a prefix directory in a typical install.

    Returns
    -------
    str
        Full commit hex, or ``unknown``.
    """
    if root is None:
        root = Path(__file__).resolve().parents[2]
    if not _is_this_source_checkout(root):
        return "unknown"
    try:
        completed = process_launch.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            stdout=process_launch.PIPE,
            stderr=process_launch.PIPE,
            text=True,
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    except (OSError, process_launch.TimeoutExpired):
        return "unknown"
    if completed.returncode != 0:
        return "unknown"
    commit = completed.stdout.strip()
    return commit or "unknown"


def development_mark_lines(
    version: str = __version__,
    *,
    changelog: str | None = None,
    root: Path | None = None,
) -> tuple[str, ...]:
    """Return the build-level mark when this tree is newer than its release.

    The published release is the latest dated heading in ``CHANGELOG.md``.
    A package version above that release, or notes under ``[Unreleased]``,
    produces one mark. The mark does not name individual features, so a
    later change cannot leave a typed feature list stale. An install that
    is not this source checkout has no changelog to read and no mark.

    Parameters
    ----------
    version : str, default=__version__
        Package version to compare with the changelog release.
    changelog : str | None, default=None
        Changelog text. ``None`` reads this source checkout.
    root : Path | None, default=None
        Source root used when ``changelog`` is omitted.

    Returns
    -------
    tuple[str, ...]
        One mark, or empty when this build is the published release.
    """
    if changelog is None:
        if root is None:
            root = Path(__file__).resolve().parents[2]
        changelog = _changelog_text(root)
        if changelog is None:
            return ()
    released, unreleased = changelog_release(changelog)
    if _version_key(version) <= _version_key(released) and not unreleased:
        return ()
    return (
        f"this build is newer than the published release {released}; "
        f"see CHANGELOG [Unreleased]; {DEVELOPMENT_MARK}",
    )


def _direct_url_metadata(document: str) -> dict[str, object]:
    """Read a bounded PEP 610 object, treating unreadable metadata as absent."""
    try:
        payload = loads_document(document)
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _recorded_wheel_digest(payload: Mapping[str, object]) -> str | None:
    """Return the recorded archive sha256, if that field is nonempty text."""
    archive = payload.get("archive_info")
    if not isinstance(archive, dict):
        return None
    hashes = archive.get("hashes")
    if not isinstance(hashes, dict):
        return None
    digest = hashes.get("sha256")
    return digest if isinstance(digest, str) and digest else None


def wheel_digest_from_direct_url(document: str) -> str | None:
    """Return only the sha256 recorded in PEP 610 ``archive_info``.

    Parameters
    ----------
    document : str
        JSON text of ``direct_url.json``.

    Returns
    -------
    str | None
        The recorded sha256, or ``None`` when the metadata cannot supply one.
        A ``file:`` URL is never opened or hashed.
    """
    return _recorded_wheel_digest(_direct_url_metadata(document))


def installed_wheel_report(distribution: str = DISTRIBUTION) -> tuple[str, str | None]:
    """Classify an install as a recorded wheel, an unrecorded wheel, or neither.

    Parameters
    ----------
    distribution : str, default=DISTRIBUTION
        Distribution name. Defaults to ``synapse-channel``.

    Returns
    -------
    tuple[str, str | None]
        ``("recorded", digest)`` when ``direct_url.json`` records a sha256,
        ``("digest_not_recorded", None)`` when ``WHEEL`` metadata is present
        but no digest was recorded, or ``("not_a_wheel", None)`` for an
        editable or local directory install, a source checkout, or a missing
        distribution. A directory install stays ``not_a_wheel`` even when a
        ``WHEEL`` file is also present. A ``file:`` URL is never opened.
    """
    try:
        dist = importlib.metadata.distribution(distribution)
    except importlib.metadata.PackageNotFoundError:
        return "not_a_wheel", None
    document = dist.read_text("direct_url.json")
    if document is not None:
        origin = _direct_url_metadata(document)
        digest = _recorded_wheel_digest(origin)
        if digest is not None:
            return "recorded", digest
        if isinstance(origin.get("dir_info"), dict):
            return "not_a_wheel", None
    if dist.read_text("WHEEL") is not None:
        return "digest_not_recorded", None
    return "not_a_wheel", None


def installed_wheel_digest(distribution: str = DISTRIBUTION) -> str | None:
    """Return the recorded wheel sha256, or ``None`` when none was recorded.

    Parameters
    ----------
    distribution : str, default=DISTRIBUTION
        Distribution name. Defaults to ``synapse-channel``.

    Returns
    -------
    str | None
        The recorded digest. A wheel whose digest was not recorded and an
        install that is not a wheel both return ``None``; use
        :func:`installed_wheel_report` to tell those apart.
    """
    _status, digest = installed_wheel_report(distribution)
    return digest


def declared_profile(env: Mapping[str, str] | None = None) -> tuple[str, str]:
    """Return the declared profile name and where that declaration came from.

    Parameters
    ----------
    env : Mapping[str, str] | None, default=None
        Environment to read. A known ``SYNAPSE_QUALIFIED_PROFILE`` selects
        that name and the source ``environment``. An unset or unknown value
        stays the package default, ``loopback``, with source
        ``package default``. Setting the variable is not qualification
        evidence; no receipt is bound to this value.

    Returns
    -------
    tuple[str, str]
        Profile name and source.
    """
    source_env = os.environ if env is None else env
    selected = source_env.get(PROFILE_ENV, "").strip()
    if selected in KNOWN_PROFILES:
        return selected, PROFILE_SOURCE_ENVIRONMENT
    return PACKAGE_DEFAULT_PROFILE, PROFILE_SOURCE_PACKAGE_DEFAULT


def _declared_profile_fields(
    profile: str | None,
    profile_source: str | None,
) -> tuple[str, str]:
    """Return the name and source stored on one build identity.

    Parameters
    ----------
    profile : str | None
        Declared profile name. With ``profile_source`` it records that pair;
        both omitted reads :func:`declared_profile`; one without the other is
        refused.
    profile_source : str | None
        Where the declared profile name came from; given with ``profile``.

    Returns
    -------
    tuple[str, str]
        Profile name and source.

    Raises
    ------
    ValueError
        If exactly one of the name and the source is supplied, or the source
        is not ``environment`` or ``package default``.
    """
    if profile is None and profile_source is None:
        return declared_profile()
    if profile is not None and profile_source in (
        PROFILE_SOURCE_ENVIRONMENT,
        PROFILE_SOURCE_PACKAGE_DEFAULT,
    ):
        return profile, profile_source
    raise ValueError("declare both the profile name and its source, or neither")


def identity_mapping(
    *,
    version: str = __version__,
    commit: str | None = None,
    wheel: str | None = None,
    discover_wheel: bool = True,
    profile: str | None = None,
    profile_source: str | None = None,
) -> dict[str, object]:
    """Return the build identity as data.

    Parameters
    ----------
    version : str, default=__version__
        Package version.
    commit : str | None, default=None
        Source commit. ``None`` reads the checkout.
    wheel : str | None, default=None
        Wheel digest used when ``discover_wheel`` is false.
    discover_wheel : bool, default=True
        Read the installed distribution when true.
    profile : str | None, default=None
        Declared profile name. ``None`` reads the environment together with
        ``profile_source``.
    profile_source : str | None, default=None
        ``environment`` or ``package default`` when ``profile`` is set.

    Returns
    -------
    dict[str, object]
        Version, commit, wheel digest or ``None``, declared profile, its
        source, and development marks.
    """
    if discover_wheel:
        wheel_status, digest = installed_wheel_report()
    elif isinstance(wheel, str) and wheel:
        wheel_status, digest = "recorded", wheel
    else:
        wheel_status, digest = "not_a_wheel", None
    declared_name, source = _declared_profile_fields(profile, profile_source)
    marks = list(development_mark_lines(version))
    return {
        "version": version,
        "source_commit": source_commit() if commit is None else commit,
        "wheel_status": wheel_status,
        "wheel_digest": digest,
        "declared_profile": declared_name,
        "profile_source": source,
        "development_marks": marks,
    }


def identity_lines(
    *,
    version: str = __version__,
    commit: str | None = None,
    wheel: str | None = None,
    discover_wheel: bool = True,
    profile: str | None = None,
    profile_source: str | None = None,
) -> tuple[str, ...]:
    """Return the human build-identity lines.

    Parameters
    ----------
    version : str, default=__version__
        Package version.
    commit : str | None, default=None
        Source commit. ``None`` reads the checkout.
    wheel : str | None, default=None
        Wheel digest used when ``discover_wheel`` is false.
    discover_wheel : bool, default=True
        Read the installed distribution when true.
    profile : str | None, default=None
        Declared profile name. ``None`` reads the environment together with
        ``profile_source``.
    profile_source : str | None, default=None
        ``environment`` or ``package default`` when ``profile`` is set.

    Returns
    -------
    tuple[str, ...]
        One artefact, one declared profile, and any unreleased-feature marks.

    Raises
    ------
    TypeError
        If the identity's development marks are not a list.
    """
    identity = identity_mapping(
        version=version,
        commit=commit,
        wheel=wheel,
        discover_wheel=discover_wheel,
        profile=profile,
        profile_source=profile_source,
    )
    status = identity.get("wheel_status")
    digest = identity["wheel_digest"]
    if status == "digest_not_recorded":
        wheel_text = WHEEL_NOT_RECORDED
    elif isinstance(digest, str) and digest:
        wheel_text = digest
    else:
        wheel_text = WHEEL_NOT_A_WHEEL
    lines = [
        f"synapse-channel {identity['version']}",
        f"source commit: {identity['source_commit']}",
        f"wheel digest: {wheel_text}",
        f"declared profile: {identity['declared_profile']} ({identity['profile_source']})",
    ]
    marks = identity["development_marks"]
    if isinstance(marks, list):
        lines.extend(str(mark) for mark in marks)
    else:
        raise TypeError("development marks must be a list")
    return tuple(lines)


def identity_text(
    *,
    version: str = __version__,
    commit: str | None = None,
    wheel: str | None = None,
    discover_wheel: bool = True,
    profile: str | None = None,
    profile_source: str | None = None,
) -> str:
    """Return :func:`identity_lines` as one block of text."""
    return "\n".join(
        identity_lines(
            version=version,
            commit=commit,
            wheel=wheel,
            discover_wheel=discover_wheel,
            profile=profile,
            profile_source=profile_source,
        )
    )


def mcp_instructions() -> str:
    """Return the MCP server instructions that carry the same build identity."""
    return identity_text()
