<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2027 Miroslav Šotek. All rights reserved.
© Code 2020–2027 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — contribution guide
-->

# Contributing to SYNAPSE CHANNEL

Thank you for considering a contribution. This guide covers how to set up a
development environment and the standards a change must meet to be merged.

## Python support and tooling

The package and contributor environments require Python 3.11 or newer. Mypy
and Ruff check that same floor. The linter target does not extend runtime
support below the package metadata. Ruff rules and the complete coverage gate
remain unchanged.

## Getting started

1. Fork and clone the repository.
2. Create a virtual environment and install the package with its dev toolchain:

   ```bash
   python -m venv .venv
   . .venv/bin/activate
   pip install -e ".[dev,benchmark]"
   python -m pip install --require-hashes -r .github/requirements/requirements-config-lint.txt
   python -m pip install --require-hashes --only-binary=:all: -r .github/requirements/requirements-import-linter.txt
   python -m pip install --require-hashes --only-binary=:all: -r .github/requirements/requirements-deptry.txt
   npm ci --prefix .github/markdownlint --ignore-scripts
   npm ci --prefix .github/pyright --ignore-scripts
   ```

   The pinned machine key lives under `XDG_DATA_HOME` (`$XDG_DATA_HOME/synapse/identity/machine.pem`,
   or `~/.local/share/synapse/identity/machine.pem` when that variable is unset).
   Redirecting `XDG_DATA_HOME` creates a second machine key. A hub that already
   pinned the seat to the first key then refuses the connection with close code
   4013. Keep one data home for every command that must present that key.
   `synapse doctor` names this holder in the `machine-key-home` check.

3. Install Taplo 0.10.0 and Vale 3.34.0 and put them on `PATH`. The Markdown
   formatting hook uses Node.js 22 or newer. Then install the git hooks:

   ```bash
   make install-hooks
   ```

   A commit that stages Python or `pyproject.toml` runs strict mypy across the
   whole configured tree. Expect this correctness gate to add tens of seconds;
   it deliberately ignores staged-file narrowing. The hook prefers the
   repository `.venv` on POSIX or Windows. If the dev environment lives
   elsewhere, set `SYNAPSE_MYPY_PYTHON` to its absolute Python path; an invalid
   override fails closed.

   The hooks are mandatory. When every `pre-commit` hook has passed, the
   `commit-msg` hook adds `Hooks-Verified: pre-commit sha256:<16 hex>` above the
   `Seat:` trailer. The value is a digest of the staged `.pre-commit-config.yaml`.
   The pre-push hook and the `commit-trailers` CI workflow refuse any new commit
   without a stamp that matches its own hook configuration. So a commit made
   with `--no-verify`, with `git commit-tree`, or from a worktree whose hooks
   are not installed cannot be pushed. Run `make install-hooks` in every
   worktree, and never land commits through a temporary index.

   The subject is a Conventional Commits header,
   `<type>[(<scope>)][!]: <description>`. The type is one of `bench`, `build`,
   `chore`, `ci`, `docs`, `feat`, `fix`, `perf`, `refactor`, `release`, `revert`,
   `style` and `test`. The scope is lower case, and the description does not
   end with a full stop. Write a revert as `revert: …`, not Git's default
   `Revert "…"`. The hook checks every new subject; the history audit checks
   the commits made after the rule was introduced.

   A commit message is public, so the same hook also reads its subject and
   body. It refuses attribution trailers that a tool adds by default
   (`Co-Authored-By`, `Claude-Session`, "Generated with …") and internal
   coordination identifiers: agent seat ids, review or handover record names
   and hub event citations. Keep that provenance in the private coordination
   records. Product names in prose, such as the name of an integration, stay
   allowed. The history audit applies this rule to commits made after it was
   introduced. Planning codes are not matched, because their set changes with
   every programme; keep them out of public messages by reading each message
   before you commit.

   The installed pre-push hooks are deliberately lightweight. They check the
   generated capability snapshot, commit-trailer history, version surfaces and
   that the news fragments name every public interface break since `origin/main`,
   in seconds. They do not run pytest, coverage, or `tools/preflight.sh`; CI owns
   exhaustive tests for ordinary pushes. Run the exhaustive script locally only
   when the current task explicitly reserves resources for it or for an
   owner-authorised release verification.

## Development workflow

`.devcontainer/devcontainer.json` gives a container with the CI lint job's
Python, the Node version every workflow pins, and the hash-locked development
dependencies; its image, named in the `Dockerfile` beside it, and its features are
pinned by digest, and `tests/test_devcontainer.py` keeps it in step with CI.

The `Makefile` wraps the common tasks (`make help` lists them):

| Target | What it does |
| --- | --- |
| `make lint` | ruff lint + format check |
| `make fmt` | auto-fix lint and apply formatting |
| `make typecheck` | strict `mypy`, then `pyright` over the package source |
| `make test` | the test suite with the coverage gate |
| `make cov` | tests with a per-line missing-coverage report |
| `make reuse` | SPDX/REUSE licensing compliance |
| `make preflight` | exhaustive opt-in local gate when resources are explicitly reserved |

## Development and notebook locks

The [minimum dependency policy](docs/installation.md#minimum-supported-dependencies)
covers the installed package. For development, the PEP 735 `dev` group pins
the shared test and analysis tools. The development lock needs Python 3.11.5 or
newer, because the repaired `pymdown-extensions` does. The `assurance` group includes those tools,
a Jupyter kernel, the notebook executor and the build backend. Neither group
adds dependencies to a normal installation.

Use the command in the header of `.github/requirements/requirements-dev.txt`
to regenerate the hash-locked development environment. Export the notebook
environment with the same resolutions for shared packages. Preserve the
license header on both generated files.

```bash
uv pip compile pyproject.toml --group assurance --universal --python-version 3.11 \
  --constraint .github/requirements/requirements-dev.txt --only-binary :all: \
  --no-header --format pylock.toml --output-file pylock.toml
# Restore the license header before formatting the generated file.
taplo fmt --config .taplo.toml pylock.toml
```

The lint job syncs the PEP 751 export into a fresh environment with
`--require-hashes`. It builds the checkout wheel offline with the locked
backend and records its SHA-256 digest. Pip verifies that digest when it
installs the wheel without fetching dependencies. This checks that the
kernel receives the same wheel the job built. The job runs every notebook
in a local kernel and fails on any error or unexecuted code cell.
The [tutorial](docs/tutorial.md) uses a disposable hub, so it needs no
running service.

### Versions kept behind the newest release

Before every push the whole tool chain is compared with its sources: Python and npm
locks, Actions, hooks, container images, interpreters and the tools the workflows
download. Every version moves to the newest compatible release, in every place that
names it. A version may stay behind only with a reason in this list:

- **A release that comes out after the comparison for a push has begun**, as long as it
  repairs no security fault. It moves with the next push. A security repair never waits.
- **Python 3.12** in the lane that measures coverage, on Linux, Windows and macOS, and
  in the jobs that plan and complete it. The other jobs with one version run on 3.15.
  This lane moves once its coverage has been measured on both versions.
- **`mcp` 1.30.0 and the pins that follow from Semgrep** in
  `requirements-semgrep.txt`. Semgrep asks for these versions; two of them are replaced
  by repaired ones in `semgrep-overrides.in`. The lock serves Semgrep alone.
- **`importlib-metadata` below 10.2.** 10.2.0 adds a dependency whose published
  metadata names no author, maintainer or project address.
- **`@types/vscode` 1.101.0.** It equals the oldest editor the extension supports
  (`engines.vscode`), so newer interfaces cannot be used by mistake.
- **`@types/node`** follows the Node.js release line that runs the code, which for the
  editor extension and the Pi extension is 22.
- **`@vscode/test-electron` 3.1.0.** 4.0.0 needs a run in a real editor first.
- **`cross-spawn` 7.1.2** for the Pi host. Pi asks for release line 7.
- **The agent hosts** (`integrations/vendor-watch/compatibility.json`). Each is admitted
  after its own check; the file carries the reason for each.
- **The editors of the OpenCode journeys** (`integrations/opencode/compatibility.json`):
  Neovim, Emacs, Zed and IntelliJ IDEA with their extensions. A version is admitted
  after its journey has passed in the real editor.
- **`magic-string` 1.5.3 and the two `@fontsource` packages 6.0.1** in the cockpit's
  lock. Every change of the cockpit is released with a complete run of its browser
  journeys. So 1.5.4, published on 29 December 2026 for the build tools alone, and
  6.0.2 of 30 December, which changes the style sheets of the fonts, move with the
  next cockpit change. So do `lru-cache` 11.6.9 and `entities` 9.0.1 of 1 January
  2027, which only the tests of the cockpit load.
- **`rpds-py` 2026.9.1** stands in the development lock beside the newest release. It
  serves Python 3.11, for which its makers publish nothing newer.
- **Old on purpose:** the lowest supported dependencies, two earlier releases of this
  package and the Wasmtime fixture. These locks test old versions.

## Reviewing generated reports

The development lock includes Syrupy. Three tests compare generated reports
with approved snapshots in `tests/__snapshots__`. The capability inventory
and guarantee register use small repositories with known inputs. They
check every line of the generated JSON and Markdown, including blank lines.
The conformance test reads the real registry and checks the published
status, invariant IDs and limitations for every boundary. The existing
freshness checks still compare the generated files with their sources.

```bash
python -m pytest --no-cov \
  tests/test_capability_manifest.py::test_main_update_branch \
  tests/test_guarantee_register.py::test_update_then_check_and_stale_outputs_are_refused \
  tests/test_invariant_conformance.py::test_update_is_atomic_and_makes_check_pass
```

Read the diff against the specification and the underlying evidence. If
a change is intentional, run the affected test alone with
`--snapshot-update`, inspect its `.ambr` diff and rerun the command above
without update mode. Commit the reviewed snapshot with the change that
requires it. CI only compares snapshots.

## Complete CI shards

The Linux planning job collects the modules for each interpreter and publishes
one immutable assignment per lane. It checks the assignment's complete module
union before publishing the worker matrix. Python 3.12 uses eleven shards
for the paired runtime and coverage passes. Each other interpreter uses eight.
The planner lists the 3.12 workers first and limits the matrix to 256 jobs.
Each worker checks its own pytest collection against the assigned lane and
records the plan digest with the results.

Each Python 3.12 Linux worker first runs its assigned tests with Typeguard
checking `synapse_channel`, including all collection items. The same plan,
host tools and random seed apply to the separate coverage run. Instrumentation
and unresolved type warnings fail the worker. Only the ordinary run supplies
timings and coverage. To reproduce the runtime checks for a module, use

```bash
python -m pytest tests/test_merkle.py --typeguard-packages=synapse_channel \
  --typeguard-collection-check-strategy=ALL_ITEMS --no-cov \
  -W error::typeguard.InstrumentationWarning -W error::typeguard.TypeHintWarning
```

Negative tests that deliberately violate an annotation must also verify
the domain response. For a synchronous call, `tests/invalid_arguments.py`
checks the exact sequence of module and argument names before letting the
application validate the input. A missing or additional violation fails the
test. Keep the scope to one call. Return type failures always propagate.

The planner schedules whole modules longest first onto the least-loaded worker.
Measured weights come from complete xunit1 JUnit reports from a qualified push to
main. A new module uses the median of the current measured set. With no usable
history the planner announces a deterministic even split. Malformed history fails
planning. If the slowest shard projects above 600 seconds of ordinary test
time, the planner reports a fitting shard count and the longest module. Setup
and the Typeguard pass add to the elapsed job time. The observed results
include candidate modules only for the current collection.

The worker records skipped collectors separately. JUnit must match those
zero-duration records. Only executed test cases contribute to the timing
history.
A JUnit case counts for the module that collected it. When its `file` is
the defining file of a class built elsewhere, such as a Hypothesis stateful
`TestCase`, its `classname` names that module; a case that neither places
fails the shard.

Every runner keeps the same native backends and interpreter-specific host
prerequisites. Shard zero also executes the explicit Linux metadata-refusal
follow-up; each interpreter runs it once.

The Python 3.12 shards also install four exact agent hosts, so that their
real-host tests run instead of skipping:

- Codex CLI: `npm ci --ignore-scripts` in `integrations/codex-cli` under Node
  26.15.1, with `SYNAPSE_TEST_CODEX_BIN` at its `node_modules/.bin/codex`;
- Pi: the same in `integrations/pi`, then `tools/sync_pi_dependency_pins.py`,
  with `SYNAPSE_TEST_PI_BIN` at its `node_modules/.bin/pi`;
- Claude Code 2.1.311: the same in `integrations/claude-code`, with a `claude`
  wrapper on `PATH`;
- OpenCode 1.18.32: the release archive, checked against its pinned SHA-256
  digests, with `OPENCODE_BIN` at the binary.

Without them a run skips those tests, for example "exact Codex 0.156.0 binary
unavailable", and leaves their lines unmeasured. To reproduce a shard's coverage
on another host, install the same hosts the way `.github/workflows/ci.yml` does
and set the same variables.

`tools.pytest_shard` records the complete inventory, selected IDs and actual
completed outcomes, bound to the source SHA, run, interpreter and configuration.
`tools/ci_shard_artifacts.py pack` refuses unsuccessful or incomplete receipts.
Only successful shards publish authoritative indexed artifacts. `test-complete`
requires every shard, verifies identical interpreter inventories and an exact
union without omissions or duplicates, combines actual Python 3.12 branch and
subprocess coverage, then applies the whole-package 99.94% threshold.
The union also counts one Windows part: `test-windows` runs, on hosted Windows,
the test files that exercise Windows-only lines (Win32 openers, process
accounting, the native queue), as one complete `tools.pytest_shard` receipt with
Python 3.12 coverage, and packs it with `pack --platform win32`. `test-complete`
names it with `--platform-coverage win32=DIRECTORY`; the `[tool.coverage.paths]`
aliases in `pyproject.toml` map its Windows checkout onto `src/synapse_channel`.
A named part that is missing, failed, foreign, from a newer attempt or altered
fails the gate; the threshold is the same with or without it. A test file joins
that list only when it passes on hosted Windows.
A shard has no individual coverage floor because it measures only its partition.
Missing, failed, skipped, duplicate, foreign or altered artifacts fail the gate.
A failed-job rerun keeps this run's successful shard artifacts and its original
plan. The aggregate accepts those earlier attempts from the same run
and still refuses a newer attempt, a different run, or an incomplete shard.
The required `ci` job includes the matrix, the Windows part and the complete-union gate.

Focused runner and artifact checks use the actual pytest, JUnit and coverage
entry points. The aggregate verifies each completed selection against the
published plan and qualifies the module durations. The workflow saves
the results of a successful main push under its run-and-attempt cache key.
Pull requests and manual runs can read main history. Hosted timing comparisons
include planning, setup and queue time.

The advisory cross-OS workflow plans the complete default macOS collection on a
native macOS runner, then assigns four shards from that plan.
`cross-os-filesystem (macos-latest)` checks the executed union and binds native
platform, interpreter, source, run, configuration and plan digest.
The selected Windows coverage files are collected and planned as a single native
shard. Its plan is published before tests start and reused on retries. Its JUnit
history is stored under its own profile.

`tests/test_ci_portable_shards.py` exercises real portable runner/artifact journeys
and the aggregate shell gate. Local Linux qualification does not certify native
macOS behaviour; a successful hosted macOS run is required for that result.

### The next CPython (`python-next`)

`.github/workflows/python-next.yml` runs the whole suite once a week, and on demand,
on the next CPython prerelease (now 3.16), in eight shards with the same system
packages and native session as `ci`. It is not a required check. It tests the newest
main commit that has a green `ci` run and compares each test with that run's 3.15
shards (`tools/python_next.py`, with outcomes from `tools/pytest_outcomes.py`):

- It **fails** when a test that ran failed on the prerelease but passed on 3.15 and
  in the control run described below, when a test module failed to import for any other reason than a missing
  dependency, or when a shard did not run to its end.
- It **reports, without failing**, every dependency of the hash lock that has no
  wheel for the prerelease yet, and every module or test that could not run without
  it, by name, and every test that passed on 3.15 but skipped itself on the
  prerelease. The lane adds no skip markers of its own.
- Each shard runs the failures that name no missing dependency once more: the
  **control run**, on 3.15, with the same packages installed and the same ones
  absent. A test that starts a program sees only that program's exit status, not the
  import that failed inside it. What fails in the control run too is listed by name
  as not run. A control run that did not end properly excuses nothing.

The lane replaces one locked package. CPython 3.16.0a3 has no
`asyncio.get_event_loop_policy`, which `pytest-asyncio` 1.5.0 calls before every
test, so the lane installs 2.0.0a1 from `requirements-python-next.txt`. A test asks
for the removal of that file as soon as the development lock holds a newer release.

This scope is the `python-next` row of `.github/ci-exception-ledger.json`. The row
expires at the prerelease's first release candidate: from then on the census step
fails until the row is renewed by a new decision or the lane moves into `ci`. A red
`python-next` run is a real interpreter difference and is fixed like any red run.

### Pinned container images (`image-pins`)

Every container image is pinned by digest. Dependabot renews the images of the
Dockerfiles in the folders that `.github/dependabot.yml` names, and no others: an image
in a workflow and a feature of the development container stay as they are.
`.github/workflows/image-pins.yml` therefore compares every pin with its tag once a week,
and on demand. It fails when a tag has moved on and the pinned image is more than 45 days
old or has no date, and when a registry does not answer for a pin. Renew the digest then,
and read what changed in the image. `python -m tools.check_image_pins` makes the same
comparison locally; run it before a release.

### Mutation testing (`mutation`)

Coverage shows that a test ran a line, not that it would notice a wrong one.
`.github/workflows/mutation.yml` therefore changes chosen modules once a week, and
on demand, one operator or constant at a time, and runs the tests that guard them.
A change that no test notices has survived.

`tools/mutation_targets.toml` names each module, its tests and a floor: the smallest
accepted share of noticed changes. A run fails below the floor. The floors are
measured values and only rise. A survivor that no test can notice, because the
program behaves the same, is explained in a comment beside its target. To measure
one module before a push:

```bash
python -m tools.mutation_gate --config tools/mutation_targets.toml --target auth
```

The gate measures the committed `HEAD` in a disposable worktree, so commit first.
The tests of one change may take 1.5 GiB of memory where the system has `prlimit`, as
Linux does. A change that lets a loop run without end then fails its test instead of
taking the memory of the machine.
A module joins the list when a silent error in it would admit, lose or falsify
something, and when its own tests run in seconds.

## Standards a change must meet

A session tests the package of its own checkout. When the interpreter would
import `synapse_channel` from somewhere else, such as a released wheel or an
editable install of another checkout, `tests/conftest.py` stops the session
and names both places. To test an installed package on purpose, name its
folder in `SYNAPSE_TESTED_PACKAGE`.

A test must close every file, socket and child process it opens. The pytest
settings in `pyproject.toml` turn `ResourceWarning` and
`pytest.PytestUnraisableExceptionWarning` into errors, so a leak fails the test
that caused it, locally and in every CI job. For warnings raised while tests
are collected and run, this is equivalent to passing
`-W error::ResourceWarning -W error::pytest.PytestUnraisableExceptionWarning`;
a command-line `-W` also covers warnings raised when the interpreter starts.
`tests/test_pytest_leak_warnings.py` proves the setting with a real leaking probe.

Linux CI checks that the sandbox CLI copies binary data between read-only and
writable directories with both Wasmtime APIs. The current development wheel
uses `fs_mutable`. A separate Python process loads Wasmtime 47.0.1 from the
test cache to exercise `DirPerms` and `FilePerms`. Prepare the second wheel
without changing your development environment and run both cases locally.

```bash
python -m pip install --require-hashes --no-deps --only-binary=:all: \
  -r .github/requirements/requirements-wasmtime-preopens.txt \
  --target .pytest_cache/wasmtime-preopens
python -m pytest tests/fixtures/wasmtime_preopens_linux.py
```

The CLI release compatibility tests run the complete published 0.48.0 and
0.99.27 hubs. Their missing exact-confirmation extension refuses a fresh manual
release without mutating the claim; legacy lock cleanup still works. Prepare
both hash-pinned wheels before running the focused tests:

```bash
python -m pip download --require-hashes --no-deps --only-binary=:all: \
  -r .github/requirements/requirements-legacy-release.txt \
  --dest .pytest_cache/legacy-release
python -m pip download --require-hashes --no-deps --only-binary=:all: \
  -r .github/requirements/requirements-release-admission.txt \
  --dest .pytest_cache/legacy-release
```

The test fixture verifies the wheel again and extracts it into a temporary
subprocess profile. It uses the existing dev dependencies and never installs
the old release over the candidate. For a preloaded wheel directory, set
`SYNAPSE_LEGACY_WHEEL_DIR`. A missing or altered wheel fails the test prerequisite;
it does not skip the journey. This historical protocol fixture is not a
deployment recommendation or a general minor-version compatibility guarantee.

The POSIX ownership tests for adapter files and for the OpenCode password file
also require `SYNAPSE_TEST_FOREIGN_OWNER_FILE`: a regular file owned by a
different UID, directly inside a safe directory owned by the test user. Its
contents are never opened or changed. Each test requires the exact leaf-owner
refusal; an earlier parent-directory refusal does not qualify. For focused
local runs, point this variable at an existing native fixture. A missing or
unsuitable fixture fails the prerequisite instead of skipping the case.

The Linux full-suite, macOS full-suite and OpenCode integration jobs prepare an
inert root-owned file in a new private runner-owned temporary directory through
`.github/actions/native-file-owner`. Only that CI setup changes the new file's
owner; tests never invoke privilege tools. Windows uses its separate DACL
qualification and does not borrow a POSIX UID result.

The explicit Linux metadata-refusal profile requires `libseccomp.so.2` and a
kernel that permits an unprivileged process to install a seccomp filter:

```bash
python -m pytest tests/fixtures/opencode/metadata_denial_linux.py
```

It confines only a disposable child process, where real `fchmod` calls return
`EPERM`. Both existing and absent configuration targets must survive the refused
publication, with no leaked descriptor or temporary file; the parent must still
publish successfully. Missing native capability fails this profile. The Linux
matrix and OpenCode integration jobs collect it explicitly; the Python 3.12
coverage lane appends its real subprocess coverage before uploading reports.
The filename keeps Linux kernel requirements out of default macOS and Windows
collection, without adding a conditional skip or claiming cross-platform proof.

The protected filesystem profile similarly requires a native 64-bit Linux
`x86_64` or `aarch64` userspace with `openat2`, procfs and inotify:

```bash
python -m pytest tests/fixtures/protected_paths_linux.py
```

It exercises actual kernel path resolution, mount and symlink refusal,
absent-leaf checks, descriptor cleanup and independent processes changing file
bytes, metadata or parent attachments. The former device-mismatch and
concurrent-inspection cases live here with native observations. Linux CI
collects the complete profile together with `tests` on every supported Python
version, preserving both default filename patterns and adding this profile:

```bash
python -m pytest tests -o 'python_files=test_*.py *_test.py protected_paths_linux.py'
```

Python 3.12 measures that combined population before evaluating its
coverage floor, so native implementation is included in the first report.
Missing native prerequisites fail this profile. Default collection retains
portable descriptor/input checks and
the existing POSIX platform guards; it does not collect these Linux-only cases
on macOS or Windows. The modeled architecture-refusal test proves only the
guard's rejection behaviour, while the explicit profile proves Linux behaviour.

Protected authority peer authentication requires Linux `SO_PEERCRED`. The
shared `requires_linux_peer_credentials` marker in
`tests/protected_write_socket_examples.py` enrolls only tests that require that
native credential backend, and its conditional guard is tracked in
`tests/test_coverage_exclusion_ledger.py`. Invalid-policy cases and signed TCP
status remain in every platform inventory.
`tests/test_protected_write_socket_platform.py` exercises actual unsupported-host
refusal before accept callbacks, tasks or listening sockets, and a real portable
Unix stream uses a short relative path beneath a deliberately long private
pytest directory. Only that POSIX asyncio stream case excludes Windows.
These checks use the actual host; Linux runs do not certify macOS or Windows.

Installation capture and sealed-byte custody have three dedicated Linux profiles:

```bash
python -m pytest tests/fixtures/protected_install_artifacts_linux.py
python -m pytest tests/fixtures/protected_installation_set_linux.py
python -m pytest tests/fixtures/protected_sealed_installation_linux.py
```

They read public root-owned OS configuration and executable files through their
actual descriptor ancestry. These files exercise artifact capture mechanics;
they are not a complete application installation or secret-provisioning fixture.
The sealing profile requires Linux `memfd_create` and file seals. Actual duplicated
descriptors, disposable readers, close-on-exec and a child file-size limit test
byte integrity, handover and cleanup. Tests never install accounts, alter OS files
or use real credentials. Missing native prerequisites fail these profiles.
Linux CI adds their exact filenames alongside `protected_paths_linux.py` to the
two default pytest filename patterns, measuring the complete native population
in the initial coverage invocation. Default collection keeps portable enrollment
and modeled unsupported-platform guards; those guards are not foreign-OS proof.

The cgroup, mount and process-subtree profiles require native Linux cgroup v2,
a working systemd user session, procfs and Bubblewrap user namespaces:

```bash
python -m pytest \
  tests/fixtures/protected_write_cgroup_controls_linux.py \
  tests/fixtures/protected_write_cgroup_parsing_linux.py \
  tests/fixtures/protected_write_kernel_boundary_linux.py \
  tests/fixtures/protected_write_kernel_capture_races_linux.py \
  tests/fixtures/protected_write_mount_attributes_linux.py \
  tests/fixtures/protected_write_mounts_linux.py \
  tests/fixtures/protected_write_subtree_linux.py \
  tests/fixtures/protected_write_subtree_membership_linux.py \
  tests/fixtures/protected_write_subtree_stop_linux.py
```

They capture real retained descriptors, migration controls and namespace mount
tables, and terminate only disposable owned process groups. Their transient user
services have bounded lifetimes and resource limits. The Linux matrix prepares
the runner's user bus and collects every profile in each indexed interpreter
inventory; Python 3.12 includes their coverage in the complete 99.94% union.
On disposable GitHub-hosted Linux runners, the native-session composite action
loads a Bubblewrap-only AppArmor profile admitting user namespaces while leaving
the global restriction unchanged. Before tests, a delegated unprivileged process
must demonstrate separate user, mount, PID and network namespaces, a private
procfs, a read-only root and a functioning isolated loopback. Missing capabilities
fail setup. The profile is an ephemeral CI prerequisite, not a host installation
recipe; the action refuses other environments.

Native subprocess coverage is appended only when that shard produced native
coverage files. A shard without such observations still requires its main
coverage database, successful shard receipt and output directory. The coverage
runner gives every native writer case a fresh SHA-256 node-ID directory before
fixture setup. Each selected case must supply its own valid branch coverage
file before any data is merged; extra observations from one case cannot replace
a missing observation from another. Unassigned or invalid files fail the merge.
The complete interpreter inventory and
99.94% union gate remain mandatory; an empty native directory does not represent
native qualification.
Missing prerequisites fail the profiles. Default collection retains both
portable filename patterns and excludes these explicitly named Linux profiles
on other operating systems. Successful observations do not certify a dedicated
installed authority, migration exclusion or recovery custody.

- **Tests.** Every new module, function, and branch ships with tests. Aggregate
  coverage stays at or above the 99.94% floor; a change must not lower it.
  [Checking the coverage figure](docs/coverage.md) shows how to read the
  measured figure of a CI run and how to measure it again.
- **Test taxonomy.** Reserve the `e2e` name and real-runtime CI mental
  model for journeys that exercise a live process path (CLI subprocess,
  hub socket, or `real_hub`). Documentation and design-doc guards use
  `pytest.mark.docs_contract` (see `tests/*_design_docs.py`). Do not name
  a docs-only guard `*_e2e_*`. CI prints an advisory inventory via
  `python tools/report_test_taxonomy.py` (counts only; never a red gate).
- **Coverage exclusions are ledgered.** Every `pragma: no cover` in `src/` and
  every conditional skip in `tests/` is enumerated with a justification class
  in `tests/test_coverage_exclusion_ledger.py`; the suite fails the moment the
  tree and the ledger disagree, so adding one is a deliberate, reviewed edit.
  The `coverage-exclusion-ledger` pre-commit hook runs that test whenever a
  commit changes a Python file under `src/` or `tests/`, so the disagreement is
  refused at the commit, not first in CI. The `package-shape` hook does the same
  for the table of string enums and for the size of the split MCP modules.
  Unconditional skips and xfails are not accepted.
- **Types.** `mypy` runs in strict mode and must pass with no new ignores.
  `pyright` is the second type checker: CI runs it in standard mode over `src/`
  with the settings in `[tool.pyright]`, at the version locked in
  `.github/pyright/package-lock.json`. Mark a `Protocol` method that returns a
  value with `@abstractmethod` and give it only a docstring; an `...` body would
  count as an uncovered line. An optional package that CI does not install has a
  stub in `typings/`.
- **Style.** Code is formatted with `ruff format` and linted with `ruff`
  (`E, F, I, B, UP, D` with the NumPy docstring convention). Public symbols carry
  NumPy-style docstrings.
- **Numbers from outside.** JSON admits an integer that no float can hold, and
  `float(value)` and `math.isfinite(value)` raise `OverflowError` for it. Read
  such a value with `finite_number` or `finite_float` of
  `synapse_channel.core.finite_numbers`; both answer `None`. A hook and the CI
  lint job run `python -m tools.check_number_reads`. It reads one function at a
  time and lists a call whose argument that function only checked to be a
  number. It does not see a second name for the value or a check in a caller.
- **Import contracts.** CI and local preflight use Import Linter to verify
  the Python runtime import graph. Run
  `PYTHONPATH=src lint-imports --no-cache --no-logo .importlinter` to check it
  directly. The core dependency hook also checks type-only imports and literal
  dynamic imports.
- **Release reproducibility.** The release build compares the wheel and source
  archive from two independent runners. The `release-reproducibility` artifact
  records their revision, file names and digests. A difference prevents signing
  and adds a diffoscope report from the comparison job. To compare two local
  outputs from `tools/build_release_payload.py`, run
  `bash tools/compare_release_payloads.sh CANONICAL REBUILT NEW_REPORT_DIRECTORY`.
- **Dead-code review.** The Python dead-code job uploads a Vulture report for
  `src/` and the scanned commit. Install the tool with
  `python -m pip install --require-hashes --only-binary=:all: --no-deps -r .github/requirements/requirements-vulture.txt`.
  Reproduce the report with `bash tools/run_vulture_report.sh NEW_REPORT_DIRECTORY`.
  Findings prompt review of call sites, dynamic dispatch, compatibility and
  tests. Record the disposition and evidence in the project's internal backlog
  before wiring a missing consumer or removing code. Scanner errors fail the job.
- **Python complexity.** Run `python -m tools.check_complexity_budget` with the
  locked development tools. Ruff measures every Python function under `src/`.
  A new function can score at most ten. Existing functions above ten have an
  exact ceiling in `tools/complexity_budget.toml`. When a score falls, lower its
  entry or remove it once the score reaches ten. Use
  `python -m tools.check_complexity_budget --report` to see the measured scores.
  The commit hook checks the proposed tree, and push CI checks each commit
  against its first parent.
- **Docstrings.** Every public module, class, function and method needs a
  numpy-convention docstring; Ruff's pydocstyle rules (`D`) refuse one
  without. Run `python -m tools.check_docstring_budget` for the second half:
  it counts pydoclint's findings per rule over `src/` with the options in
  `[tool.pydoclint]` and compares each count with
  `tools/docstring_budget.toml`. pydoclint checks that a docstring agrees with
  its signature: arguments and their types, returns, yields, raised exceptions
  and class attributes. A new finding fails. When you fix findings, lower the
  rule's ceiling to the new count in the same commit, and remove the entry at
  zero; the check fails until you do. The commit hook and the lint job run it.
- **Time limits in tests.** A wait for something that must happen takes
  `HANG_GUARD_SECONDS` from `tests/hang_guard.py`, which grows with the load of
  the host up to four minutes; the commands refuse a limit above five. A number
  of your own passes on an idle machine and fails sound code on a busy one.
  State one only where the time is what you test, or where the wait has to
  expire. `python -m tools.check_test_time_limits` counts the fixed limits that
  are left and compares them with `tools/test_time_limits.toml`; a new one
  fails, and a repair lowers the ceiling in the same commit. This holds for a
  loop with its own `deadline = time.monotonic() + …` or `clock() - started < …`
  too, for a loop over `range(…)` that pauses between two looks (use `until` or
  `read_until`), for a number that a waiting function of the tests has as its
  default or gets from a test, for one that any other call takes as
  `timeout=` or `…_timeout_seconds=`, and for an assertion that a measured time
  stayed below a number. Load only adds time: where a test has to show that
  something is quick, measure again until one attempt was. Add
  `--list process`, `--list wait`, `--list loop`, `--list elapsed`,
  `--list pauses`, `--list helper` or `--list keyword` to see them. The tests of all clients take `HANG_GUARD_MS` or `onThisHost(…)` from
  `clients/cockpit/test/hostTime.ts` for the same reason; `--list client` names
  the exceptions. The editor's integration tests are compiled on their own and
  have a copy of the rule in `clients/vscode/test/integration/hostTime.cts`.
- **Test order.** Indexed Linux and Windows runs randomise order within the
  existing shard assignments. CI logs the run-number seed and reuses it on
  retries. To reproduce an order in a dev environment, install
  `.github/requirements/requirements-random-order.txt` with
  `pip install --require-hashes --no-deps`, then add
  `--randomly-seed=<seed> --randomly-dont-reset-seed` to the pytest command.
- **Dependency declarations.** Run `deptry src` to compare Python runtime
  imports with project dependencies and extras. CI and preflight run the same
  check. Review each finding against its loader and installation profile before
  changing a declaration. The Deptry settings in `pyproject.toml` record the
  optional engines loaded at runtime and the operator-provided SQLCipher
  fallback.
- **Lowest direct dependencies.** The compatibility workflow builds the wheel
  once and tests it on Python 3.11 through 3.15 with the lowest compatible
  direct versions from the `all` and `a2a-grpc` extras. It runs the live Hub
  smoke and exercises the installed optional runtimes. For local replay,
  install `.github/requirements/requirements-lowest-dependencies.txt` with
  `pip install --require-hashes` in a separate tooling environment. The runner
  also needs the TSS2 development libraries, Software TPM and SoftHSM packages
  listed in the workflow. Invoke
  `tools/run_lowest_dependencies.sh WHEEL NEW_OUTPUT_DIR [PYTHON]`
  with a built wheel and an unused output path.
- **Shell scripts.** The CI lint job and local preflight run ShellCheck on all
  tracked `.sh`, `.bash` and `.zsh` files. Install ShellCheck to run the same
  check locally.
- **Container build recipes.** CI and local preflight run `tools/run_hadolint.sh`
  over the tracked Dockerfiles and Containerfiles, including the fuzz builder.
  Install Hadolint 2.20.0 to run the same check locally.
- **Bandit.** The hooks run it on the staged Python files. In `src` every
  finding stops the commit, in `clients`, `examples`, `integrations` and `tools`
  one of medium or high severity. The CI lint job reads the same trees whole.
  Run `pre-commit run bandit-package --all-files` and
  `pre-commit run bandit-programs --all-files` to read them whole here.
- **Configuration and Markdown.** The same pre-commit hooks run yamllint,
  Markdownlint and Taplo locally and on the tracked tree in CI. Run them on
  demand with `pre-commit run <hook> --all-files` using the IDs `yamllint`,
  `markdownlint` and `taplo`. The hooks report issues without rewriting files.
- **Documentation prose.** Vale checks the language in tracked Markdown.
  Run `pre-commit run vale --all-files` to check it before committing.
  The checked-in rules apply to prose, with code examples parsed separately.
- **Doctests.** An `Examples` section with `>>>` lines states real behaviour,
  including a refusal where the function has one. A module that gains one is
  listed in `tools/doctest_modules.txt`; `tests/test_doctest_modules.py` runs
  every listed example and fails when a module with an example is unlisted, and
  the CI lint job runs the list through `pytest --doctest-modules`.
- **Examples in `docs/`.** Every fenced `python` block carries, on the line
  directly above it, `<!-- example: runs -->` or
  `<!-- example: illustrates REASON -->`, where REASON is `live-hub`,
  `external-store`, `fragment` or `cli-subprocess`.
  `tests/test_docs_examples.py` runs each `runs` block in a fresh isolated
  interpreter, in an empty directory with its own home and no `SYN*` or
  `SYNAPSE*` variables, and requires exit 0. It compiles each other block,
  top-level `await` allowed, and requires every `synapse_channel` name it
  imports to exist. A `runs` block may not name a hub URI with a literal host,
  so it can never act on a hub running on your machine. An unclassified fence
  or an unknown comment fails the test.
- **`docs/llms.txt`.** The site's llmstxt.org index is generated from
  `mkdocs.yml` and the pages: `python tools/generate_llms_txt.py --update`. A
  page in `nav` needs an H1 followed by a prose paragraph whose first sentence
  says what the page is about. The pre-commit hook and the CI lint job run
  `--check`, which fails while the file is stale.
- **Public API breaks.** The CI lint job runs `tools/check_api_breaks.py`, which
  compares the package with the push's previous tip (or a pull request's base)
  through griffe. A removed public object, a removed or newly required
  parameter or a changed default passes only when a `changed` or `removed`
  news fragment in `changelog.d/` names the object's exact dotted path, with
  what a caller must change. The commit that prepares a release moves the
  fragments into the section of its version; the same text counts there until
  the version has its tag. Run it locally with
  `python tools/check_api_breaks.py --base origin/main`. It refuses to compare with
  another griffe than the one in the development lock, so put that environment
  first on `PATH`, for a push too.
- **Semgrep.** `tools/semgrep/synapse.yml` holds invariants the code keeps:
  no shell, no `eval`, no pickle-style loading, no switched-off TLS
  verification and the rest listed there. A new rule comes with `ruleid:` and
  `ok:` cases in `tests/semgrep/synapse.py`. A finding is fixed, never
  suppressed. `tools/run_semgrep.sh` runs the cases and then the scan, as the
  CI lint job does, with Semgrep installed from
  `.github/requirements/requirements-semgrep.txt` into its own environment. The
  lock carries repaired versions of two packages that Semgrep's metadata refuses
  (`semgrep-overrides.in` beside it), so install it with
  `pip install --no-deps --require-hashes`.
- **OSV-Scanner.** The CI lint job installs one pinned OSV-Scanner release
  (`tools/install_osv_scanner.py` checks the checksum document and the binary
  against two SHA-256 pins) and scans `pylock.toml`, the npm locks and every
  committed requirement profile (`tools/run_osv_scanner.sh`). A known
  vulnerability fails the job; the fix is a dependency update, never an ignore
  entry. It runs in CI only.
- **Dependency review.** Every pull request to `main` runs
  `actions/dependency-review-action`, pinned by commit, with
  `fail-on-severity: moderate`: a pull request that adds or upgrades a
  dependency with a known vulnerability of moderate severity or above fails.
  No licence list is applied. The workflow reads the repository's visibility
  first and fails while the repository is private, because a private
  repository has no dependency graph to review here; a green check therefore
  always means the review ran.
- **Lean proofs.** A change to `core/scoping.py` or `core/lifecycle.py` keeps
  `formal/lean` in step: `tests/test_lean_conformance.py` fails when the Python
  answers leave the model's, and the `formal` workflow fails when the model's
  answers change without `formal/lean/conformance.json` being regenerated
  (`lake exe conformance > conformance.json`). See
  [formal verification](docs/formal-verification.md).
- **Licensing.** Every new file carries the SPDX header block (see any existing
  file); `make reuse` must stay clean.
- **Single responsibility.** One module is one responsibility; split rather than
  grow a module that does two things.
- **No fabricated data.** Every benchmark number in the docs comes from a
  committed, runnable script under `benchmarks/` with results checked in.
- **Changelog.** A user-visible change adds one news fragment to
  [`changelog.d/`](changelog.d/README.md), named `+<slug>.<type>.md` with a
  Keep a Changelog type (`added`, `changed`, `deprecated`, `removed`, `fixed`,
  `security`). `python tools/check_changelog_fragments.py` checks every name and
  entry, as a commit hook and in CI; towncrier writes the fragments into
  `CHANGELOG.md` at a release.
- **Backward compatibility.** Current `0.x` releases do not promise backward
  compatibility across minor releases. A change to the wire protocol, a CLI
  flag's meaning, or a public function's signature states its compatibility
  impact in the commit or PR, updates its frozen contract, and adds changelog
  plus migration notes. A wire-incompatible change also bumps
  `WIRE_PROTOCOL_VERSION`. Starting with `1.0.0`, a breaking stable public
  Python API change requires a package major release. See
  [`docs/api-stability.md`](docs/api-stability.md).
- **Threat-model delta.** A change that touches authentication, ACLs, exposure
  guards, TLS, rate limiting, or the durable log states what it changes in the
  posture and updates [`SECURITY.md`](SECURITY.md) or
  [`docs/paranoid-mode.md`](docs/paranoid-mode.md) when a control's contract moves.

Five additional Linux profiles exercise durable protected execution:

```bash
python -m pytest \
  tests/fixtures/protected_write_descriptor_filter_linux.py \
  tests/fixtures/protected_write_sequence_linux.py \
  tests/fixtures/protected_write_execution_frontier_linux.py \
  tests/fixtures/protected_write_observation_effect_faults_linux.py \
  tests/fixtures/protected_write_observation_topology_faults_linux.py
```

The descriptor-filter profile requires native Linux x86-64, seccomp and procfs.
Irreversible filters run only in disposable children; real ancillary transfers,
thread synchronization, `pidfd_getfd` denial and inherited filters are checked. The counter profile
uses actual process/thread contention, restart, file replacement and child-only
file-size limits. A descriptor-specific libseccomp rule produces a real child-only
`fsync` refusal without substituting a syscall. Checksummed counter records reject real partial updates and
stored mixed carry bytes rather than issuing a reused sequence. The remaining profiles use real SQLite journals and native
`openat2` filesystem observations to reject incomplete or inconsistent execution
evidence. Their fixtures exercise storage mechanics, without certifying installed
writer isolation or quiescence. Missing native capabilities fail these profiles.
Linux CI collects all five exact filenames alongside the existing two default
filename patterns on Python 3.11–3.15; Python 3.12 includes their real subprocess
coverage. They are outside default macOS and Windows collection.

### Kernel-checked execution and authority IPC profiles

Three Linux profiles exercise the composed writer entry point and its actual
authority transport:

```bash
python -m pytest \
  tests/fixtures/protected_write_kernel_execution_linux.py \
  tests/fixtures/protected_write_filtered_status_ipc_linux.py \
  tests/fixtures/protected_write_prebegin_race_linux.py
```

They require Linux cgroup v2, procfs, `openat2`, Unix peer credentials and,
for the filtered writer, the Linux x86-64 seccomp backend. The composition
profile verifies refusal before a status request, execution consumption or
filesystem effect when root scope, evidence scope, root identity or the live
kernel boundary differs. The transport profiles use real processes, signed
WebSocket messages and durable authority state to observe enrollment revocation
and refuse a delayed begin after revocation. These component checks do not
certify a dedicated installed writer, revocation fencing or recovery custody.

Both Linux interpreter commands collect the exact profile filenames alongside
the existing inventory; Python 3.12 includes their actual subprocess coverage
in the complete 99.94% gate. Missing prerequisites fail the profiles.
Default macOS and Windows collection does not include these native profiles.

### Protected frontend control tests

The private protected frontend channel requires native Linux `SO_PEERCRED`.
Its portable policy, codec and authenticated-session tests remain collectable
on other platforms. Native cases reuse the existing peer-credential marker:

```bash
python -m pytest tests/test_protected_write_request_session.py
python -m pytest tests/test_protected_write_control_policy.py
python -m pytest tests/test_protected_write_control_wire.py
python -m pytest tests/test_protected_write_control_server.py
python -m pytest tests/test_protected_write_control_client.py
python -m pytest tests/test_protected_write_control_gateway.py
python -m pytest tests/test_protected_write_handler_binding.py
```

The gateway journeys spawn and reap an actual separate frontend process with
no authority key or journal argument. They exercise two external WebSocket
clients, all seven protected verbs, signed request/result binding, raw ambiguous
JSON, unsigned and ordinary-frame refusal, revocation and shared durable replay.
Native control tests check actual PID/UID/GID mismatch, foreign connection and
epoch selectors, sequence refusal, bounded reservations and partial-frame
deadlines. A separate native SQLite writer lock delays a real journal commit
while the tests cancel a client or close the control server. The server must
drain that admitted mutation before returning, with no automatic replay.

These are same-UID diagnostic processes with private temporary sockets, not
installed dedicated identities. They create no host accounts, production
listeners or replacement actors, and do not prove isolated signer custody or
the supervisor's prior-actor termination gate.

### Known-state recovery profiles

The recovery handler's authenticated loopback and key-conflict journeys use
`tests/test_protected_write_recover_handler.py` and
`tests/test_protected_write_recover_conflict.py`. Six additional Linux profiles
exercise real native observations and immutable storage:

```bash
python -m pytest \
  tests/fixtures/protected_write_recovery_snapshot_linux.py \
  tests/fixtures/protected_write_recovery_evidence_linux.py \
  tests/fixtures/protected_write_recovery_candidate_linux.py \
  tests/fixtures/protected_write_recovery_admission_inputs_linux.py \
  tests/fixtures/protected_write_recovery_topology_faults_linux.py \
  tests/fixtures/protected_write_recovery_escaped_descriptor_linux.py
```

They require native Linux `openat2`, procfs and the current descriptor backend.
The descriptor-transfer profile additionally requires Linux x86-64 seccomp,
cgroup v2 and a working systemd user session. It owns a transient resource-bounded
service and two disposable processes, comparing a real blocked transfer with an
outside descriptor holder that remains able to alter the file after the writer
group is killed. Its cleanup terminates and reaps every owned child. An empty
group and a frozen packet do not prove current filesystem custody.

Both complete Linux interpreter inventories include all six exact filenames
alongside the two existing default patterns and all earlier native profiles.
Python 3.12 includes their actual subprocess coverage in the complete
99.94% gate. Missing prerequisites fail; these profiles add no conditional skips
and stay outside default macOS/Windows collection. Passing component journeys
qualify observation, binding and refusal mechanics, not an installed recovery
service or separate-principal writer isolation.

### Finite Linux runtime qualification

`python -m tools.protected_runtime_probe.prepare --help` describes ordinary-user
packet preparation. It freezes the current source, WebSockets 17.4 dependency,
licences and native inputs with exact byte pins. Review the manifest and
bootstrap hashes independently before considering an execution attempt.

Licence inputs must be regular files within the capsule's per-file byte bound.
Capture rejects symlinks at the licence file or its immediate parent, and rejects
nonregular files before staging. Stable ordinary cache hardlinks remain supported.

The printed command is **guest-side only** and contains no `sudo`. It requires
one independently reviewed disposable Linux guest with one virtual CPU. The
manifest binds a new UUID for that attempt. Before creating backing, accounts,
mounts or cgroups, the pinned bootstrap checks that exact native DMI UUID, the
hypervisor CPU flag and the complete initial-user-namespace UID mapping. A
mapped-root user namespace or an ordinary host refuses before setup. A packet
or a successful identity check grants no launch authority; the complete guest
launcher, readonly seed, private disks, evidence return and resource envelope
must also pass independent review.

All four dedicated accounts, `/opt` directories, mounts, cgroups and run backing
exist **inside that guest only**. Its private disk supplies the guest mount
`/media/anulum/GOTM`; this path is never a host share. Guest poweroff ends active
processes, mounts and cgroups. Account metadata and retained backing remain in
the held guest disk. Host artifacts are the disk, readonly seed and returned raw
evidence and logs. Keep them until owner-authorized retirement; no automatic
deletion or workstation account, `/opt`, mount or cgroup change is part of this
workflow. Failed cleanup remains a hold requiring inspection.

If a readonly remount and its subsequent detachment both fail, the bind can
remain writable until guest shutdown. Both failures remain in the exception
chain. Treat that view as unqualified: do not start the controller from it, and
retain the guest disk and failure logs for inspection.

The default packet is explicitly a **host-tools prerequisite** profile. The
captured-runtime profile additionally requires all four inputs:
`--runtime-image`, `--runtime-manifest`, `--runtime-sha256` and
`--dependency-wheel`. They identify an independently pinned complete native
runtime and its original WebSockets wheel. Every native object must match the
observed import closure and its system-package or original-wheel provenance;
a missing captured executable never falls back to host Python.

To record that captured profile, also supply both `--instrumentation-root`
and `--instrumentation-wheel`. The root names the `coverage` package inside a
complete original Coverage 7.17.0 wheel tree. The preparer verifies its full
RECORD, native tracer, licences and source bindings and adds the explicit
`--instrumentation` selector to the operator command. It records six process
contexts: controller, namespace wrapper, authority, client, operator and writer.
Recording tightens the controller's `RLIMIT_FSIZE` soft and hard limits to at
most 16 MiB; every role child inherits that bound. The report records the actual
controller limits. The authority also uses a SIGTERM graceful stop only in this
instrumented profile. EFBIG and SIGXFSZ are graded as instrumentation **ERROR**,
with no product-result claim. These resource and shutdown differences must stay
with exported evidence; they are not an uninstrumented performance comparison.

Each process serializes only its own in-memory branch data into its enrolled
output. The parent seals raw datasets only after successful producer exits and
quiescence; privileged code never parses a child's SQLite database.
Failed collection is terminal. Inspect failure-retention metadata before closing
the campaign. Closing invalidates every resource accessor before cleanup starts,
including when saving fails, and repeated closure does not touch reused descriptors.

Use `python -m tools.protected_runtime_probe.instrumentation_analysis --help`
for ordinary-user analysis of the exact report, capsule, sealed dataset copies
and byte-identical current source. Analysis checks every association before
parsing private working copies and refuses an existing output directory. It
preserves the original sealed inputs and reports registered files separately
from files with executed arcs. Bootstrap admission, readonly recapture,
collector startup and final sealing/publication are explicitly unmeasured.

Two ledgered pragma sites in the fixed child launcher cover three source lines:
the collector context header, its nested call, and the unreachable normal return.
The header is executed; excluding the block is necessary to cover the call at
the collector transition. Tests pin both fixed target exits and their exact
choices, and verify real target recording and exit propagation through the final
save. Scoped coverage reports retain these exclusions explicitly.

Store analysis inputs under a private (`0700`) directory. Each sealed dataset
copy must have mode `0444`, including copies extracted from an evidence archive.
Adjust only the copies' permissions; preserve their bytes and the original
archive.

These results qualify finite prerequisite and recording mechanics. They do not
install a service or writer, issue a protected-operation grant, certify recovery
or revocation fencing, establish whole-runtime acceptance or replace performance
evidence. Run the owning `tests/test_protected_runtime_probe_*.py` tests for
ordinary API, CLI and refusal contracts; successful ordinary tests alone do not
establish dedicated host-role isolation.

The [qualification evidence contract](docs/coordination-spec.md#finite-runtime-qualification-evidence)
keeps host prerequisites, captured runtime, instrumented execution, ordinary
analysis and portable observations separate. In particular, the complete
application coverage gate does not qualify the probe tools' coverage, and
source-bound observations cannot be transferred to changed source or another
platform. The [security policy](SECURITY.md#threat-model-and-posture) also states
the trusted writer's symmetric authority-key boundary.

The ordinary role-boundary tests use private account files and single-UID user
namespaces; they do not create host accounts. Setting `SYNAPSE_TEST_COVERAGE_DIR`
to an existing writable directory records both real fixture CLI entries and
their credential API calls, including the account-free child's separate mount
root. Each database has adjacent source hashes for its actual namespace paths.
This diagnostic measurement preserves the original isolation flags and kernel
refusals; it does not replace a run without measurement or the separate guest
qualification above.

The existing Windows security-floor job and macOS shard zero also publish
source-bound portability observations after their measured tests succeed.
Artifact names include the exact commit, run ID, attempt and platform. Each
contains raw branch data, collection configuration, source hashes and a manifest
with the actual OS, Python and Coverage versions. Sources must match committed
Git blobs before and after collection. Windows checkout preserves those bytes
without line-ending conversion. Consumers must verify the successful producer
job and exact invocation before mapping source-identical filenames. These
observations do not certify native isolation or whole-scope coverage.

### Changes to `core/*`

The `core/` modules sit on the request, authentication, and durability hot paths,
so a change there carries extra weight. State in the commit or PR which invariant
the change preserves — no overlapping claims, no ACL bypass, no unauthenticated
mutation, replay idempotency, no lost durability — and add the test that pins it.
When a hot-path module (`hub.py`, `state.py`, `message_auth.py`, `persistence.py`)
grows a second responsibility, prefer extracting a new module over widening it.

### Starting child processes

A child process starts only through `synapse_channel.core.process_launch`.

- It takes an argument vector, never a shell.
- It resolves the executable on the `PATH` of the environment the child gets.
- It closes standard input unless the caller passes input or `INHERIT`.
- A non-interactive `run` needs a finite timeout; `run_interactive` is the one
  launch that keeps the terminal without a timeout.
- It re-exports the standard `subprocess` types, so no other module needs to
  import `subprocess`.

`tests/test_process_launch_guard.py` scans `src/` for every way to start a
process: `subprocess`, `asyncio.subprocess` and `pty` imports, the asyncio and
event-loop launchers, the `os` exec, spawn, `system` and `popen` families, and
dynamic imports. It compares the result with an exact list. Modules still
migrating are listed in `MIGRATING`; a change that moves one removes it there in
the same commit. The same test pins, per file, every line of `src/` and `tools/`
that silences Bandit.

A tool that reads a public source uses `tools/https_fetch.py`: HTTPS alone, a size
limit, and no redirect to another host. Its test serves the fixed address with
`tests/https_site_support.py`, so the real command runs unchanged.

### JSON readers

Use `core.protocol.loads_bounded` for incoming frames and
`core.protocol.loads_document` for documents, including local files,
database rows and JSON recovered from canonical bytes. The document
reader accepts the same decoder options as `json.loads`. A narrower
limit still applies when a format requires it. Exercise the real reader
at its limit and one level above it, including the refusal path.

`tests/test_json_decode_guard.py` checks the source tree for direct
decoder references. The isolated regex worker runs with only the Python
standard library. Its one input is the parent process's three-level
request, whose shape the same test checks.

### Structure budget

A long module is not a defect while it holds one responsibility. What points at
a second one is counted from the syntax tree for `src/synapse_channel` and
`tools`: constructor parameters, attributes set in `__init__`, objects a
constructor builds, function length and branches, internal imports of a module,
and access to another object's private members. Units above a threshold are
listed with their exact figure in `tools/structure_budget.toml`.

Known initialisation attributes are also counted through calls to methods of the same
class, starting at `__init__`. The transitive union includes conditional helpers,
recursive calls, assignment forms and literal attribute setters. Moving an
assignment into a helper therefore does not reduce that figure. The original
direct-constructor count remains a separate historical indicator. Calls whose
effects cannot be resolved from the class source are printed as
`initialisation unresolved`; they require source review and do not establish
that the call assigns no attributes. The numeric figure is a known lower bound
when such flags are present; source review must account for those effects.

Schema 2 introduces this indicator without changing the original measures.
When comparing with a schema-1 baseline, its initialisation figures come from
the exact parent commit's Python blobs, measured with the current algorithm.
They never come from the candidate working tree. A listed figure cannot grow
during the migration, and the schema cannot subsequently be downgraded.

Schema 3 adds `[allowed_private_access.modules]`, mapping a repository-relative
module path to the `owner._attr` private accesses permitted in that module
alone. A module-scoped allowance is refused when its module path does not exist
within the measured roots (`allowed_module_missing`) or when a listed name is
not used in that module (`stale_allowed_private`), and using that name in any
other module still counts as unlisted private access. Adding a module or a new
name for a module against the baseline is refused (`allowed_list_grown`) unless
a `measure = "configuration"` `[[exceptions]]` entry names it with unit key
`"<module path>::<name>"`; removing the module-scoped entry while keeping that
exception is refused as `exception_unused`. A schema-1 or schema-2 ledger
cannot declare `[allowed_private_access.modules]`, a schema-2 baseline loads
cleanly against schema 3, and downgrading from schema 3 is refused as
`schema_downgrade`.

The syntactic gate does not establish that a module has one responsibility.
Review growth at the change boundary: name the component that owns the behaviour
and check whether the module, function or class still does one thing. The
300-line module, 50-line function and 10-method class guidelines trigger that
review. A compatibility facade may retain existing entry points while the
owning component holds their implementation; new behaviour belongs with its
owner. Splitting a file or adding forwarding methods alone does not demonstrate
that responsibility has been separated.

```bash
python -m tools.check_structure_budget --check --baseline HEAD    # pre-commit runs this
python -m tools.check_structure_budget --update --baseline HEAD   # after shortening a listed unit
python -m tools.check_structure_budget --report --baseline HEAD   # before and after figures
python -m tools.check_structure_budget --check --walk-from BEFORE --to SHA   # CI on push
```

On a push, CI judges every first-parent commit after the ref's previous tip
against its own parent, so a ceiling raised by an earlier commit of a
fast-forward push is caught even when the tip keeps it. A rewritten history (a
previous tip that is not an ancestor), a range Git cannot list and a push of
more than 100 commits are refused, the last naming the command to run by hand;
a pull request is judged against its base.

A listed figure may only fall, and the ledger is lowered in the same commit. A
new unit above a threshold is refused: split it by responsibility. Moving a
listed unit unchanged is recorded as a `[[moves]]` entry for that one commit. An
`[[exceptions]]` entry with a reason, an owner and a review date is the only way
to accept a unit above a threshold outside the ledger; it fails the check once
its date has passed. Configuration exceptions also expire after their accepted
values enter the baseline, and a threshold cannot exceed its recorded allowance.
A measured root may be added but cannot be removed from the baseline's scope;
otherwise unmeasured source growth could bypass the guard. Both `--check` and
`--update` refuse these changes before the ledger is written.

## Pull requests

1. Branch from `main`.
2. Make the change with tests and docs in the same commit sequence.
3. Run the scoped lint, type and behavioural checks for the change and require
   the applicable hosted CI gates. Reserve an exhaustive local preflight only
   when the task explicitly has resources for it.
4. Open a pull request describing the change, the rationale, and how it was
   verified. Link any related issue.

The wire protocol and coordination model are described in
[`ARCHITECTURE.md`](ARCHITECTURE.md) and [`TEAM_PROTOCOL.md`](TEAM_PROTOCOL.md);
read those before changing message types or the hub state machine.

## Releasing

Cutting a release is owner-gated and runs the mandatory release gate:

1. **Bump** the version across every carrier — `pyproject.toml`,
   `src/synapse_channel/__init__.py`, `CITATION.cff`, `.zenodo.json`,
   `codemeta.json`, `server.json`, and the `README.md` citation — until
   `python tools/check_version_sync.py` reports a single in-sync version;
   regenerate the capability snapshot, and build the `CHANGELOG.md` `[X.Y.Z]`
   section from the news fragments with
   `towncrier build --version X.Y.Z --date YYYY-MM-DD --yes` (then add the
   release's summary paragraph above its first heading), until
   `python tools/check_changelog_fragments.py --release X.Y.Z` passes. Land the
   bump on a CI-green base.
2. **Gate.** Run the seven-phase release certification (code hygiene, security
   `0/0/0`, metadata and version-consistency, git hygiene, build plus clean-env
   install smoke, release mechanics, post-tag plan). For this public repository
   the heavy phases are the push-then-CI matrix at the exact head SHA, and the GO
   report cites CI-green there. The report also names the newest `docker` run: its
   summary must list no serious finding of the image that nobody has assessed. Add
   the missing statements to `.github/container-vex.openvex.json` first, each with
   what keeps it true. Any blocker is a NO-GO.
3. **Tag.** Only after the GO report, a distinct-terminal second eye, and the
   owner's explicit publish-go, cut a **signed** tag at the exact release
   commit: `git tag -s vX.Y.Z <commit>` (see [Signed tags](#signed-tags)). Pushing
   the tag runs the OIDC trusted-publish to PyPI, which is **irreversible**.
   The `release` workflow then starts `docker`, `docs` and `mcp-registry` for the tag
   by itself; do not start them by hand.
4. **Verify** post-tag: the PyPI version is live with `yanked=false`, the
   published wheel and sdist SHA-256 digests match the build provenance (the
   release workflow prints them in the GitHub Release notes), and the tag
   dereferences to the exact release commit.
5. **Adopt.** Move every hub, client and waiter that the project runs itself to the
   verified release at once, and check them as described in
   [Verifying a local upgrade](docs/deployment.md#verifying-a-local-upgrade). A
   running hub, waiter or bridge keeps the former version until it restarts, so
   compare the version of each process, not only of the installed package.

### Signed tags

Every release tag since `v0.99.51` carries an SSH signature, and the release build
refuses a tag without one. Its first job verifies the tag with the signers that
`main` lists in `.github/allowed_signers`, before anything is built or published.

Sign with the key you already push with. Set it for this repository alone, so that
no other repository on the machine begins to sign with it:

```bash
git config --local gpg.format ssh
git config --local user.signingkey ~/.ssh/id_ed25519.pub
```

Register that public key on GitHub as a **Signing Key** (Settings → SSH and GPG
keys → New SSH key → key type *Signing Key*), and add it to
`.github/allowed_signers` on `main` before the first tag it signs. Then cut the tag
with `-s` and verify it with the repository's own signers:

```bash
git tag -s vX.Y.Z <commit>
git -c gpg.ssh.allowedSignersFile=.github/allowed_signers verify-tag vX.Y.Z
```

The file gives each key the time window in which it signed. When a key is replaced,
end its window and keep its line, so the older tags still verify. When a key is
compromised, remove its line.
