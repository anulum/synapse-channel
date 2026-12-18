# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — workflow pin checker
"""Pinned remote actions, image digests, and checkout credentials."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from tools.check_workflow_pins import check_directory, main, parse_allow

ROOT = Path(__file__).resolve().parents[1]
SHA = "a" * 40
DIGEST = "b" * 64
PINNED = f"example/action@{SHA}"
IMAGE = f"example/image@sha256:{DIGEST}"


def _write(directory: Path, name: str, text: str) -> Path:
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path


def test_live_workflows_pass() -> None:
    """The repository workflow directory exits cleanly."""
    directory = ROOT / ".github" / "workflows"
    assert check_directory(directory) == []
    assert main([str(directory)]) == 0


def test_an_unpinned_step_action_fails(tmp_path: Path) -> None:
    """A floating step reference is refused."""
    _write(
        tmp_path,
        "remote.yml",
        "jobs:\n  build:\n    steps:\n      - uses: actions/checkout@v4\n",
    )
    details = [item.detail for item in check_directory(tmp_path)]
    assert any("action is not pinned: actions/checkout@v4" in detail for detail in details)


def test_a_short_commit_pin_fails(tmp_path: Path) -> None:
    """An abbreviated commit is not a pin: only the full 40-character commit is."""
    _write(
        tmp_path,
        "short.yml",
        "jobs:\n  build:\n    steps:\n      - uses: example/action@abc1234\n",
    )
    details = [item.detail for item in check_directory(tmp_path)]
    assert details == ["build action is not pinned: example/action@abc1234"]


def test_an_unpinned_reusable_workflow_fails(tmp_path: Path) -> None:
    """A reusable workflow on a branch name is refused."""
    _write(
        tmp_path,
        "called.yml",
        "jobs:\n  caller:\n    uses: example/repo/.github/workflows/ci.yml@main\n",
    )
    findings = check_directory(tmp_path)
    assert [item.detail for item in findings] == ["caller reusable workflow is not pinned"]


def test_an_unpinned_container_image_fails(tmp_path: Path) -> None:
    """A job container without a digest is refused."""
    _write(tmp_path, "box.yml", "jobs:\n  build:\n    container: ubuntu:24.04\n")
    findings = check_directory(tmp_path)
    assert findings[0].detail == "build image is not pinned: ubuntu:24.04"


def test_an_unpinned_service_image_fails(tmp_path: Path) -> None:
    """A service image without a digest is refused."""
    _write(
        tmp_path,
        "svc.yml",
        "jobs:\n  build:\n    services:\n      db:\n        image: redis:7\n",
    )
    findings = check_directory(tmp_path)
    assert findings[0].detail == "build image is not pinned: redis:7"


_DIGEST = "a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373"


def _matrix_service(values: str) -> str:
    return (
        "jobs:\n  smoke:\n    strategy:\n      matrix:\n"
        f"        registry: {values}\n"
        "    services:\n      registry:\n        image: ${{ matrix.registry }}\n"
    )


def test_a_matrix_service_image_is_held_to_every_value_it_takes(tmp_path: Path) -> None:
    """A service image named by a matrix key passes only when every listed value is pinned."""
    pinned = f"[registry:2@sha256:{_DIGEST}, registry:3@sha256:{_DIGEST}]"
    _write(tmp_path, "matrix.yml", _matrix_service(pinned))
    assert check_directory(tmp_path) == []
    _write(tmp_path, "matrix.yml", _matrix_service(f"[registry:2@sha256:{_DIGEST}, registry:3]"))
    assert [finding.detail for finding in check_directory(tmp_path)] == [
        "smoke image is not pinned: registry:3"
    ]


@pytest.mark.parametrize(
    "values", ["${{ fromJSON(needs.plan.outputs.images) }}", "[]", "[1]", "{a: b}"]
)
def test_a_matrix_service_image_that_cannot_be_read_is_refused(tmp_path: Path, values: str) -> None:
    """A computed, empty, non-text or non-list matrix value is not trusted as pinned."""
    _write(tmp_path, "matrix.yml", _matrix_service(values))
    assert [finding.detail for finding in check_directory(tmp_path)] == [
        "smoke image is not pinned: ${{ matrix.registry }}"
    ]


def test_a_matrix_service_image_without_its_matrix_is_refused(tmp_path: Path) -> None:
    """A matrix reference in a job with no strategy, or another key, stays unresolved."""
    _write(
        tmp_path,
        "matrix.yml",
        "jobs:\n  smoke:\n    services:\n      registry:\n        image: ${{ matrix.registry }}\n",
    )
    assert [finding.detail for finding in check_directory(tmp_path)] == [
        "smoke image is not pinned: ${{ matrix.registry }}"
    ]


def test_a_bare_checkout_fails_and_a_named_reason_allows_it(tmp_path: Path) -> None:
    """A checkout keeps credentials unless that job is named with a reason."""
    _write(
        tmp_path,
        "cred.yml",
        "jobs:\n  one:\n    steps:\n      - uses: actions/checkout@"
        + SHA
        + "\n  two:\n    steps:\n      - uses: actions/checkout@"
        + SHA
        + "\n",
    )
    bare = check_directory(tmp_path)
    assert [item.detail for item in bare] == [
        "one checkout persists credentials",
        "two checkout persists credentials",
    ]
    allow, errors = parse_allow(["cred.yml:one:publishes from this job"])
    assert errors == []
    remaining = check_directory(tmp_path, allow)
    assert [item.detail for item in remaining] == ["two checkout persists credentials"]


def test_a_checkout_with_options_but_no_credential_choice_fails(tmp_path: Path) -> None:
    """Other checkout options do not stand in for ``persist-credentials: false``."""
    _write(
        tmp_path,
        "depth.yml",
        "jobs:\n  build:\n    steps:\n      - uses: actions/checkout@"
        + SHA
        + "\n        with:\n          fetch-depth: 0\n",
    )
    assert [item.detail for item in check_directory(tmp_path)] == [
        "build checkout persists credentials"
    ]


def test_an_allowlist_entry_without_a_reason_fails() -> None:
    """An exemption that does not say why is itself a failure."""
    allowed, findings = parse_allow(["ci.yml:build:"])
    assert allowed == {}
    assert findings[0].detail == "allowlist entry needs a non-empty reason"
    assert main([".", "--allow", "ci.yml:build:"]) == 1


def test_pinned_local_and_digest_references_pass(tmp_path: Path) -> None:
    """Commit pins, local actions, and digest images are accepted."""
    _write(
        tmp_path,
        "good.yml",
        "\n".join(
            [
                "jobs:",
                "  build:",
                "    container:",
                f"      image: {IMAGE}",
                "    services:",
                "      db:",
                f"        image: {IMAGE}",
                "    steps:",
                f"      - uses: {PINNED}",
                "        with:",
                "          persist-credentials: false",
                "      - uses: ./.github/actions/local",
                f"      - uses: docker://example/image@sha256:{DIGEST}",
                "      - run: echo ready",
                "  caller:",
                "    uses: ./.github/workflows/local.yml",
                "  remote:",
                f"    uses: example/repo/.github/workflows/ci.yml@{SHA}",
                "",
            ]
        ),
    )
    _write(tmp_path, "also.yaml", "jobs:\n  idle:\n    steps: []\n")
    _write(tmp_path, "empty.yml", "name: empty\n")
    assert check_directory(tmp_path) == []


def test_malformed_workflow_shapes_are_reported(tmp_path: Path) -> None:
    """Unreadable files and unexpected shapes are findings, not silent skips."""
    _write(tmp_path, "broken.yml", "jobs: [\n")
    _write(tmp_path, "list.yml", "- just\n")
    _write(
        tmp_path,
        "shapes.yml",
        "\n".join(
            [
                "jobs:",
                "  1: {}",
                "  text: nope",
                "  odd:",
                "    uses: 5",
                "    steps: ready",
                "    container:",
                "      image: 7",
                "    services:",
                "      db: ready",
                "  mixed:",
                "    steps:",
                "      - run: echo",
                "      - uses: 5",
                "      - ready",
                "",
            ]
        ),
    )
    details = {item.detail for item in check_directory(tmp_path)}
    assert "workflow YAML could not be read" in details
    assert "workflow file has no mapping" in details
    assert "odd reusable workflow is not text" in details
    assert "odd steps are not a list" in details
    assert "mixed action reference is not text" in details
    assert "mixed step is not a mapping" in details
    assert "text job is not a mapping" in details
    assert "odd container image is not text" in details
    assert "odd service db is not a mapping" in details


def test_a_missing_directory_exits_2(tmp_path: Path) -> None:
    """A directory that is not there is a usage failure."""
    assert main([str(tmp_path / "missing")]) == 2


def test_main_reports_a_pin_failure(tmp_path: Path) -> None:
    """A failing directory is printed and returns 1."""
    _write(
        tmp_path,
        "svc.yml",
        (
            "jobs:\n  build:\n    services:\n      skip:\n        image: 1\n"
            "      db:\n        image: redis:7\n"
        ),
    )
    assert main([str(tmp_path)]) == 1


@pytest.mark.parametrize("checkout", ["Actions/Checkout", "ACTIONS/CHECKOUT"])
def test_a_checkout_in_any_letter_case_must_drop_credentials(tmp_path: Path, checkout: str) -> None:
    """GitHub resolves the action case-insensitively, so the credential rule does too."""
    _write(
        tmp_path,
        "case.yml",
        f"jobs:\n  build:\n    steps:\n      - uses: {checkout}@{SHA}\n",
    )
    details = [item.detail for item in check_directory(tmp_path)]
    assert details == ["build checkout persists credentials"]


@pytest.mark.parametrize("job", ["on", "off", "yes", "no", "Yes", "ON"])
def test_a_job_named_like_a_yaml_one_one_boolean_is_still_checked(tmp_path: Path, job: str) -> None:
    """Workflows use YAML 1.2 booleans: a job named ``on`` is a job, not ``True``."""
    _write(
        tmp_path,
        "named.yml",
        "\n".join(
            [
                "on: push",
                "jobs:",
                f"  {job}:",
                "    steps:",
                "      - uses: evil/unpinned@main",
                f"      - uses: actions/checkout@{SHA}",
                "",
            ]
        ),
    )
    details = [item.detail for item in check_directory(tmp_path)]
    assert details == [
        f"{job} action is not pinned: evil/unpinned@main",
        f"{job} checkout persists credentials",
    ]
    assert main([str(tmp_path), "--allow", f"named.yml:{job}:reviewed release job"]) == 1
    assert yaml.safe_load("x: yes") == {"x": True}  # the global loader is untouched


def test_only_true_and_false_are_booleans_for_the_credential_choice(tmp_path: Path) -> None:
    """``persist-credentials: no`` is text under YAML 1.2, so it does not drop credentials."""
    _write(
        tmp_path,
        "choice.yml",
        "\n".join(
            [
                "jobs:",
                "  text:",
                "    steps:",
                f"      - uses: actions/checkout@{SHA}",
                "        with:",
                "          persist-credentials: no",
                "  real:",
                "    steps:",
                f"      - uses: actions/checkout@{SHA}",
                "        with:",
                "          persist-credentials: false",
                "",
            ]
        ),
    )
    details = [item.detail for item in check_directory(tmp_path)]
    assert details == ["text checkout persists credentials"]


@pytest.mark.parametrize(
    "uses",
    [
        f"example/action@v4@{SHA}",
        f"@{SHA}",
        f"example@{SHA}",
        f"example//action@{SHA}",
        f"example/action@sha256:{DIGEST}",
        f"docker://example/image@v1@sha256:{DIGEST}",
        f"docker://@sha256:{DIGEST}",
    ],
)
def test_a_reference_must_have_one_at_after_a_repository_path(tmp_path: Path, uses: str) -> None:
    """Splitting on the last ``@`` alone accepted forged references; each is refused."""
    _write(tmp_path, "forged.yml", f"jobs:\n  build:\n    steps:\n      - uses: '{uses}'\n")
    details = [item.detail for item in check_directory(tmp_path)]
    assert details == [f"build action is not pinned: {uses}"]


@pytest.mark.parametrize(
    "image",
    [f"example/image@v1@sha256:{DIGEST}", f"@sha256:{DIGEST}", f"example/image@sha256:{DIGEST}x"],
)
def test_an_image_must_be_one_name_and_one_digest(tmp_path: Path, image: str) -> None:
    """Container images follow the same single-``@`` rule."""
    _write(tmp_path, "image.yml", f"jobs:\n  build:\n    container: '{image}'\n")
    details = [item.detail for item in check_directory(tmp_path)]
    assert details == [f"build image is not pinned: {image}"]


def test_jobs_containers_and_services_that_cannot_be_read_are_findings(tmp_path: Path) -> None:
    """Every shape the check cannot read fails closed instead of being skipped."""
    _write(tmp_path, "jobs.yml", "jobs: [build]\n")
    _write(
        tmp_path,
        "shapes.yml",
        "\n".join(
            [
                "jobs:",
                "  a:",
                "    container: 5",
                "    services: [db]",
                "  b:",
                "    services:",
                "      db:",
                "        image: 7",
                "",
            ]
        ),
    )
    details = [item.detail for item in check_directory(tmp_path)]
    assert details == [
        "jobs are not a mapping",
        "a container is not text or a mapping",
        "a services are not a mapping",
        "b service db image is not text",
    ]


def test_a_workflow_that_is_not_utf8_is_a_finding(tmp_path: Path) -> None:
    """Undecodable bytes are reported, not raised."""
    (tmp_path / "binary.yml").write_bytes(b"jobs:\n  build: \xff\xfe\n")
    assert [item.detail for item in check_directory(tmp_path)] == ["workflow file is not UTF-8"]
