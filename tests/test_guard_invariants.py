# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the invariants behind the pragma-excluded defensive guards
"""Prove the invariant that keeps each pragma-excluded defensive guard unreachable.

The owner's rule (2026-12-21, for the whole ecosystem): a defensive guard that no
real input reaches is never removed. It carries a pragma, an entry in
``tests/test_coverage_exclusion_ledger.py`` and in ``docs/coverage-debt.md``,
and a test here proving why nothing reaches it. Each test names its guard.
"""

from __future__ import annotations

import asyncio
import datetime
import re
import socket
import ssl
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from fixtures.opencode.process import find_opencode
from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.agent_tmux_types import AgentTmuxConfig
from synapse_channel.cli_doctor_mailbox import fetch_doctor_roster
from synapse_channel.cli_service import PROBE_NAME, hub_answers
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.client.diagnostics import check_sqlcipher_event_store
from synapse_channel.core.at_rest_keys import generate_key_file
from synapse_channel.core.atomic_operations import OperationDraft
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.persistence_operations import decode_operation
from synapse_channel.core.persistence_sqlcipher import (
    SqlCipherKeyError,
    SqlCipherUnavailableError,
    connect_event_store,
)
from synapse_channel.core.state import SynapseState
from synapse_channel.core.tls import (
    build_mutual_tls_server_ssl_context,
    build_server_ssl_context,
)
from synapse_channel.opencode_composer import LAUNCH_ENV
from synapse_channel.opencode_composer_files import read_document
from synapse_channel.opencode_composer_probe import editor_environment, profile_directory


@contextmanager
def _listener(reply: bytes | None) -> Iterator[int]:
    """Accept connections on a loopback port, answer ``reply`` once if given, then close."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    port = int(server.getsockname()[1])

    def serve() -> None:
        """Answer every connection until the listening socket closes."""
        while True:
            try:
                connection, _ = server.accept()
            except OSError:
                return
            with connection:
                if reply is not None:
                    connection.recv(4096)
                    connection.sendall(reply)

    worker = threading.Thread(target=serve, daemon=True)
    worker.start()
    try:
        yield port
    finally:
        server.close()
        worker.join(timeout=HANG_GUARD_SECONDS)


def _refused_port() -> int:
    """Return a loopback port that had a listener a moment ago and now has none."""
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = int(probe.getsockname()[1])
    probe.close()
    return port


def test_failed_hub_connections_reach_the_service_probe_as_none_not_an_error() -> None:
    """Guard: ``cli_service.hub_answers`` ``except (OSError, ConnectionClosed)``.

    ``fetch_doctor_roster`` turns every connection failure into ``None`` itself, so
    the probe's own handler never sees one.
    """
    with _listener(None) as closing, _listener(b"not http at all\r\n\r\n") as garbage:
        uris = (
            f"ws://127.0.0.1:{_refused_port()}",
            f"ws://127.0.0.1:{closing}",
            f"ws://127.0.0.1:{garbage}",
            f"wss://127.0.0.1:{closing}",
        )
        for uri in uris:
            roster = asyncio.run(
                fetch_doctor_roster(
                    uri=uri,
                    name=PROBE_NAME,
                    token=None,
                    agent_factory=SynapseAgent,
                    ready_timeout=1.0,
                )
            )
            assert roster is None, uri
            assert hub_answers(uri=uri, token=None, ready_timeout=1.0) is False, uri


def test_a_key_file_opens_a_store_encrypted_or_refuses_it(tmp_path: Path) -> None:
    """Guard: ``client.diagnostics.check_sqlcipher_event_store`` ``if not encrypted``.

    With a key file, ``connect_event_store`` takes the SQLCipher path only: an
    encrypted connection or an exception, never a plaintext connection.
    """
    key = generate_key_file(tmp_path / "hub.key")
    plain = tmp_path / "plain.db"
    store = EventStore(plain)
    store.append("chat", {"n": 1})
    store.close()
    with pytest.raises((SqlCipherKeyError, SqlCipherUnavailableError)):
        connect_event_store(plain, key_file=key, read_only=True)
    diagnosis = check_sqlcipher_event_store(plain, key)
    assert diagnosis.status == "fail"
    assert "without SQLCipher" not in diagnosis.detail
    encrypted = tmp_path / "encrypted.db"
    try:
        sealed = EventStore(encrypted, key_file=key)
    except SqlCipherUnavailableError:
        return
    sealed.append("chat", {"n": 1})
    sealed.close()
    connection, is_encrypted = connect_event_store(encrypted, key_file=key, read_only=True)
    connection.close()
    assert is_encrypted is True


def _claim_draft(task_id: str) -> OperationDraft:
    """Return a durable claim draft for ``task_id``."""
    return OperationDraft(
        response={"task_id": task_id},
        events=((EventKind.CLAIM, {"task_id": task_id}),),
        intent={"family": "claim"},
    )


def _claim_of(task_id: str) -> Callable[[SynapseState], object]:
    """Return a mutation that claims ``task_id`` for sender ``A``."""

    def mutate(state: SynapseState) -> object:
        """Claim the task on the candidate state."""
        return state.claim("A", task_id)

    return mutate


def _draft_of(task_id: str) -> Callable[[object], OperationDraft]:
    """Return a prepare step that drafts the claim of ``task_id``."""

    def prepare(_result: object) -> OperationDraft:
        """Draft the durable claim whatever the mutation returned."""
        return _claim_draft(task_id)

    return prepare


async def test_a_keyed_request_with_a_journal_always_runs_in_atomic_mode(tmp_path: Path) -> None:
    """Guard: ``handlers.planning._run_board_operation`` ``if execution is None``.

    The handler enters only with a journal and a non-empty ``str(idem_key or "")``;
    the ledger derives its key from that same expression, so the atomic runner
    never answers ``None`` there. Without a key it does, as the handler expects.
    """
    with EventStore(tmp_path / "atomic.db") as journal:
        hub = SynapseHub(journal=journal, anti_rollback_checkpoint=False)
        for index, idem_key in enumerate(("k", " ", "0", "ключ")):
            task = f"T-{index}"
            execution = await hub.run_atomic_operation(
                {"sender": "A", "type": "claim", "idem_key": idem_key, "task_id": task},
                _claim_of(task),
                _draft_of(task),
            )
            assert execution is not None, idem_key
            assert execution.outcome == "inserted", idem_key
        for missing in ({}, {"idem_key": ""}, {"idem_key": None}, {"idem_key": 0}):
            unkeyed = await hub.run_atomic_operation(
                {"sender": "A", "type": "claim", **missing},
                lambda state: state.claim("A", "T-unkeyed"),
                lambda _result: _claim_draft("T-unkeyed"),
            )
            assert unkeyed is None, missing


async def test_replayed_and_conflicting_results_always_carry_an_object_response(
    tmp_path: Path,
) -> None:
    """Guard: ``handlers.operator_relay._send_atomic_execution`` ``response is None``.

    A replay answers the stored response and a conflict a built one; both are JSON
    objects, and the journal refuses to decode a stored response that is not.
    """
    with EventStore(tmp_path / "replay.db") as journal:
        hub = SynapseHub(journal=journal, anti_rollback_checkpoint=False)
        request = {"sender": "A", "type": "claim", "idem_key": "same", "task_id": "T-same"}
        first = await hub.run_atomic_operation(
            dict(request),
            lambda state: state.claim("A", "T-same"),
            lambda _r: _claim_draft("T-same"),
        )
        replay = await hub.run_atomic_operation(
            dict(request),
            lambda state: state.claim("A", "T-same"),
            lambda _r: _claim_draft("T-same"),
        )
        conflict = await hub.run_atomic_operation(
            {**request, "task_id": "T-other"},
            lambda state: state.claim("A", "T-other"),
            lambda _r: _claim_draft("T-other"),
        )
    assert first is not None and first.outcome == "inserted"
    assert replay is not None and replay.outcome == "replayed"
    assert conflict is not None and conflict.outcome == "conflict"
    assert isinstance(replay.response, dict) and replay.response == first.response
    assert isinstance(conflict.response, dict)
    for stored in ("null", "[]", '"text"', "7"):
        with pytest.raises(ValueError, match="JSON object"):
            decode_operation(("key", "digest", stored, "0" * 64, 1, 1, 0.0))


async def test_an_inserted_or_uncommitted_result_carries_the_mutation_exactly(
    tmp_path: Path,
) -> None:
    """Guard: ``handlers.operator_relay._send_atomic_execution`` ``isinstance`` check.

    The relay's two atomic paths pass mutations typed to return its release or
    two-person application. The runner hands back exactly what the mutation
    returned, for a committed and for an uncommitted operation.
    """
    produced: list[object] = []

    def mutate(state: SynapseState) -> object:
        """Claim a task and return a fresh object the runner must pass through."""
        state.claim("A", f"T-{len(produced)}")
        marker = object()
        produced.append(marker)
        return marker

    with EventStore(tmp_path / "mutation.db") as journal:
        hub = SynapseHub(journal=journal, anti_rollback_checkpoint=False)
        inserted = await hub.run_atomic_operation(
            {"sender": "A", "type": "claim", "idem_key": "inserted"},
            mutate,
            lambda _result: _claim_draft("T-0"),
        )
        uncommitted = await hub.run_atomic_operation(
            {"sender": "A", "type": "claim", "idem_key": "uncommitted"},
            mutate,
            lambda _result: None,
        )
    assert inserted is not None and inserted.outcome == "inserted"
    assert uncommitted is not None and uncommitted.outcome == "uncommitted"
    assert inserted.mutation is produced[0]
    assert uncommitted.mutation is produced[1]


def _self_signed(directory: Path) -> tuple[Path, Path]:
    """Write a fresh self-signed loopback certificate and its key; return their paths."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    certfile = directory / "hub.pem"
    keyfile = directory / "hub.key"
    certfile.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    keyfile.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    keyfile.chmod(0o600)
    return certfile, keyfile


def test_a_certificate_and_key_always_give_a_server_context(tmp_path: Path) -> None:
    """Guard: ``core.tls.build_mutual_tls_server_ssl_context`` ``if context is None``.

    ``build_server_ssl_context`` answers ``None`` only when no TLS material at all
    is given; the mutual-TLS builder refuses a missing certificate or key first.
    """
    certfile, keyfile = _self_signed(tmp_path)
    plain = build_server_ssl_context(certfile=certfile, keyfile=keyfile)
    with_ca = build_server_ssl_context(certfile=certfile, keyfile=keyfile, client_ca_file=certfile)
    assert isinstance(plain, ssl.SSLContext)
    assert isinstance(with_ca, ssl.SSLContext)
    assert build_server_ssl_context(certfile=None, keyfile=None) is None
    mutual = build_mutual_tls_server_ssl_context(
        certfile=certfile, keyfile=keyfile, client_ca_file=certfile
    )
    assert mutual.verify_mode == ssl.CERT_REQUIRED


def test_every_editor_environment_writes_a_fresh_string_launch_nonce(tmp_path: Path) -> None:
    """Guard: ``opencode_composer_startup.launch_editor_session`` ``launch_nonce`` check.

    Native startup reads ``profile.json`` right after ``editor_environment`` wrote
    it under the probe lock. Each call writes a fresh 32-hex-digit string nonce and
    hands the same value to the editor environment.
    """
    command = tmp_path / "opencode"
    command.symlink_to(find_opencode())
    config = AgentTmuxConfig(
        "E2E/native-composer",
        "agent",
        tmp_path,
        agent_command=(str(command), "--mini"),
        registry_dir=tmp_path / "registry",
        opencode_editor_readback=True,
    )
    nonces: list[str] = []
    for _ in range(2):
        environment = editor_environment(config)
        value: Any = read_document(profile_directory(config) / "profile.json")["launch_nonce"]
        assert isinstance(value, str)
        assert re.fullmatch("[0-9a-f]{32}", value)
        assert f"{LAUNCH_ENV}={value}" in environment
        nonces.append(value)
    assert nonces[0] != nonces[1]
