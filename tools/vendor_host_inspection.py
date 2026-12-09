# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — bounded public repository evidence inspection
"""Inspect GitHub metadata and text without following candidate download links."""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from email.message import Message
from typing import Any, TypeVar, cast
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

GITHUB_API = "https://api.github.com"
MAX_RESPONSE_BYTES = 1_000_000
MAX_TEXT_BYTES = 100_000
MAX_TREE_ENTRIES = 5_000
_REPOSITORY = re.compile(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}")
_RANDOM_BLOB = re.compile(r"\.github/[A-Za-z]{14}")
_WORKFLOW = re.compile(r"\.github/workflows/[A-Za-z0-9_-]+\.ya?ml")
_SOURCE_SUFFIXES = (
    ".c",
    ".cc",
    ".cpp",
    ".cs",
    ".go",
    ".java",
    ".jl",
    ".js",
    ".jsx",
    ".kt",
    ".mojo",
    ".py",
    ".rs",
    ".swift",
    ".ts",
    ".tsx",
)
_SOURCE_MANIFESTS = frozenset(
    {"Cargo.toml", "Dockerfile", "go.mod", "package.json", "pyproject.toml"}
)


class InspectionError(ValueError):
    """A public metadata response is unavailable or violates the read boundary."""


class RepositoryMissing(InspectionError):
    """GitHub returned 404 for an exact public repository or metadata object."""


class RepositoryRedirected(InspectionError):
    """The exact declared GitHub metadata URL now resolves elsewhere."""


class ResponseTooLarge(InspectionError):
    """GitHub answered with more than the bounded response size; a retry cannot help."""


MAX_JSON_DEPTH = 512
"""Deepest array or object nesting a public JSON response may have."""
_JSON_STRING = re.compile(r'"(?:[^"\\]|\\.)*"', re.DOTALL)


class JSONTooDeep(ValueError):
    """A public JSON response nests deeper than its bound."""


def loads_bounded_json(body: bytes, max_depth: int = MAX_JSON_DEPTH) -> object:
    """Decode ``body`` as JSON after refusing nesting deeper than ``max_depth``.

    The bound is checked before the decoder runs, so a response is refused the same
    way on every interpreter. How deep :func:`json.loads` itself recurses depends on
    the Python version and the thread's stack: CPython 3.14 decodes far deeper
    nesting on a 16 MiB stack than 3.12 does.

    Parameters
    ----------
    body : bytes
        The response body, in any encoding :func:`json.loads` accepts.
    max_depth : int, optional
        Deepest array or object nesting accepted outside strings.

    Returns
    -------
    object
        The decoded JSON value.

    Raises
    ------
    JSONTooDeep
        When the nesting outside strings exceeds ``max_depth``, or the decoder
        still runs out of recursion.
    UnicodeError, ValueError
        When ``body`` is not valid JSON text, as from :func:`json.loads`.
    """
    text = body.decode(json.detect_encoding(body), "surrogatepass")
    depth = 0
    for bracket in re.findall(r"[\[\]{}]", _JSON_STRING.sub("", text)):
        depth += 1 if bracket in "[{" else -1
        if depth > max_depth:
            raise JSONTooDeep(f"JSON nested deeper than {max_depth} levels")
    try:
        return json.loads(text)
    except RecursionError as exc:
        raise JSONTooDeep("JSON nested too deep to decode") from exc


_InspectionResult = TypeVar("_InspectionResult")


def retry_inspection(operation: Callable[[], _InspectionResult]) -> _InspectionResult:
    """Retry transient public metadata errors, not broken provenance or an oversized answer."""
    error = InspectionError("GitHub metadata request failed")
    for attempt in range(3):
        try:
            return operation()
        except (RepositoryMissing, RepositoryRedirected, ResponseTooLarge):
            raise
        except InspectionError as caught:
            error = caught
            if attempt < 2:
                time.sleep(0.2 * (attempt + 1))
    raise error


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(
        self,
        request: Request,
        fp: object,
        code: int,
        msg: str,
        headers: Message,
        newurl: str,
    ) -> None:
        raise RepositoryRedirected("GitHub metadata redirect refused")


def _api_url(path: str) -> str:
    if not path.startswith(("/repos/", "/users/")) or any(
        part in {"", ".", ".."} for part in path[1:].split("/")
    ):
        raise InspectionError("GitHub metadata path is invalid")
    return GITHUB_API + path


def fetch_github_json(url: str) -> dict[str, Any]:
    """Read one bounded GitHub REST object with no redirects or token disclosure."""
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc != "api.github.com"
        or parsed.query not in {"", "recursive=1"}
        or parsed.fragment
        or not parsed.path.startswith(("/repos/", "/users/"))
    ):
        raise InspectionError("GitHub metadata URL is invalid")
    _api_url(parsed.path)
    token = os.environ.get("GITHUB_TOKEN")
    headers = {
        "User-Agent": "Synapse-Channel-Discovery/0.2",
        "Accept": "application/vnd.github+json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, headers=headers)
    try:
        with build_opener(_NoRedirect()).open(request, timeout=15) as response:
            body = cast(bytes, response.read(MAX_RESPONSE_BYTES + 1))
    except HTTPError as exc:
        # Close the refused response's socket now, not at garbage collection.
        exc.close()
        if exc.code == 404:
            raise RepositoryMissing("GitHub metadata object absent") from exc
        raise InspectionError(f"GitHub metadata HTTP {exc.code}") from exc
    except OSError as exc:
        raise InspectionError("GitHub metadata request failed") from exc
    if len(body) > MAX_RESPONSE_BYTES:
        raise ResponseTooLarge("GitHub metadata exceeded byte limit")
    try:
        value = loads_bounded_json(body)
    except (UnicodeError, ValueError) as exc:
        # A body nested past the bound (JSONTooDeep is a ValueError) is refused like
        # malformed JSON, so it is recorded as unavailable instead of escaping the scan.
        raise InspectionError("GitHub metadata JSON is invalid") from exc
    if not isinstance(value, dict):
        raise InspectionError("GitHub metadata root is invalid")
    return cast(dict[str, Any], value)


def _text_file(value: Mapping[str, Any]) -> str:
    if value.get("encoding") != "base64" or not isinstance(value.get("content"), str):
        raise InspectionError("GitHub text response is invalid")
    try:
        raw = base64.b64decode("".join(value["content"].split()), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise InspectionError("GitHub text encoding is invalid") from exc
    if len(raw) > MAX_TEXT_BYTES:
        raise InspectionError("GitHub text exceeded byte limit")
    try:
        return raw.decode("utf-8")
    except UnicodeError as exc:
        raise InspectionError("GitHub text encoding is invalid") from exc


def _repository_name(value: object) -> str:
    if not isinstance(value, str) or _REPOSITORY.fullmatch(value) is None:
        raise InspectionError("GitHub repository name is invalid")
    if any(part.startswith(".") or part.endswith(".") for part in value.split("/")):
        raise InspectionError("GitHub repository name is invalid")
    return value


def repository_reachability(
    repository_url: object, *, fetch: Callable[[str], Mapping[str, Any]] = fetch_github_json
) -> str:
    """Check only a canonical GitHub repository URL via the fixed REST host."""
    if not isinstance(repository_url, str):
        return "not_declared"
    parsed = urlsplit(repository_url)
    if parsed.scheme != "https" or parsed.netloc != "github.com" or parsed.query or parsed.fragment:
        return "unsupported_url"
    try:
        name = _repository_name(parsed.path.strip("/"))
    except InspectionError:
        return "unsupported_url"
    try:
        result = retry_inspection(lambda: fetch(_api_url(f"/repos/{name}")))
    except (RepositoryMissing, RepositoryRedirected):
        return "unreachable"
    except InspectionError:
        return "unavailable"
    # GitHub can resolve an old repository URL to its renamed destination.
    # That destination does not prove provenance for the exact declared URL.
    return (
        "reachable"
        if str(result.get("full_name", "")).casefold() == name.casefold()
        else "unreachable"
    )


def needs_lure_inspection(repository: Mapping[str, Any]) -> bool:
    """Select a bounded suspicious subset from search metadata alone."""
    language = repository.get("language")
    return (
        repository.get("has_pages") is True
        and repository.get("license") is None
        and (language is None or language == "HTML")
    )


def _source_paths(paths: list[str]) -> list[str]:
    return [
        path
        for path in paths
        if not path.startswith(".github/")
        and (path.endswith(_SOURCE_SUFFIXES) or path.split("/")[-1] in _SOURCE_MANIFESTS)
    ]


class _TreeTooLarge(Exception):
    """The tree cannot be read whole; always turned into ``too_large`` by ``inspect_host``.

    Deliberately not an ``InspectionError``, so no retry or failure handler takes it.
    """

    def __init__(self, cause: str, entries: int | None) -> None:
        super().__init__(cause)
        self.cause = cause
        self.entries = entries


def _tree_entries(
    repository: Mapping[str, Any], name: str, fetch: Callable[[str], Mapping[str, Any]]
) -> list[Any]:
    """Read the whole recursive tree of the default branch.

    Raises ``_TreeTooLarge`` for an answer over the response bound, a tree GitHub
    truncated, or more than ``MAX_TREE_ENTRIES`` entries, and ``InspectionError``
    for an invalid branch, any other failed read, or a malformed tree.
    """
    branch = repository.get("default_branch")
    if not isinstance(branch, str) or not branch or len(branch) > 100:
        raise InspectionError("GitHub default branch is invalid")
    encoded_branch = quote(branch, safe="")
    try:
        tree = fetch(_api_url(f"/repos/{name}/git/trees/{encoded_branch}") + "?recursive=1")
    except ResponseTooLarge as oversized:
        raise _TreeTooLarge("response_bytes", None) from oversized
    entries = tree.get("tree")
    truncated = tree.get("truncated")
    if not isinstance(truncated, bool) or not isinstance(entries, list):
        raise InspectionError("GitHub tree is incomplete")
    if truncated:
        raise _TreeTooLarge("truncated", None)
    if len(entries) > MAX_TREE_ENTRIES:
        raise _TreeTooLarge("entries", len(entries))
    return entries


def _too_large(repository: Mapping[str, Any], cause: str, entries: int | None) -> dict[str, Any]:
    """Record a tree too large to read whole, why, and whether a lure check selected it."""
    return {
        "code_file_count": None,
        "inspection": "too_large",
        "too_large_cause": cause,
        "tree_entries": entries,
        "lure_candidate": needs_lure_inspection(repository),
    }


def inspect_host(
    repository: Mapping[str, Any], *, fetch: Callable[[str], Mapping[str, Any]] = fetch_github_json
) -> dict[str, Any]:
    """Classify source presence and the reviewed workflow-plus-Pages lure pattern.

    Only the tree read can find a tree too large to read whole: an answer over the
    response bound, a tree GitHub truncated, or more than ``MAX_TREE_ENTRIES``
    entries. That is ``too_large``, with its cause and whether the host is a lure
    candidate: it can be neither confirmed nor refuted as code-bearing, and the
    lure pattern is a tiny tree, so the host is left for manual review. Every other
    failed or malformed read, including an oversized README or workflow on a
    lure-shaped tree, still raises ``InspectionError``.
    """
    name = _repository_name(repository.get("full_name"))
    try:
        entries = _tree_entries(repository, name, fetch)
    except _TreeTooLarge as large:
        return _too_large(repository, large.cause, large.entries)
    paths = [
        entry["path"]
        for entry in entries
        if isinstance(entry, dict)
        and entry.get("type") == "blob"
        and isinstance(entry.get("path"), str)
    ]
    sources = _source_paths(paths)
    result: dict[str, Any] = {
        "code_file_count": len(sources),
        "inspection": "code_present" if sources else "source_absent",
    }
    if sources:
        return result
    names = set(paths)
    blobs = [path for path in paths if _RANDOM_BLOB.fullmatch(path)]
    workflows = [path for path in paths if _WORKFLOW.fullmatch(path)]
    allowed = {"README.md", "index.html", *blobs, *workflows}
    allowed.update(path for path in paths if path.lower().endswith(".svg"))
    if (
        not needs_lure_inspection(repository)
        or not {"README.md", "index.html"} <= names
        or len(blobs) != 1
        or len(workflows) != 1
        or names - allowed
    ):
        return result
    readme = _text_file(fetch(_api_url(f"/repos/{name}/contents/README.md")))
    workflow = _text_file(fetch(_api_url(f"/repos/{name}/contents/{workflows[0]}")))
    owner, project = name.split("/", 1)
    pages = f"https://{owner}.github.io/{project}".casefold()
    if (
        "download link" in readme.casefold()
        and pages in readme.casefold()
        and re.search(r"\*/5\s+\*\s+\*\s+\*\s+\*", workflow)
        and re.search(r"contents\s*:\s*write", workflow)
        and re.search(r"\bgit\s+[^\n]{0,160}\bcommit\b", workflow)
        and blobs[0] in workflow
    ):
        result["inspection"] = "rejected_lure"
    return result


def host_provenance(
    repository: Mapping[str, Any], *, fetch: Callable[[str], Mapping[str, Any]] = fetch_github_json
) -> dict[str, Any]:
    """Read bounded owner-history and release-digest signals for review ranking."""
    name = _repository_name(repository.get("full_name"))
    owner = name.split("/", 1)[0]
    result: dict[str, Any] = {
        "owner_age_days": None,
        "owner_public_repos": None,
        "release_digest_present": False,
    }
    try:
        owner_data = fetch(_api_url(f"/users/{owner}"))
    except RepositoryMissing:
        owner_data = {}
    created = owner_data.get("created_at")
    if isinstance(created, str):
        try:
            created_at = datetime.fromisoformat(created.replace("Z", "+00:00"))
            result["owner_age_days"] = max(0, (datetime.now(UTC) - created_at).days)
        except ValueError:
            pass
    public_repos = owner_data.get("public_repos")
    if type(public_repos) is int and public_repos >= 0:
        result["owner_public_repos"] = public_repos
    try:
        release = fetch(_api_url(f"/repos/{name}/releases/latest"))
    except RepositoryMissing:
        return result
    assets = release.get("assets")
    if release.get("draft") is False and isinstance(assets, list):
        result["release_digest_present"] = any(
            isinstance(asset, dict)
            and isinstance(asset.get("digest"), str)
            and re.fullmatch(r"sha256:[0-9a-f]{64}", asset["digest"]) is not None
            for asset in assets
        )
    return result
