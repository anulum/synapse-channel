#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — fail-closed versioned release documentation archive and Pages overlay
"""Plan, verify, fast-forward, and overlay versioned Mike documentation archives.

All archive verification, bundle application, and overlay commands rely solely on
the Python standard library and fixed-argv Git invocations so the archive-writing
workflow job never installs third-party packages while holding ``contents: write``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

RELEASE_PREFIX = "releases"
MAX_MANIFEST_BYTES = 262_144
MAX_METADATA_BYTES = 65_536
MAX_JSON_DEPTH = 8
ARCHIVE_BRANCH = "gh-pages"
CANDIDATE_REF = "refs/docs-archive-candidate"

_TAG_RE = re.compile(r"^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-([0-9A-Za-z.-]+))?\Z")
_SHA40_RE = re.compile(r"^[0-9a-f]{40}\Z")
_ALIAS_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*\Z")
_ALLOWED_OUTSIDE_DIFF = frozenset({"A\t.nojekyll"})
_FORBIDDEN_TREE_MODES = frozenset({"120000", "160000"})


class ArchivePolicyError(ValueError):
    """Raised when an archive input, transition, bundle, or overlay breaks policy."""


@dataclass(frozen=True)
class ReleaseVersion:
    """Strict SemVer release tag with total ordering."""

    major: int
    minor: int
    patch: int
    prerelease: tuple[int | str, ...] | None
    raw: str

    @property
    def is_stable(self) -> bool:
        """Return whether the tag carries no pre-release suffix."""
        return self.prerelease is None

    def __lt__(self, other: object) -> bool:
        """Compare two parsed release versions using SemVer 2.0 precedence."""
        if not isinstance(other, ReleaseVersion):
            return NotImplemented
        left_core = (self.major, self.minor, self.patch)
        right_core = (other.major, other.minor, other.patch)
        if left_core != right_core:
            return left_core < right_core
        return _compare_prerelease(self.prerelease, other.prerelease) < 0


@dataclass(frozen=True)
class ArchiveEntry:
    """One validated version record from ``releases/versions.json``."""

    version: str
    parsed: ReleaseVersion
    title: str
    aliases: tuple[str, ...]


@dataclass(frozen=True)
class ArchivePlan:
    """Action plan computed before building or updating a release archive."""

    action: str
    tag: str
    update_latest: bool
    set_default: bool

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-serialisable dictionary for workflow outputs."""
        return {
            "action": self.action,
            "tag": self.tag,
            "update_latest": self.update_latest,
            "set_default": self.set_default,
        }


def _compare_prerelease(
    left: tuple[int | str, ...] | None, right: tuple[int | str, ...] | None
) -> int:
    if left == right:
        return 0
    if left is None:
        return 1
    if right is None:
        return -1
    for a, b in zip(left, right, strict=False):
        if a == b:
            continue
        if isinstance(a, int) and isinstance(b, int):
            return -1 if a < b else 1
        if isinstance(a, int):
            return -1
        if isinstance(b, int):
            return 1
        return -1 if a < b else 1
    return -1 if len(left) < len(right) else 1


def _parse_prerelease_part(part: str, raw: str) -> int | str:
    if not part:
        raise ArchivePolicyError(f"invalid release tag: {raw!r}")
    if part.isdigit():
        if len(part) > 1 and part.startswith("0"):
            raise ArchivePolicyError(f"invalid release tag: {raw!r}")
        return int(part)
    return part


def parse_release_tag(raw: str) -> ReleaseVersion:
    """Parse and validate a strict ``vMAJOR.MINOR.PATCH[-PRERELEASE]`` tag."""
    match = _TAG_RE.fullmatch(raw)
    if match is None:
        raise ArchivePolicyError(f"invalid release tag: {raw!r}")
    pre_raw = match.group(4)
    prerelease = (
        None
        if pre_raw is None
        else tuple(_parse_prerelease_part(part, raw) for part in pre_raw.split("."))
    )
    return ReleaseVersion(
        major=int(match.group(1)),
        minor=int(match.group(2)),
        patch=int(match.group(3)),
        prerelease=prerelease,
        raw=raw,
    )


def _check_json_bounds(raw: str, *, max_bytes: int, max_depth: int) -> None:
    if len(raw.encode("utf-8")) > max_bytes:
        raise ArchivePolicyError(f"JSON payload exceeds size limit of {max_bytes} bytes")
    depth = 0
    in_string = False
    escaped = False
    for ch in raw:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "{[":
            depth += 1
            if depth > max_depth:
                raise ArchivePolicyError(f"JSON payload exceeds nesting depth limit {max_depth}")
        elif ch in "}]":
            depth -= 1
    if in_string:
        raise ArchivePolicyError("unterminated JSON string")


def _load_bounded_json(raw: str, *, max_bytes: int, max_depth: int) -> object:
    _check_json_bounds(raw, max_bytes=max_bytes, max_depth=max_depth)
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ArchivePolicyError(f"payload is not valid JSON: {exc.msg}") from exc


def _parse_manifest_entry(item: object) -> ArchiveEntry:
    if not isinstance(item, dict):
        raise ArchivePolicyError("versions.json entries must be JSON objects")
    version = item.get("version")
    title = item.get("title")
    aliases = item.get("aliases")
    if not isinstance(version, str):
        raise ArchivePolicyError("versions.json entry version must be a string")
    parsed = parse_release_tag(version)
    if not isinstance(title, str) or not title.strip():
        raise ArchivePolicyError(f"versions.json entry {version!r} has an invalid title")
    if not isinstance(aliases, list) or not all(
        isinstance(a, str) and _ALIAS_RE.fullmatch(a) is not None and not a.startswith("v")
        for a in aliases
    ):
        raise ArchivePolicyError(f"versions.json entry {version!r} has invalid aliases")
    return ArchiveEntry(version=version, parsed=parsed, title=title, aliases=tuple(aliases))


def parse_versions_manifest(raw: str) -> tuple[ArchiveEntry, ...]:
    """Parse and validate ``releases/versions.json`` with size and depth bounds."""
    loaded = _load_bounded_json(raw, max_bytes=MAX_MANIFEST_BYTES, max_depth=MAX_JSON_DEPTH)
    if not isinstance(loaded, list):
        raise ArchivePolicyError("versions.json must be a JSON list")
    entries = tuple(_parse_manifest_entry(item) for item in loaded)
    versions = [entry.version for entry in entries]
    if len(set(versions)) != len(versions):
        raise ArchivePolicyError("versions.json contains duplicate version entries")
    latest_holders = [entry for entry in entries if "latest" in entry.aliases]
    if len(latest_holders) > 1:
        raise ArchivePolicyError("versions.json assigns latest to more than one version")
    has_stable = any(entry.parsed.is_stable for entry in entries)
    if latest_holders and has_stable and not latest_holders[0].parsed.is_stable:
        raise ArchivePolicyError("latest alias cannot point to a pre-release when stable exists")
    return entries


def render_mkdocs_config(source: Path, output: Path) -> None:
    """Derive a strict Mike configuration under ``/releases`` from ``mkdocs.yml``."""
    import yaml

    loaded = yaml.safe_load(source.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ArchivePolicyError("mkdocs.yml must contain a YAML mapping")
    site_url = loaded.get("site_url")
    if not isinstance(site_url, str) or not site_url.startswith("https://"):
        raise ArchivePolicyError("mkdocs.yml requires an https:// site_url")
    trimmed = site_url.rstrip("/")
    if trimmed.endswith(f"/{RELEASE_PREFIX}"):
        raise ArchivePolicyError(f"mkdocs.yml site_url already ends with /{RELEASE_PREFIX}")
    loaded["site_url"] = f"{trimmed}/{RELEASE_PREFIX}"
    docs_dir_raw = loaded.get("docs_dir", "docs")
    if not isinstance(docs_dir_raw, str) or not docs_dir_raw.strip():
        raise ArchivePolicyError("mkdocs.yml docs_dir must be a non-empty string")
    docs_dir_path = Path(docs_dir_raw)
    if not docs_dir_path.is_absolute():
        docs_dir_path = (source.resolve().parent / docs_dir_path).resolve()
    loaded["docs_dir"] = str(docs_dir_path)
    loaded["strict"] = True
    extra = loaded.get("extra", {})
    if not isinstance(extra, dict):
        raise ArchivePolicyError("mkdocs.yml extra section must be a mapping")
    version_cfg = extra.get("version", {})
    if not isinstance(version_cfg, dict):
        raise ArchivePolicyError("mkdocs.yml extra.version section must be a mapping")
    extra["version"] = {**version_cfg, "provider": "mike"}
    loaded["extra"] = extra
    output.write_text(yaml.safe_dump(loaded, sort_keys=False), encoding="utf-8")


def _run_git(
    repo: Path, *args: str, env_override: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    if env_override:
        env.update(env_override)
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def _git_output(repo: Path, *args: str, env_override: dict[str, str] | None = None) -> str:
    completed = _run_git(repo, *args, env_override=env_override)
    if completed.returncode != 0:
        detail = f"{completed.stderr.strip()} {completed.stdout.strip()}".strip()
        raise ArchivePolicyError(f"git {' '.join(args)} failed: {detail}")
    return completed.stdout


def _resolve_commit(repo: Path, ref: str) -> str:
    return _git_output(repo, "rev-parse", "--verify", f"{ref}^{{commit}}").strip()


def _tree_exists(repo: Path, spec: str) -> bool:
    completed = _run_git(repo, "cat-file", "-t", spec)
    return completed.returncode == 0 and completed.stdout.strip() == "tree"


def _blob_text(repo: Path, spec: str) -> str | None:
    completed = _run_git(repo, "show", spec)
    if completed.returncode != 0:
        return None
    return completed.stdout


def _release_subtrees(repo: Path, rev: str) -> dict[str, str]:
    output = _git_output(repo, "ls-tree", f"{rev}:{RELEASE_PREFIX}")
    subtrees: dict[str, str] = {}
    for line in output.splitlines():
        meta, name = line.split("\t", maxsplit=1)
        _mode, kind, oid = meta.split(" ")
        if kind == "tree":
            subtrees[name] = oid
    return subtrees


def _verify_subtrees_match_manifest(
    subtrees: dict[str, str], entries: tuple[ArchiveEntry, ...]
) -> None:
    manifest_versions = {entry.version for entry in entries}
    manifest_aliases = {alias for entry in entries for alias in entry.aliases}
    subtree_names = set(subtrees)
    missing = manifest_versions - subtree_names
    unexpected = subtree_names - manifest_versions - manifest_aliases
    if missing or unexpected:
        raise ArchivePolicyError("archive directory and versions.json mismatch")


def _assert_no_special_modes(repo: Path, tree_spec: str) -> None:
    output = _git_output(repo, "ls-tree", "-r", tree_spec)
    for line in output.splitlines():
        meta, path = line.split("\t", maxsplit=1)
        mode = meta.split(" ", maxsplit=1)[0]
        if mode in _FORBIDDEN_TREE_MODES:
            raise ArchivePolicyError(f"forbidden symlink or gitlink in archive: {path}")


def _read_archive_state(repo: Path, rev: str) -> tuple[tuple[ArchiveEntry, ...], dict[str, str]]:
    if not _tree_exists(repo, f"{rev}:{RELEASE_PREFIX}"):
        return (), {}
    manifest_text = _blob_text(repo, f"{rev}:{RELEASE_PREFIX}/versions.json")
    if manifest_text is None:
        raise ArchivePolicyError("releases/ tree exists without releases/versions.json")
    entries = parse_versions_manifest(manifest_text)
    subtrees = _release_subtrees(repo, rev)
    _verify_subtrees_match_manifest(subtrees, entries)
    return entries, subtrees


def plan_archive_update(archive_repo: Path, branch: str, tag: str) -> ArchivePlan:
    """Compute whether ``tag`` should be archived and whether ``latest`` moves."""
    parsed = parse_release_tag(tag)
    entries, _subtrees = _read_archive_state(archive_repo, branch)
    if any(entry.version == tag for entry in entries):
        return ArchivePlan(
            action="already_archived",
            tag=tag,
            update_latest=False,
            set_default=False,
        )
    highest_stable = max(
        (entry.parsed for entry in entries if entry.parsed.is_stable),
        default=None,
    )
    update_latest = parsed.is_stable and (highest_stable is None or parsed > highest_stable)
    redirect = _blob_text(archive_repo, f"{branch}:{RELEASE_PREFIX}/index.html")
    has_redirect = redirect is not None and "latest" in redirect
    return ArchivePlan(
        action="deploy",
        tag=tag,
        update_latest=update_latest,
        set_default=update_latest and not has_redirect,
    )


def _verify_outside_diff(repo: Path, before: str, after: str) -> None:
    outside = _git_output(
        repo, "diff", "--name-status", before, after, "--", ".", f":(exclude){RELEASE_PREFIX}/**"
    )
    unexpected = [line for line in outside.splitlines() if line not in _ALLOWED_OUTSIDE_DIFF]
    if unexpected:
        raise ArchivePolicyError("unexpected changes outside releases/: " + ", ".join(unexpected))


def _verify_manifest_after(
    repo: Path, after: str, tag: str, entries: tuple[ArchiveEntry, ...]
) -> None:
    if not any(entry.version == tag for entry in entries):
        raise ArchivePolicyError(f"archived tag {tag!r} is missing from versions.json")
    if _blob_text(repo, f"{after}:{RELEASE_PREFIX}/{tag}/index.html") is None:
        raise ArchivePolicyError(f"archived version {tag!r} is missing index.html")
    stable_entries = [entry for entry in entries if entry.parsed.is_stable]
    if stable_entries:
        highest = max(stable_entries, key=lambda entry: entry.parsed)
        if "latest" not in highest.aliases:
            raise ArchivePolicyError(
                f"latest alias must point to highest stable release {highest.version}"
            )
        redirect = _blob_text(repo, f"{after}:{RELEASE_PREFIX}/index.html")
        if redirect is None or "latest" not in redirect:
            raise ArchivePolicyError("releases/index.html must redirect to latest")


def verify_archive_transition(archive_repo: Path, before: str, after: str, tag: str) -> None:
    """Verify fast-forward ancestry, path confinement, immutability, and ``latest``."""
    parse_release_tag(tag)
    before_sha = _resolve_commit(archive_repo, before)
    after_sha = _resolve_commit(archive_repo, after)
    if before_sha == after_sha:
        raise ArchivePolicyError("archive transition did not advance HEAD")
    if _run_git(archive_repo, "merge-base", "--is-ancestor", before_sha, after_sha).returncode != 0:
        raise ArchivePolicyError("archive transition is not fast-forward")
    _verify_outside_diff(archive_repo, before_sha, after_sha)
    _assert_no_special_modes(archive_repo, f"{after_sha}:{RELEASE_PREFIX}")

    prior_entries, prior_trees = _read_archive_state(archive_repo, before_sha)
    after_trees = _release_subtrees(archive_repo, after_sha)
    for prior_entry in prior_entries:
        prior_version = prior_entry.version
        if after_trees.get(prior_version) != prior_trees[prior_version]:
            raise ArchivePolicyError(
                f"previously archived version {prior_version} was mutated or removed"
            )

    manifest_text = _blob_text(archive_repo, f"{after_sha}:{RELEASE_PREFIX}/versions.json")
    if manifest_text is None:
        raise ArchivePolicyError("after transition is missing releases/versions.json")
    entries = parse_versions_manifest(manifest_text)
    _verify_manifest_after(archive_repo, after_sha, tag, entries)
    _verify_subtrees_match_manifest(after_trees, entries)


def _parse_bundle_metadata(metadata_path: Path) -> tuple[str, str, str]:
    loaded = _load_bounded_json(
        metadata_path.read_text(encoding="utf-8"),
        max_bytes=MAX_METADATA_BYTES,
        max_depth=MAX_JSON_DEPTH,
    )
    if not isinstance(loaded, dict):
        raise ArchivePolicyError("bundle metadata must be a JSON object")
    tag = loaded.get("tag")
    before_sha = loaded.get("before_sha")
    after_sha = loaded.get("after_sha")
    if (
        not isinstance(tag, str)
        or not isinstance(before_sha, str)
        or not isinstance(after_sha, str)
        or _SHA40_RE.fullmatch(before_sha) is None
        or _SHA40_RE.fullmatch(after_sha) is None
    ):
        raise ArchivePolicyError("bundle metadata requires tag, before_sha, and after_sha")
    parse_release_tag(tag)
    return tag, before_sha, after_sha


def apply_archive_bundle(archive_repo: Path, bundle: Path, metadata: Path) -> str:
    """Verify an archive bundle against ``HEAD`` and fast-forward the archive branch."""
    tag, before_sha, after_sha = _parse_bundle_metadata(metadata)
    current_head = _resolve_commit(archive_repo, "HEAD")
    if current_head != before_sha:
        raise ArchivePolicyError(
            f"archive HEAD {current_head} does not match expected before_sha {before_sha}"
        )
    _git_output(archive_repo, "bundle", "verify", str(bundle))
    try:
        _git_output(
            archive_repo,
            "fetch",
            "--no-tags",
            str(bundle),
            f"refs/heads/{ARCHIVE_BRANCH}:{CANDIDATE_REF}",
        )
        fetched_sha = _resolve_commit(archive_repo, CANDIDATE_REF)
        if fetched_sha != after_sha:
            raise ArchivePolicyError(
                f"bundle tip {fetched_sha} does not match metadata after_sha {after_sha}"
            )
        verify_archive_transition(archive_repo, before_sha, after_sha, tag)
        _git_output(archive_repo, "merge", "--ff-only", CANDIDATE_REF)
    finally:
        _run_git(archive_repo, "update-ref", "-d", CANDIDATE_REF)
    return after_sha


def export_releases_overlay(archive_repo: Path, branch: str, site_dir: Path) -> str:
    """Export ``<branch>:releases`` into ``site_dir/releases`` without altering root pages."""
    if not site_dir.is_dir():
        raise ArchivePolicyError(f"site directory does not exist: {site_dir}")
    target = site_dir / RELEASE_PREFIX
    if target.exists():
        raise ArchivePolicyError(f"target overlay path already exists: {target}")
    tree_spec = f"{branch}:{RELEASE_PREFIX}"
    if not _tree_exists(archive_repo, tree_spec):
        return "absent"
    _assert_no_special_modes(archive_repo, tree_spec)
    _read_archive_state(archive_repo, branch)
    with tempfile.TemporaryDirectory() as tmp_dir:
        index_env = {"GIT_INDEX_FILE": str(Path(tmp_dir) / "overlay.index")}
        _git_output(
            archive_repo,
            "read-tree",
            f"--prefix={RELEASE_PREFIX}/",
            tree_spec,
            env_override=index_env,
        )
        prefix = str(site_dir.resolve()) + os.sep
        _git_output(
            archive_repo,
            "checkout-index",
            "--all",
            f"--prefix={prefix}",
            env_override=index_env,
        )
    return "exported"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Plan, verify, fast-forward, and overlay versioned Mike documentation archives."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    render_p = sub.add_parser("render-config")
    render_p.add_argument("--source-mkdocs", type=Path, required=True)
    render_p.add_argument("--output", type=Path, required=True)

    plan_p = sub.add_parser("plan")
    plan_p.add_argument("--archive-repo", type=Path, required=True)
    plan_p.add_argument("--branch", required=True)
    plan_p.add_argument("--tag", required=True)
    plan_p.add_argument("--json", action="store_true")

    verify_p = sub.add_parser("verify-transition")
    verify_p.add_argument("--archive-repo", type=Path, required=True)
    verify_p.add_argument("--before", required=True)
    verify_p.add_argument("--after", required=True)
    verify_p.add_argument("--tag", required=True)

    apply_p = sub.add_parser("apply-bundle")
    apply_p.add_argument("--archive-repo", type=Path, required=True)
    apply_p.add_argument("--bundle", type=Path, required=True)
    apply_p.add_argument("--metadata", type=Path, required=True)

    overlay_p = sub.add_parser("export-overlay")
    overlay_p.add_argument("--archive-repo", type=Path, required=True)
    overlay_p.add_argument("--branch", required=True)
    overlay_p.add_argument("--site-dir", type=Path, required=True)
    return parser


def _dispatch(args: argparse.Namespace) -> None:
    if args.command == "render-config":
        render_mkdocs_config(args.source_mkdocs, args.output)
    elif args.command == "plan":
        plan = plan_archive_update(args.archive_repo, args.branch, args.tag)
        print(json.dumps(plan.as_dict(), sort_keys=True))
    elif args.command == "verify-transition":
        verify_archive_transition(args.archive_repo, args.before, args.after, args.tag)
        print(json.dumps({"verified": True, "tag": args.tag}, sort_keys=True))
    elif args.command == "apply-bundle":
        applied = apply_archive_bundle(args.archive_repo, args.bundle, args.metadata)
        print(json.dumps({"applied_sha": applied}, sort_keys=True))
    else:
        status = export_releases_overlay(args.archive_repo, args.branch, args.site_dir)
        print(json.dumps({"overlay": status}, sort_keys=True))


def main(argv: Sequence[str] | None = None) -> int:
    """Run the requested archive command; return 0 on success or 1 on policy refusal."""
    args = _build_parser().parse_args(argv)
    try:
        _dispatch(args)
    except (ArchivePolicyError, OSError) as exc:
        print(f"docs-release-archive refused: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
