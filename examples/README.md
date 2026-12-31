<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# Examples

Runnable, self-contained demos. Each one starts its own hub, so
nothing needs to be running first. After installing the package, the source-checkout-free
first 60 seconds path is:

```bash
python -m pip install synapse-channel
synapse doctor
synapse demo
synapse quickstart-coding
```

The installed demo succeeds when it prints:

```text
success: coordination demo completed
```

Its `CLAUDE` and `CODEX` names are scripted in-process `SynapseAgent` labels;
the installed demo launches no provider CLI and spends no model turn.

`synapse quickstart-coding` creates a temporary coding-agents workspace, runs it,
removes the temporary workspace after success, and prints `success: coding fleet
demo completed`.

From a source checkout, the same demo code is also available as scripts:

```bash
python examples/coordination_demo.py
python examples/llm_team_demo.py
python examples/four_steps.py
```

To generate the same coding-agents demo as an editable workspace after install:

```bash
synapse new coding-fleet ./demo-fleet
cd ./demo-fleet
python run_demo.py
```

## `coordination_demo.py`

A narrated walk through the coordination plane: a planner declares a plan on the
blackboard, a dependent task stays blocked, a worker claims a file scope, an
overlapping claim is refused, the plan task finishes so the dependent unblocks,
and the task is handed off — all against a live hub. Expected output:

```text
• Two agents are online: PLANNER and WORKER.
• PLANNER declared BUILD and TEST (TEST depends on BUILD).
• Board ready set: ['BUILD']  (TEST waits on BUILD)
• WORKER claimed BUILD with a file scope over src/.
• PLANNER's overlapping claim on src/app.py was refused: ...
• WORKER finished BUILD (checkpoint saved); board ready set: ['TEST']
• WORKER handed TEST off to PLANNER with no release/re-claim gap.
```

## `llm_team_demo.py`

Ask an on-channel model worker a question and print its reply. It uses a local
Ollama model when one is reachable (a real answer) and falls back to the
deterministic offline backend otherwise. The selected host still needs the
documented dependencies and local socket/runtime support.

## `coding_agents_demo.py`

Two agents edit one repository in parallel: one leases the API source, the other
the tests; the hub refuses the overlapping live claim, the configured mutation
guard's provider-neutral check refuses an unclaimed covered mutation, and the first messages the second
directly when the API is ready. This is the worked version of the
[parallel coding agents recipe](../docs/recipes.md).

## `four_steps.py`

What an approval needs and what a signed record proves, on an empty private hub with
the installed program only. Signing needs the extra `encryption`
(`pip install 'synapse-channel[encryption]'`). The script shows: an author's own verdict carries no approval, a named author
cannot approve, a version that nobody reviewed cannot be approved, and one changed word
in the signed record is found. Two limits run as well. The hub compares names, so the
same party passes under a second name. An event missing in the middle of a journal is
refused, but its keeper can leave out the newest events before signing. The script ends
with `success: four steps completed`, and with exit status 1 when any answer differs
from its description. See [verdicts](../docs/verdicts.md) and the
[evidence bundle](../docs/evidence-bundle.md).

## `integrator_adapter.py`

One file write carried through the six steps of the
[integrator contract](../docs/integrator-contract.md): the worker registers and
claims the task, `run_worker_session` starts `integrator_provider.py`, which
declares its `SYN_OPERATION_ID` before writing, a separate checker granted
`operation-evidence` publishes the outcome report and a file verification, the
worker releases the claim, and the report is read again as an inquiry would. It
prints `success: integrator adapter completed`. Its `run_adapter(uri, workdir)`
coroutine is what `tests/test_integrator_contract.py` drives; it imports only
the names the contract pins, plus the in-process hub it serves.

Each demo with an in-process hub exposes a `run_demo(port, ...)` coroutine that the
test-suite drives; `four_steps.py` is run as a whole. So maintained tests can
qualify their exact source/runtime profiles; they do not qualify every future version or native provider host.
