# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — release artifact flow invariants
"""Pin one verified distribution build across GitHub Release and PyPI."""

from __future__ import annotations

import re
from fnmatch import fnmatchcase
from pathlib import Path

import yaml
from tools.build_release_csaf import csaf_filename

REPO_ROOT = Path(__file__).resolve().parents[1]
RELEASE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release.yml"
PUBLISH_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "publish.yml"
BUILD_RELEASE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "build-release.yml"
MCP_REGISTRY_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "mcp-registry.yml"
MCP_GUIDE = REPO_ROOT / "docs" / "mcp.md"
SECURITY_POLICY = REPO_ROOT / "SECURITY.md"
# The signing job's exact grant, level by level; the caller grants exactly this.
ATTEST_PERMISSIONS = {
    "actions": "read",
    "artifact-metadata": "write",
    "attestations": "write",
    "contents": "read",
    "id-token": "write",
}


def _publisher_pins(text: str) -> tuple[str, str]:
    """Return the version and the digest under which ``text`` takes the registry publisher."""
    archive = r"mcp-publisher_linux_amd64\.tar\.gz"
    pins = re.findall(
        rf"/registry/releases/download/v(\d+\.\d+\.\d+)/{archive}\n"
        rf" +printf '%s  %s\\n' \\\n +([0-9a-f]{{64}}) \\\n +{archive} \| sha256sum --check",
        text,
    )
    assert len(pins) == 1, "the publisher needs one address with one complete SHA-256 digest"
    version, digest = pins[0]
    return version, digest


def test_publish_and_release_reuse_one_digest_verified_artifact() -> None:
    release = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    publish = PUBLISH_WORKFLOW.read_text(encoding="utf-8")
    build_release = BUILD_RELEASE_WORKFLOW.read_text(encoding="utf-8")
    mcp_registry = MCP_REGISTRY_WORKFLOW.read_text(encoding="utf-8")
    security = " ".join(SECURITY_POLICY.read_text(encoding="utf-8").split())
    caller, after_caller = publish.split("\n  integrity:", maxsplit=1)
    integrity, publish_job = after_caller.split("\n  publish:", maxsplit=1)
    build, after_build = build_release.split("\n  reproduce:", maxsplit=1)
    reproduce, after_reproduce = after_build.split("\n  compare:", maxsplit=1)
    comparison, attest = after_reproduce.split("\n  attest:", maxsplit=1)
    recipe = "python tools/build_release_payload.py"
    pinned_tools = "pip install --require-hashes -r .github/requirements/requirements-tools.txt"

    # One recipe builds the payload (tools/build_release_payload.py: export under
    # umask 0022, pinned backend without isolation, commit-time SOURCE_DATE_EPOCH,
    # repacked sdist); no workflow calls the build frontend itself.
    assert "python -m build" not in release + publish + build_release
    assert recipe not in publish
    assert build_release.count(recipe) == 2
    assert "uses: ./.github/workflows/build-release.yml" in caller
    assert "python tools/capability_manifest.py --check" in build
    assert f"{recipe} --out release-artifact" in build
    assert build.index(pinned_tools) < build.index(recipe)
    assert build.index("tools/capability_manifest.py --check") < build.index(recipe)
    assert "--output-reproducible" in build
    assert (
        "sha256sum -- *.whl *.tar.gz *-sbom.cdx.json *-vex.cdx.json *-cle.json \\\n"
        '            *-ro-crate-metadata.json "${advisories[@]}" > SHA256SUMS' in build
    )
    # The advisories' file names come from the tool, so the pattern has to match them.
    pattern = re.search(r"-name '(synapse-channel-ghsa-[^']+)'", build)
    assert pattern is not None
    assert fnmatchcase(csaf_filename("SYNAPSE-CHANNEL-GHSA-2345-6789-cfgh"), pattern[1])
    for document in ("sbom.cdx.json", "vex.cdx.json", "cle.json"):
        assert f"release-artifact/synapse-channel-${{GITHUB_REF_NAME}}-{document}" in build
    # pip leaves the SBOM environment before it is described; the finisher, the VEX
    # builder and the lifecycle builder run before the payload is recorded, and the
    # documents are validated against their schemas.
    assert ".sbom-venv/bin/python -m pip uninstall --yes pip" in build
    assert build.index("tools/finish_release_sbom.py") < build.index("tools/build_release_vex.py")
    assert build.index("tools/build_release_cle.py") < build.index("> SHA256SUMS")
    # The description of the release covers every other document, so it comes last.
    assert (
        build.index("tools/build_release_csaf.py")
        < build.index("tools/build_ro_crate.py release")
        < build.index("> SHA256SUMS")
    )
    assert "--register .github/security-advisories.json" in build
    assert "--schemas vendor/csaf-2.0" in build
    assert "--analyses .github/vex-analyses.json" in build
    assert "JsonStrictValidator(SchemaVersion.V1_6)" in build
    assert "sha256sum --check --strict" in build.split("ECMA-428 CLE", 1)[1]
    assert "name: release-dist" in build
    assert "actions/upload-artifact@" in build
    assert "id-token: write" not in build
    assert 'tags: ["v*"]' in publish
    assert "workflow_dispatch:" not in publish

    # The integrity gate installs the exact artifacts in clean environments,
    # loads every wheel console script from installed site-packages, and proves
    # wheel/sdist parity. It runs after the signer boundary and before
    # publication, and never rebuilds, so the one signed build stays
    # authoritative.
    assert "needs: build-release" in integrity
    assert "name: release-dist" in integrity
    assert "actions/download-artifact@" in integrity
    assert "import synapse_channel" in integrity
    assert "synapse --help" in integrity
    assert "tools/check_installed_console_scripts.py" in integrity
    assert "--project-metadata pyproject.toml" in integrity
    assert integrity.index("pip install --require-hashes --no-deps") < integrity.index(
        "tools/check_installed_console_scripts.py"
    )
    assert "tools/check_wheel_sdist_parity.py" in integrity
    assert "python -m build" not in integrity
    assert "id-token: write" not in integrity

    # A second runner rebuilds the same tag independently, on another Python, and
    # attest refuses to sign unless both payloads match file for file.
    assert "needs:" not in reproduce
    assert 'python-version: "3.13"' in reproduce
    assert reproduce.index(pinned_tools) < reproduce.index(f"{recipe} --out reproduced")
    assert "name: reproduced-digests" in reproduce
    assert "path: reproduced/SHA256SUMS" in reproduce
    assert "id-token: write" not in reproduce

    assert "name: reproduced-dist" in reproduce
    assert "needs: [build, reproduce]" in comparison
    assert "name: release-dist" in comparison
    assert "name: reproduced-dist" in comparison
    assert "bash tools/compare_release_payloads.sh" in comparison
    assert "timeout 120s diffoscope --text" in comparison
    assert "name: release-reproducibility" in comparison
    assert "id-token: write" not in comparison
    assert "needs: [build, reproduce, compare]" in attest
    assert "name: reproduced-digests" in attest
    assert 'echo "$name built $built reproduced $rebuilt"' in attest
    assert 'if [ "$built" != "$rebuilt" ]; then status=1; fi' in attest
    assert 'exit "$status"' in attest
    assert attest.index("Require the independent rebuild") < attest.index("actions/attest@")
    assert "artifact-metadata: write" in attest
    assert "attestations: write" in attest
    assert "id-token: write" in attest
    assert "name: release-dist" in attest
    assert "sha256sum --check --strict SHA256SUMS" in attest
    assert "find . -maxdepth 1 -type f ! -name SHA256SUMS" in attest
    assert "actions/attest@1e69f48acb82d1966a394da916b4c1698aa569d6" in attest
    assert "subject-checksums: release-artifact/SHA256SUMS" in attest
    assert "steps.provenance.outputs.bundle-path" in attest
    assert "synapse-channel-${GITHUB_REF_NAME}-provenance.sigstore.json" in attest
    assert "name: release-provenance" in attest
    assert attest.index("sha256sum --check") < attest.index("actions/attest@")

    assert "needs: [build-release, integrity]" in publish_job
    assert "id-token: write" in publish_job
    assert "actions/download-artifact@" in publish_job
    assert "sha256sum --check --strict SHA256SUMS" in publish_job
    assert "find . -maxdepth 1 -type f ! -name SHA256SUMS" in publish_job
    assert "cp release-artifact/*.whl release-artifact/*.tar.gz publish-dist/" in publish_job
    assert "packages-dir: publish-dist/" in publish_job
    assert "skip-existing:" not in publish
    # The caller grants the signing permissions to the called workflow, whose
    # attest job alone uses them; the trusted-publish job needs its own token.
    assert publish.count("id-token: write") == 2
    assert "id-token: write" in caller
    assert build_release.count("id-token: write") == 1
    assert publish_job.index("actions/download-artifact@") < publish_job.index("sha256sum --check")
    assert publish_job.index("sha256sum --check") < publish_job.index("cp release-artifact/*.whl")
    assert publish_job.index("cp release-artifact/*.whl") < publish_job.index(
        "gh-action-pypi-publish@"
    )

    assert "workflow_run:" in release
    assert "workflows: [publish]" in release
    assert "github.event.workflow_run.conclusion == 'success'" in release
    # The tag is derived from the published commit, not the unreliable
    # workflow_run.head_branch (which resolves to the branch containing a tagged
    # commit — e.g. main — and silently skipped the release job).
    assert "startsWith(github.event.workflow_run.head_branch" not in release
    assert 'git tag --points-at "$HEAD_SHA"' in release
    assert 'echo "tag=$tag" >> "$GITHUB_OUTPUT"' in release
    assert "ref: ${{ github.event.workflow_run.head_sha }}" in release
    assert "run-id: ${{ github.event.workflow_run.id }}" in release
    assert "github-token: ${{ secrets.GITHUB_TOKEN }}" in release
    assert release.count("actions/download-artifact@") == 2
    assert "name: release-dist" in release
    assert "name: release-provenance" in release
    assert "sha256sum --check --strict SHA256SUMS" in release
    assert "find . -maxdepth 1 -type f ! -name SHA256SUMS" in release
    assert "gh attestation verify" in release
    assert '--bundle "$PROVENANCE_BUNDLE"' in release
    assert '--repo "$GITHUB_REPOSITORY"' in release
    assert '"$GITHUB_REPOSITORY/.github/workflows/build-release.yml"' in release
    assert "workflows/publish.yml" not in release
    assert '--source-ref "$SOURCE_REF"' in release
    assert '--source-digest "$SOURCE_SHA"' in release
    assert "--deny-self-hosted-runners" in release
    assert "tag_name: ${{ steps.tag.outputs.tag }}" in release
    assert "target_commitish: ${{ github.event.workflow_run.head_sha }}" in release
    assert "release-artifact/*" in release
    assert "release-provenance/*" in release
    assert "PyPI is then live while the GitHub Release is absent" in release
    assert release.index("actions/download-artifact@") < release.index("sha256sum --check")
    assert release.index("sha256sum --check") < release.index("gh attestation verify")
    assert release.index("gh attestation verify") < release.index("action-gh-release@")
    # The verified digests are also published in the release-notes body itself
    # (a fenced "Artifact checksums (SHA-256)" section), appended AFTER the strict
    # SHA256SUMS verification and BEFORE the GitHub Release is created, so a
    # consumer can confirm own-provenance straight from the notes.
    assert "## Artifact checksums (SHA-256)" in release
    assert "cat release-artifact/SHA256SUMS" in release
    assert release.index("sha256sum --check") < release.index("cat release-artifact/SHA256SUMS")
    assert release.index("cat release-artifact/SHA256SUMS") < release.index("action-gh-release@")
    assert "python -m build" not in release
    assert "id-token: write" not in release
    assert "actions: write" in release
    assert "gh workflow run docker.yml --ref main" in release
    assert "gh workflow run mcp-registry.yml --ref main" in release
    assert "gh workflow run docs.yml --ref main" in release
    assert '--field release_tag="$RELEASE_TAG"' in release
    assert '--field release_sha="$RELEASE_SHA"' in release
    assert release.index("action-gh-release@") < release.index("gh workflow run docker.yml")
    assert release.index("gh workflow run docker.yml") < release.index(
        "gh workflow run mcp-registry.yml"
    )
    assert release.index("gh workflow run mcp-registry.yml") < release.index(
        "gh workflow run docs.yml"
    )

    # MCP Registry publication is a recovery-safe, tag-bound OIDC workflow.
    # It publishes metadata only after proving that the immutable PyPI package
    # and the checked-out server.json describe the same release.
    assert "workflow_dispatch:" in mcp_registry
    assert "release_tag:" in mcp_registry
    assert "permissions: {}" in mcp_registry
    assert mcp_registry.count("id-token: write") == 1
    assert "contents: read" in mcp_registry
    assert "ref: refs/tags/${{ inputs.release_tag }}" in mcp_registry
    assert 'git show-ref --verify --quiet "$tag_ref"' in mcp_registry
    assert 'git rev-parse "$tag_ref^{commit}"' in mcp_registry
    assert 'metadata_version" != "$version' in mcp_registry
    assert "--phase package" in mcp_registry
    assert "--phase registry" in mcp_registry
    assert "PYTHONPATH=. python tools/verify_mcp_registry_release.py" in mcp_registry
    assert _publisher_pins(mcp_registry) == _publisher_pins(MCP_GUIDE.read_text(encoding="utf-8"))
    assert "sha256sum --check --strict" in mcp_registry
    assert "./mcp-publisher validate server.json" in mcp_registry
    assert "./mcp-publisher login github-oidc" in mcp_registry
    assert "./mcp-publisher publish server.json" in mcp_registry
    assert "steps.existing.outputs.published != 'true'" in mcp_registry
    assert "secrets." not in mcp_registry
    assert mcp_registry.index("--phase package") < mcp_registry.index(
        "./mcp-publisher login github-oidc"
    )
    assert mcp_registry.index("./mcp-publisher validate server.json") < mcp_registry.index(
        "./mcp-publisher login github-oidc"
    )
    assert mcp_registry.index("./mcp-publisher login github-oidc") < mcp_registry.index(
        "./mcp-publisher publish server.json"
    )

    assert "gh release download vX.Y.Z" in security
    assert "sha256sum --check SHA256SUMS" in security
    assert 'bundle="synapse-channel-vX.Y.Z-provenance.sigstore.json"' in security
    assert 'gh attestation verify "$artifact"' in security
    assert "--repo anulum/synapse-channel" in security
    assert (
        "--signer-workflow anulum/synapse-channel/.github/workflows/build-release.yml" in security
    )
    assert "--signer-workflow anulum/synapse-channel/.github/workflows/publish.yml" in security
    assert "From the first release after 0.99.74" in security
    assert "--source-ref refs/tags/vX.Y.Z" in security
    assert "--deny-self-hosted-runners" in security
    assert "tools/build_release_payload.py --ref vX.Y.Z --out rebuilt" in security
    assert "--require-hashes -r release-tools.txt" in security
    assert "Not claimed: the container image byte for byte" in security


def _jobs(path: Path) -> dict[str, dict[str, object]]:
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    jobs: dict[str, dict[str, object]] = workflow["jobs"]
    return jobs


def test_the_signer_boundary_takes_nothing_from_its_caller() -> None:
    """build-release.yml has no inputs or secrets, refuses non-tag refs and checks out the tag."""
    workflow = yaml.safe_load(BUILD_RELEASE_WORKFLOW.read_text(encoding="utf-8"))
    # PyYAML reads the bare key ``on`` as the boolean true.
    assert workflow[True] == {"workflow_call": None}
    assert workflow["permissions"] == {"contents": "read"}
    jobs = _jobs(BUILD_RELEASE_WORKFLOW)
    assert set(jobs) == {"build", "reproduce", "compare", "attest"}
    for name, job in jobs.items():
        assert job["if"] == "startsWith(github.ref, 'refs/tags/v')", name
        steps = job["steps"]
        assert isinstance(steps, list)
        for step in steps:
            if str(step.get("uses", "")).startswith("actions/checkout@"):
                # Only the build job reads the release tags, for the lifecycle document.
                history = {"fetch-depth": 0, "fetch-tags": True} if name == "build" else {}
                assert step["with"] == {
                    "ref": "${{ github.sha }}",
                    "persist-credentials": False,
                    **history,
                }, name
    for name, job in jobs.items():
        expected = ATTEST_PERMISSIONS if name == "attest" else {"contents": "read"}
        assert job["permissions"] == expected, name


def test_the_tag_workflow_calls_the_boundary_locally_with_a_superset_of_its_permissions() -> None:
    """The call is local, passes no secrets and grants every permission a called job uses."""
    caller = _jobs(PUBLISH_WORKFLOW)["build-release"]
    assert caller["uses"] == "./.github/workflows/build-release.yml"
    assert "secrets" not in caller and "with" not in caller
    granted = caller["permissions"]
    assert granted == ATTEST_PERMISSIONS
    order = {"none": 0, "read": 1, "write": 2}
    for name, job in _jobs(BUILD_RELEASE_WORKFLOW).items():
        used = job["permissions"]
        assert isinstance(used, dict)
        for scope, level in used.items():
            assert order[granted.get(scope, "none")] >= order[level], (name, scope)
    assert set(_jobs(PUBLISH_WORKFLOW)) == {"build-release", "integrity", "publish"}


def test_every_install_in_the_release_workflows_checks_hashes() -> None:
    """Each pip install in publish.yml and build-release.yml runs with --require-hashes.

    A new unhashed install in the signer boundary or the tag workflow would let
    the index choose code that runs before signing or publication.
    """
    installs = 0
    for path in (PUBLISH_WORKFLOW, BUILD_RELEASE_WORKFLOW):
        for name, job in _jobs(path).items():
            steps = job.get("steps", [])
            assert isinstance(steps, list)
            for step in steps:
                command = str(step.get("run", "")).replace("\\\n", " ")
                for line in command.splitlines():
                    if "pip install" in line:
                        installs += 1
                        assert "--require-hashes" in line, (path.name, name, line)
    assert installs == 11
