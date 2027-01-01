# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — trust-on-first-use identity pin store

"""The hub's durable name→key pin table: recording, persistence, and refusal."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import TypedDict

import pytest

from synapse_channel.core.identity_pin_governance import pin_reclaim_denial
from synapse_channel.core.identity_pins import IdentityPin, IdentityPinStore

NAME = "PROJ/pinned-agent"
VALID_KEY = base64.b64encode(bytes(range(32))).decode("ascii")
OTHER_KEY = base64.b64encode(bytes(range(1, 33))).decode("ascii")


def test_an_in_memory_store_pins_for_the_hub_lifetime_only(tmp_path: Path) -> None:
    store = IdentityPinStore()
    assert store.path is None
    assert store.pinned(NAME) is None
    store.pin(NAME, key_id="machine-abc", public_key=VALID_KEY, now=123.0)
    pin = store.pinned(NAME)
    assert pin is not None
    assert (pin.key_id, pin.public_key, pin.pinned_at) == ("machine-abc", VALID_KEY, 123.0)
    assert len(store) == 1
    assert store.reclaim(NAME, expected_key_id="machine-abc") == pin
    assert store.pinned(NAME) is None
    # Nothing was persisted anywhere.
    assert list(tmp_path.iterdir()) == []


def test_a_file_backed_store_survives_a_restart(tmp_path: Path) -> None:
    path = tmp_path / "pins.json"
    store = IdentityPinStore(path=path)
    store.pin(NAME, key_id="machine-abc", public_key=VALID_KEY, now=123.0)
    store.pin("PROJ/other", key_id="machine-def", public_key=OTHER_KEY, now=124.0)

    reloaded = IdentityPinStore(path=path)
    pin = reloaded.pinned(NAME)
    assert pin is not None
    assert pin.key_id == "machine-abc"
    assert pin.public_key == VALID_KEY
    assert pin.pinned_at == 123.0
    assert len(reloaded) == 2
    # The file is inspectable JSON with sorted names, so operators can inspect
    # the exact expected key before using the governed recovery path.
    data = json.loads(path.read_text(encoding="utf-8"))
    assert list(data["pins"]) == sorted(data["pins"])


def test_repinning_a_name_replaces_its_key(tmp_path: Path) -> None:
    path = tmp_path / "pins.json"
    store = IdentityPinStore(path=path)
    store.pin(NAME, key_id="machine-abc", public_key=VALID_KEY, now=1.0)
    store.pin(NAME, key_id="machine-def", public_key=OTHER_KEY, now=2.0)
    pin = IdentityPinStore(path=path).pinned(NAME)
    assert pin is not None
    assert pin.key_id == "machine-def"
    assert pin.public_key == OTHER_KEY


def test_a_malformed_key_can_never_be_pinned(tmp_path: Path) -> None:
    store = IdentityPinStore()
    with pytest.raises(ValueError):
        store.pin(NAME, key_id="k", public_key="not-base64!", now=1.0)
    with pytest.raises(ValueError):
        store.pin(NAME, key_id="k", public_key=base64.b64encode(b"short").decode(), now=1.0)
    assert store.pinned(NAME) is None


def test_a_malformed_pin_file_is_refused_loudly(tmp_path: Path) -> None:
    # Silently discarding pins would be a security downgrade, so every
    # malformation is an error: bad JSON, wrong shape, or a bad key inside.
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        IdentityPinStore(path=bad_json)

    wrong_shape = tmp_path / "shape.json"
    wrong_shape.write_text(json.dumps({"pins": []}), encoding="utf-8")
    with pytest.raises(ValueError):
        IdentityPinStore(path=wrong_shape)

    bad_key = tmp_path / "key.json"
    bad_key.write_text(
        json.dumps({"pins": {NAME: {"key_id": "k", "public_key": "junk"}}}), encoding="utf-8"
    )
    with pytest.raises(ValueError):
        IdentityPinStore(path=bad_key)

    bad_entry = tmp_path / "entry.json"
    bad_entry.write_text(json.dumps({"pins": {NAME: "junk"}}), encoding="utf-8")
    with pytest.raises(ValueError, match="must be an object"):
        IdentityPinStore(path=bad_entry)


def test_the_file_holds_one_line_for_each_name_and_a_new_name_adds_one(tmp_path: Path) -> None:
    # The hub writes this file while it serves nobody, and it meets new names all day.
    # An indented file cost it five lines and a slow encoding of every pin each time.
    path = tmp_path / "pins.json"
    store = IdentityPinStore(path=path)
    store.pin('PROJ/ž "quoted"', key_id="machine-abc", public_key=VALID_KEY, now=1.0)
    store.pin("PROJ/b", key_id="machine-def", public_key=OTHER_KEY, now=2.5)
    before = path.read_text(encoding="utf-8").splitlines()

    IdentityPinStore(path=path).pin("PROJ/a", key_id="k", public_key=VALID_KEY, now=3.0)

    after = path.read_text(encoding="utf-8").splitlines()
    assert len(before) == 2 + 2
    assert [line for line in after if line not in before] == [
        f'"PROJ/a": {{"key_id": "k", "pinned_at": 3.0, "public_key": "{VALID_KEY}"}},'
    ]
    assert [line for line in before if line not in after] == []
    assert json.loads("\n".join(after))["pins"]['PROJ/ž "quoted"'] == {
        "key_id": "machine-abc",
        "pinned_at": 1.0,
        "public_key": VALID_KEY,
    }


def test_a_file_of_an_earlier_version_is_read_and_written_in_lines(tmp_path: Path) -> None:
    path = tmp_path / "pins.json"
    entry = {"key_id": "machine-abc", "public_key": VALID_KEY, "pinned_at": 1.0}
    path.write_text(json.dumps({"pins": {NAME: entry}}, indent=2) + "\n", encoding="utf-8")

    store = IdentityPinStore(path=path)
    store.pin("PROJ/other", key_id="machine-def", public_key=OTHER_KEY, now=2.0)

    assert json.loads(path.read_text(encoding="utf-8"))["pins"][NAME] == entry
    assert len(path.read_text(encoding="utf-8").splitlines()) == 4
    assert store.reclaim(NAME, expected_key_id="machine-abc") is not None
    assert list(json.loads(path.read_text(encoding="utf-8"))["pins"]) == ["PROJ/other"]


def test_a_missing_file_starts_empty_and_is_created_on_first_pin(tmp_path: Path) -> None:
    path = tmp_path / "deep" / "pins.json"
    store = IdentityPinStore(path=path)
    assert len(store) == 0
    assert not path.exists()
    store.pin(NAME, key_id="machine-abc", public_key=VALID_KEY, now=1.0)
    assert path.is_file()
    # No temporary residue from the atomic write.
    assert [p.name for p in path.parent.iterdir()] == ["pins.json"]


def test_reclaim_is_compare_and_swap_and_persists_without_touching_other_names(
    tmp_path: Path,
) -> None:
    path = tmp_path / "pins.json"
    store = IdentityPinStore(path=path)
    store.pin(NAME, key_id="machine-abc", public_key=VALID_KEY, now=1.0)
    store.pin("PROJ/other", key_id="machine-def", public_key=OTHER_KEY, now=2.0)

    assert store.reclaim(NAME, expected_key_id="stale-observation") is None
    assert IdentityPinStore(path=path).pinned(NAME) is not None

    removed = store.reclaim(NAME, expected_key_id="machine-abc")
    assert removed is not None and removed.key_id == "machine-abc"
    reloaded = IdentityPinStore(path=path)
    assert reloaded.pinned(NAME) is None
    assert reloaded.pinned("PROJ/other") is not None
    assert store.reclaim(NAME, expected_key_id="machine-abc") is None


def test_failed_reclaim_replace_keeps_the_live_pin_and_cleans_tempfile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "pins.json"
    store = IdentityPinStore(path=path)
    store.pin(NAME, key_id="machine-abc", public_key=VALID_KEY, now=1.0)

    def fail_replace(_source: Path, _target: Path) -> None:
        raise OSError("disk unavailable")

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(OSError, match="disk unavailable"):
        store.reclaim(NAME, expected_key_id="machine-abc")

    assert store.pinned(NAME) is not None
    assert [entry.name for entry in tmp_path.iterdir()] == ["pins.json"]


class _PinReclaimOverrides(TypedDict, total=False):
    """Inputs that vary across reclaim denial cases."""

    pin_name: str
    expected_key_id: str
    reason: str
    pin: IdentityPin | None
    acl_allowed: bool
    requester_bound: bool
    journal_available: bool
    owner_online: bool
    lease_live: bool


_PIN_RECLAIM_DENIAL_CASES: tuple[tuple[_PinReclaimOverrides, str], ...] = (
    ({"pin_name": ""}, "pin name is required"),
    ({"expected_key_id": ""}, "expected key id is required"),
    ({"reason": ""}, "non-empty operator reason"),
    ({"reason": "x" * 501}, "exceeds 500"),
    ({"pin_name": "OPS/operator"}, "own live connection"),
    ({"acl_allowed": False}, "no identity-pin-reclaim ACL grant"),
    ({"requester_bound": False}, "not cryptographically bound"),
    ({"journal_available": False}, "no durable journal"),
    ({"pin": None}, "no identity pin"),
    (
        {"pin": IdentityPin("other", VALID_KEY, 1.0)},
        "does not match the expected key id",
    ),
    ({"owner_online": True}, "pinned identity is online"),
    ({"lease_live": True}, "ownership lease is still live"),
)


@pytest.mark.parametrize(("overrides", "detail"), _PIN_RECLAIM_DENIAL_CASES)
def test_pin_reclaim_policy_fails_closed_at_each_independent_gate(
    overrides: _PinReclaimOverrides, detail: str
) -> None:
    def denial(*, break_glass: bool = False) -> str:
        """Evaluate this case using normal defaults for the remaining inputs."""
        return pin_reclaim_denial(
            requester="OPS/operator",
            pin_name=overrides.get("pin_name", NAME),
            expected_key_id=overrides.get("expected_key_id", "machine-abc"),
            reason=overrides.get("reason", "recover wedged holder"),
            pin=overrides.get("pin", IdentityPin("machine-abc", VALID_KEY, 1.0)),
            acl_allowed=overrides.get("acl_allowed", True),
            requester_bound=overrides.get("requester_bound", True),
            journal_available=overrides.get("journal_available", True),
            owner_online=overrides.get("owner_online", False),
            lease_live=overrides.get("lease_live", False),
            stale_owner_reclaimable=False,
            break_glass=break_glass,
        )

    assert detail in denial()
    if overrides in ({"owner_online": True}, {"lease_live": True}):
        assert denial(break_glass=True) == ""


def test_pin_reclaim_policy_allows_a_stale_exact_pin() -> None:
    assert (
        pin_reclaim_denial(
            requester="OPS/operator",
            pin_name=NAME,
            expected_key_id="machine-abc",
            reason="recover wedged holder",
            pin=IdentityPin("machine-abc", VALID_KEY, 1.0),
            acl_allowed=True,
            requester_bound=True,
            journal_available=True,
            owner_online=False,
            lease_live=False,
            stale_owner_reclaimable=False,
            break_glass=False,
        )
        == ""
    )


def test_pin_reclaim_policy_allows_a_consume_stale_online_holder_after_ttl() -> None:
    assert (
        pin_reclaim_denial(
            requester="OPS/operator",
            pin_name=NAME,
            expected_key_id="machine-abc",
            reason="recover wedged holder",
            pin=IdentityPin("machine-abc", VALID_KEY, 1.0),
            acl_allowed=True,
            requester_bound=True,
            journal_available=True,
            owner_online=True,
            lease_live=True,
            stale_owner_reclaimable=True,
            break_glass=False,
        )
        == ""
    )


def test_stale_override_cannot_bypass_an_offline_live_lease() -> None:
    denial = pin_reclaim_denial(
        requester="OPS/operator",
        pin_name=NAME,
        expected_key_id="machine-abc",
        reason="recover wedged holder",
        pin=IdentityPin("machine-abc", VALID_KEY, 1.0),
        acl_allowed=True,
        requester_bound=True,
        journal_available=True,
        owner_online=False,
        lease_live=True,
        stale_owner_reclaimable=True,
        break_glass=False,
    )

    assert "ownership lease is still live" in denial


def test_a_pin_time_beyond_a_float_keeps_the_pin(tmp_path: Path) -> None:
    """The time is a note for people; the key it stands beside still protects the name."""
    path = tmp_path / "pins.json"
    IdentityPinStore(path=path).pin(NAME, key_id="machine-abc", public_key=VALID_KEY, now=123.0)
    path.write_text(
        path.read_text(encoding="utf-8").replace("123.0", "1" + "0" * 400), encoding="utf-8"
    )
    pin = IdentityPinStore(path=path).pinned(NAME)
    assert pin is not None
    assert (pin.public_key, pin.pinned_at) == (VALID_KEY, 0.0)
