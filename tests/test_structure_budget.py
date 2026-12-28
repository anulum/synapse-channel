# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the structure budget rejects growth and admits only what it should
"""Run the real structure-budget checker on real git repositories with planted violations.

Every test starts ``python -m tools.check_structure_budget`` as a process, the
way the pre-commit hook and the CI lint job start it, against a small
repository built in a temporary directory. A violation must end with exit
status 1 and its reason code; an input that cannot be judged with status 2.
"""

from __future__ import annotations

import datetime
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
LONG = 70
"""Body lines of the listed function in the fixture; the threshold is 60."""

LEDGER_HEAD = """schema = 1
roots = ["pkg"]

[thresholds]
constructor_parameters = 12
init_attributes = 20
init_constructions = 5
function_body_lines = 60
function_branches = 15
module_internal_imports = 25
private_access = 0

[allowed_private_access]
names = ["argparse._SubParsersAction"]
"""


def _function(name: str, lines: int) -> str:
    body = "\n".join(f"    v{i} = {i}" for i in range(lines - 1))
    return f"def {name}():\n{body}\n    return 0\n"


class Repo:
    """A temporary git repository with one measured package and a ledger."""

    def __init__(self, root: Path) -> None:
        self.root = root
        (root / "pkg").mkdir(parents=True)
        self.git("init", "-q")
        self.write("pkg/long.py", _function("listed", LONG))

    def git(self, *arguments: str) -> str:
        done = subprocess.run(
            ["git", "-C", str(self.root), "-c", "user.name=T", "-c", "user.email=t@example.invalid"]
            + list(arguments),
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout

    def write(self, relative: str, text: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def ledger(self) -> str:
        return (self.root / "budget.toml").read_text(encoding="utf-8")

    def append_ledger(self, text: str) -> None:
        self.write("budget.toml", self.ledger() + text)

    def commit(self) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "state")

    def run(self, mode: str, *baseline: str) -> tuple[int, str]:
        done = subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.check_structure_budget",
                mode,
                *(baseline or ("--baseline", "HEAD")),
                "--root",
                str(self.root),
                "--ledger",
                "budget.toml",
            ],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=False,
        )
        return done.returncode, done.stdout + done.stderr


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    """Return a repository whose ledger lists one 70-line function, committed."""
    made = Repo(tmp_path / "work")
    made.commit()
    made.write("budget.toml", LEDGER_HEAD)
    code, out = made.run("--update")
    assert code == 0, out
    assert "bootstrap: HEAD holds no ledger" in out
    assert '"pkg/long.py::listed" = 70' in made.ledger()
    assert made.ledger().startswith("# SPDX-License-" + "Identifier: AGPL-3.0-or-later\n")
    made.commit()
    return made


def test_clean_tree_holds_and_reports_nothing_changed(repo: Repo) -> None:
    assert repo.run("--check") == (0, "structure budget holds: listed figures 1, exceptions 0\n")
    assert repo.run("--report") == (0, "no listed figure changed\n")


def test_new_unit_over_a_threshold_is_refused_and_cannot_be_added_by_update(repo: Repo) -> None:
    parameters = ", ".join(f"p{i}" for i in range(13))
    repo.write("pkg/wide.py", f"class Wide:\n    def __init__(self, {parameters}):\n        pass\n")
    before = repo.ledger()
    code, out = repo.run("--check")
    assert code == 1
    assert "over_threshold_unlisted: constructor_parameters pkg/wide.py::Wide" in out
    code, out = repo.run("--update")
    assert code == 1
    assert "new_debt: constructor_parameters pkg/wide.py::Wide" in out
    assert repo.ledger() == before


def test_twelve_parameters_are_within_the_threshold(repo: Repo) -> None:
    parameters = ", ".join(f"p{i}" for i in range(12))
    repo.write("pkg/wide.py", f"class Wide:\n    def __init__(self, {parameters}):\n        pass\n")
    assert repo.run("--check")[0] == 0


def test_listed_unit_may_not_grow_even_with_an_edited_ledger(repo: Repo) -> None:
    repo.write("pkg/long.py", _function("listed", LONG + 5))
    code, out = repo.run("--check")
    assert code == 1
    assert (
        "above_ceiling: function_body_lines pkg/long.py::listed: 75 is above its ceiling 70" in out
    )
    before = repo.ledger()
    code, out = repo.run("--update")
    assert code == 1
    assert "raised_ceiling: function_body_lines pkg/long.py::listed: 70 -> 75" in out
    assert repo.ledger() == before
    repo.write("budget.toml", before.replace('listed" = 70', 'listed" = 75'))
    code, out = repo.run("--check")
    assert code == 1
    assert "raised_ceiling" in out


def test_shortened_unit_must_lower_the_ledger_and_update_does_it(repo: Repo) -> None:
    repo.write("pkg/long.py", _function("listed", LONG - 5))
    code, out = repo.run("--check")
    assert code == 1
    assert (
        "stale_ceiling: function_body_lines pkg/long.py::listed: 65 is below its ceiling 70" in out
    )
    assert repo.run("--update")[0] == 0
    assert '"pkg/long.py::listed" = 65' in repo.ledger()
    assert repo.run("--check")[0] == 0
    assert repo.run("--report") == (0, "function_body_lines pkg/long.py::listed: 70 -> 65\n")


def test_unit_brought_under_its_threshold_leaves_the_ledger(repo: Repo) -> None:
    repo.write("pkg/long.py", _function("listed", 60))
    code, out = repo.run("--check")
    assert code == 1
    assert "stale_entry: function_body_lines pkg/long.py::listed" in out
    assert repo.run("--update")[0] == 0
    assert "pkg/long.py::listed" not in repo.ledger()
    assert repo.run("--report") == (
        0,
        "function_body_lines pkg/long.py::listed: 70 -> within threshold\n",
    )


def test_private_access_to_another_object_is_new_debt_but_the_allowed_name_is_not(
    repo: Repo,
) -> None:
    repo.write("pkg/parser.py", "import argparse\n\nKIND = argparse._SubParsersAction\n")
    assert repo.run("--check")[0] == 0
    repo.write("pkg/reach.py", "def reach(hub):\n    return hub._system\n")
    code, out = repo.run("--check")
    assert code == 1
    assert "over_threshold_unlisted: private_access pkg/reach.py: 1 is above the threshold 0" in out


def test_recorded_move_carries_the_ceiling_and_must_not_grow(repo: Repo) -> None:
    (repo.root / "pkg/long.py").unlink()
    repo.write("pkg/moved.py", _function("listed", LONG))
    move = '\n[[moves]]\nfrom = "pkg/long.py::listed"\nto = "pkg/moved.py::listed"\n'
    repo.append_ledger(move + 'measure = "function_body_lines"\n')
    assert repo.run("--update")[0] == 0
    assert '"pkg/moved.py::listed" = 70' in repo.ledger()
    assert repo.run("--check")[0] == 0

    repo.write("pkg/moved.py", _function("listed", LONG + 1))
    code, out = repo.run("--update")
    assert code == 1
    assert "raised_ceiling: function_body_lines pkg/moved.py::listed: 70 -> 71" in out

    repo.write("pkg/moved.py", _function("listed", LONG))
    repo.commit()
    code, out = repo.run("--check")
    assert code == 1
    assert "stale_move: function_body_lines pkg/moved.py::listed" in out


def test_move_from_a_unit_the_baseline_never_listed_cannot_admit_new_debt(repo: Repo) -> None:
    repo.write("pkg/fresh.py", _function("fresh", LONG))
    move = '\n[[moves]]\nfrom = "pkg/never.py::listed"\nto = "pkg/fresh.py::fresh"\n'
    repo.append_ledger(move + 'measure = "function_body_lines"\n')
    code, out = repo.run("--update")
    assert code == 1
    assert "new_debt: function_body_lines pkg/fresh.py::fresh" in out
    assert "stale_move: function_body_lines pkg/fresh.py::fresh" in out
    assert "Traceback" not in out


def test_move_carries_a_ceiling_for_its_own_measure_only(tmp_path: Path) -> None:
    branches = "".join(f"    if a == {i}:\n        return {i}\n" for i in range(16))
    padding = "".join(f"    v{i} = {i}\n" for i in range(40))
    source = f"def tangled(a):\n{branches}{padding}    return -1\n"
    made = Repo(tmp_path / "work")
    made.write("pkg/long.py", source)
    made.commit()
    made.write("budget.toml", LEDGER_HEAD)
    assert made.run("--update")[0] == 0
    assert '"pkg/long.py::tangled" = 16' in made.ledger()
    made.commit()

    (made.root / "pkg/long.py").unlink()
    made.write("pkg/moved.py", source)
    move = '\n[[moves]]\nfrom = "pkg/long.py::tangled"\nto = "pkg/moved.py::tangled"\n'
    made.append_ledger(move + 'measure = "function_body_lines"\n')
    code, out = made.run("--update")
    assert code == 1
    assert "new_debt: function_branches pkg/moved.py::tangled" in out
    assert "new_debt: function_body_lines" not in out

    made.append_ledger(move + 'measure = "function_branches"\n')
    assert made.run("--update")[0] == 0
    assert made.run("--check")[0] == 0


def test_unrecorded_move_is_new_debt(repo: Repo) -> None:
    (repo.root / "pkg/long.py").unlink()
    repo.write("pkg/moved.py", _function("listed", LONG))
    code, out = repo.run("--update")
    assert code == 1
    assert "new_debt: function_body_lines pkg/moved.py::listed" in out


def _exception(
    unit: str, allowed: int, review_by: str, measure: str = "function_body_lines"
) -> str:
    return (
        f'\n[[exceptions]]\nunit = "{unit}"\nmeasure = "{measure}"\nallowed = {allowed}\n'
        f'reason = "generated table"\nowner = "core"\nreview_by = "{review_by}"\n'
    )


def test_exception_admits_a_new_unit_until_its_review_date(repo: Repo) -> None:
    future = (datetime.date.today() + datetime.timedelta(days=30)).isoformat()
    past = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    repo.write("pkg/table.py", _function("table", 90))
    head = repo.ledger()
    repo.write("budget.toml", head + _exception("pkg/table.py::table", 90, future))
    assert repo.run("--check")[0] == 0
    assert repo.run("--update")[0] == 0
    assert 'pkg/table.py::table" = ' not in repo.ledger().split("[[exceptions]]")[0]

    repo.write("pkg/table.py", _function("table", 91))
    code, out = repo.run("--check")
    assert code == 1
    assert (
        "above_ceiling: function_body_lines pkg/table.py::table: 91 is above the excepted 90" in out
    )

    repo.write("pkg/table.py", _function("table", 90))
    repo.write("budget.toml", head + _exception("pkg/table.py::table", 90, past))
    code, out = repo.run("--check")
    assert code == 1
    assert f"exception_expired: function_body_lines pkg/table.py::table: review_by {past}" in out

    repo.write("pkg/table.py", _function("table", 10))
    repo.write("budget.toml", head + _exception("pkg/table.py::table", 90, future))
    code, out = repo.run("--check")
    assert code == 1
    assert "exception_unused: function_body_lines pkg/table.py::table" in out


def test_exception_for_an_unknown_measure_cannot_be_judged(repo: Repo) -> None:
    repo.append_ledger(_exception("pkg/x.py::f", 90, "2099-01-01", measure="elegance"))
    code, out = repo.run("--check")
    assert code == 2
    assert "ledger_malformed: exception of pkg/x.py::f names an unknown measure" in out


def test_exception_is_still_valid_on_its_review_date(repo: Repo) -> None:
    today = datetime.date.today().isoformat()
    repo.write("pkg/table.py", _function("table", 90))
    repo.append_ledger(_exception("pkg/table.py::table", 90, today))
    assert repo.run("--check")[0] == 0


def test_incomplete_exception_cannot_be_judged(repo: Repo) -> None:
    repo.append_ledger('\n[[exceptions]]\nunit = "pkg/x.py::f"\nmeasure = "function_body_lines"\n')
    code, out = repo.run("--check")
    assert code == 2
    assert "exception_incomplete" in out
    repo.git("checkout", "-q", "--", "budget.toml")
    repo.append_ledger(_exception("pkg/x.py::f", 90, "next spring"))
    code, out = repo.run("--check")
    assert code == 2
    assert "is not an ISO date" in out


def test_raising_a_threshold_or_allowing_a_private_name_needs_an_exception(repo: Repo) -> None:
    future = (datetime.date.today() + datetime.timedelta(days=30)).isoformat()
    original = repo.ledger()
    raised = original.replace("function_body_lines = 60", "function_body_lines = 80")
    repo.write("budget.toml", raised)
    code, out = repo.run("--check")
    assert code == 1
    assert "threshold_raised: configuration function_body_lines: 60 -> 80" in out
    excepted = raised + _exception("function_body_lines", 80, future, measure="configuration")
    repo.write("budget.toml", excepted)
    code, out = repo.run("--check")
    assert "threshold_raised" not in out
    assert "stale_entry: function_body_lines pkg/long.py::listed" in out
    lowered = original.replace("function_branches = 15", "function_branches = 14")
    repo.write("budget.toml", lowered)
    assert repo.run("--check")[0] == 0

    grown = original.replace(
        '["argparse._SubParsersAction"]', '["argparse._SubParsersAction", "a._b"]'
    )
    repo.write("budget.toml", grown)
    code, out = repo.run("--check")
    assert code == 1
    assert "allowed_list_grown: configuration a._b" in out
    repo.write("budget.toml", grown + _exception("a._b", 0, future, measure="configuration"))
    assert repo.run("--check")[0] == 0


@pytest.mark.parametrize("mode", ["--check", "--update"])
@pytest.mark.parametrize("setting", ["threshold", "private-name"])
def test_configuration_exception_expires_after_its_committed_admission(
    repo: Repo, mode: str, setting: str
) -> None:
    """A standing allowance still expires after its admitted value enters the baseline."""
    original = repo.ledger()
    today = datetime.date.today().isoformat()
    past = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    if setting == "threshold":
        candidate = original.replace("constructor_parameters = 12", "constructor_parameters = 13")
        unit, allowed = "constructor_parameters", 13
        parameters = ", ".join(f"p{i}" for i in range(13))
        repo.write(
            "pkg/wide.py", f"class Wide:\n    def __init__(self, {parameters}):\n        pass\n"
        )
    else:
        candidate = original.replace(
            '["argparse._SubParsersAction"]', '["argparse._SubParsersAction", "hub._system"]'
        )
        unit, allowed = "hub._system", 0
        repo.write("pkg/reach.py", "def reach(hub):\n    return hub._system()\n")
    repo.write("budget.toml", candidate + _exception(unit, allowed, today, measure="configuration"))
    assert repo.run("--check")[0] == 0
    repo.commit()
    repo.write("budget.toml", repo.ledger().replace(today, past))
    before = repo.ledger()
    code, out = repo.run(mode)
    assert code == 1
    assert f"exception_expired: configuration {unit}: review_by {past}" in out
    assert repo.ledger() == before


@pytest.mark.parametrize("mode", ["--check", "--update"])
def test_configuration_exception_cannot_admit_a_larger_threshold(repo: Repo, mode: str) -> None:
    """The numeric allowance remains a bound when the configuration grows again."""
    future = (datetime.date.today() + datetime.timedelta(days=30)).isoformat()
    original = repo.ledger()
    candidate = original.replace("constructor_parameters = 12", "constructor_parameters = 14")
    repo.write(
        "budget.toml",
        candidate + _exception("constructor_parameters", 13, future, measure="configuration"),
    )
    parameters = ", ".join(f"p{i}" for i in range(14))
    repo.write("pkg/wide.py", f"class Wide:\n    def __init__(self, {parameters}):\n        pass\n")
    before = repo.ledger()
    code, out = repo.run(mode)
    assert code == 1
    assert "above_ceiling: configuration constructor_parameters: 14 is above the excepted 13" in out
    assert repo.ledger() == before


def test_configuration_exception_for_removed_private_allowance_is_unused(repo: Repo) -> None:
    """A leftover private-name permission is visible after its allow-list entry is removed."""
    future = (datetime.date.today() + datetime.timedelta(days=30)).isoformat()
    repo.append_ledger(_exception("hub._system", 0, future, measure="configuration"))
    code, out = repo.run("--check")
    assert code == 1
    assert "exception_unused: configuration hub._system" in out


@pytest.mark.parametrize("mode", ["--check", "--update"])
def test_measured_root_cannot_be_removed_to_hide_new_units(repo: Repo, mode: str) -> None:
    """Replacing the source scope with an empty directory cannot make hidden growth green."""
    repo.write("other/kept.py", "def kept():\n    return 1\n")
    original = repo.ledger()
    repo.write("budget.toml", original.replace('roots = ["pkg"]', 'roots = ["pkg", "other"]'))
    assert repo.run("--check")[0] == 0
    repo.commit()
    parameters = ", ".join(f"p{i}" for i in range(13))
    repo.write("pkg/wide.py", f"class Wide:\n    def __init__(self, {parameters}):\n        pass\n")
    candidate = repo.ledger().replace('roots = ["pkg", "other"]', 'roots = ["other"]')
    candidate = candidate.replace('"pkg/long.py::listed" = 70', "")
    repo.write("budget.toml", candidate)
    before = repo.ledger()
    code, out = repo.run(mode)
    assert code == 1
    assert "roots_removed: configuration roots: measured roots removed: ['pkg']" in out
    assert repo.ledger() == before


def test_additional_measured_root_keeps_existing_growth_guards(repo: Repo) -> None:
    """Extending measurement accepts clean sources and rejects real new private accesses."""
    repo.write("other/kept.py", "def kept():\n    return 1\n")
    repo.write("budget.toml", repo.ledger().replace('roots = ["pkg"]', 'roots = ["pkg", "other"]'))
    assert repo.run("--check")[0] == 0
    repo.write("other/kept.py", "def kept(hub):\n    return hub._system()\n")
    code, out = repo.run("--check")
    assert code == 1
    assert "over_threshold_unlisted: private_access other/kept.py" in out


@pytest.mark.parametrize(
    ("damage", "reason"),
    [
        ("schema = 3", "schema = 4"),
        ("private_access = 0", "private_access = -1"),
        ("private_access = 0", "private_access = 0\nunknown_measure = 3"),
        ('roots = ["pkg"]', "roots = []"),
        ("[thresholds]", "[thresholds"),
        ("[thresholds]\n", "thresholds = 3\n[other]\n"),
        ("schema = 3", "schema = 3\nexceptions = 3"),
        ("schema = 3", "schema = 3\nmoves = [{from = 'a'}]"),
        ("schema = 3", "schema = 3\nmoves = 3"),
        (
            'names = ["argparse._SubParsersAction"]',
            'names = ["argparse._SubParsersAction"]\nextra = 1',
        ),
        ('names = ["argparse._SubParsersAction"]', 'names = [""]'),
        (
            'names = ["argparse._SubParsersAction"]',
            'names = ["argparse._SubParsersAction"]\nmodules = 3',
        ),
        (
            'names = ["argparse._SubParsersAction"]',
            'names = ["argparse._SubParsersAction"]\n'
            '[allowed_private_access.modules]\n"" = ["a._b"]',
        ),
        (
            'names = ["argparse._SubParsersAction"]',
            'names = ["argparse._SubParsersAction"]\n'
            '[allowed_private_access.modules]\n"pkg/a.py" = []',
        ),
    ],
)
def test_malformed_ledger_cannot_be_judged(repo: Repo, damage: str, reason: str) -> None:
    repo.write("budget.toml", repo.ledger().replace(damage, reason))
    code, out = repo.run("--check")
    assert code == 2
    assert "ledger_malformed" in out


def test_inputs_that_cannot_be_read_fail_closed(repo: Repo, tmp_path: Path) -> None:
    code, out = repo.run("--check", "--baseline", "no-such-revision")
    assert (code, "baseline_unavailable: unknown revision" in out) == (2, True)

    repo.write("pkg/broken.py", "def broken(:\n")
    code, out = repo.run("--check")
    assert (code, "pkg/broken.py" in out) == (2, True)
    (repo.root / "pkg/broken.py").unlink()

    repo.write("budget.toml", repo.ledger().replace('roots = ["pkg"]', 'roots = ["absent"]'))
    code, out = repo.run("--check")
    assert (code, "measured root is not a directory: absent" in out) == (2, True)

    (repo.root / "budget.toml").unlink()
    code, out = repo.run("--check")
    assert (code, "ledger_missing" in out) == (2, True)

    plain = tmp_path / "plain"
    (plain / "pkg").mkdir(parents=True)
    (plain / "budget.toml").write_text(LEDGER_HEAD, encoding="utf-8")
    outside = Repo.__new__(Repo)
    outside.root = plain
    code, out = outside.run("--check")
    assert (code, "baseline_unavailable" in out) == (2, True)
    assert outside.run("--check", "--no-baseline")[0] == 0


def test_git_that_cannot_answer_fails_closed(repo: Repo, tmp_path: Path) -> None:
    arguments = [sys.executable, "-m", "tools.check_structure_budget", "--check"]
    target = ["--root", str(repo.root)]
    outside = subprocess.run(
        [*arguments, "--baseline", "HEAD", *target, "--ledger", str(tmp_path / "elsewhere.toml")],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert outside.returncode == 2
    assert "ledger_missing" in outside.stdout
    (tmp_path / "elsewhere.toml").write_text(LEDGER_HEAD, encoding="utf-8")
    outside = subprocess.run(
        [*arguments, "--baseline", "HEAD", *target, "--ledger", str(tmp_path / "elsewhere.toml")],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert outside.returncode == 2
    assert "baseline_unavailable: git ls-tree failed" in outside.stdout
    no_git = subprocess.run(
        [*arguments, "--baseline", "HEAD", *target, "--ledger", "budget.toml"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "PATH": str(tmp_path / "empty")},
    )
    assert no_git.returncode == 2
    assert "baseline_unavailable: cannot run git" in no_git.stdout


def test_report_without_a_baseline_says_there_is_nothing_to_compare(repo: Repo) -> None:
    assert repo.run("--report", "--no-baseline") == (0, "no baseline ledger: nothing to compare\n")


def test_a_mode_and_a_baseline_choice_are_both_required(repo: Repo) -> None:
    done = subprocess.run(
        [sys.executable, "-m", "tools.check_structure_budget", "--check"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 2
    # argparse words this differently from CPython 3.16 on; both name the three options.
    error = done.stderr.splitlines()[-1]
    assert "required" in error
    assert all(option in error for option in ("--baseline", "--no-baseline", "--walk-from"))


def test_this_repository_meets_its_own_structure_budget() -> None:
    done = subprocess.run(
        [sys.executable, "-m", "tools.check_structure_budget", "--check", "--no-baseline"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout
    assert "structure budget holds" in done.stdout


def test_hook_checks_the_parent_and_ci_walks_every_pushed_commit() -> None:
    hooks = (REPO / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    hook = hooks.split("- id: structure-budget")[1].split("- id:")[0]
    assert "entry: python -m tools.check_structure_budget --check --baseline HEAD\n" in hook
    assert "always_run: true" in hook
    assert "pass_filenames: false" in hook
    workflow = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    lint = workflow.split("  lint:\n")[1].split("\n  typecheck:\n")[0]
    assert "fetch-depth: 0" in lint
    # A push is judged commit by commit; a pull request or a manual run against its parent.
    assert 'if [ "$EVENT_NAME" = "push" ]; then\n' in lint
    assert (
        'python -m tools.check_structure_budget --check --walk-from "$PUSH_BEFORE" '
        '--to "$PUSH_TIP" --default-branch origin/main\n'
    ) in lint
    assert "python -m tools.check_structure_budget --check --baseline HEAD^\n" in lint
    assert "PUSH_BEFORE: ${{ github.event.before }}\n" in lint
    assert "continue-on-error" not in lint


def _legacy_initialisation(repo: Repo) -> str:
    """Commit the original seven-measure format with fields hidden in a helper."""
    source = (
        "class Wide:\n"
        " def __init__(self):\n"
        "  self.a = self.b = self.c = 0\n"
        "  self.receive()\n"
        " def receive(self):\n" + "".join(f"  self.field{i} = {i}\n" for i in range(22))
    )
    repo.write("pkg/wide.py", source)
    repo.write(
        "budget.toml",
        LEDGER_HEAD + '\n[ceilings.function_body_lines]\n"pkg/long.py::listed" = 70\n',
    )
    repo.commit()
    return source


def test_initialisation_migration_uses_parent_blobs_and_cannot_bless_child_growth(
    repo: Repo,
) -> None:
    """The historical blind spot is measured without accepting added fields."""
    parent_source = _legacy_initialisation(repo)
    legacy = repo.ledger()
    repo.write("pkg/wide.py", parent_source + "  self.added = 1\n")
    repo.git("add", "pkg/wide.py")
    code, out = repo.run("--update")
    assert code == 1, out
    assert "raised_ceiling: initialisation_attributes pkg/wide.py::Wide: 25 -> 26" in out
    assert repo.ledger() == legacy

    repo.write("pkg/wide.py", parent_source)
    code, out = repo.run("--update")
    assert code == 0, out
    assert "schema = 3" in repo.ledger()
    assert '"pkg/wide.py::Wide" = 25' in repo.ledger()
    assert '"pkg/long.py::listed" = 70' in repo.ledger()
    assert repo.run("--check")[0] == 0
    repo.commit()

    repo.write("pkg/wide.py", parent_source + "  self.added = 1\n")
    code, out = repo.run("--check")
    assert code == 1
    assert "above_ceiling: initialisation_attributes pkg/wide.py::Wide" in out
    repo.write("budget.toml", repo.ledger().replace('Wide" = 25', 'Wide" = 26'))
    code, out = repo.run("--check")
    assert code == 1
    assert "raised_ceiling: initialisation_attributes" in out


def test_new_helper_only_wide_class_is_refused_by_the_actual_gate(repo: Repo) -> None:
    """Moving every assignment outside __init__ no longer escapes admission."""
    repo.write(
        "pkg/hidden.py",
        "class Hidden:\n def __init__(self):\n  self.receive()\n def receive(self):\n"
        + "".join(f"  self.field{i} = {i}\n" for i in range(21)),
    )
    code, out = repo.run("--check")
    assert code == 1
    assert "over_threshold_unlisted: initialisation_attributes pkg/hidden.py::Hidden" in out
    code, out = repo.run("--update")
    assert code == 1
    assert "new_debt: initialisation_attributes pkg/hidden.py::Hidden" in out


def test_initialisation_uncertainty_is_visible_in_the_cli_result(repo: Repo) -> None:
    """Inherited and dynamic effects are flagged instead of claimed to be zero."""
    repo.write(
        "pkg/dynamic.py",
        "class Dynamic(Base):\n def __init__(self):\n"
        "  self.inherited()\n  setattr(self, name, 1)\n",
    )
    code, out = repo.run("--check")
    assert code == 0
    assert "initialisation unresolved: pkg/dynamic.py::Dynamic" in out
    assert "unresolved method inherited" in out
    assert "dynamic attribute name" in out


def test_schema_cannot_be_downgraded_to_reopen_measurement_bootstrap(repo: Repo) -> None:
    """A current baseline cannot be reset by writing a legacy candidate ledger."""
    repo.write(
        "budget.toml",
        LEDGER_HEAD + '\n[ceilings.function_body_lines]\n"pkg/long.py::listed" = 70\n',
    )
    code, out = repo.run("--check")
    assert code == 1
    assert "schema_downgrade" in out


def test_legacy_schema_cannot_claim_the_new_measure(repo: Repo) -> None:
    """The closed upgrade accepts the indicator only in its declared format."""
    repo.write(
        "budget.toml",
        LEDGER_HEAD.replace(
            "init_attributes = 20", "init_attributes = 20\ninitialisation_attributes = 20"
        ),
    )
    code, out = repo.run("--check")
    assert code == 2
    assert "initialisation measure requires schema 2" in out


def test_missing_parent_blob_refuses_migration_without_rewriting_ledger(repo: Repo) -> None:
    """A real missing historical object cannot supply a trusted replacement ceiling."""
    _legacy_initialisation(repo)
    before = repo.ledger()
    blob = repo.git("rev-parse", "HEAD:pkg/wide.py").strip()
    object_path = repo.root / ".git" / "objects" / blob[:2] / blob[2:]
    assert object_path.is_file()
    # Git stores objects read-only. Windows refuses to unlink that attribute.
    if os.name == "nt":
        os.chmod(object_path, 0o666)
    object_path.unlink()
    code, out = repo.run("--update")
    assert code == 2
    assert "baseline_unavailable" in out
    assert repo.ledger() == before


def _with_module_allowance(ledger_text: str, module_path: str, names: list[str]) -> str:
    """Insert ``[allowed_private_access.modules]`` with one module entry into a ledger."""
    import json as _json

    block = (
        f"\n[allowed_private_access.modules]\n{_json.dumps(module_path)} = {_json.dumps(names)}\n"
    )
    anchor = 'names = ["argparse._SubParsersAction"]\n'
    assert anchor in ledger_text
    return ledger_text.replace(anchor, anchor + block, 1)


def test_module_scoped_private_allowance_permits_only_named_module_and_refuses_others(
    repo: Repo,
) -> None:
    """A module-scoped allowance admits private access only in its declared module."""
    future = (datetime.date.today() + datetime.timedelta(days=30)).isoformat()
    repo.write("pkg/adapter.py", "def read(parser):\n    return parser._actions\n")
    candidate = _with_module_allowance(repo.ledger(), "pkg/adapter.py", ["parser._actions"])
    candidate += _exception("pkg/adapter.py::parser._actions", 0, future, measure="configuration")
    repo.write("budget.toml", candidate)
    code, out = repo.run("--check")
    assert code == 0, out
    assert repo.run("--update")[0] == 0
    assert "[allowed_private_access.modules]" in repo.ledger()
    assert '"pkg/adapter.py" = ["parser._actions"]' in repo.ledger()
    base = repo.git("rev-parse", "HEAD").strip()
    repo.commit()
    walk = repo.run("--check", "--walk-from", base, "--to", "HEAD")
    assert walk[0] == 0, walk[1]

    # Another module using the same allowed name is refused.
    repo.write("pkg/other.py", "def leak(parser):\n    return parser._actions\n")
    code, out = repo.run("--check")
    assert code == 1
    assert "over_threshold_unlisted: private_access pkg/other.py: 1 is above the threshold 0" in out
    (repo.root / "pkg/other.py").unlink()

    # The allowed module using a different unlisted private name is still refused.
    repo.write("pkg/adapter.py", "def read(parser):\n    return parser._actions, parser._other\n")
    code, out = repo.run("--check")
    assert code == 1
    assert (
        "over_threshold_unlisted: private_access pkg/adapter.py: 1 is above the threshold 0" in out
    )


def test_module_scoped_private_allowance_refuses_missing_path_and_stale_name(repo: Repo) -> None:
    """A missing module path or an unused name in the module is refused by check and walk."""
    from tools.check_structure_budget import check_tree, parse_ledger
    from tools.structure_measures import measure_roots

    future = (datetime.date.today() + datetime.timedelta(days=30)).isoformat()
    base = repo.git("rev-parse", "HEAD").strip()

    # Missing module path is refused.
    missing = _with_module_allowance(repo.ledger(), "pkg/absent.py", ["parser._actions"])
    missing += _exception("pkg/absent.py::parser._actions", 0, future, measure="configuration")
    repo.write("budget.toml", missing)
    code, out = repo.run("--check")
    assert code == 1
    assert "allowed_module_missing: configuration pkg/absent.py" in out
    # Direct check_tree call without observed_private still refuses the missing module path.
    parsed_missing = parse_ledger(missing)
    figures = measure_roots(
        repo.root,
        parsed_missing.roots,
        allowed_private=parsed_missing.allowed_private,
        allowed_private_by_module=parsed_missing.allowed_private_by_module,
    )
    direct = check_tree(parsed_missing, figures, datetime.date.today())
    assert any(v.code == "allowed_module_missing" and v.unit == "pkg/absent.py" for v in direct)

    # Stale name (module exists but does not use the allowed private name) is refused.
    repo.write("pkg/adapter.py", "def read(parser):\n    return parser\n")
    stale = _with_module_allowance(
        repo.git("show", f"{base}:budget.toml"), "pkg/adapter.py", ["parser._actions"]
    )
    stale += _exception("pkg/adapter.py::parser._actions", 0, future, measure="configuration")
    repo.write("budget.toml", stale)
    code, out = repo.run("--check")
    assert code == 1
    assert "stale_allowed_private: configuration pkg/adapter.py::parser._actions" in out
    # Direct check_tree with observed_private omitted skips only the stale-usage scan.
    parsed_stale = parse_ledger(stale)
    figures_stale = measure_roots(
        repo.root,
        parsed_stale.roots,
        allowed_private=parsed_stale.allowed_private,
        allowed_private_by_module=parsed_stale.allowed_private_by_module,
    )
    assert not any(
        v.code == "stale_allowed_private"
        for v in check_tree(parsed_stale, figures_stale, datetime.date.today())
    )

    # The commit walk enforces the stale refusal on committed blobs too.
    repo.commit()
    walk_code, walk_out = repo.run("--check", "--walk-from", base, "--to", "HEAD")
    assert walk_code == 1
    assert "stale_allowed_private: configuration pkg/adapter.py::parser._actions" in walk_out


def test_module_scoped_private_allowance_growth_requires_exception_and_tracks_unused_and_expiry(
    repo: Repo,
) -> None:
    """Adding a module-scoped name needs a configuration exception that stays tracked."""
    today = datetime.date.today().isoformat()
    past = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    repo.write("pkg/adapter.py", "def read(parser):\n    return parser._actions\n")
    base_ledger = repo.ledger()

    # Adding a module-scoped name without a configuration exception is refused.
    without_exception = _with_module_allowance(base_ledger, "pkg/adapter.py", ["parser._actions"])
    repo.write("budget.toml", without_exception)
    code, out = repo.run("--check")
    assert code == 1
    assert "allowed_list_grown: configuration pkg/adapter.py::parser._actions" in out

    # Admitting with a matching configuration exception succeeds.
    admitted = without_exception + _exception(
        "pkg/adapter.py::parser._actions", 0, today, measure="configuration"
    )
    repo.write("budget.toml", admitted)
    assert repo.run("--check")[0] == 0
    repo.commit()

    # Adding a second name to the same module without a second exception is refused.
    repo.write(
        "pkg/adapter.py",
        "def read(parser, action):\n    return parser._actions, action._choices_actions\n",
    )
    grown = repo.ledger().replace(
        '["parser._actions"]', '["action._choices_actions", "parser._actions"]'
    )
    repo.write("budget.toml", grown)
    code, out = repo.run("--check")
    assert code == 1
    assert "allowed_list_grown: configuration pkg/adapter.py::action._choices_actions" in out

    # Removing the module entry while leaving its configuration exception is refused as unused.
    repo.write("pkg/adapter.py", "def read(parser):\n    return parser\n")
    leftover = base_ledger + _exception(
        "pkg/adapter.py::parser._actions", 0, today, measure="configuration"
    )
    repo.write("budget.toml", leftover)
    code, out = repo.run("--check")
    assert code == 1
    assert "exception_unused: configuration pkg/adapter.py::parser._actions" in out

    # Expiring the review date after committed admission is refused.
    repo.write("pkg/adapter.py", "def read(parser):\n    return parser._actions\n")
    repo.write("budget.toml", admitted.replace(today, past))
    code, out = repo.run("--check")
    assert code == 1
    assert (
        f"exception_expired: configuration pkg/adapter.py::parser._actions: review_by {past}" in out
    )


def test_schema_three_loads_schema_two_baseline_and_refuses_legacy_modules_or_downgrade(
    repo: Repo,
) -> None:
    """A schema-2 baseline checks clean against schema 3; legacy modules and downgrades fail."""
    schema_two_ledger = repo.ledger().replace("schema = 3", "schema = 2")
    repo.write("budget.toml", schema_two_ledger)
    repo.commit()
    base_v2 = repo.git("rev-parse", "HEAD").strip()

    # Upgrading a schema-2 baseline (with no module table, like 48ad181c) to schema 3 checks clean.
    repo.write("budget.toml", schema_two_ledger.replace("schema = 2", "schema = 3"))
    assert repo.run("--check")[0] == 0
    assert repo.run("--update")[0] == 0
    assert "schema = 3" in repo.ledger()
    repo.commit()
    walk = repo.run("--check", "--walk-from", base_v2, "--to", "HEAD")
    assert walk[0] == 0, walk[1]

    # Downgrading from schema 3 to schema 2 or schema 1 is refused.
    downgrade_candidates = (
        repo.ledger().replace("schema = 3", "schema = 2"),
        LEDGER_HEAD + '\n[ceilings.function_body_lines]\n"pkg/long.py::listed" = 70\n',
    )
    for downgraded in downgrade_candidates:
        repo.write("budget.toml", downgraded)
        code, out = repo.run("--check")
        assert code == 1, out
        assert "schema_downgrade: configuration schema: schema may not fall" in out

    # Legacy schema-1 and schema-2 ledgers cannot declare [allowed_private_access.modules].
    repo.write("pkg/adapter.py", "def read(parser):\n    return parser._actions\n")
    legacy_candidates = (
        schema_two_ledger,
        LEDGER_HEAD + '\n[ceilings.function_body_lines]\n"pkg/long.py::listed" = 70\n',
    )
    for base_old in legacy_candidates:
        with_modules = _with_module_allowance(base_old, "pkg/adapter.py", ["parser._actions"])
        repo.write("budget.toml", with_modules)
        code, out = repo.run("--check")
        assert code == 2, out
        assert "module-scoped private allowances require schema 3" in out

    # A non-table top-level allowed_private_access value is also rejected as malformed.
    committed = repo.git("show", "HEAD:budget.toml")
    non_table = committed.replace(
        '[allowed_private_access]\nnames = ["argparse._SubParsersAction"]\n', ""
    )
    repo.write(
        "budget.toml", non_table.replace("schema = 3", "schema = 3\nallowed_private_access = 3")
    )
    code, out = repo.run("--check")
    assert code == 2, out
    assert "allowed_private_access must be a table" in out


def test_schema_two_baseline_without_module_table_checks_clean_against_schema_three(
    tmp_path: Path,
) -> None:
    """A committed schema-2 baseline with no module table checks clean against schema 3."""
    made = Repo(tmp_path / "work")
    made.commit()
    schema_two = (
        LEDGER_HEAD.replace("schema = 1", "schema = 2").replace(
            "init_attributes = 20", "init_attributes = 20\ninitialisation_attributes = 20"
        )
        + '\n[ceilings.function_body_lines]\n"pkg/long.py::listed" = 70\n'
    )
    made.write("budget.toml", schema_two)
    assert made.run("--check", "--no-baseline")[0] == 0
    made.commit()
    base = made.git("rev-parse", "HEAD").strip()

    made.write("budget.toml", schema_two.replace("schema = 2", "schema = 3"))
    code, out = made.run("--check", "--baseline", base)
    assert code == 0, out
    assert "structure budget holds" in out
    made.commit()
    walk_code, walk_out = made.run("--check", "--walk-from", base, "--to", "HEAD")
    assert walk_code == 0, walk_out
