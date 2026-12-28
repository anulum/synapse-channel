# Installation

SYNAPSE CHANNEL requires Python 3.11 or newer.

## Minimum supported dependencies

We review minimum versions at each release using the support windows in
Scientific Python [SPEC 0](https://scientific-python.org/specs/spec-0000/).
Review a Python minor three years after its first release and a core dependency
two years after its first feature release. Check upstream security support,
available distributions and the impact on deployed hubs before retiring a
version.

We retain CPython 3.11 and 3.12 and `websockets` 13.0 beyond those review
windows for existing deployments. The package declares `requires-python >=3.11`
and `websockets>=13.0`. CI tests CPython 3.11 through 3.15. On each minor the
`lowest-direct` job in `websockets-compatibility.yml` installs the wheel with
the lowest compatible direct dependencies and exercises the hub and clients.
It also runs the WebAssembly execution tests, including binary file transfer
between granted directories and receipt reporting for interrupted tools.
The optional extras have their own lower bounds in `pyproject.toml`.

Revisit those exceptions at each release. A change to a minimum version must
update the package metadata, dependency locks, CI matrix and release notes
together. Verify the installed wheel at the proposed minimum before raising it.

## From PyPI

```bash
pip install synapse-channel
```

For the `synapse` command on your `PATH` as an isolated CLI, use
[pipx](https://pipx.pypa.io/):

```bash
pipx install synapse-channel
```

## From source

```bash
git clone https://github.com/anulum/synapse-channel
cd synapse-channel
python -m venv .venv
. .venv/bin/activate
pip install -e .
```

This installs the `synapse` console command and the `synapse_channel` package.

## Published-wheel integrity

The release workflow defines a gate that installs the exact built wheel in a clean environment
before publication. It compares the installed console-script metadata with
`pyproject.toml`, requires every generated wrapper, loads every declared
callable, and refuses any `synapse_channel` module that resolves outside the
clean environment's site-packages tree. This covers all 13 commands, including
the short `syn`, `syn-*`, `synapse`, and `synapse-channel` entry points; checking
only `synapse --help` would not detect an omitted alias module. The workflow
definition alone is not an executed qualification: retain the exact wheel
digest and successful matching run before claiming that artifact passed.

## Optional extras

| Extra | Adds |
| --- | --- |
| `dev` | The development toolchain (ruff, mypy, pytest, pre-commit). |
| `benchmark` | `tiktoken`, for real token counts in the relay benchmark. |
| `docs` | The documentation-site toolchain (MkDocs Material, mkdocstrings). |
| `wasm` | Wasmtime for the explicitly invoked capability-limited sandbox. |
| `otel` | The OpenTelemetry SDK + OTLP/HTTP exporters, for `synapse causality otel --endpoint` and `synapse fleet-scorecard --endpoint`. |
| `mcp` | MCP stdio server/client dependencies and cryptographic helpers. |
| `a2a-grpc` | gRPC runtime for the default-off `a2a-serve --grpc-port` sibling. |
| `semantic` | Local tree-sitter runtime and Python, JavaScript/JSX, TypeScript/TSX, Rust, Go, Java, C#, and Ruby grammar wheels for function-level Git-diff claims. |
| `encryption` | Software cryptography for encrypted channels, identities, cards, and envelopes. |
| `sqlcipher` | SQLCipher wheel for an explicitly keyed live event store. |
| `pkcs11` | PKCS #11 key-provider adapter. |
| `tpm2` | TPM2 key-provider adapter; source builds require the platform TSS2 headers. |
| `cloud-hsm` | Boto3-backed cloud-HSM wrapping adapters. |
| `all` | Aggregate runtime extras; it excludes contributor-only `dev`, `docs`, and `benchmark`. |

The `docs` extra builds the full API reference with mkdocstrings.
Use Python 3.11.5 or newer for this extra. It requires
[`pymdown-extensions` 14.1](https://pypi.org/project/pymdown-extensions/14.1/)
or newer because earlier releases could stall while processing Markdown.
See the [upstream advisories](https://github.com/facelessuser/pymdown-extensions/security/advisories).
Installing the package without this extra still supports Python 3.11.0.

Install one or more with, for example:

```bash
pip install -e ".[dev,benchmark]"
```

For offline-capable semantic diff inference after installation:

```bash
pip install 'synapse-channel[semantic]'
python tools/semantic_diff_claims.py --base main --check
```

The grammar wheels are installed up front. Claim resolution never downloads a
parser at runtime.

## Usage profiles and activation

The base package is the default. Profiles are measurable discovery and
installation envelopes, not global switches: commands remain discoverable,
and no optional process or trust boundary activates merely because its
dependency is installed.

| Profile | Install boundary | Activate | Deactivate |
|---|---|---|---|
| `first-use` | `pip install synapse-channel` | Run install → `doctor` → self-contained `demo` | The demo stops its temporary hub; remove the chosen evidence directory if unwanted. |
| `core` | `pip install synapse-channel` | Start only the exact hub, waiter, or dashboard selected by the operator | Stop that exact process or user unit; there is no global profile state. |
| `adapters` | Select only from `mcp`, `a2a-grpc`, `otel`, `semantic`, `wasm` | Launch the selected adapter or pass its explicit endpoint/semantic flag | Stop its process, remove its host launch entry, or omit the opt-in flag. |
| `governance` | Select only the required software or hardware backend extra | Pass the documented policy, key, trust, or storage option | Remove it only through that feature's migration and custody procedure. |
| `labs` | Select `benchmark` or `wasm` when required | Invoke the experimental command explicitly | Stop that invocation; no lab runs implicitly in the background. |
| `all` | `pip install 'synapse-channel[all]'` | Invoke only intended capabilities | Use a clean base-only environment and stop explicitly launched processes. |

Inspect the exact command set, extras, and activation/deactivation text from the
installed package:

```bash
synapse commands --profile first-use --json
synapse commands --profile adapters
```

The first-use payload is regression-bound to three concepts and three shell
commands, below the public limit of eight, with no optional extra and no
implicitly started persistent service.

For a contributor checkout, the local `.venv` should mirror the declared
development, documentation, and benchmark extras.

The product and contributor toolchain require Python 3.11 or newer. CI runs
security and audit tools on Python 3.15 and tests the product on Python
3.11, 3.12, 3.13, 3.14 and 3.15. The development lock retains platform and interpreter
markers for these supported profiles; the drift checker evaluates them for
the active Python, platform and requested extra.

Python 3.10 reached end of life on 1 October 2026. Before upgrading, install
a supported interpreter and recreate the virtual environment or use
`pipx reinstall synapse-channel --python python3.11` for a pipx installation.
Keep the hub database, signing keys and configuration at their existing paths;
changing the interpreter does not migrate or reset durable coordination state.

Verify the environment before running larger local gates:

```bash
.venv/bin/python tools/check_dev_dependency_drift.py --check
.venv/bin/python tools/audit_dependency_tooling.py --check
```

`audit_dependency_tooling.py` is an offline maintenance audit. It checks that
the local preflight script still includes ruff, mypy, pytest, Bandit, MkDocs,
pip-audit, dependency drift, and this audit; that workflow actions are pinned to
full commit SHAs; that Dependabot watches GitHub Actions, Python, and Docker;
and that PyPI publish/download tracking surfaces remain wired.

## Verifying

```bash
synapse --version
synapse doctor
```

## Fastest safe trial path

Use one self-contained path before changing a real checkout:

```bash
python -m pip install synapse-channel
synapse doctor
synapse demo --output ./synapse-golden-demo
```

The demo starts and stops its own local hub, uses a disposable committed Git
repository, proves separate claims and overlapping-claim refusal, denies a
mutation before handoff, permits it after handoff, and writes an observed
verification receipt plus a static dashboard. It needs no persistent hub,
provider CLI, Git hook, MCP host, or A2A bridge. The same exact three-command
block is regression-bound across the README, quick start, CLI reference, and
this installation guide, and its `synapse demo` command is exercised as a real
subprocess.

After that proof passes, use `synapse fleet-init --fix` to prepare a persistent
local workspace, hub, and waiter, then run `synapse git-init --name
trial-agent` inside the real repository before an agent edits it. Optional A2A
interoperability is a follow-on in the [A2A bridge guide](a2a-conformance.md); it is not a
prerequisite for first coordination value.

## Staying up to date

`synapse --version` is network-silent by default. If you want it to check PyPI
for newer releases, opt in explicitly:

```bash
SYNAPSE_UPDATE_CHECK=1 synapse --version
```

The opt-in check reuses a successful cached result for 24 hours and appends a
one-line notice when its known version is newer. An absent or stale cache can
cause a fetch on each invocation:

```text
synapse-channel 0.31.0
  → 0.32.0 is available (you have 0.31.0): pipx upgrade synapse-channel
    (unset SYNAPSE_UPDATE_CHECK or set SYNAPSE_NO_UPDATE_CHECK=1 to silence)
```

The opt-in check runs synchronously and can delay `--version`. It fetches
release metadata over HTTPS with an 8 MiB response limit and a two-second
socket timeout. DNS and total command time have no hard deadline. A failed
fetch may use a stale cached version while offline.
The check is disabled unless `SYNAPSE_UPDATE_CHECK` is nonempty; a nonempty
`SYNAPSE_NO_UPDATE_CHECK` suppresses it. Releases are
published on the [GitHub releases](https://github.com/anulum/synapse-channel/releases)
page with notes from the changelog — watch the repository (**Watch → Custom →
Releases**) to be notified of every update.
