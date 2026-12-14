# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — unimplemented protocol declarations stay inert

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import cast

import pytest

from invalid_arguments import missing_return
from synapse_channel.ack import AckIdentity
from synapse_channel.cli_doctor_federation import (
    _Connector as DoctorConnector,
)
from synapse_channel.cli_doctor_federation import (
    _ExtraInfoTransport as DoctorTransport,
)
from synapse_channel.cli_doctor_federation import (
    _PeerCertificate as DoctorCertificate,
)
from synapse_channel.cli_doctor_federation import (
    _Socket as DoctorSocket,
)
from synapse_channel.cli_participants_opencode import ParticipantBuilder
from synapse_channel.commit import IdentityLike
from synapse_channel.core.aef_verification import AefReplayIndex
from synapse_channel.core.dead_letter_forwarding_transport import (
    _Connector as ForwardConnector,
)
from synapse_channel.core.dead_letter_forwarding_transport import (
    _Socket as ForwardSocket,
)
from synapse_channel.core.federation_fetch import _Connector as FetchConnector
from synapse_channel.core.federation_fetch import _ExtraInfoTransport as FetchTransport
from synapse_channel.core.federation_fetch import _Socket as FetchSocket
from synapse_channel.core.fleet_scorecard_metrics import BenchmarkRun
from synapse_channel.core.http_response import _Readable
from synapse_channel.core.message_auth_durable import DurableReplayLedger
from synapse_channel.core.multihub_equivocation import FingerprintableHubEvent
from synapse_channel.core.tls import _ExtraInfoTransport as TlsTransport
from synapse_channel.core.tls import _PeerCertificate as TlsCertificate
from synapse_channel.ergonomics_inbox import InboxIdentity
from synapse_channel.locks import LockIdentity
from synapse_channel.reap import ReapIdentity
from synapse_channel.safe_webhook_transport import _ResponseBody as WebhookResponseBody


def _call(member: object, *args: object, **kwargs: object) -> object:
    """Call one protocol function body. A real type supplies its own."""

    function = cast(Callable[..., object], member)
    return function(*args, **kwargs)


async def _await(member: object, *args: object) -> object:
    """Await one protocol coroutine body. A real socket supplies its own."""

    function = cast(Callable[..., Awaitable[object]], member)
    return await function(*args)


def _assert_empty_property(pytestconfig: pytest.Config, member: object) -> None:
    """Call one protocol property body. A real type supplies its own."""

    function = cast(property, member).fget
    assert function is not None
    with missing_return(pytestconfig):
        assert cast(Callable[[object], object], function)(object()) is None


def test_an_unimplemented_ack_identity_does_not_name_anyone(pytestconfig: pytest.Config) -> None:
    """The declaration reads nothing. The ergonomics identity supplies the names."""

    _assert_empty_property(pytestconfig, AckIdentity.project)
    _assert_empty_property(pytestconfig, AckIdentity.identity)


def test_an_unimplemented_commit_identity_does_not_name_anyone(pytestconfig: pytest.Config) -> None:
    """The declaration reads nothing. The resolved identity supplies the names."""

    _assert_empty_property(pytestconfig, IdentityLike.project)
    _assert_empty_property(pytestconfig, IdentityLike.identity)


def test_an_unimplemented_lock_identity_does_not_name_anyone(pytestconfig: pytest.Config) -> None:
    """The declaration reads nothing. The query identity supplies the names."""

    _assert_empty_property(pytestconfig, LockIdentity.project)
    _assert_empty_property(pytestconfig, LockIdentity.identity)


def test_an_unimplemented_inbox_identity_does_not_name_anyone(pytestconfig: pytest.Config) -> None:
    """The declaration reads nothing. The inbox identity supplies the names."""

    _assert_empty_property(pytestconfig, InboxIdentity.project)
    _assert_empty_property(pytestconfig, InboxIdentity.identity)


def test_an_unimplemented_reap_identity_does_not_name_a_waiter(pytestconfig: pytest.Config) -> None:
    """The declaration reads nothing. The reaper identity supplies the names."""

    _assert_empty_property(pytestconfig, ReapIdentity.project)
    _assert_empty_property(pytestconfig, ReapIdentity.identity)
    _assert_empty_property(pytestconfig, ReapIdentity.waiter_name)


def test_an_unimplemented_fingerprint_event_carries_nothing(pytestconfig: pytest.Config) -> None:
    """The declaration reads nothing. A stored hub event supplies the fields."""

    _assert_empty_property(pytestconfig, FingerprintableHubEvent.hub_id)
    _assert_empty_property(pytestconfig, FingerprintableHubEvent.seq)
    _assert_empty_property(pytestconfig, FingerprintableHubEvent.ts)
    _assert_empty_property(pytestconfig, FingerprintableHubEvent.kind)
    _assert_empty_property(pytestconfig, FingerprintableHubEvent.payload)


def test_an_unimplemented_benchmark_run_measures_nothing(pytestconfig: pytest.Config) -> None:
    """The declaration reads nothing. A stored benchmark run supplies the fields."""

    _assert_empty_property(pytestconfig, BenchmarkRun.run_id)
    _assert_empty_property(pytestconfig, BenchmarkRun.started_at)
    _assert_empty_property(pytestconfig, BenchmarkRun.package_version)
    _assert_empty_property(pytestconfig, BenchmarkRun.cpu_model)
    _assert_empty_property(pytestconfig, BenchmarkRun.governor)
    _assert_empty_property(pytestconfig, BenchmarkRun.metrics)


def test_an_unimplemented_replay_index_records_nothing() -> None:
    """The declaration records nothing. A receipt index supplies the memory."""

    classify = cast(Callable[..., object], AefReplayIndex.classify_and_remember)
    assert classify(object(), "log", 1, "receipt") is None


async def test_an_unimplemented_doctor_socket_does_not_transmit(
    pytestconfig: pytest.Config,
) -> None:
    """The probe declarations transmit nothing. A live socket supplies the frames."""

    assert await _await(DoctorSocket.send, object(), "frame") is None
    with missing_return(pytestconfig):
        assert await _await(DoctorSocket.recv, object()) is None
    with missing_return(pytestconfig):
        assert _call(DoctorConnector.__call__, object(), "ws://peer") is None
    assert _call(DoctorTransport.get_extra_info, object(), "ssl_object") is None
    assert _call(DoctorCertificate.getpeercert, object(), binary_form=True) is None


async def test_an_unimplemented_fetch_socket_does_not_transmit(pytestconfig: pytest.Config) -> None:
    """The fetch declarations transmit nothing. A live socket supplies the frames."""

    assert await _await(FetchSocket.send, object(), "frame") is None
    with missing_return(pytestconfig):
        assert await _await(FetchSocket.recv, object()) is None
    with missing_return(pytestconfig):
        assert _call(FetchConnector.__call__, object(), "ws://peer") is None
    assert _call(FetchTransport.get_extra_info, object(), "ssl_object") is None


async def test_an_unimplemented_forward_socket_does_not_transmit(
    pytestconfig: pytest.Config,
) -> None:
    """The forward declarations transmit nothing. A live socket supplies the frame."""

    assert await _await(ForwardSocket.send, object(), "frame") is None
    with missing_return(pytestconfig):
        assert _call(ForwardConnector.__call__, object(), "ws://owner") is None


def test_an_unimplemented_response_reader_does_not_read(pytestconfig: pytest.Config) -> None:
    """The reader declaration returns nothing. A real response supplies the bytes."""

    with missing_return(pytestconfig):
        assert _call(_Readable.read, object(), 8) is None


def test_an_unimplemented_tls_peer_does_not_present_a_certificate() -> None:
    """The TLS declarations return nothing. A live transport supplies the certificate."""

    assert _call(TlsTransport.get_extra_info, object(), "ssl_object") is None
    assert _call(TlsCertificate.getpeercert, object(), binary_form=True) is None


def test_an_unimplemented_durable_replay_ledger_admits_nothing(
    pytestconfig: pytest.Config,
) -> None:
    """The replay-ledger declaration stores nothing. A concrete store supplies decisions."""

    # The floor may be absent, so its empty body satisfies the declaration under runtime checks.
    floor = cast(property, DurableReplayLedger.replay_floor).fget
    assert floor is not None
    assert cast(Callable[[object], object], floor)(object()) is None
    with missing_return(pytestconfig):
        assert (
            _call(
                DurableReplayLedger.admit,
                object(),
                key_id="k1",
                sender="A/one",
                nonce="n1",
                sequence=1,
                timestamp=1.0,
                now=1.0,
            )
            is None
        )


def test_an_unimplemented_participant_builder_builds_nothing(
    pytestconfig: pytest.Config,
) -> None:
    """The builder declaration constructs nothing. The registry supplies the factory."""

    with missing_return(pytestconfig):
        assert (
            _call(
                ParticipantBuilder.__call__,
                object(),
                "opencode",
                identity="A/one",
                model="m1",
                timeout=1.0,
            )
            is None
        )


def test_an_unimplemented_webhook_response_body_reads_nothing(
    pytestconfig: pytest.Config,
) -> None:
    """The body declaration drains nothing. A live HTTP response supplies bytes."""

    with missing_return(pytestconfig):
        assert _call(WebhookResponseBody.read, object(), 8) is None
