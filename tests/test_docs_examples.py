# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the Python examples in docs/ run, or compile with real imports
"""Hold every fenced Python example of ``docs/`` to its declared class.

A ``runs`` example runs in a fresh isolated interpreter and exits 0. An
``illustrates REASON`` example compiles and imports only ``synapse_channel``
names that exist. The collector refuses an unclassified fence, an unknown
comment and an unclosed fence; its own failure paths are tested on small pages.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tools import docs_examples
from tools.docs_examples import (
    Example,
    ExampleError,
    check_illustration,
    collect_examples,
    run_example,
)

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src"


def _collected() -> tuple[list[Example], ExampleError | None]:
    try:
        return collect_examples(ROOT / "docs"), None
    except ExampleError as error:
        return [], error


EXAMPLES, COLLECTION_ERROR = _collected()
RUNS = [example for example in EXAMPLES if example.reason is None]
ILLUSTRATIONS = [example for example in EXAMPLES if example.reason is not None]


def _page(tmp_path: Path, text: str) -> Path:
    docs = tmp_path / "docs"
    docs.mkdir(exist_ok=True)
    (docs / "page.md").write_text(text, encoding="utf-8")
    return docs


def test_every_python_fence_in_the_docs_is_classified() -> None:
    assert COLLECTION_ERROR is None, str(COLLECTION_ERROR)
    assert RUNS and ILLUSTRATIONS
    assert {example.reason for example in ILLUSTRATIONS} <= docs_examples.ILLUSTRATION_REASONS


def _id(example: Example) -> str:
    return f"{example.path.name}:{example.line}"


@pytest.mark.parametrize("example", RUNS, ids=[_id(example) for example in RUNS])
def test_a_runs_example_runs_on_its_own(example: Example, tmp_path: Path) -> None:
    run_example(example, source=SOURCE, workdir=tmp_path)


@pytest.mark.parametrize("example", ILLUSTRATIONS, ids=[_id(example) for example in ILLUSTRATIONS])
def test_an_illustration_compiles_and_imports_only_real_names(example: Example) -> None:
    check_illustration(example)


@pytest.mark.parametrize(
    "text",
    ["```python\nx = 1\n```\n", "- item\n\n    ```python\n    x = 1\n    ```\n"],
    ids=["column-0", "indented"],
)
def test_an_unclassified_fence_is_refused(tmp_path: Path, text: str) -> None:
    with pytest.raises(ExampleError, match="has no example comment"):
        collect_examples(_page(tmp_path, text))


@pytest.mark.parametrize(
    "comment",
    ["<!-- example: skip -->", "<!-- example: illustrates nothing -->", "<!-- note -->"],
)
def test_an_unknown_comment_is_refused(tmp_path: Path, comment: str) -> None:
    text = f"{comment}\n```python\nx = 1\n```\n"
    with pytest.raises(ExampleError):
        collect_examples(_page(tmp_path, text))


def test_an_unclosed_fence_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ExampleError, match="not closed"):
        collect_examples(_page(tmp_path, "<!-- example: runs -->\n```python\nx = 1\n"))


def test_an_indented_runs_block_is_dedented_and_runs(tmp_path: Path) -> None:
    text = (
        "- item\n\n    <!-- example: runs -->\n    ```python\n    import synapse_channel\n    ```\n"
    )
    (example,) = collect_examples(_page(tmp_path, text))
    assert (example.line, example.reason, example.code) == (4, None, "import synapse_channel\n")
    run_example(example, source=SOURCE, workdir=tmp_path)


def test_a_failing_runs_block_fails(tmp_path: Path) -> None:
    example = Example(Path("docs/page.md"), 3, None, "raise SystemExit(3)\n")
    with pytest.raises(ExampleError, match="exited 3"):
        run_example(example, source=SOURCE, workdir=tmp_path)


def test_a_block_that_does_not_finish_in_time_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(docs_examples, "RUN_TIMEOUT_SECONDS", 0.5)
    example = Example(Path("docs/page.md"), 3, None, "import time\ntime.sleep(30)\n")
    with pytest.raises(ExampleError, match="did not finish in time"):
        run_example(example, source=SOURCE, workdir=tmp_path)


def test_an_illustration_is_never_executed(tmp_path: Path) -> None:
    example = Example(Path("docs/page.md"), 3, "fragment", "raise SystemExit(3)\n")
    with pytest.raises(ExampleError, match="only a runs example is executed"):
        run_example(example, source=SOURCE, workdir=tmp_path)


def test_an_illustration_with_a_syntax_error_fails() -> None:
    example = Example(Path("docs/page.md"), 3, "fragment", "def broken(:\n")
    with pytest.raises(ExampleError, match="does not compile"):
        check_illustration(example)


@pytest.mark.parametrize(
    "code",
    [
        "from synapse_channel import DoesNotExist\n",
        "import synapse_channel.does_not_exist\n",
        "from synapse_channel.does_not_exist import thing\n",
    ],
    ids=["missing-name", "missing-module", "missing-from-module"],
)
def test_an_illustration_importing_a_missing_name_fails(code: str) -> None:
    example = Example(Path("docs/page.md"), 3, "live-hub", code)
    with pytest.raises(ExampleError, match="imports a missing"):
        check_illustration(example)


def test_an_illustration_may_await_and_import_submodules_and_other_packages() -> None:
    code = (
        "import json\n"
        "from . import nothing\n"
        "from synapse_channel import core\n"
        "from synapse_channel.core.protocol import loads_bounded\n"
        "reply = await agent.ask(loads_bounded('{}'))\n"
    )
    check_illustration(Example(Path("docs/page.md"), 3, "live-hub", code))


@pytest.mark.parametrize(
    "uri", ["ws://localhost:8876", "WSS://HUB.EXAMPLE:8876"], ids=["lower", "upper"]
)
def test_a_runs_block_naming_a_hub_uri_is_refused(tmp_path: Path, uri: str) -> None:
    text = f'<!-- example: runs -->\n```python\nuri = "{uri}"\n```\n'
    with pytest.raises(ExampleError, match="classify it as illustrates live-hub"):
        collect_examples(_page(tmp_path, text))


def test_a_run_sees_a_private_home_and_no_synapse_variables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SYN_IDENTITY", "PROJECT/live-seat")
    monkeypatch.setenv("SYNAPSE_URI", "ws://localhost:8876")
    code = (
        "import os, pathlib\n"
        "assert not [n for n in os.environ if n.startswith(('SYN_', 'SYNAPSE'))]\n"
        "assert pathlib.Path.home() == pathlib.Path.cwd()\n"
        "assert os.environ['XDG_STATE_HOME'].startswith(os.getcwd())\n"
    )
    run_example(Example(Path("docs/page.md"), 3, None, code), source=SOURCE, workdir=tmp_path)
