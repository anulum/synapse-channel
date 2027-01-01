# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the check that finds a number check without an answer for a large integer

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from tools.check_number_reads import NumberReadError, check, main, number_reads

from hang_guard import HANG_GUARD_SECONDS

ROOT = Path(__file__).resolve().parents[1]


def _module(*body: str) -> str:
    """Return a module with one function of the given lines."""
    return "\n".join(["def read(value, other):", *(f"    {line}" for line in body), ""])


@pytest.mark.parametrize(
    ("kinds", "call"),
    [
        ("(int, float)", "float(value)"),
        ("int | float", "math.isfinite(value)"),
        ("(float, int, str)", "isfinite(value)"),
        ("bool", "float(value)"),
        ("int", "float(value)"),
    ],
)
def test_a_value_only_known_as_a_number_is_reported(kinds: str, call: str) -> None:
    source = _module(f"if isinstance(value, {kinds}):", f"    return {call}", "return None")
    assert list(number_reads(source)) == [(3, call)]


BOTH = "isinstance(value, int | float)"


@pytest.mark.parametrize(
    "body",
    [
        ("return float(value)",),
        (f"if {BOTH}:", "    return float(other)"),
        (f"if {BOTH}:", "    return float(value, other)"),
        ("if isinstance(value, str):", "    return float(value)"),
        ("return isinstance(value, float) and math.isfinite(value)",),
        ("return isinstance(value, int) or math.isfinite(value)",),
        ("return not isinstance(value, int) and math.isfinite(value)",),
        (
            f"assert {BOTH}",
            "if isinstance(value, float):",
            "    return math.isfinite(value)",
            "return True",
        ),
        (f"assert {BOTH}", "return True if isinstance(value, int) else math.isfinite(value)"),
        (
            "if isinstance(value, int):",
            "    return value",
            f"return {BOTH} and math.isfinite(value)",
        ),
        (
            f"if not {BOTH}:",
            "    return None",
            "try:",
            "    return float(value)",
            "except (OverflowError, ValueError):",
            "    return None",
        ),
        (f"assert {BOTH}", "try:", "    return float(value)", "except:", "    return None"),
    ],
    ids=[
        "untested",
        "another",
        "two-arguments",
        "text",
        "after-a-float-test",
        "after-an-integer-test",
        "after-a-negated-test",
        "branch-for-floats",
        "expression-for-floats",
        "integers-have-left",
        "handled",
        "bare",
    ],
)
def test_the_right_forms_are_not_reported(body: tuple[str, ...]) -> None:
    assert list(number_reads(_module(*body))) == []


@pytest.mark.parametrize(
    ("body", "line"),
    [
        (
            (
                "if isinstance(value, float):",
                "    return value",
                f"return float(value) if {BOTH} else None",
            ),
            4,
        ),
        (("if isinstance(value, int):", "    return float(value)", "return None"), 3),
        (
            (
                "if isinstance(value, int):",
                "    other = value",
                f"return {BOTH} and math.isfinite(value)",
            ),
            4,
        ),
        ((f"while {BOTH}:", "    value = float(value)"), 3),
        ((f"with {BOTH} as other:", "    return [float(value) for _ in other]"), 3),
    ],
    ids=["floats-have-left", "integers-only", "integers-stay", "loop", "comprehension"],
)
def test_a_test_that_leaves_an_integer_does_not_cover_the_call(
    body: tuple[str, ...], line: int
) -> None:
    assert [found for found, _ in number_reads(_module(*body))] == [line]


def test_each_function_answers_for_its_own_tests() -> None:
    """A test inside another function neither covers a call nor accuses one."""
    covered_inside = _module(
        "def inner(value):",
        "    return isinstance(value, float) and math.isfinite(value)",
        f"return {BOTH} and math.isfinite(value)",
    )
    assert [line for line, _ in number_reads(covered_inside)] == [4]
    tested_outside = _module(
        "def inner(value):", "    return float(value)", f"return {BOTH} and inner(value)"
    )
    assert list(number_reads(tested_outside)) == []
    of_a_lambda = f"keep = lambda value: {BOTH} and math.isfinite(value)\n"
    assert [line for line, _ in number_reads(of_a_lambda)] == [1]
    of_the_module = f"value = load()\nif {BOTH}:\n    value = float(value)\n"
    assert [line for line, _ in number_reads(of_the_module)] == [3]


def test_a_handler_of_something_else_does_not_cover_the_call() -> None:
    source = _module(
        "assert isinstance(value, (int, float))",
        "try:",
        "    return float(value)",
        "except ValueError:",
        "    return float(value)",
    )
    assert [line for line, _ in number_reads(source)] == [4, 6]


def test_the_package_has_no_such_read() -> None:
    """Run as the commit hook and the lint job run it."""
    result = subprocess.run(
        [sys.executable, "-m", "tools.check_number_reads"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )
    assert (result.returncode, result.stderr) == (0, ""), result.stdout


def test_a_finding_names_its_place_and_the_repair(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "src").mkdir()
    source = _module("return isinstance(value, int | float) and math.isfinite(value)")
    (tmp_path / "src" / "one.py").write_text(source, encoding="utf-8")
    assert main(["--root", str(tmp_path)]) == 1
    shown = capsys.readouterr().out.splitlines()
    assert shown[0] == "src/one.py:2: math.isfinite(value)"
    assert "finite_number" in shown[1]


def test_a_tree_that_cannot_be_read_is_no_clean_result(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(NumberReadError, match="src cannot be read"):
        check(tmp_path)
    (tmp_path / "src").mkdir()
    with pytest.raises(NumberReadError, match="no Python file"):
        check(tmp_path)
    (tmp_path / "src" / "broken.py").write_text("def read(:\n", encoding="utf-8")
    assert main(["--root", str(tmp_path)]) == 2
    assert "src/broken.py cannot be read" in capsys.readouterr().err


def test_a_folder_that_stays_closed_is_no_clean_result(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    closed = tmp_path / "src" / "extra"
    closed.mkdir(parents=True)
    (tmp_path / "src" / "clean.py").write_text("LIMIT = 1\n", encoding="utf-8")
    (closed / "one.py").write_text(_module(f"return {BOTH} and float(value)"), encoding="utf-8")
    assert main(["--root", str(tmp_path)]) == 1
    closed.chmod(0)
    try:
        assert main(["--root", str(tmp_path)]) == 2
    finally:
        closed.chmod(0o700)
    assert "extra cannot be read" in capsys.readouterr().err
