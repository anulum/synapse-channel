# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the custodian map decides who answers for an orphaned mailbox
"""One order decides the custodian, and a bad map is refused rather than guessed."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path
from typing import Never

import pytest

from synapse_channel.cli import build_parser
from synapse_channel.cli_hub_auth import load_mailbox_custodians_for_hub
from synapse_channel.cli_hub_startup import HubStartup, HubStartupFactories, HubStartupRefused
from synapse_channel.core.identity_namespace import project_of as identity_project_of
from synapse_channel.core.mailbox_custodians import (
    MailboxCustodianError,
    MailboxCustodians,
    load_mailbox_custodians,
    parse_mailbox_custodians,
)


def test_the_name_entry_wins_then_the_project_then_the_wildcard() -> None:
    custodians = parse_mailbox_custodians(
        {"*": "OWNER/owner", "P": "P/manager", "P/seat": "P/lead", "BARE": "OWNER/desk"}
    )
    assert custodians.custodian_for("P/seat") == "P/lead"
    assert custodians.custodian_for(" P/other ") == "P/manager"
    assert custodians.custodian_for("Q/seat") == "OWNER/owner"
    assert custodians.custodian_for("BARE") == "OWNER/desk"
    assert custodians.custodian_for("lonely") == "OWNER/owner"
    assert custodians.custodian_for("") is None


def test_a_role_mailbox_is_looked_up_under_its_key_then_its_role_project() -> None:
    custodians = MailboxCustodians({"*": "OWNER/owner", "P": "P/manager", "role:P/lead": "P/boss"})
    assert custodians.custodian_for("role:P/lead") == "P/boss"
    assert custodians.custodian_for(" role:P/reviewer ") == "P/manager"
    assert custodians.custodian_for("role:Q/reviewer") == "OWNER/owner"


def test_a_presence_holder_is_looked_up_under_its_name_then_its_project_then_wildcard() -> None:
    custodians = MailboxCustodians(
        {
            "*": "OWNER/owner",
            "P": "P/manager",
            "P/seat": "P/lead",
            "SYNAPSE-CHANNEL": "SYNAPSE-CHANNEL/manager",
            "EXACT-presence": "EXACT/ops",
            "EXACT": "EXACT/manager",
        }
    )
    assert custodians.custodian_for("EXACT-presence") == "EXACT/ops"
    assert custodians.custodian_for("P-presence") == "P/manager"
    assert custodians.custodian_for(" P-presence ") == "P/manager"
    assert custodians.custodian_for("SYNAPSE-CHANNEL-presence") == "SYNAPSE-CHANNEL/manager"
    assert custodians.custodian_for("Q-presence") == "OWNER/owner"
    assert custodians.custodian_for("P/seat-presence") == "P/manager"

    project_only = MailboxCustodians(
        {"P": "P/manager", "P-presence": "P/ops", "SYNAPSE-CHANNEL": "SYNAPSE-CHANNEL/manager"}
    )
    assert project_only.custodian_for("Q-presence") is None
    assert project_only.custodian_for("-presence") is None
    assert project_only.custodian_for("P -presence") is None
    assert project_only.custodian_for("*-presence") is None
    assert project_only.custodian_for("P-presence-presence") is None
    assert project_only.custodian_for("role:P-presence") is None
    assert project_only.custodian_for("ROLE:P-presence") is None
    assert project_only.custodian_for("role:") is None
    assert project_only.custodian_for("P-PRESENCE") is None
    # Presence-holder custody never grants the presence connection project ACL identity.
    assert identity_project_of("P-presence") == ""
    assert identity_project_of("SYNAPSE-CHANNEL-presence") == ""


def test_without_a_matching_entry_there_is_no_custodian() -> None:
    custodians = parse_mailbox_custodians({"P": "P/manager"})
    assert custodians.custodian_for("Q/seat") is None
    assert custodians.custodian_for("P") == "P/manager"
    assert MailboxCustodians().custodian_for("P/seat") is None


def test_a_missing_file_is_an_empty_map(tmp_path: Path) -> None:
    custodians = load_mailbox_custodians(tmp_path / "absent.json")
    assert custodians.entries == {}
    assert custodians.custodian_for("P/seat") is None


def test_a_file_is_read_with_home_expansion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    (tmp_path / "custodians.json").write_text(json.dumps({"*": "OWNER/owner"}), encoding="utf-8")
    assert load_mailbox_custodians("~/custodians.json").custodian_for("P/x") == "OWNER/owner"


@pytest.mark.parametrize("text", ["{", "[]", '"P"', b"\xff\xfe".decode("latin-1")])
def test_a_file_that_is_not_a_json_object_is_refused(tmp_path: Path, text: str) -> None:
    path = tmp_path / "custodians.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(MailboxCustodianError):
        load_mailbox_custodians(path)


def test_a_file_that_is_not_utf8_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "custodians.json"
    path.write_bytes(b'{"*": "\xff"}')
    with pytest.raises(MailboxCustodianError, match="not valid JSON"):
        load_mailbox_custodians(path)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"P": ""}, "non-empty"),
        ({"P": 7}, "non-empty"),
        ({"": "P/manager"}, "non-empty"),
        ({"P": "seat@OTHER-HUB"}, "another hub"),
        ({"P/*": "P/manager"}, "pattern"),
        ({"P": "P/?"}, "pattern"),
        ({"/seat": "P/manager"}, "<project>/<name>"),
        ({"P": "P/ "}, "<project>/<name>"),
        ({"*": "A/a", " * ": "B/b"}, "twice"),
        ({"P": "A/a", " P": "B/b"}, "twice"),
    ],
)
def test_a_malformed_entry_is_refused(data: dict[str, object], message: str) -> None:
    with pytest.raises(MailboxCustodianError, match=message):
        parse_mailbox_custodians(data)


def _unexpected_start(*_args: object, **_kwargs: object) -> Never:
    """Reading a custodian map must not start a service or open a store."""
    raise AssertionError("custodian loading invoked a startup factory")


@pytest.fixture
def startup() -> Iterator[HubStartup]:
    factories = HubStartupFactories(
        runner=_unexpected_start,
        hub=_unexpected_start,
        journal=_unexpected_start,
        replay=_unexpected_start,
        logging=_unexpected_start,
        tls=_unexpected_start,
        certificate_pin_support=_unexpected_start,
        drain_aef=_unexpected_start,
    )
    with ExitStack() as resources:
        yield HubStartup(
            args=build_parser().parse_args(["hub"]), factories=factories, resources=resources
        )


def test_hub_startup_loads_the_map_and_refuses_a_malformed_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], startup: HubStartup
) -> None:
    load_mailbox_custodians_for_hub(startup)
    assert startup.config.auth.mailbox_custodians is None
    good = tmp_path / "custodians.json"
    good.write_text(json.dumps({"P": "P/manager"}), encoding="utf-8")
    parser = build_parser()
    startup.args = parser.parse_args(["hub", "--mailbox-custodians", str(good)])
    assert startup.args.mailbox_custodians == str(good)
    load_mailbox_custodians_for_hub(startup)
    assert startup.config.auth.mailbox_custodians == {"P": "P/manager"}
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    startup.args = parser.parse_args(["hub", "--mailbox-custodians", str(bad)])
    with pytest.raises(HubStartupRefused):
        load_mailbox_custodians_for_hub(startup)
    assert "custodian map is not valid JSON" in capsys.readouterr().err
