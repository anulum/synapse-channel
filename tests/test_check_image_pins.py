# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — tests for the check of pinned container images
"""``tools/check_image_pins.py`` against a real registry endpoint and real Git repositories.

The endpoint is an HTTP server on the loopback interface that serves image indexes,
manifests and configurations under their own digests. A pin names its host and port, so
the check reaches it the way it reaches any other registry.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml
from tools.check_image_pins import DEFAULT_MAX_AGE_DAYS, Pin, main, pinned_images

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "image-pins.yml"
ABSENT = "sha256:" + "0" * 64


@dataclass
class RegistryEndpoint:
    """Documents of one repository, by their path below ``/v2/team/image/``."""

    address: str = ""
    documents: dict[str, bytes] = field(default_factory=dict)

    def store(self, kind: str, content: object) -> str:
        """Serve one JSON document under its digest and return the digest."""
        body = json.dumps(content).encode("utf-8")
        digest = "sha256:" + hashlib.sha256(body).hexdigest()
        self.documents[f"{kind}/{digest}"] = body
        return digest

    def image(self, created: str | None) -> str:
        """Serve an index with an image for ARM and one for ``linux/amd64``."""
        entries: list[dict[str, object]] = [{"digest": ABSENT}]
        for architecture, value in (("arm64", "1999-01-01T00:00:00Z"), ("amd64", created)):
            config = self.store("blobs", {} if value is None else {"created": value})
            entries.append(
                {
                    "digest": self.store("manifests", {"config": {"digest": config}}),
                    "platform": {"os": "linux", "architecture": architecture},
                }
            )
        return self.store("manifests", {"manifests": entries})

    def tag(self, name: str, digest: str) -> None:
        """Let a tag name one of the stored manifests."""
        self.documents[f"manifests/{name}"] = self.documents[f"manifests/{digest}"]


@pytest.fixture
def registry() -> Iterator[RegistryEndpoint]:
    """Run the endpoint for one test."""
    endpoint = RegistryEndpoint()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            body = endpoint.documents.get(self.path.removeprefix("/v2/team/image/"))
            self.send_response(404 if body is None else 200)
            self.send_header("Content-Length", str(len(body or b"")))
            self.end_headers()
            self.wfile.write(body or b"")

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        endpoint.address = f"127.0.0.1:{server.server_port}/team/image"
        yield endpoint
        server.shutdown()
        thread.join()


def _repository(root: Path, *images: str) -> Path:
    """Create a Git repository whose Dockerfile names the images."""
    lines = "".join(f"FROM {image}\n" for image in images)
    (root / "Dockerfile").write_text(f"# built from\n{lines}", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "Dockerfile"], cwd=root, check=True)
    return root


def _days_ago(days: int) -> str:
    return (dt.datetime.now(dt.UTC) - dt.timedelta(days=days)).isoformat()


def test_an_old_image_is_accepted_while_its_tag_still_names_it(
    registry: RegistryEndpoint, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    digest = registry.image("2023-10-02T21:19:20Z")
    registry.tag("2", digest)
    root = _repository(tmp_path, f"{registry.address}:2@{digest}")

    assert main(["--root", str(root)]) == 0
    printed = capsys.readouterr().out
    assert "ok      " in printed
    assert "current, built 2023-10-02 (Dockerfile:2)" in printed
    assert "image pins: 1 images, 0 refused" in printed


@pytest.mark.parametrize(
    ("age", "options", "expected"),
    [
        (DEFAULT_MAX_AGE_DAYS - 2, [], 0),
        (DEFAULT_MAX_AGE_DAYS + 2, [], 1),
        (DEFAULT_MAX_AGE_DAYS + 2, ["--max-age-days", str(DEFAULT_MAX_AGE_DAYS + 9)], 0),
    ],
)
def test_a_pin_behind_its_tag_is_refused_once_it_is_too_old(
    registry: RegistryEndpoint,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    age: int,
    options: list[str],
    expected: int,
) -> None:
    pinned = registry.image(_days_ago(age))
    registry.tag("latest", registry.image(_days_ago(0)))
    root = _repository(tmp_path, f"{registry.address}@{pinned}")

    assert main(["--root", str(root), *options]) == expected
    printed = capsys.readouterr().out
    assert f"image:latest@{pinned[:19]} behind its tag" in printed
    assert f"{expected} refused" in printed


def test_a_pin_behind_its_tag_is_refused_when_nothing_dates_it(
    registry: RegistryEndpoint, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    other = {"manifests": [{"digest": ABSENT, "platform": {"os": "linux", "architecture": "arm"}}]}
    undated = [
        registry.image(None),
        registry.store("manifests", other),
        registry.store("manifests", {"layers": []}),
    ]
    registry.tag("1", registry.image(_days_ago(0)))
    root = _repository(tmp_path, *(f"{registry.address}:1@{digest}" for digest in undated))

    assert main(["--root", str(root)]) == 1
    printed = capsys.readouterr().out
    assert printed.count("behind its tag, built None") == 3
    assert "image pins: 3 images, 3 refused" in printed


def test_a_pin_that_cannot_be_read_is_refused_with_its_reason(
    registry: RegistryEndpoint, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    digest = registry.image(_days_ago(1))
    registry.tag("good", digest)
    registry.documents["manifests/text"] = b"not a manifest"
    registry.documents["manifests/list"] = b"[]"
    swapped = "sha256:" + "1" * 64
    registry.documents[f"manifests/{swapped}"] = registry.documents[f"manifests/{digest}"]
    root = _repository(
        tmp_path,
        f"{registry.address}:gone@{digest}",
        f"{registry.address}:good@{ABSENT}",
        f"{registry.address}:good@{swapped}",
        f"{registry.address}:list@{digest}",
        f"{registry.address}:text@{digest}",
        f"127.0.0.1:1/team/image:1@{digest}",
    )

    assert main(["--root", str(root)]) == 1
    printed = capsys.readouterr().out
    for reason in (
        "the registry answered 404 for manifests/gone",
        f"the registry answered 404 for manifests/{ABSENT}",
        f"the registry answered with {digest} for {swapped}",
        "manifests/list is not a JSON object",
        "manifests/text is not JSON",
        "cannot reach http://127.0.0.1:1/v2/team/image/manifests/1",
    ):
        assert f"unread: {reason}" in printed
    assert "image pins: 6 images, 6 refused" in printed


def test_a_repository_without_a_pinned_image_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A search that finds nothing has not shown that the images are current."""
    root = _repository(tmp_path, "python:3.15-slim")
    assert main(["--root", str(root)]) == 1
    assert f"no pinned image in {root}" in capsys.readouterr().err


def test_a_folder_outside_git_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".git").write_text("gitdir: nowhere\n", encoding="utf-8")
    assert main(["--root", str(tmp_path)]) == 1
    assert f"git cannot search {tmp_path}" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("image", "name", "tag", "base", "repository"),
    [
        ("registry:2", "registry", "2", "https://registry-1.docker.io", "library/registry"),
        ("team/tool", "team/tool", "latest", "https://registry-1.docker.io", "team/tool"),
        ("ghcr.io/team/tool:v1.2", "ghcr.io/team/tool", "v1.2", "https://ghcr.io", "team/tool"),
        ("host:5000/tool:3", "host:5000/tool", "3", "https://host:5000", "tool"),
        ("127.0.0.1:5000/tool", "127.0.0.1:5000/tool", "latest", "http://127.0.0.1:5000", "tool"),
    ],
)
def test_a_name_leads_to_its_registry(
    tmp_path: Path, image: str, name: str, tag: str, base: str, repository: str
) -> None:
    root = _repository(tmp_path, f"{image}@{ABSENT}")
    (pin,) = pinned_images(root)
    assert pin == Pin(name, tag, ABSENT)
    registry = pin.registry()
    assert (registry.base, registry.repository) == (base, repository)


def test_every_image_of_this_repository_is_read() -> None:
    """Each line that pins an image is among the places, and Markdown is not searched."""
    tracked = subprocess.run(
        ["git", "ls-files", "--", "*Dockerfile", ".github/workflows/*", ".devcontainer/*"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    expected = {
        f"{name}:{number}"
        for name in tracked
        for number, line in enumerate((ROOT / name).read_text(encoding="utf-8").splitlines(), 1)
        if re.search(r"@sha256:[0-9a-f]{64}", line)
    }
    places = {place for found in pinned_images(ROOT).values() for place in found}
    assert expected
    assert places == expected


def test_the_command_runs_as_the_weekly_job_starts_it(
    registry: RegistryEndpoint, tmp_path: Path
) -> None:
    digest = registry.image(_days_ago(3))
    registry.tag("1", digest)
    root = _repository(tmp_path, f"{registry.address}:1@{digest}")
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    (step,) = [one for one in workflow["jobs"]["pinned-images"]["steps"] if "run" in one]
    python, *arguments = step["run"].split()
    assert python == "python"
    command = [sys.executable, *arguments, "--root", str(root)]
    done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    assert (done.returncode, done.stderr) == (0, "")
    assert "image pins: 1 images, 0 refused" in done.stdout
