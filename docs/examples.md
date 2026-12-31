<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# Examples

Self-contained, runnable demos live in the `examples/` directory. Each one
starts its own hub, so nothing needs to be running first:

```bash
python -m pip install synapse-channel
synapse doctor
synapse quickstart-coding
python examples/coordination_demo.py
python examples/llm_team_demo.py
python examples/coding_agents_demo.py
python examples/four_steps.py
```

`synapse quickstart-coding` creates and removes a temporary workspace after it
prints `success: coding fleet demo completed`. For the coding-agents flow as an
installed, editable workspace:

```bash
synapse new coding-fleet ./demo-fleet
cd ./demo-fleet
python run_demo.py
```

## `coordination_demo.py`

A narrated walk through the whole coordination plane: a planner declares a plan on
the blackboard, a dependent task stays blocked, a worker claims a file scope, an
overlapping claim is refused, the plan task finishes so the dependent unblocks,
and the task is handed off.

## `llm_team_demo.py`

Ask an on-channel model worker a question and print its reply. It uses a local
Ollama model when one is reachable (a real answer) and the deterministic offline
backend otherwise. It still needs the documented Python/package dependencies,
local sockets and any selected Ollama runtime/model; this is not an all-host
qualification.

## `coding_agents_demo.py`

The [parallel coding agents recipe](recipes.md) in code: two agents lease disjoint
file scopes, the hub refuses the overlapping claim, and the configured mutation
guard's provider-neutral check refuses an unclaimed mutation before the first messages the second directly
when the API is ready.

## `four_steps.py`

What an approval needs and what a signed record proves, on an empty private hub with
the installed program only. Signing needs the extra `encryption`
(`pip install 'synapse-channel[encryption]'`). The script shows: an author's own verdict carries no approval, a named author
cannot approve, a version that nobody reviewed cannot be approved, and one changed word
in the signed record is found. Two limits run as well. The hub compares names, so the
same party passes under a second name. An event missing in the middle of a journal is
refused, but its keeper can leave out the newest events before signing. The script ends
with `success: four steps completed`, and with exit status 1 when any answer differs
from its description. See [verdicts](verdicts.md) and the
[evidence bundle](evidence-bundle.md).

Each demo with an in-process hub exposes a `run_demo(port, ...)` coroutine that the
test-suite drives; `four_steps.py` is run as a whole. So the maintained tests can
qualify their exact source/runtime profiles. Their existence does not guarantee arbitrary future versions or native vendor hosts.
