# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — four refusals around one reviewed file, and two limits
"""Show on an empty private hub what an approval needs and what a record proves.

Run it with the Python environment that holds the installed package. The extra
``encryption`` brings the library that signs the record::

    python -m pip install 'synapse-channel[encryption]'
    python examples/four_steps.py

The script starts a hub of its own on this machine in a temporary folder and
drives it with the installed program only. It prints every command with the
unedited answer and removes the folder at the end. A hub that is already in use
is never touched. No model is called, and no network beyond this machine is used.

The four steps:

1. The verdict of an author about their own work does not carry an approval.
2. A named author cannot approve, although somebody else accepted the file.
3. A version that nobody reviewed cannot be approved.
4. One changed word in the signed record is found.

Two limits are run as well, because a reader should see them. The hub compares
names, so a second name of the same party passes. And a record proves what it
holds, not that it holds everything: an event missing in the middle is refused,
but whoever keeps the journal can leave out the newest events before signing.

The exit status is 0 when every step went as described here.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from synapse_channel.core.private_file import create_private_file
from synapse_channel.core.signature_suite import (
    SUITE_ED25519,
    generate_key,
    key_document,
    trust_document,
)

AUTHOR, REVIEWER, PERSON = "demo/author", "demo/reviewer", "demo/person"
SECOND_NAME, KEEPER = "demo/author-again", "demo/keeper"
FILE = "payments.py"
FIRST = "def total(rows):\n    return sum(rows)\n"
CHANGED = "def total(rows):\n    return sum(rows, start=0)\n"
THIRD = "def total(rows):\n    return sum(list(rows))\n"
TEST = "from payments import total\n\nassert total([100, 250, 50]) == 400\n"
TASK = "TOTAL"
START_SECONDS = 60.0
MAY_DISCLOSE = {
    "permission": "evidence",
    "target_kind": "evidence",
    "target_pattern": "forensic-bundle-full",
    "namespace": "demo",
    "reason": "the keeper of the journal may disclose what it holds",
}
_DIGEST = re.compile(r"\b([0-9a-f]{8})[0-9a-f]{56}\b")

WITHOUT_THE_FIRST = (
    "DELETE FROM events WHERE seq = (SELECT MIN(seq) FROM events WHERE payload LIKE ?)"
)
UNTIL_THE_FIRST = (
    "DELETE FROM events WHERE seq >= (SELECT MIN(seq) FROM events WHERE payload LIKE ?)"
)


class FourSteps:
    """A temporary folder with one file, one hub and the commands run against it."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.work = folder / "work"
        self.work.mkdir()
        self.program = (sys.executable, "-m", "synapse_channel.cli")
        with closing(socket.socket()) as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = int(probe.getsockname()[1])
        self.uri = f"ws://127.0.0.1:{self.port}"
        kept = ("PATH", "LANG", "TMPDIR", "SYSTEMROOT", "TEMP", "TMP", "PYTHONPATH")
        self.env = {name: os.environ[name] for name in kept if name in os.environ}
        self.env |= {"HOME": str(folder), "USERPROFILE": str(folder), "SYNAPSE_URI": self.uri}
        self.different: list[str] = []

    def run(self, *arguments: str, expect: int, answer: str) -> None:
        """Run one command, print it with its answer, and compare both with the description."""
        shown = [_DIGEST.sub(r"\1…", part) for part in arguments]
        print(f"$ synapse {shlex.join(shown)}", flush=True)
        done = subprocess.run(
            [*self.program, *arguments],
            cwd=self.work,
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        text = (done.stdout + done.stderr).strip()
        print(text or f"(no output, exit status {done.returncode})", flush=True)
        if done.returncode != expect or answer not in text:
            self.different.append(
                f"{shlex.join(shown[:2])}: exit status {done.returncode}, expected {expect} "
                f"with {answer!r}"
            )

    def deliver(self, text: str) -> str:
        """Write one version of the file and return its SHA-256."""
        return self.write(FILE, text)

    def write(self, name: str, text: str) -> str:
        """Write one file of the project and return its SHA-256."""
        path = self.work / name
        path.write_text(text, encoding="utf-8", newline="\n")
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def accept(self, reviewer: str, digest: str) -> None:
        """Let one name accept exactly this version, with the test it read as the input."""
        test = self.write("test_payments.py", TEST)
        self.run(
            *("verdict", "record", "--name", reviewer, "--namespace", "demo", "--task", TASK),
            *("--author", AUTHOR, "--sequence", "1", "--outcome", "accepted"),
            *("--subject", digest, "--input", test),
            expect=0,
            answer="",
        )

    def approve(self, name: str, digest: str, *, expect: int, answer: str) -> None:
        """Let one name approve exactly this version; the hub decides."""
        self.run(
            *("approval", "decide", "--name", name, "--subject", digest, "--approve"),
            expect=expect,
            answer=answer,
        )

    def wait_for_hub(self, hub: subprocess.Popen[bytes]) -> None:
        """Return when the hub answers, or stop when it ended or never came up."""
        limit = time.monotonic() + START_SECONDS
        while hub.poll() is None and time.monotonic() < limit:
            ready = subprocess.run(
                [*self.program, "health"], env=self.env, capture_output=True, check=False
            )
            if ready.returncode == 0:
                return
            time.sleep(0.2)
        log = (self.folder / "hub.log").read_text(encoding="utf-8", errors="replace")
        raise RuntimeError(f"the private hub did not start:\n{log}")

    def write_keys(self) -> None:
        """Create the key that signs the record, its trust file and the keeper's permission."""
        key = generate_key(SUITE_ED25519)
        key_file = self.folder / "record.key"
        create_private_file(key_file)
        key_file.write_text(key_document(key), encoding="utf-8")
        (self.work / "trust.json").write_text(trust_document(key), encoding="utf-8")
        self.write("keeper.json", json.dumps({"rules": [MAY_DISCLOSE]}))

    def export(self, journal: str, record: str, *, expect: int = 0, answer: str = "") -> None:
        """Write the signed record of the task from one journal."""
        self.run(
            *("bundle", "export", journal, "--scope", TASK),
            *("--level", "full", "--operator", KEEPER, "--acl-policy", "keeper.json"),
            *("--signing-key", "../record.key", "--output", record),
            expect=expect,
            answer=answer,
        )

    def verify(self, record: str, *, expect: int, answer: str) -> None:
        """Check a signed record without any hub."""
        self.run(
            *("bundle", "verify", record, "--trust-file", "trust.json"),
            expect=expect,
            answer=answer,
        )


def _heading(text: str) -> None:
    print(f"\n{text}", flush=True)


def _steps(demo: FourSteps) -> None:
    """Run the first three steps against the live hub."""
    _heading("1. The author accepts their own work. A person wants to approve it.")
    first = demo.deliver(FIRST)
    demo.accept(AUTHOR, first)
    demo.approve(PERSON, first, expect=1, answer="reviewed by nobody but its author")

    _heading("2. Somebody else accepts the file. Now its author wants to approve it.")
    demo.accept(REVIEWER, first)
    demo.approve(AUTHOR, first, expect=1, answer="the approver is an author of the subject")
    demo.approve(PERSON, first, expect=0, answer="recorded")

    _heading("3. The file changes after the review. The person wants to approve the new version.")
    demo.approve(PERSON, demo.deliver(CHANGED), expect=1, answer="no verdict recorded")


def _record(demo: FourSteps) -> None:
    """Run the fourth step on the journal of the stopped hub."""
    _heading("4. The signed record of all this is checked, then one word of it is changed.")
    demo.export("../hub.db", "record.json")
    demo.verify("record.json", expect=0, answer='"ok": true')
    record = demo.work / "record.json"
    before = record.read_bytes()
    after = before.replace(REVIEWER.encode(), b"demo/reviewed", 1)
    if after == before or SECOND_NAME.encode() not in before:
        demo.different.append("the record does not name the reviewer and the last approval")
    record.write_bytes(after)
    print(f"(in record.json the first {REVIEWER} becomes demo/reviewed)", flush=True)
    demo.verify("record.json", expect=1, answer="leaf hash mismatch")


def _second_name(demo: FourSteps) -> None:
    """Run the limit of the second step, so that nobody has to take it on trust."""
    _heading("Limit of step 2. The hub compares names. The author takes a second one.")
    third = demo.deliver(THIRD)
    demo.accept(REVIEWER, third)
    demo.approve(SECOND_NAME, third, expect=0, answer="recorded")


def _leave_out(demo: FourSteps, copy: str, statement: str, name: str) -> None:
    """Copy the journal and remove events that name one party, as the keeper could."""
    shutil.copyfile(demo.folder / "hub.db", demo.folder / copy)
    with closing(sqlite3.connect(demo.folder / copy)) as journal, journal:
        journal.execute(statement, (f"%{name}%",))


def _shortened(demo: FourSteps) -> None:
    """Export from the two copies of the journal in which something is missing."""
    _heading("Limit of step 4. Whoever keeps the journal leaves an event out before signing.")
    print("(gap.db is the journal without the first verdict of the reviewer)", flush=True)
    demo.export("../gap.db", "gap.json", expect=1, answer="event range contains sequence gaps")
    print("(shorter.db is the journal that ends before the last approval)", flush=True)
    demo.export("../shorter.db", "shorter.json")
    demo.verify("shorter.json", expect=0, answer='"ok": true')
    if SECOND_NAME in (demo.work / "shorter.json").read_text(encoding="utf-8"):
        demo.different.append("the shorter record still names the last approval")


def main() -> int:
    """Run the four steps and the two limits; return 1 when anything went differently."""
    with tempfile.TemporaryDirectory(prefix="four-steps-") as name:
        demo = FourSteps(Path(name))
        demo.write_keys()
        command = [*demo.program, "hub", "--host", "127.0.0.1", "--port", str(demo.port)]
        with (demo.folder / "hub.log").open("wb") as log:
            hub = subprocess.Popen(
                [*command, "--db", str(demo.folder / "hub.db")],
                cwd=demo.folder,
                env=demo.env,
                stdout=log,
                stderr=log,
            )
        try:
            demo.wait_for_hub(hub)
            _steps(demo)
            _second_name(demo)
        finally:
            hub.terminate()
            hub.wait()
        _leave_out(demo, "gap.db", WITHOUT_THE_FIRST, REVIEWER)
        _leave_out(demo, "shorter.db", UNTIL_THE_FIRST, SECOND_NAME)
        _record(demo)
        _shortened(demo)
        for line in demo.different:
            print(f"different from the description: {line}", file=sys.stderr)
    if demo.different:
        return 1
    print("\nsuccess: four steps completed", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
