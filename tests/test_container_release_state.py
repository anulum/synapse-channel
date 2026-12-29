# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — tests for the state of a release's container image
"""``tools/container_release_state.py`` with a real HTTP registry on the loopback interface.

The manifest of the release is written by ``tools/container_release_manifest.py``, the
program that writes it in a release, and the image's digest is the hash of the bytes that
the registry serves for the tag.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from tools.container_release_manifest import main as write_release_manifest
from tools.container_release_state import FILES, MANIFEST_FILE, main

from hang_guard import HANG_GUARD_SECONDS

ROOT = Path(__file__).resolve().parents[1]
TAG = "v1.2.3"
IMAGE = b'{"schemaVersion": 2, "layers": []}'
DIGEST = "sha256:" + hashlib.sha256(IMAGE).hexdigest()
NAMES = [f"synapse-channel-{TAG}-{name}" for name in FILES]


@pytest.fixture
def registry() -> Iterator[str]:
    """Serve one repository whose only tag names the image."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            known = self.path == f"/v2/team/image/manifests/{TAG}"
            self.send_response(200 if known else 404)
            self.send_header("Content-Length", str(len(IMAGE) if known else 0))
            self.end_headers()
            self.wfile.write(IMAGE if known else b"")

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        yield f"http://127.0.0.1:{server.server_port}"
        server.shutdown()
        thread.join()


@dataclass
class Release:
    """The files of one release as the workflow hands them to the tool."""

    folder: Path

    @property
    def output(self) -> Path:
        """The step's output file."""
        return self.folder / "output"

    def arguments(self, registry: str, tag: str = TAG, repository: str = "team/image") -> list[str]:
        """Return the command line of the workflow for this release."""
        return [
            *("--tag", tag),
            *("--assets", str(self.folder / "names.txt")),
            *("--manifest", str(self.folder / MANIFEST_FILE)),
            *("--registry", registry),
            *("--repository", repository),
            *("--output", str(self.output)),
        ]

    def holds(self, names: list[str]) -> None:
        """Write the list of the release's files."""
        (self.folder / "names.txt").write_text("".join(f"{n}\n" for n in names), encoding="utf-8")

    def manifest(self, digest: str = DIGEST, tag: str = TAG) -> None:
        """Let the release program write the manifest."""
        sbom = self.folder / "sbom.json"
        sbom.write_text('{"spdxVersion": "SPDX-2.3", "SPDXID": "SPDXRef-DOCUMENT"}', "utf-8")
        bundle = self.folder / "bundle.json"
        bundle.write_text("{}", encoding="utf-8")
        written = write_release_manifest(
            [
                *("--image", "registry.example/team/image", "--tag", tag, "--digest", digest),
                *("--source-repository", "team/image", "--source-commit", "0" * 40),
                *("--sbom", str(sbom), "--provenance-bundle", str(bundle)),
                *("--sbom-attestation-bundle", str(bundle)),
                *("--output", str(self.folder / MANIFEST_FILE)),
            ]
        )
        assert written == 0


@pytest.fixture
def release(tmp_path: Path) -> Release:
    """Return a release that already has a line in the step's output file."""
    made = Release(tmp_path)
    made.output.write_text("earlier=line\n", encoding="utf-8")
    return made


def test_a_release_without_container_files_still_needs_its_image(
    release: Release, registry: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """The wheel and its files say nothing about the image, nor do files of another tag."""
    release.holds(["SHA256SUMS", "x-1.2.3.whl", *(n.replace(TAG, "v1.2.2") for n in NAMES)])

    assert main(release.arguments(registry)) == 0
    assert release.output.read_text(encoding="utf-8") == "earlier=line\nstate=new\n"
    assert "the image is to be published" in capsys.readouterr().out


def test_a_release_with_its_image_and_all_files_is_complete(
    release: Release, registry: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """The second start for a tag finds nothing to do."""
    release.holds(["SHA256SUMS", *NAMES])
    release.manifest()

    assert main(release.arguments(registry)) == 0
    assert release.output.read_text(encoding="utf-8") == "earlier=line\nstate=complete\n"
    assert "nothing is left to do" in capsys.readouterr().out


@pytest.mark.parametrize("held", [1, len(NAMES) - 1])
def test_a_release_with_some_of_the_files_is_refused(
    release: Release, registry: str, held: int, capsys: pytest.CaptureFixture[str]
) -> None:
    """The message counts what is there and names what is missing."""
    release.holds(NAMES[:held])

    assert main(release.arguments(registry)) == 1
    message = capsys.readouterr().err
    assert f"release {TAG} holds {held} of its {len(FILES)} container files" in message
    assert all((name in message) == (name in FILES[held:]) for name in FILES)
    assert release.output.read_text(encoding="utf-8") == "earlier=line\n"


def test_a_tag_that_names_another_image_is_refused(
    release: Release, registry: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Both digests stand in the message, the recorded and the published one."""
    other = "sha256:" + "a" * 64
    release.holds(NAMES)
    release.manifest(digest=other)

    assert main(release.arguments(registry)) == 1
    message = capsys.readouterr().err
    assert other in message and DIGEST in message


def test_a_tag_that_the_registry_lacks_is_refused(
    release: Release, registry: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """A complete release whose image is gone is no complete release."""
    release.holds(NAMES)
    release.manifest()

    assert main(release.arguments(registry, repository="team/gone")) == 1
    assert f"the registry answered 404 for team/gone:{TAG}" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (None, "cannot be read"),
        ("{", "cannot be read"),
        ("[]", "is not about v1.2.3"),
        (json.dumps({"image": {"tag": "v1.2.2", "digest": DIGEST}}), "is not about v1.2.3"),
        (json.dumps({"image": {"tag": TAG, "digest": 5}}), "records no sha256 digest"),
        (json.dumps({"image": {"tag": TAG, "digest": "sha256:ab"}}), "records no sha256 digest"),
    ],
)
def test_a_manifest_that_proves_nothing_is_refused(
    release: Release,
    registry: str,
    content: str | None,
    reason: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing, broken or foreign manifest never counts as a complete release."""
    release.holds(NAMES)
    if content is not None:
        (release.folder / MANIFEST_FILE).write_text(content, encoding="utf-8")

    assert main(release.arguments(registry)) == 1
    assert reason in capsys.readouterr().err


def test_a_word_that_is_no_release_tag_is_refused(
    release: Release, registry: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """A branch name reaches neither the release nor the registry."""
    release.holds([])

    assert main(release.arguments(registry, tag="main")) == 1
    assert "--tag must be vX.Y.Z, got 'main'" in capsys.readouterr().err


def test_the_files_are_those_that_the_workflow_attaches() -> None:
    """A container file added to the workflow alone would make every release incomplete."""
    workflow = (ROOT / ".github" / "workflows" / "docker.yml").read_text(encoding="utf-8")
    named = set(
        re.findall(r"synapse-channel-\$\{(?:RELEASE_TAG|\{ [^}]+ \})\}-([\w.-]+)", workflow)
    )

    assert named == set(FILES)


def test_the_command_runs_as_the_workflow_starts_it(release: Release, registry: str) -> None:
    """``python -m tools.container_release_state`` from the repository's root."""
    release.holds([])
    run = subprocess.run(
        [sys.executable, "-m", "tools.container_release_state", *release.arguments(registry)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )

    assert run.returncode == 0, run.stderr
    assert run.stdout.startswith(f"release {TAG} holds no container file yet")
