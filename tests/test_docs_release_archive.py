# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — versioned release documentation archive and workflow tests
"""Verify fail-closed Mike release archiving, Pages overlay, and workflow boundaries."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml
from tools.docs_release_archive import (
    ArchivePolicyError,
    ReleaseVersion,
    apply_archive_bundle,
    export_releases_overlay,
    main,
    parse_release_tag,
    parse_versions_manifest,
    plan_archive_update,
    render_mkdocs_config,
    verify_archive_transition,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DOCS_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "docs.yml"
RELEASE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release.yml"
MIKE_REQUIREMENTS = REPO_ROOT / ".github" / "requirements" / "requirements-mike.txt"


def _git(repo: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test Author",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test Author",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    return completed.stdout.strip()


def _init_archive_repo(tmp_path: Path, name: str = "archive") -> tuple[Path, str]:
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, "init", "-b", "gh-pages")
    (repo / "index.html").write_text("<html>root legacy</html>\n", encoding="utf-8")
    _git(repo, "add", "index.html")
    _git(repo, "commit", "-m", "init gh-pages")
    return repo, _git(repo, "rev-parse", "HEAD")


def _commit_release(
    repo: Path,
    *,
    tag: str,
    versions: list[dict[str, object]],
    page_body: str = "<html>release</html>\n",
    add_nojekyll: bool = False,
    index_html: str | None = '<meta http-equiv="refresh" content="0; url=latest/">\n',
) -> str:
    releases = repo / "releases"
    version_dir = releases / tag
    version_dir.mkdir(parents=True, exist_ok=True)
    (version_dir / "index.html").write_text(page_body, encoding="utf-8")
    (releases / "versions.json").write_text(json.dumps(versions, indent=2) + "\n", encoding="utf-8")
    if index_html is not None:
        (releases / "index.html").write_text(index_html, encoding="utf-8")
    if add_nojekyll:
        (repo / ".nojekyll").write_text("", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", f"archive {tag}")
    return _git(repo, "rev-parse", "HEAD")


def test_docs_and_release_workflows_separate_authority_and_pin_mike() -> None:
    """Workflows keep build/write authority separate, serialize Pages, and hash-pin Mike."""
    req_text = MIKE_REQUIREMENTS.read_text(encoding="utf-8")
    assert "SPDX-License-" + "Identifier: AGPL-3.0-or-later" in req_text
    assert "mike==2.2.0 --hash=sha256:" in req_text
    assert "verspec==0.2.1 --hash=sha256:" in req_text
    assert "inversion==1.0.1 --hash=sha256:" in req_text

    docs_text = DOCS_WORKFLOW.read_text(encoding="utf-8")
    docs = yaml.safe_load(docs_text)
    assert docs["permissions"] == {"contents": "read"}
    assert docs["concurrency"] == {"group": "pages", "cancel-in-progress": False}
    dispatch_inputs = docs[True]["workflow_dispatch"]["inputs"]
    assert set(dispatch_inputs) == {"release_tag", "release_sha"}

    jobs = docs["jobs"]
    assert set(jobs) == {"prepare-archive", "write-archive", "build", "deploy"}
    assert jobs["prepare-archive"]["permissions"] == {"contents": "read"}
    assert jobs["write-archive"]["permissions"] == {"contents": "write"}
    assert jobs["build"]["permissions"] == {"contents": "read"}
    assert jobs["deploy"]["permissions"] == {"pages": "write", "id-token": "write"}

    # Both archive jobs are skipped on a push. A job after them runs only when its
    # condition calls a status function; without one the site was built and never published.
    assert jobs["deploy"]["needs"] == "build"
    assert jobs["deploy"]["if"] == "${{ !cancelled() && needs.build.result == 'success' }}"
    assert "always() && !cancelled()" in jobs["build"]["if"]

    write_steps = "\n".join(str(step.get("run", "")) for step in jobs["write-archive"]["steps"])
    assert "pip install" not in write_steps
    assert "tools/docs_release_archive.py apply-bundle" in write_steps
    assert "git push origin HEAD:refs/heads/gh-pages" in write_steps
    assert "--force" not in write_steps

    prepare_steps = "\n".join(str(step.get("run", "")) for step in jobs["prepare-archive"]["steps"])
    assert "gh release view" in prepare_steps
    assert "requirements-mike.txt" in prepare_steps
    assert "tools/docs_release_archive.py plan" in prepare_steps
    assert "tools/docs_release_archive.py render-config" in prepare_steps
    assert "tools/docs_release_archive.py verify-transition" in prepare_steps
    assert "mike deploy" in prepare_steps
    assert "mike set-default" in prepare_steps

    build_steps = "\n".join(str(step.get("run", "")) for step in jobs["build"]["steps"])
    assert "mkdocs build --strict" in build_steps
    assert "tools/docs_release_archive.py export-overlay" in build_steps

    for job in jobs.values():
        for step in job["steps"]:
            if str(step.get("uses", "")).startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] is False
            run_script = str(step.get("run", ""))
            assert "${{" not in run_script

    release_text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    assert "gh workflow run docs.yml --ref main" in release_text
    assert '--field release_tag="$RELEASE_TAG"' in release_text
    assert '--field release_sha="$RELEASE_SHA"' in release_text
    assert release_text.index("gh workflow run mcp-registry.yml") < release_text.index(
        "gh workflow run docs.yml"
    )


def test_parse_release_tag_orders_semver_and_rejects_malformed_tags() -> None:
    """Strict SemVer ordering places pre-releases below stable and refuses traversal."""
    ordered = [
        parse_release_tag("v0.99.74"),
        parse_release_tag("v0.99.75"),
        parse_release_tag("v0.99.77"),
        parse_release_tag("v1.0.0-1"),
        parse_release_tag("v1.0.0-alpha"),
        parse_release_tag("v1.0.0-alpha.1"),
        parse_release_tag("v1.0.0-alpha.2"),
        parse_release_tag("v1.0.0-alpha.beta"),
        parse_release_tag("v1.0.0-beta"),
        parse_release_tag("v1.0.0-beta.2"),
        parse_release_tag("v1.0.0-beta.11"),
        parse_release_tag("v1.0.0-rc.1"),
        parse_release_tag("v1.0.0"),
    ]
    for earlier, later in zip(ordered[:-1], ordered[1:], strict=True):
        assert earlier < later
        assert not (later < earlier)
    assert not (ordered[0] < ordered[0])
    assert not (ordered[-2] < ordered[-2])
    assert ordered[-1].is_stable
    assert not ordered[-2].is_stable
    assert ordered[0] == ReleaseVersion(0, 99, 74, None, "v0.99.74")
    assert ordered[0].__lt__("not-a-version") is NotImplemented

    for bad in (
        "",
        "0.99.74",
        "v01.0.0",
        "v1.0",
        "v1.0.0-",
        "v1.0.0-01",
        "v1.0.0-rc..1",
        "v1.0.0/../main",
        "v1.0.0+build",
        "v1.0.0-rc.1.",
    ):
        with pytest.raises(ArchivePolicyError):
            parse_release_tag(bad)


def test_parse_versions_manifest_handles_valid_and_adversarial_inputs() -> None:
    """Bounded linear parser validates manifests and refuses deep, oversized, or bad shapes."""
    entries = parse_versions_manifest(
        json.dumps([{"version": "v0.99.75", "title": "v0.99.75", "aliases": ["latest"]}])
    )
    assert len(entries) == 1
    assert entries[0].version == "v0.99.75"
    assert entries[0].aliases == ("latest",)

    # Linear scanner must handle thousands of escaped quotes in a string without backtracking.
    escaped = '{"a":"' + '\\"' * 5000 + '"}'
    with pytest.raises(ArchivePolicyError, match="JSON list"):
        parse_versions_manifest(escaped)

    with pytest.raises(ArchivePolicyError, match="size limit"):
        parse_versions_manifest("[" + " " * 300_000 + "]")
    with pytest.raises(ArchivePolicyError, match="nesting depth"):
        parse_versions_manifest("[" * 12 + "]" * 12)
    with pytest.raises(ArchivePolicyError, match="valid JSON"):
        parse_versions_manifest("{not-json")
    with pytest.raises(ArchivePolicyError, match="unterminated"):
        parse_versions_manifest('["unterminated')

    bad_manifests: list[object] = [
        ["not-a-dict"],
        [{"version": 123, "title": "t", "aliases": []}],
        [{"version": "bad", "title": "t", "aliases": []}],
        [
            {"version": "v0.99.74", "title": "v0.99.74", "aliases": []},
            {"version": "v0.99.74", "title": "v0.99.74", "aliases": []},
        ],
        [{"version": "v0.99.74", "title": "", "aliases": []}],
        [{"version": "v0.99.74", "title": "v0.99.74", "aliases": "latest"}],
        [{"version": "v0.99.74", "title": "v0.99.74", "aliases": [1]}],
        [{"version": "v0.99.74", "title": "v0.99.74", "aliases": ["../escape"]}],
        [{"version": "v0.99.74", "title": "v0.99.74", "aliases": ["v1.0.0"]}],
        [
            {"version": "v0.99.74", "title": "v0.99.74", "aliases": ["latest"]},
            {"version": "v0.99.75", "title": "v0.99.75", "aliases": ["latest"]},
        ],
        [
            {"version": "v0.99.75", "title": "v0.99.75", "aliases": []},
            {"version": "v1.0.0-rc.1", "title": "v1.0.0-rc.1", "aliases": ["latest"]},
        ],
    ]
    for payload in bad_manifests:
        with pytest.raises(ArchivePolicyError):
            parse_versions_manifest(json.dumps(payload))


def test_render_mkdocs_config_derives_strict_mike_overlay(tmp_path: Path) -> None:
    """Derived config appends /releases, enables strict mode, and preserves extra settings."""
    out = tmp_path / "mkdocs-r13.yml"
    render_mkdocs_config(REPO_ROOT / "mkdocs.yml", out)
    loaded = yaml.safe_load(out.read_text(encoding="utf-8"))
    assert loaded["site_url"] == "https://anulum.github.io/synapse-channel/releases"
    assert loaded["docs_dir"] == str((REPO_ROOT / "docs").resolve())
    assert loaded["strict"] is True
    assert loaded["extra"]["version"] == {"provider": "mike"}

    with_extra = tmp_path / "with_extra.yml"
    abs_docs = str((tmp_path / "abs_docs").resolve())
    with_extra.write_text(
        f"site_name: Demo\nsite_url: https://example.com/docs/\ndocs_dir: {abs_docs}\n"
        "extra:\n  generator: false\n",
        encoding="utf-8",
    )
    out2 = tmp_path / "out2.yml"
    render_mkdocs_config(with_extra, out2)
    loaded2 = yaml.safe_load(out2.read_text(encoding="utf-8"))
    assert loaded2["site_url"] == "https://example.com/docs/releases"
    assert loaded2["docs_dir"] == abs_docs
    assert loaded2["extra"]["generator"] is False
    assert loaded2["extra"]["version"] == {"provider": "mike"}

    for bad_yaml in (
        "- list\n",
        "site_name: NoUrl\n",
        "site_url: http://insecure.example.com\n",
        "site_url: https://example.com/releases\n",
        "site_url: https://example.com/docs\ndocs_dir: ''\n",
        "site_url: https://example.com/docs\nextra: bad\n",
        "site_url: https://example.com/docs\nextra:\n  version: bad\n",
    ):
        bad_file = tmp_path / "bad.yml"
        bad_file.write_text(bad_yaml, encoding="utf-8")
        with pytest.raises(ArchivePolicyError):
            render_mkdocs_config(bad_file, tmp_path / "bad_out.yml")


def test_archive_lifecycle_planning_immutability_bundles_and_overlay(tmp_path: Path) -> None:
    """Exercise initial deploy, upgrade, out-of-order, pre-release, retry, bundle, and overlay."""
    work_repo, base_sha = _init_archive_repo(tmp_path, "work")
    mirror_repo = tmp_path / "mirror"
    subprocess.run(["git", "clone", str(work_repo), str(mirror_repo)], check=True)
    _git(mirror_repo, "checkout", "gh-pages")

    # Before any archive exists, overlay reports absent and plan asks for deploy + latest + default.
    site_dir = tmp_path / "site_initial"
    site_dir.mkdir()
    (site_dir / "index.html").write_text("<html>main site</html>\n", encoding="utf-8")
    assert export_releases_overlay(mirror_repo, "gh-pages", site_dir) == "absent"
    plan_first = plan_archive_update(work_repo, "gh-pages", "v0.99.74")
    assert plan_first.as_dict() == {
        "action": "deploy",
        "tag": "v0.99.74",
        "update_latest": True,
        "set_default": True,
    }

    # First release v0.99.74 + .nojekyll outside releases/
    sha_74 = _commit_release(
        work_repo,
        tag="v0.99.74",
        versions=[{"version": "v0.99.74", "title": "v0.99.74", "aliases": ["latest"]}],
        page_body="<html>v0.99.74</html>\n",
        add_nojekyll=True,
    )
    verify_archive_transition(work_repo, base_sha, sha_74, "v0.99.74")

    bundle_74 = tmp_path / "b74.bundle"
    meta_74 = tmp_path / "m74.json"
    _git(work_repo, "bundle", "create", str(bundle_74), f"^{base_sha}", "refs/heads/gh-pages")
    meta_74.write_text(
        json.dumps({"tag": "v0.99.74", "before_sha": base_sha, "after_sha": sha_74}),
        encoding="utf-8",
    )
    apply_archive_bundle(mirror_repo, bundle_74, meta_74)
    assert _git(mirror_repo, "rev-parse", "HEAD") == sha_74

    # Newer stable v0.99.75 moves latest forward; releases/index.html already redirects to latest.
    plan_75 = plan_archive_update(work_repo, "gh-pages", "v0.99.75")
    assert plan_75.as_dict() == {
        "action": "deploy",
        "tag": "v0.99.75",
        "update_latest": True,
        "set_default": False,
    }
    sha_75 = _commit_release(
        work_repo,
        tag="v0.99.75",
        versions=[
            {"version": "v0.99.75", "title": "v0.99.75", "aliases": ["latest"]},
            {"version": "v0.99.74", "title": "v0.99.74", "aliases": []},
        ],
        page_body="<html>v0.99.75</html>\n",
    )
    verify_archive_transition(work_repo, sha_74, sha_75, "v0.99.75")

    # Older maintenance release v0.99.73 and pre-release v1.0.0-rc.1 keep latest on v0.99.75.
    assert plan_archive_update(work_repo, "gh-pages", "v0.99.73").as_dict() == {
        "action": "deploy",
        "tag": "v0.99.73",
        "update_latest": False,
        "set_default": False,
    }
    assert plan_archive_update(work_repo, "gh-pages", "v1.0.0-rc.1").as_dict() == {
        "action": "deploy",
        "tag": "v1.0.0-rc.1",
        "update_latest": False,
        "set_default": False,
    }

    # Retrying already-archived v0.99.75 is an immutable no-op.
    assert plan_archive_update(work_repo, "gh-pages", "v0.99.75").as_dict() == {
        "action": "already_archived",
        "tag": "v0.99.75",
        "update_latest": False,
        "set_default": False,
    }

    # Export overlay preserves root digests byte-for-byte.
    site_root = tmp_path / "site_overlay"
    site_root.mkdir()
    root_page = site_root / "index.html"
    root_page.write_text("<html>unversioned main</html>\n", encoding="utf-8")
    digest_before = hashlib.sha256(root_page.read_bytes()).hexdigest()
    assert export_releases_overlay(work_repo, "gh-pages", site_root) == "exported"
    assert hashlib.sha256(root_page.read_bytes()).hexdigest() == digest_before
    assert (site_root / "releases" / "v0.99.74" / "index.html").read_text(encoding="utf-8") == (
        "<html>v0.99.74</html>\n"
    )
    assert (site_root / "releases" / "v0.99.75" / "index.html").read_text(encoding="utf-8") == (
        "<html>v0.99.75</html>\n"
    )

    # Pre-existing site/releases is refused fail-closed.
    with pytest.raises(ArchivePolicyError, match="already exists"):
        export_releases_overlay(work_repo, "gh-pages", site_root)

    # Pre-release archived before any stable release needs no latest alias or redirect.
    pre_repo, pre_base = _init_archive_repo(tmp_path, "prerelease_only")
    assert plan_archive_update(pre_repo, "gh-pages", "v1.0.0-rc.1").as_dict() == {
        "action": "deploy",
        "tag": "v1.0.0-rc.1",
        "update_latest": False,
        "set_default": False,
    }
    pre_sha = _commit_release(
        pre_repo,
        tag="v1.0.0-rc.1",
        versions=[{"version": "v1.0.0-rc.1", "title": "v1.0.0-rc.1", "aliases": []}],
        index_html=None,
    )
    verify_archive_transition(pre_repo, pre_base, pre_sha, "v1.0.0-rc.1")


def test_fail_closed_refusals_for_tampering_symlinks_and_bad_bundles(tmp_path: Path) -> None:
    """Every security and immutability violation fails closed on real Git objects."""
    repo, base_sha = _init_archive_repo(tmp_path, "tamper")
    sha_74 = _commit_release(
        repo,
        tag="v0.99.74",
        versions=[{"version": "v0.99.74", "title": "v0.99.74", "aliases": ["latest"]}],
        add_nojekyll=True,
    )
    sha_75 = _commit_release(
        repo,
        tag="v0.99.75",
        versions=[
            {"version": "v0.99.75", "title": "v0.99.75", "aliases": ["latest"]},
            {"version": "v0.99.74", "title": "v0.99.74", "aliases": []},
        ],
    )

    # 1. Equal or non-ancestor transitions refused.
    with pytest.raises(ArchivePolicyError, match="advance"):
        verify_archive_transition(repo, sha_74, sha_74, "v0.99.74")
    with pytest.raises(ArchivePolicyError, match="fast-forward"):
        verify_archive_transition(repo, sha_75, sha_74, "v0.99.74")

    # 2. Historical version tree mutation refused.
    _git(repo, "checkout", "-b", "bad-history", sha_75)
    (repo / "releases" / "v0.99.74" / "index.html").write_text("tampered\n", encoding="utf-8")
    sha_hist = _commit_release(
        repo,
        tag="v0.99.76",
        versions=[
            {"version": "v0.99.76", "title": "v0.99.76", "aliases": ["latest"]},
            {"version": "v0.99.75", "title": "v0.99.75", "aliases": []},
            {"version": "v0.99.74", "title": "v0.99.74", "aliases": []},
        ],
    )
    with pytest.raises(ArchivePolicyError, match="previously archived"):
        verify_archive_transition(repo, sha_75, sha_hist, "v0.99.76")

    # 3. Path change outside releases/ refused.
    _git(repo, "checkout", "-b", "bad-outside", sha_75)
    (repo / "index.html").write_text("clobbered root\n", encoding="utf-8")
    sha_out = _commit_release(
        repo,
        tag="v0.99.76",
        versions=[
            {"version": "v0.99.76", "title": "v0.99.76", "aliases": ["latest"]},
            {"version": "v0.99.75", "title": "v0.99.75", "aliases": []},
            {"version": "v0.99.74", "title": "v0.99.74", "aliases": []},
        ],
    )
    with pytest.raises(ArchivePolicyError, match="outside releases"):
        verify_archive_transition(repo, sha_75, sha_out, "v0.99.76")

    # 4. Backward latest alias refused.
    _git(repo, "checkout", "-b", "bad-latest", sha_75)
    sha_back = _commit_release(
        repo,
        tag="v0.99.73",
        versions=[
            {"version": "v0.99.75", "title": "v0.99.75", "aliases": []},
            {"version": "v0.99.74", "title": "v0.99.74", "aliases": []},
            {"version": "v0.99.73", "title": "v0.99.73", "aliases": ["latest"]},
        ],
    )
    with pytest.raises(ArchivePolicyError, match="latest"):
        verify_archive_transition(repo, sha_75, sha_back, "v0.99.73")

    # 5. Missing redirect in releases/index.html refused.
    _git(repo, "checkout", "-b", "bad-redirect", sha_75)
    sha_noredir = _commit_release(
        repo,
        tag="v0.99.76",
        versions=[
            {"version": "v0.99.76", "title": "v0.99.76", "aliases": ["latest"]},
            {"version": "v0.99.75", "title": "v0.99.75", "aliases": []},
            {"version": "v0.99.74", "title": "v0.99.74", "aliases": []},
        ],
        index_html="<html>no redirect</html>\n",
    )
    with pytest.raises(ArchivePolicyError, match="releases/index.html"):
        verify_archive_transition(repo, sha_75, sha_noredir, "v0.99.76")

    # 6. Symlink inside releases/ refused by both verify_transition and export_overlay.
    _git(repo, "checkout", "-b", "bad-symlink", sha_75)
    link_path = repo / "releases" / "v0.99.76" / "escape"
    link_path.parent.mkdir(parents=True, exist_ok=True)
    link_path.symlink_to("/etc/passwd")
    sha_sym = _commit_release(
        repo,
        tag="v0.99.76",
        versions=[
            {"version": "v0.99.76", "title": "v0.99.76", "aliases": ["latest"]},
            {"version": "v0.99.75", "title": "v0.99.75", "aliases": []},
            {"version": "v0.99.74", "title": "v0.99.74", "aliases": []},
        ],
    )
    with pytest.raises(ArchivePolicyError, match="symlink"):
        verify_archive_transition(repo, sha_75, sha_sym, "v0.99.76")
    sym_site = tmp_path / "sym_site"
    sym_site.mkdir()
    with pytest.raises(ArchivePolicyError, match="symlink"):
        export_releases_overlay(repo, "bad-symlink", sym_site)

    # 7. Missing tag in versions.json, missing index.html, and version-dir mismatch refused.
    _git(repo, "checkout", "-b", "bad-missing-tag", sha_75)
    (repo / "releases" / "v0.99.76").mkdir(parents=True)
    (repo / "releases" / "v0.99.76" / "index.html").write_text("ok\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "dir without manifest entry")
    sha_mismatch = _git(repo, "rev-parse", "HEAD")
    with pytest.raises(ArchivePolicyError, match="mismatch"):
        plan_archive_update(repo, "bad-missing-tag", "v0.99.77")
    with pytest.raises(ArchivePolicyError, match="missing from versions.json"):
        verify_archive_transition(repo, sha_75, sha_mismatch, "v0.99.76")

    _git(repo, "checkout", "-b", "bad-no-page", sha_75)
    (repo / "releases" / "v0.99.76").mkdir(parents=True)
    (repo / "releases" / "v0.99.76" / "note.txt").write_text("no index\n", encoding="utf-8")
    (repo / "releases" / "versions.json").write_text(
        json.dumps(
            [
                {"version": "v0.99.76", "title": "v0.99.76", "aliases": ["latest"]},
                {"version": "v0.99.75", "title": "v0.99.75", "aliases": []},
                {"version": "v0.99.74", "title": "v0.99.74", "aliases": []},
            ]
        ),
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "missing index page")
    sha_nopage = _git(repo, "rev-parse", "HEAD")
    with pytest.raises(ArchivePolicyError, match="index.html"):
        verify_archive_transition(repo, sha_75, sha_nopage, "v0.99.76")

    # 8. Corrupt releases/ without versions.json and rogue directories refused.
    _git(repo, "checkout", "-b", "bad-no-manifest", base_sha)
    (repo / "releases" / "v0.99.74").mkdir(parents=True)
    (repo / "releases" / "v0.99.74" / "index.html").write_text("x\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "missing manifest")
    sha_noman = _git(repo, "rev-parse", "HEAD")
    with pytest.raises(ArchivePolicyError, match="versions.json"):
        plan_archive_update(repo, "bad-no-manifest", "v0.99.74")
    with pytest.raises(ArchivePolicyError, match="versions.json"):
        verify_archive_transition(repo, base_sha, sha_noman, "v0.99.74")

    _git(repo, "checkout", "-b", "bad-rogue-dir", sha_75)
    (repo / "releases" / "rogue").mkdir(parents=True)
    (repo / "releases" / "rogue" / "index.html").write_text("rogue\n", encoding="utf-8")
    sha_rogue = _commit_release(
        repo,
        tag="v0.99.76",
        versions=[
            {"version": "v0.99.76", "title": "v0.99.76", "aliases": ["latest"]},
            {"version": "v0.99.75", "title": "v0.99.75", "aliases": []},
            {"version": "v0.99.74", "title": "v0.99.74", "aliases": []},
        ],
    )
    with pytest.raises(ArchivePolicyError, match="mismatch"):
        verify_archive_transition(repo, sha_75, sha_rogue, "v0.99.76")

    # 9. apply_archive_bundle refusals (bad metadata, HEAD mismatch, after_sha mismatch).
    _git(repo, "checkout", "gh-pages")
    bundle = tmp_path / "good.bundle"
    _git(repo, "bundle", "create", str(bundle), f"^{sha_74}", "refs/heads/gh-pages")
    list_meta = tmp_path / "list_meta.json"
    list_meta.write_text("[]", encoding="utf-8")
    with pytest.raises(ArchivePolicyError, match="JSON object"):
        apply_archive_bundle(repo, bundle, list_meta)
    bad_meta = tmp_path / "bad_meta.json"
    bad_meta.write_text('{"tag": "v0.99.75"}', encoding="utf-8")
    with pytest.raises(ArchivePolicyError, match="metadata"):
        apply_archive_bundle(repo, bundle, bad_meta)

    wrong_base_meta = tmp_path / "wrong_base.json"
    wrong_base_meta.write_text(
        json.dumps({"tag": "v0.99.75", "before_sha": sha_74, "after_sha": sha_75}),
        encoding="utf-8",
    )
    with pytest.raises(ArchivePolicyError, match="HEAD"):
        apply_archive_bundle(repo, bundle, wrong_base_meta)

    mirror = tmp_path / "mirror_bad"
    subprocess.run(["git", "clone", str(repo), str(mirror)], check=True)
    _git(mirror, "checkout", "-B", "gh-pages", sha_74)
    wrong_after = tmp_path / "wrong_after.json"
    wrong_after.write_text(
        json.dumps({"tag": "v0.99.75", "before_sha": sha_74, "after_sha": "0" * 40}),
        encoding="utf-8",
    )
    with pytest.raises(ArchivePolicyError, match="after_sha"):
        apply_archive_bundle(mirror, bundle, wrong_after)

    # 10. export_overlay refuses missing site dir; invalid git rev fails closed.
    with pytest.raises(ArchivePolicyError, match="directory"):
        export_releases_overlay(repo, "gh-pages", tmp_path / "does_not_exist")
    with pytest.raises(ArchivePolicyError, match="git rev-parse"):
        verify_archive_transition(repo, "nonexistent-ref", sha_75, "v0.99.75")


def test_cli_entrypoints_cover_all_subcommands_and_error_exit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI subcommands return 0 on valid runs and 1 with a diagnostic on refusal."""
    repo, base_sha = _init_archive_repo(tmp_path, "cli_work")
    mirror = tmp_path / "cli_mirror"
    subprocess.run(["git", "clone", str(repo), str(mirror)], check=True)
    _git(mirror, "checkout", "gh-pages")

    rendered = tmp_path / "mkdocs-derived.yml"
    assert (
        main(
            [
                "render-config",
                "--source-mkdocs",
                str(REPO_ROOT / "mkdocs.yml"),
                "--output",
                str(rendered),
            ]
        )
        == 0
    )
    assert rendered.is_file()

    assert (
        main(
            [
                "plan",
                "--archive-repo",
                str(repo),
                "--branch",
                "gh-pages",
                "--tag",
                "v0.99.74",
                "--json",
            ]
        )
        == 0
    )
    planned = json.loads(capsys.readouterr().out)
    assert planned["action"] == "deploy"
    assert planned["update_latest"] is True

    sha_74 = _commit_release(
        repo,
        tag="v0.99.74",
        versions=[{"version": "v0.99.74", "title": "v0.99.74", "aliases": ["latest"]}],
        add_nojekyll=True,
    )
    assert (
        main(
            [
                "verify-transition",
                "--archive-repo",
                str(repo),
                "--before",
                base_sha,
                "--after",
                sha_74,
                "--tag",
                "v0.99.74",
            ]
        )
        == 0
    )

    bundle = tmp_path / "cli.bundle"
    meta = tmp_path / "cli.meta.json"
    _git(repo, "bundle", "create", str(bundle), f"^{base_sha}", "refs/heads/gh-pages")
    meta.write_text(
        json.dumps({"tag": "v0.99.74", "before_sha": base_sha, "after_sha": sha_74}),
        encoding="utf-8",
    )
    assert (
        main(
            [
                "apply-bundle",
                "--archive-repo",
                str(mirror),
                "--bundle",
                str(bundle),
                "--metadata",
                str(meta),
            ]
        )
        == 0
    )

    site_dir = tmp_path / "cli_site"
    site_dir.mkdir()
    assert (
        main(
            [
                "export-overlay",
                "--archive-repo",
                str(mirror),
                "--branch",
                "gh-pages",
                "--site-dir",
                str(site_dir),
            ]
        )
        == 0
    )
    assert (site_dir / "releases" / "v0.99.74" / "index.html").is_file()

    # Refusal exits 1 with a clean stderr diagnostic.
    assert (
        main(
            [
                "plan",
                "--archive-repo",
                str(repo),
                "--branch",
                "gh-pages",
                "--tag",
                "invalid",
                "--json",
            ]
        )
        == 1
    )
    err = capsys.readouterr().err
    assert re.search(r"invalid release tag", err, re.IGNORECASE)
