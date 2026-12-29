# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the shipped container compose file starts a hub that can bind

from __future__ import annotations

import re
import stat
import subprocess
from pathlib import Path
from typing import Any, cast

import yaml
from packaging.requirements import Requirement

from _platform_caps import requires_linux
from hang_guard import HANG_GUARD_SECONDS

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "docker-compose.yml"
LOCAL_DEVELOPMENT_COMPOSE = ROOT / "docker-compose.local-development.yml"
DOCKER_WORKFLOW = ROOT / ".github" / "workflows" / "docker.yml"
DOCKERFILE = ROOT / "Dockerfile"
DOCKERIGNORE = ROOT / ".dockerignore"
CONTAINER_BUILD_REQUIREMENTS = (
    ROOT / ".github" / "requirements" / "requirements-container-build.txt"
)
CONTAINER_REQUIREMENTS = ROOT / ".github" / "requirements" / "requirements-container.txt"


def _load(path: Path) -> dict[str, Any]:
    """Parse a YAML deployment artifact into a mapping."""
    return cast("dict[str, Any]", yaml.safe_load(path.read_text(encoding="utf-8")))


def _hub_command(path: Path = COMPOSE) -> list[str]:
    """Return the hub service's command tokens from one Compose file."""
    service = _load(path)["services"]["hub"]
    command = service.get("command", [])
    assert isinstance(command, list), "the hub command must be an explicit argv list"
    return [str(token) for token in command]


def test_production_compose_has_no_insecure_runtime_override() -> None:
    """The canonical production profile must remain fail-closed."""
    command = _hub_command()
    assert "--host=0.0.0.0" in command
    assert not any(token.startswith("--insecure-") for token in command)
    assert not any(token.startswith("--relay-log") for token in command)
    for required in (
        "--token-file=/run/synapse/token",
        "--db-key-file=/run/synapse/db.key",
        "--tls-certfile=/run/synapse/tls.crt",
        "--tls-keyfile=/run/synapse/tls.key",
        "--identity-trust=/run/synapse/identity-trust.json",
        "--require-identity-binding",
    ):
        assert required in command


def test_production_healthcheck_signs_with_its_enrolled_probe_key() -> None:
    """The hub binds identity, so the probe must prove the HEALTH name."""
    probe = [str(token) for token in _load(COMPOSE)["services"]["hub"]["healthcheck"]["test"]]
    assert probe[:3] == ["CMD", "synapse", "health"]
    assert "--identity-key-file=/run/synapse/health.pem" in probe
    assert "--identity-key-id=compose-health" in probe
    assert not any(token.startswith("--name") for token in probe)


def test_production_compose_mounts_owner_custody_inputs_read_only() -> None:
    """Production refuses ambient env secrets and requires explicit files."""
    service = _load(COMPOSE)["services"]["hub"]
    assert str(service["user"]).startswith("${SYNAPSE_UID:?")
    mounts = {str(item["target"]): item for item in service["volumes"]}
    assert set(mounts) == {
        "/data",
        "/run/synapse/token",
        "/run/synapse/db.key",
        "/run/synapse/tls.crt",
        "/run/synapse/tls.key",
        "/run/synapse/identity-trust.json",
        "/run/synapse/health.pem",
    }
    assert all(mounts[path]["read_only"] is True for path in mounts if path != "/data")
    assert service["ports"] == ["127.0.0.1:8876:8876"]


def test_container_health_uses_the_declared_concrete_host_authority() -> None:
    """Wildcard binds must not make the Host guard reject the liveness probe."""
    authority = "127.0.0.1:8876"
    assert f"--advertised-host={authority}" in _hub_command()
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")
    assert f'"--advertised-host", "{authority}"' in dockerfile
    assert f'"--uri", "ws://{authority}"' in dockerfile


def test_local_development_downgrade_is_loud_bounded_and_separate() -> None:
    """The insecure topology exists only in its explicit local-dev file."""
    document = _load(LOCAL_DEVELOPMENT_COMPOSE)
    services = document["services"]
    assert set(services) == {"hub"}
    assert services["hub"]["ports"] == ["127.0.0.1:8876:8876"]
    command = _hub_command(LOCAL_DEVELOPMENT_COMPOSE)
    assert "--insecure-off-loopback" in command
    assert "--insecure-plaintext-at-rest" in command
    assert "--insecure-unbound-identity" in command
    prose = LOCAL_DEVELOPMENT_COMPOSE.read_text(encoding="utf-8")
    assert "INSECURE LOCAL DEVELOPMENT ONLY" in prose
    assert "NEVER USE IN PRODUCTION" in prose


def test_docker_workflow_smoke_tests_the_compose_file() -> None:
    """CI must exercise the compose file, not only build the image.

    The compose file's start-up (which caught the refuse-to-bind default) is only
    guarded if a workflow actually runs ``docker compose up`` against it.
    """
    workflow = _load(DOCKER_WORKFLOW)
    assert "compose-smoke" in workflow["jobs"], "docker workflow needs a compose-smoke job"
    steps = workflow["jobs"]["compose-smoke"]["steps"]
    run_scripts = " ".join(str(step.get("run", "")) for step in steps)
    assert "docker compose up" in run_scripts
    assert "Create owner-only Compose smoke credentials" in [
        str(step.get("name", "")) for step in steps
    ]
    assert "openssl rand 32" in run_scripts
    assert "--uri wss://127.0.0.1:8876" in run_scripts
    assert "--token-file /run/synapse/token" in run_scripts
    assert "openssl genpkey -algorithm ed25519" in run_scripts
    assert '"key_id": "compose-health"' in run_scripts
    assert "SYNAPSE_IDENTITY_TRUST_FILE=" in run_scripts
    assert "SYNAPSE_HEALTH_KEY_FILE=" in run_scripts
    assert "--identity-key-file /run/synapse/health.pem" in run_scripts
    assert "Confirm the hub refuses an unenrolled registration" in [
        str(step.get("name", "")) for step in steps
    ]
    assert 'header != b"SQLite format 3\\x00"' in run_scripts
    assert "Confirm the image can sign and verify identity registrations" in [
        str(step.get("name", "")) for step in steps
    ]
    assert "verify_registration(" in run_scripts


def test_docker_workflow_can_publish_an_immutable_release_tag_after_automation() -> None:
    """A trusted dispatch must publish the named tag, never mutable main content."""
    source = DOCKER_WORKFLOW.read_text(encoding="utf-8")
    workflow = _load(DOCKER_WORKFLOW)
    image = workflow["jobs"]["release-image"]
    steps = image["steps"]

    assert "\n  workflow_dispatch:" in source
    assert "release_tag:" in source
    assert "ref: ${{ inputs.release_tag || github.ref }}" in source
    assert 'git rev-list -n 1 "$release_tag"' in source
    assert "^v[0-9]+\\.[0-9]+\\.[0-9]+" in source

    login = next(step for step in steps if step.get("name") == "Log in to GHCR")
    build = next(
        step for step in steps if step.get("name") == "Build and push the immutable release image"
    )
    assert "if" not in login
    assert build["with"]["push"] is True
    assert "type=raw,value=${{ steps.release.outputs.tag }}" in source
    assert "type=raw,value=latest" in source


def test_a_release_image_is_built_only_while_the_release_lacks_it() -> None:
    """Two starts for one tag wait for each other, and the second finds nothing to do."""
    workflow = _load(DOCKER_WORKFLOW)
    state, image = workflow["jobs"]["release-state"], workflow["jobs"]["release-image"]
    look = next(step for step in state["steps"] if step.get("id") == "state")

    assert image["needs"] == "release-state"
    assert image["if"] == "needs.release-state.outputs.state == 'new'"
    assert "startsWith(github.event.release.tag_name, 'v')" in state["if"]
    assert state["permissions"] == {"contents": "read"}
    assert state["outputs"] == {"state": "${{ steps.state.outputs.state }}"}
    # the output goes through a pipe, so an error of the tool must end the step
    assert look["run"].startswith("set -o pipefail\n")
    assert "python3 -m tools.container_release_state" in look["run"]
    assert "inputs.release_tag || github.event.release.tag_name" in workflow["concurrency"]["group"]
    assert workflow["concurrency"]["cancel-in-progress"] is False


def test_docker_workflow_scans_every_built_image_for_fixable_vulnerabilities() -> None:
    """The image job loads the built image and grype fails it on a fixable critical finding."""
    image = _load(DOCKER_WORKFLOW)["jobs"]["image"]
    steps = image["steps"]
    build = next(
        step for step in steps if step.get("name") == "Build the pull-request or main image"
    )
    scan = next(
        step for step in steps if str(step.get("uses", "")).startswith("anchore/scan-action@")
    )
    report = next(
        step
        for step in steps
        if str(step.get("uses", "")).startswith("github/codeql-action/upload-sarif@")
    )

    assert build["with"]["load"] is True
    assert scan["with"]["image"] == build["with"]["tags"]
    assert scan["with"]["only-fixed"] is True
    assert scan["with"]["severity-cutoff"] == "critical"
    assert scan["with"]["fail-build"] is True
    assert scan["with"]["grype-version"].startswith("v")
    assert steps.index(build) < steps.index(scan) < steps.index(report)
    assert report["with"]["sarif_file"] == "${{ steps.scan.outputs.sarif }}"
    assert "github.event_name == 'push'" in report["if"]
    assert image["permissions"] == {"contents": "read", "security-events": "write"}


def test_docker_workflow_reports_what_has_no_repair_yet() -> None:
    """Two complete scans, of the image and of the libraries in its wheels, reach the check."""
    steps = _load(DOCKER_WORKFLOW)["jobs"]["image"]["steps"]
    _fixable, everything, libraries = (
        step for step in steps if str(step.get("uses", "")).startswith("anchore/scan-action@")
    )
    contents = next(step for step in steps if "image_contents.py" in step.get("run", ""))
    check = next(step for step in steps if "check_image_findings.py" in step.get("run", ""))

    assert everything["with"]["image"] == "synapse-channel:scan"
    assert "image-libraries.cdx.json" in contents["run"]
    assert libraries["with"]["sbom"] == "image-libraries.cdx.json"
    for scan in (everything, libraries):
        assert "only-fixed" not in scan["with"]
        assert scan["with"]["fail-build"] is False
        assert scan["with"]["output-format"] == "json"
        assert scan["with"]["vex"] == ".github/container-vex.openvex.json"
        assert scan["with"]["output-file"] in check["run"]
    assert "--user 0" in contents["run"], "an ordinary user cannot read every folder"
    assert steps.index(contents) < steps.index(libraries) < steps.index(check)
    for command in ("claims", "libraries > image-libraries.cdx.json"):
        assert f'"${{contents[@]}}" {command}\n' in contents["run"]
    triggers = cast("dict[object, Any]", _load(DOCKER_WORKFLOW))[True]
    for trigger in ("push", "pull_request"):
        assert {"tools/check_image_findings.py", "tools/image_contents.py"} <= set(
            triggers[trigger]["paths"]
        )


@requires_linux
def test_the_image_build_takes_the_raised_rights_from_every_program(tmp_path: Path) -> None:
    """The Dockerfile's own command, run over a small tree, leaves no set-ID bit on a file."""
    runtime_stage = DOCKERFILE.read_text(encoding="utf-8").split("FROM python:3.15-slim@")[2]
    commands = [
        line.strip().removeprefix("&& ").removesuffix(" \\")
        for line in runtime_stage.splitlines()
        if "-perm /6000" in line
    ]
    assert commands == ["find / -xdev -type f -perm /6000 -exec chmod a-s {} +"]
    assert runtime_stage.index("apt-get upgrade") < runtime_stage.index(commands[0])
    assert runtime_stage.index(commands[0]) < runtime_stage.index("USER 10001")

    modes = {"mount": 0o4755, "expiry": 0o2755, "both of them": 0o6755, "ls": 0o755}
    (tmp_path / "bin").mkdir()
    for name, mode in modes.items():
        (tmp_path / "bin" / name).touch()
        (tmp_path / "bin" / name).chmod(mode)
    command = commands[0].replace("find / ", 'find "$1" ')
    subprocess.run(
        ["sh", "-c", command, "sh", str(tmp_path)], check=True, timeout=HANG_GUARD_SECONDS
    )

    left = {name: stat.S_IMODE((tmp_path / "bin" / name).stat().st_mode) for name in modes}
    assert left == dict.fromkeys(modes, 0o755)


def test_dockerfile_installs_only_hash_locked_build_and_runtime_inputs() -> None:
    """The image must never resolve build backends or wheel dependencies live."""
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")
    _, build_stage, runtime_stage = dockerfile.split("FROM python:3.15-slim@")

    assert "requirements-container-build.txt" in build_stage
    assert "--require-hashes" in build_stage
    assert "--only-binary=:all:" in build_stage
    assert "python -m build --wheel --no-isolation" in build_stage
    assert "pip install --no-cache-dir build" not in build_stage
    assert "COPY LICENSE NOTICE.md ./" in build_stage
    assert "COPY LICENSES ./LICENSES" in build_stage

    assert "requirements-container.txt" in runtime_stage
    assert "--require-hashes" in runtime_stage
    assert "--only-binary=:all:" in runtime_stage
    assert "--no-index /tmp/*.whl" in runtime_stage
    assert runtime_stage.index("-r /tmp/requirements-container.txt") < runtime_stage.index(
        "--no-index /tmp/*.whl"
    )


def test_dockerfile_takes_debian_fixes_from_pinned_snapshots() -> None:
    """Debian updates come from dated snapshots of both feeds, never the moving mirror."""
    runtime_stage = DOCKERFILE.read_text(encoding="utf-8").split("FROM python:3.15-slim@")[2]
    upgrade = runtime_stage.index("apt-get upgrade -y")
    for feed in ("debian", "debian-security"):
        pin = re.search(
            rf"URIs: https://snapshot\.debian\.org/archive/{feed}/(\d{{8}}T\d{{6}}Z)\|g",
            runtime_stage,
        )
        assert pin is not None, feed
        assert pin.start() < upgrade
    assert 'Acquire::Check-Valid-Until "false";' in runtime_stage
    assert "rm -rf /var/lib/apt/lists/*" in runtime_stage
    assert upgrade < runtime_stage.index("useradd")


def test_container_runtime_lock_matches_the_base_project_dependency() -> None:
    """The base image closure stays exact, hashed, and aligned with metadata.

    ``cryptography`` (the ``encryption`` extra) is in the closure so a containerised
    hub can verify Ed25519 identity-bound registrations; without it
    ``--require-identity-binding`` and ``--team-secure`` could not work in the image.
    """
    lock = CONTAINER_REQUIREMENTS.read_text(encoding="utf-8")
    assert "websockets==17.4" in lock
    # The CPython 3.15 manylinux x86_64 wheel the container image installs.
    assert "--hash=sha256:3acc45494c08a4d27375a2c28474537f68910219f42624a08011221b04623d04" in lock
    assert "sqlcipher3==0.7.0" in lock
    # The CPython 3.15 manylinux_2_28 x86_64 SQLCipher wheel the image installs.
    assert "--hash=sha256:2c7b95db848e3a369ad822edc1e5de2f5bd74a67309d78a2cb2ef7f3c68f4379" in lock
    assert "--extra sqlcipher --extra encryption" in lock
    packages = [
        line.split("==", 1)[0]
        for line in lock.splitlines()
        if "==" in line and not line.startswith("#")
    ]
    assert packages == ["cffi", "cryptography", "pycparser", "sqlcipher3", "websockets"]
    assert lock.count("--hash=sha256:") >= len(packages)
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "websockets>=13.0" in pyproject
    assert '"cryptography>=42.0"' in pyproject
    # One cryptography version across the repository's hash locks.
    dev_lock = (ROOT / ".github" / "requirements" / "requirements-dev.txt").read_text(
        encoding="utf-8"
    )
    pinned = re.search(r"^cryptography==(\S+)", lock, re.MULTILINE)
    assert pinned is not None
    assert f"cryptography=={pinned.group(1)} " in dev_lock


def test_container_build_lock_contains_only_the_required_exact_toolchain() -> None:
    """The throwaway builder installs no unrelated CI or release utilities."""
    lock = CONTAINER_BUILD_REQUIREMENTS.read_text(encoding="utf-8")
    expected = {
        "build": "1.6.1",
        "colorama": "0.4.6",
        "packaging": "26.4",
        "pyproject-hooks": "1.3.3",
        "setuptools": "84.2.1",
        "wheel": "0.48.0",
    }
    requirements: dict[str, Requirement] = {}
    digests: set[str] = set()
    for line in lock.replace("\\\n", "").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        declaration, *hashes = line.split(" --hash=sha256:")
        requirement = Requirement(declaration.strip())
        assert requirement.name not in requirements
        assert requirement.name in expected
        assert str(requirement.specifier) == "==" + expected[requirement.name]
        assert requirement.url is None and not requirement.extras
        hashes = [digest.strip() for digest in hashes]
        assert len(hashes) == len(set(hashes)) == 2
        assert all(re.fullmatch(r"[0-9a-f]{64}", digest) for digest in hashes)
        digests.update(hashes)
        requirements[requirement.name] = requirement
    assert set(requirements) == set(expected)
    assert len(digests) == 12
    for name, requirement in requirements.items():
        if name == "colorama":
            assert str(requirement.marker) == 'os_name == "nt"'
        else:
            assert requirement.marker is None
    for os_name, names in (
        ("posix", set(expected) - {"colorama"}),
        ("nt", set(expected)),
    ):
        active = {
            name
            for name, requirement in requirements.items()
            if requirement.marker is None or requirement.marker.evaluate({"os_name": os_name})
        }
        assert active == names


def test_docker_context_exposes_only_the_two_required_lock_files() -> None:
    """Docker can read its locks without admitting the complete GitHub tree."""
    ignored = DOCKERIGNORE.read_text(encoding="utf-8")
    assert ".github/*" in ignored
    assert "!.github/requirements/requirements-container-build.txt" in ignored
    assert "!.github/requirements/requirements-container.txt" in ignored


def test_release_image_is_attested_and_bound_to_release_assets() -> None:
    """The published digest, SPDX SBOM, and bundles must converge in one manifest."""
    source = DOCKER_WORKFLOW.read_text(encoding="utf-8")
    release_source = source.split("\n  release-image:", maxsplit=1)[1]
    workflow = _load(DOCKER_WORKFLOW)
    release_image = workflow["jobs"]["release-image"]
    permissions = release_image["permissions"]

    assert permissions == {
        "actions": "read",
        "artifact-metadata": "write",
        "attestations": "write",
        "contents": "write",
        "id-token": "write",
        "packages": "write",
    }
    assert "anchore/sbom-action@dfcb83b97731532d72be422cbc51ee64adb6fd56" in source
    assert "syft-version: v1.58.0" in source
    assert source.count("actions/attest@1e69f48acb82d1966a394da916b4c1698aa569d6") == 2
    assert source.count("push-to-registry: true") == 2
    assert "tools/container_release_manifest.py" in source
    assert "subject-digest: ${{ steps.build.outputs.digest }}" in source
    assert "name: container-release-${{ steps.release.outputs.tag }}" in source
    assert 'gh release upload "$RELEASE_TAG" "$asset"' in source
    assert "--clobber" not in source
    assert release_source.index("id: build") < release_source.index(
        "Generate the published image SBOM"
    )
    assert release_source.index("Generate the published image SBOM") < release_source.index(
        "tools/container_release_manifest.py"
    )
    assert release_source.index("tools/container_release_manifest.py") < release_source.index(
        'gh release upload "$RELEASE_TAG" "$asset"'
    )


def test_release_image_is_signed_verified_and_its_referrers_are_required() -> None:
    """The digest is signed after its attestations, verified, then held to its referrers."""
    source = DOCKER_WORKFLOW.read_text(encoding="utf-8")
    release_source = source.split("\n  release-image:", maxsplit=1)[1].split("\n  image-signing:")[
        0
    ]
    installer = "sigstore/cosign-installer@881c63bd87e38389154debd8331404ce7ca8a3ab # v4.1.4"

    assert release_source.count(installer) == 1
    assert "cosign-release: v3.1.7" in release_source
    assert '"workflow_dispatch:refs/heads/main" | "release:refs/tags/$RELEASE_TAG") ;;' in (
        release_source
    )
    assert 'cosign sign --yes "$IMAGE_NAME@$IMAGE_DIGEST"' in release_source
    assert (
        "identity=https://github.com/$GITHUB_REPOSITORY/.github/workflows/docker.yml@$GITHUB_REF"
        in release_source
    )
    assert '--certificate-identity "$SIGNER_IDENTITY"' in release_source
    assert "--certificate-oidc-issuer https://token.actions.githubusercontent.com" in (
        release_source
    )
    for kind in ("provenance", "sbom", "signature"):
        assert f"--require {kind}" in release_source
    listing = "synapse-channel-${RELEASE_TAG}-image-referrers.json"
    assert f'--output "container-release/{listing}"' in release_source
    assert f'"{listing}" \\' in release_source
    order = [
        "name: Attest the image SBOM",
        "name: Sign the published image with cosign",
        "name: Verify the image signature against this workflow's identity",
        "tools/check_image_referrers.py",
        "tools/container_release_manifest.py",
        "-container-SHA256SUMS",
    ]
    positions = [release_source.index(marker) for marker in order]
    assert positions == sorted(positions)


def test_the_image_scan_reads_the_vex_and_the_release_ships_it() -> None:
    """grype sets aside only the assessed not_affected findings; the VEX is a release asset."""
    source = DOCKER_WORKFLOW.read_text(encoding="utf-8")
    image = source.split("\n  image:", maxsplit=1)[1].split("\n  release-image:")[0]
    release = source.split("\n  release-image:", maxsplit=1)[1].split("\n  image-signing:")[0]
    asset = "synapse-channel-${RELEASE_TAG}-image-vex.openvex.json"

    assert "vex: .github/container-vex.openvex.json" in image
    assert (
        f'cp .github/container-vex.openvex.json \\\n            "container-release/{asset}"'
        in release
    )
    assert f'"{asset}" \\' in release
    assert release.index(asset) < release.index("-container-SHA256SUMS")
    triggers = cast("dict[object, Any]", yaml.safe_load(source))[True]
    for trigger in ("push", "pull_request"):
        assert ".github/container-vex.openvex.json" in triggers[trigger]["paths"]


def test_image_signing_is_proved_on_real_registries_before_any_release() -> None:
    """Both registry generations run the same signing, verification and referrers check."""
    workflow = _load(DOCKER_WORKFLOW)
    job = workflow["jobs"]["image-signing"]
    run = "\n".join(str(step.get("run", "")) for step in job["steps"])

    assert job["if"] == "github.event_name == 'push' || github.event_name == 'pull_request'"
    assert job["permissions"] == {"contents": "read"}
    assert job["services"]["registry"]["image"] == "${{ matrix.registry }}"
    images = job["strategy"]["matrix"]["registry"]
    assert [image.split("@")[0] for image in images] == ["registry:2", "registry:3"]
    assert all(re.fullmatch(r"registry:\d@sha256:[0-9a-f]{64}", image) for image in images)
    assert "--use-signing-config=false --tlog-upload=false" in run
    assert "--type slsaprovenance1" in run and "--type spdxjson" in run
    assert "cosign verify --key" in run
    for kind in ("provenance", "sbom", "signature"):
        assert f"--require {kind}" in run
    # PyYAML reads the bare key ``on`` as the boolean True.
    raw = cast("dict[object, Any]", yaml.safe_load(DOCKER_WORKFLOW.read_text(encoding="utf-8")))
    triggers = raw[True]
    for trigger in ("push", "pull_request"):
        assert "tools/check_image_referrers.py" in triggers[trigger]["paths"]
