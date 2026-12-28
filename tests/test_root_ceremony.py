# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the owner's root key and the keys under it
"""Rehearse the ceremony on real files and refuse every way it could go wrong."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from itertools import permutations
from pathlib import Path
from typing import Any

import pytest

from _platform_caps import requires_proc
from file_watch_support import watched
from synapse_channel import cli
from synapse_channel.core.hybrid_keys import (
    ROLE_DAYS,
    HybridKey,
    HybridKeyError,
    key_stem,
    read_document,
    verify,
)
from synapse_channel.core.role_keys import REQUEST_TYPE, create_role_key, read_request
from synapse_channel.core.root_ceremony import (
    CERTIFICATE_TYPE,
    REVOCATIONS_FILE,
    REVOCATIONS_TYPE,
    ROOT_FILE,
    ROOT_TYPE,
    RootCeremonyError,
    approved_plan,
    certify,
    obstacles,
    perform,
    plan,
    plan_digest,
    plan_more,
    restore,
)
from synapse_channel.core.root_revocations import longer_list
from synapse_channel.core.root_shares import RootShareError, combine, split

START = datetime(2027, 1, 1, tzinfo=UTC)


def _run(*argv: str) -> int:
    args = cli.build_parser().parse_args(["identity", *argv])
    return int(args.func(args))


def _load(file: Path) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(file.read_text(encoding="utf-8"))
    return document


def _request(folder: Path, role: str = "release", *, trial: bool = True) -> Path:
    create_role_key(folder, role, 1, scope="GROUP-A/*", days=None, trial=trial)
    return folder / "request.json"


def _shares(folder: Path) -> list[Path]:
    return [folder / name for name in ("one", "two", "three")]


def _ceremony(folder: Path, *requests: Path, trial: bool = True) -> dict[str, Any]:
    read = [read_request(file, trial=trial) for file in requests]
    planned = plan(read, epoch=1, start=START, days=1000, trial=trial)
    perform(planned, public=folder / "public", shares=_shares(folder))
    return _load(folder / "public" / ROOT_FILE)


def test_a_whole_rehearsal_through_the_commands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two roles ask, the owner approves a digest, and any two shares work afterwards."""
    for role, more in (("rigor_gate", []), ("release", ["--days", "20"])):
        made = ["--role", role, "--scope", "GROUP-A/*", "--out", str(tmp_path / role), "--trial"]
        assert _run("role-key", *made, *more) == 0
    capsys.readouterr()
    asked = [f"--request={tmp_path / role / 'request.json'}" for role in ("release", "rigor_gate")]
    planned = str(tmp_path / "plan.json")
    start = ["--start", "2027-01-01T00:00:00Z"]
    assert _run("root", "plan", *asked, "--trial", *start, "--out", planned) == 0
    shown = capsys.readouterr().out
    assert "rehearsal" in shown and "20 days" in shown and "180 days" in shown
    assert "entries in the list of revoked keys: 0" in shown
    digest = shown.split()[-1]
    public, folders = tmp_path / "public", _shares(tmp_path)
    media = [f"--share={folder}" for folder in folders]
    approved = ["--plan", planned, "--approve", digest, "--public", str(public)]
    assert _run("root", "create", *approved, *media) == 0
    stem = capsys.readouterr().out.split()[-1]

    root = _load(public / ROOT_FILE)
    assert root["root_stem"] == stem == key_stem(root["root_key_bundle"])
    signed = _load(public / "root_trust.v1.signed.json")
    assert json.loads(verify(signed, root["root_key_bundle"], ROOT_TYPE, trial=True)) == root
    assert root["not_after_utc"] == "2032-01-01T00:00:00Z"
    listed = verify(
        _load(public / REVOCATIONS_FILE), root["root_key_bundle"], REVOCATIONS_TYPE, trial=True
    )
    assert json.loads(listed) == {
        "schema_version": "revocations.v1",
        "issuer_stem": stem,
        "delegation_scope": "*",
        "issued_at_utc": "2027-01-01T00:00:00Z",
        "entries": [],
        "dry_run": True,
    }
    ends = {}
    for file in public.glob("certificate-*"):
        text = verify(_load(file), root["root_key_bundle"], CERTIFICATE_TYPE, trial=True)
        certificate = json.loads(text)
        assert certificate["issuer_stem"] == stem and certificate["dry_run"] is True
        ends[certificate["allowed_roles"][0]] = certificate["not_after_utc"]
    assert ends == {"release": "2027-01-21T00:00:00Z", "rigor_gate": "2027-06-30T00:00:00Z"}

    files = [folder / f"root-share-{number}.json" for number, folder in enumerate(folders, 1)]
    for pair in permutations(files, 2):
        assert _run("root", "check", *(f"--share={file}" for file in pair)) == 0
        assert capsys.readouterr().out.split()[-1] == stem
    for held in [public, *folders]:
        assert not any(b"PRIVATE" in file.read_bytes() for file in held.iterdir())


def test_a_later_certificate_needs_two_shares_and_a_plan_of_its_own(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A role key is renewed without a new root key."""
    _ceremony(tmp_path)
    request = _request(tmp_path / "gate", "rigor_gate")
    planned, public = tmp_path / "more.json", tmp_path / "later"
    root = ["--root", str(tmp_path / "public" / ROOT_FILE), "--start", "2029-08-01T00:00:00Z"]
    assert _run("root", "plan", *root, f"--request={request}", "--out", str(planned)) == 0
    digest = capsys.readouterr().out.split()[-1]
    files = [
        f"--share={folder}/root-share-{n}.json" for n, folder in enumerate(_shares(tmp_path), 1)
    ]
    approved = ["--plan", str(planned), "--approve", digest, "--public", str(public)]
    assert _run("root", "certify", *approved, *files) == 2
    assert "two shares" in capsys.readouterr().out
    assert _run("root", "certify", *approved, *files[:2]) == 0
    (file,) = public.iterdir()
    bundle = _load(tmp_path / "public" / ROOT_FILE)["root_key_bundle"]
    certificate = json.loads(verify(_load(file), bundle, CERTIFICATE_TYPE, trial=True))
    assert certificate["not_after_utc"] == "2029-09-27T00:00:00Z"  # the root ends before 180 days


def test_a_live_document_is_never_taken_for_a_rehearsal(tmp_path: Path) -> None:
    """The mark is inside the signature, so removing it does not help."""
    live = _ceremony(tmp_path / "live", _request(tmp_path / "a", trial=False), trial=False)
    trial = _ceremony(tmp_path / "trial")
    assert (live["dry_run"], trial["dry_run"]) == (False, True)
    signed = _load(tmp_path / "live" / "public" / "root_trust.v1.signed.json")
    assert verify(signed, live["root_key_bundle"], ROOT_TYPE, trial=False)
    with pytest.raises(HybridKeyError, match="do not mix"):
        verify(signed, live["root_key_bundle"], ROOT_TYPE, trial=True)
    rehearsed = _load(tmp_path / "trial" / "public" / "root_trust.v1.signed.json")
    del rehearsed["dry_run"]
    with pytest.raises(HybridKeyError, match="signature is wrong"):
        verify(rehearsed, trial["root_key_bundle"], ROOT_TYPE, trial=False)


def test_a_live_ceremony_refuses_this_machine(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every folder of the test lies on one medium, so nothing is made."""
    request = _request(tmp_path / "key", trial=False)
    planned = str(tmp_path / "plan.json")
    assert _run("root", "plan", f"--request={request}", "--out", planned) == 0
    shown = capsys.readouterr().out
    assert shown.startswith("live plan")
    folders = [tmp_path / "public", *_shares(tmp_path)]
    for folder in folders:
        folder.mkdir()
    approved = ["--plan", planned, "--approve", shown.split()[-1], "--public", str(folders[0])]
    media = [f"--share={folder}" for folder in folders[1:]]
    assert _run("root", "create", *approved, *media) == 2
    assert "refused: " in capsys.readouterr().out
    assert _run("root", "create", *approved, *media[:2]) == 2
    assert "three folders" in capsys.readouterr().out
    assert [file for folder in folders for file in folder.iterdir()] == []


@pytest.mark.parametrize("name", [".root-share.trial", "root-share-1.json"])
def test_a_medium_that_does_not_close_its_files_gets_no_share(tmp_path: Path, name: str) -> None:
    """A second name would keep the share alive, so the ceremony ends without a root key."""
    planned = plan([], epoch=1, start=START, days=1000, trial=True)
    shares, second = _shares(tmp_path), tmp_path / "second"

    def link(_event: str, _args: tuple[object, ...]) -> None:
        if (shares[0] / name).exists() and not second.exists():
            os.link(shares[0] / name, second)

    with watched(link), pytest.raises((RootCeremonyError, OSError), match="other accounts|links"):
        perform(planned, public=tmp_path / "public", shares=shares)

    assert second.read_bytes() == b""
    assert not (tmp_path / "public").exists()
    assert [file for folder in shares if folder.exists() for file in folder.iterdir()] == []


def _machine(folder: Path, *, route: str = "", route6: str = "", swap: str = "") -> Path:
    (folder / "net").mkdir(parents=True)
    (folder / "net" / "route").write_text("Iface\tDestination\n" + route, encoding="ascii")
    (folder / "net" / "ipv6_route").write_text(route6, encoding="ascii")
    (folder / "swaps").write_text("Filename\tType\n" + swap, encoding="ascii")
    return folder


def test_a_network_a_swap_file_and_a_shared_medium_are_obstacles(tmp_path: Path) -> None:
    """Each is named, and a machine that does not say is refused too."""
    offline = _machine(tmp_path / "offline", route6="fe80 00 00 lo\n")
    assert obstacles([tmp_path], proc=offline) == []
    online = _machine(
        tmp_path / "online", route="eth0\t0000\n", route6="fe80 00 wlan0\n", swap="/swap file\n"
    )
    first, second, third = obstacles([tmp_path, tmp_path], proc=online)
    assert first.endswith("eth0, wlan0") and "swap" in second and "medium" in third
    (unknown,) = obstacles([tmp_path], proc=tmp_path / "absent")
    assert unknown.startswith("the state of the machine is not known")


@requires_proc
def test_four_media_are_told_apart() -> None:
    """Linux mounts these four as file systems of their own."""
    media = [Path(name) for name in ("/proc", "/sys", "/dev", "/dev/pts")]
    assert not any("medium" in text for text in obstacles(media))
    assert any("medium" in text for text in obstacles([*media, media[0]]))


def test_only_the_approved_plan_is_carried_out(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Another digest, a changed file and another kind of file are all refused."""
    planned = plan([], epoch=1, start=START, days=10, trial=True)
    file, digest = tmp_path / "plan.json", plan_digest(planned)
    file.write_text(json.dumps(planned), encoding="utf-8")
    assert approved_plan(file, digest) == planned
    for change in ({"epoch": 2}, {"schema": "another"}):
        changed = planned | change
        file.write_text(json.dumps(changed), encoding="utf-8")
        with pytest.raises(RootCeremonyError, match="not the plan"):
            approved_plan(file, digest)
    with pytest.raises(RootCeremonyError, match="not the plan"):
        approved_plan(file, plan_digest(changed))
    assert _run("root", "plan", "--trial", "--out", str(file)) == 2
    assert "File exists" in capsys.readouterr().out


def test_a_plan_keeps_to_the_limits_of_the_design(tmp_path: Path) -> None:
    """The validity is bounded, and a role key is certified once in a plan."""
    for epoch, days in ((0, 10), (1, 0), (1, 1827)):
        with pytest.raises(RootCeremonyError, match="1826 days"):
            plan([], epoch=epoch, start=START, days=days, trial=True)
    request = read_request(_request(tmp_path / "key"), trial=True)
    with pytest.raises(RootCeremonyError, match="same role key"):
        plan([request, request], epoch=1, start=START, days=10, trial=True)


def test_an_old_root_key_signs_only_for_its_own_plan_and_time(tmp_path: Path) -> None:
    """A plan names its root key, and the two kinds of plan are not exchanged."""
    one, other = _ceremony(tmp_path / "one"), _ceremony(tmp_path / "other")
    for start in (START - timedelta(seconds=1), START + timedelta(days=1000)):
        with pytest.raises(RootCeremonyError, match="does not hold"):
            plan_more(one, [], start=start)
    with pytest.raises(RootCeremonyError, match="not a root statement"):
        plan_more({"root_stem": one["root_stem"]}, [], start=START)
    planned = plan_more(one, [], start=START)
    shares = [
        folder / f"root-share-{n}.json" for n, folder in enumerate(_shares(tmp_path / "other"), 1)
    ]
    with pytest.raises(RootCeremonyError, match="another root key than the plan"):
        certify(planned, public=tmp_path, shares=shares[:2])
    with pytest.raises(RootCeremonyError, match="existing root key"):
        perform(planned, public=tmp_path, shares=_shares(tmp_path))
    assert certify(plan_more(other, [], start=START), public=tmp_path, shares=shares[1:])


def _revoke(folder: Path, name: str, start: str, *more: str) -> tuple[int, Path]:
    """Plan and sign a longer list from the one in ``folder``; return the status and the plan."""
    planned = folder.parent / f"{name}.json"
    root = ["--root", str(folder.parent / "public" / ROOT_FILE), "--start", start]
    return _run("root", "plan", *root, *more, "--out", str(planned)), planned


def test_a_role_key_is_revoked_and_stays_revoked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every later list keeps the entries before it and names its own time."""
    request = _request(tmp_path / "key")
    root = _ceremony(tmp_path, request)
    first = read_request(request, trial=True).stem
    second = HybridKey.generate("rigor_gate", 1).stem
    shares = [
        f"--share={folder}/root-share-{n}.json" for n, folder in enumerate(_shares(tmp_path), 1)
    ]
    folder = tmp_path / "public"
    for number, (stem, reason) in enumerate(((first, "the machine was stolen"), (second, "ended"))):
        listed = ["--revocations", str(folder / REVOCATIONS_FILE), "--revoke", stem, reason]
        status, planned = _revoke(
            folder, f"plan-{number}", f"2027-02-0{number + 1}T00:00:00Z", *listed
        )
        shown = capsys.readouterr().out
        assert status == 0 and f"revoked {stem}: {reason}" in shown
        assert f"entries in the list of revoked keys: {number + 1}" in shown
        folder = tmp_path / f"list-{number}"
        approved = ["--plan", str(planned), "--approve", shown.split()[-1], "--public", str(folder)]
        assert _run("root", "certify", *approved, *shares[number : number + 2]) == 0
        assert [file.name for file in folder.iterdir()] == [REVOCATIONS_FILE]
    text = verify(
        _load(folder / REVOCATIONS_FILE), root["root_key_bundle"], REVOCATIONS_TYPE, trial=True
    )
    signed = json.loads(text)
    assert signed["issued_at_utc"] == "2027-02-02T00:00:00Z"
    assert signed["entries"] == [
        {
            "revoked_stem": stem,
            "revoked_scope": "*",
            "reason": reason,
            "effective_at_utc": moment,
        }
        for stem, reason, moment in (
            (first, "the machine was stolen", "2027-02-01T00:00:00Z"),
            (second, "ended", "2027-02-02T00:00:00Z"),
        )
    ]


def test_a_list_is_lengthened_only_from_the_one_in_force(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An older time, a foreign list, a wrong name and half a request are refused."""
    root = _ceremony(tmp_path)
    current = _load(tmp_path / "public" / REVOCATIONS_FILE)
    stem = HybridKey.generate("release", 1).stem
    before = START - timedelta(seconds=1)
    for revoked, start, reason in (
        ([(stem, "why")], before, "newer than the new one"),
        ([(stem, " ")], START, "and a reason"),
        ([(stem, "why"), (stem, "why")], START, "once"),
        ([(root["root_stem"], "why")], START, "a role key"),
        ([("gotm:key:release:e0:" + "a" * 64, "why")], START, "a role key"),
    ):
        with pytest.raises(RootCeremonyError, match=reason):
            longer_list(current, root, revoked, start=start)
    other = _ceremony(tmp_path / "other")
    with pytest.raises(HybridKeyError, match="another key signed this"):
        longer_list(current, other, [(stem, "why")], start=START)
    for statement in ({}, root | {"root_stem": other["root_stem"]}):
        with pytest.raises(RootCeremonyError, match="not a root statement"):
            longer_list(current, statement, [(stem, "why")], start=START)
    signer = HybridKey.generate("root", 1)
    mine = {"root_stem": signer.stem, "root_key_bundle": signer.bundle, "dry_run": False}
    empty = signer.sign(REVOCATIONS_TYPE, {"issued_at_utc": "2027-01-01T00:00:00Z"}, trial=False)
    with pytest.raises(RootCeremonyError, match="malformed"):
        longer_list(empty, mine, [(stem, "why")], start=START)
    listed = ["--revocations", str(tmp_path / "public" / REVOCATIONS_FILE)]
    for half in (listed, ["--revoke", stem, "why"]):
        assert _revoke(tmp_path / "public", "half", "2027-02-01T00:00:00Z", *half)[0] == 2
        assert "at least one key" in capsys.readouterr().out
        assert _run("root", "plan", "--trial", *half, "--out", str(tmp_path / "new.json")) == 2
        assert "starts with an empty list" in capsys.readouterr().out


def test_live_shares_are_not_put_together_on_this_machine(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The later commands hold the live root key too, so they need the same machine."""
    live = _ceremony(tmp_path, trial=False)
    planned = tmp_path / "more.json"
    planned.write_text(json.dumps(plan_more(live, [], start=START)), encoding="utf-8")
    digest = plan_digest(plan_more(live, [], start=START))
    files = [folder / f"root-share-{n}.json" for n, folder in enumerate(_shares(tmp_path), 1)]
    given = [f"--share={file}" for file in files[:2]]
    approved = ["--plan", str(planned), "--approve", digest, "--public", str(tmp_path)]
    media = [file.parent for file in files[:2]]
    for command, folders in (
        (["certify", *approved, *given], [tmp_path, *media]),
        (["check", *given], media),
    ):
        assert _run("root", *command) == 2
        reasons = obstacles(folders)
        assert reasons and capsys.readouterr().out == f"refused: {'; '.join(reasons)}\n"
    with pytest.raises(RootCeremonyError, match="do not mix"):
        restore(files[0], files[1], trial=True)
    assert restore(files[0], files[1], trial=False).stem == live["root_stem"]


def _sealed(share: dict[str, Any]) -> dict[str, Any]:
    """Give a changed share the checksum that the changed parts have."""
    held = [f"{name}:{share['parts'][name]}" for name in sorted(share["parts"])]
    kind = "trial" if share["trial"] else "live"
    text = "\n".join([share["schema"], share["root_stem"], kind, str(share["share"]), *held])
    return share | {"sha256": hashlib.sha256(text.encode()).hexdigest()}


def test_shares_that_do_not_belong_together_are_refused() -> None:
    """Damage, a repeated share, another key and forged parts."""
    secret, stem = bytes(range(64)), "gotm:key:root:e1:" + "a" * 64
    first, second, third = split(secret, stem, trial=False)
    assert combine(first, second) == combine(third, second) == combine(first, third) == secret
    assert first["parts"] != split(secret, stem, trial=False)[0]["parts"]
    parts = {name: str(value) for name, value in dict(_parts(second)).items()}
    short = {name: base64.b64encode(b"short").decode() for name in parts}
    cases = [
        (first, "two different shares"),
        ({**second, "schema": "another"}, "not a share"),
        ({**second, "share": 4}, "not a share"),
        ({**second, "parts": []}, "not a share"),
        ({**second, "root_stem": stem[:-1] + "b"}, "different root keys"),
        ({**second, "trial": True}, "different root keys"),
        (_sealed({**second, "trial": True}), "different root keys"),
        ({**second, "parts": {**parts, "3": parts["2"]}}, "share 2 is damaged"),
        (_sealed({**second, "parts": {**parts, "3": "?"}}), "share 2 is damaged"),
        (_sealed({**second, "parts": {"2": parts["2"]}}), "two different shares"),
        (_sealed({**second, "parts": {**parts, "2": parts["3"]}}), "do not fit"),
        (_sealed({**second, "parts": {**parts, "3": short["3"]}}), "do not fit"),
    ]
    for other, reason in cases:
        with pytest.raises(RootShareError, match=reason):
            combine(first, other)


def _parts(share: dict[str, object]) -> dict[str, object]:
    held = share["parts"]
    assert isinstance(held, dict)
    return held


def test_shares_that_name_another_key_are_refused(tmp_path: Path) -> None:
    """The name is compared with the key that the parts give."""
    seeds = HybridKey.generate("root", 1).seeds
    for stem in ("gotm:key:root:e1:" + "a" * 64, "no name"):
        files = []
        for share in split(seeds, stem, trial=True)[:2]:
            files.append(tmp_path / f"{len(stem)}-{share['share']}.json")
            files[-1].write_text(json.dumps(share), encoding="utf-8")
        with pytest.raises(RootCeremonyError, match="another key than the one they name"):
            restore(files[0], files[1], trial=True)


def test_the_same_seeds_give_the_same_key_everywhere() -> None:
    """The digest was computed once and holds for every platform and library."""
    root = HybridKey.from_seeds("root", 1, bytes(64))
    assert (
        root.stem
        == "gotm:key:root:e1:7ff0e339079172e29eaff92bf4604e4ba79f0421fa8c723b26d26e6331750bd4"
    )
    gate = HybridKey.from_seeds("rigor_gate", 3, bytes(64))
    assert (
        gate.stem
        == "gotm:key:rigor_gate:e3:d68c2fb151ed4151e154c42e37e084ee0c094a757874b74560b7c78e456c4550"
    )
    assert HybridKey.from_seeds("rigor_gate", 3, gate.seeds).stem == gate.stem
    assert repr(gate.seeds) not in repr(gate)
    with pytest.raises(HybridKeyError, match="unknown role"):
        HybridKey.from_seeds("uwg_witness", 1, bytes(64))
    with pytest.raises(HybridKeyError, match="64 bytes"):
        HybridKey.from_seeds("root", 1, bytes(63))


ROLE_STEMS = {
    "approver": "c5aa7a310837c80c462f471b87c148aa5d974e46cb162f78d39943a046d02d76",
    "observer": "b752d42291caf0f5f60639211e9df21468f298cb70930ee9fdeaa985a2257c40",
    "custodian": "3e1c406c03e5e3a26ad2b7e5e601e1120b273029998f8c8e97157d4b0fe61fde",
}
"""Digest of the bundle that 64 zero bytes give each role, for every other implementation."""


@pytest.mark.parametrize("role", sorted(ROLE_STEMS))
def test_the_roles_of_a_governed_change_have_fixed_names(role: str) -> None:
    """Another program that knows the role computes the same name from the same seeds."""
    key = HybridKey.from_seeds(role, 1, bytes(64))
    assert key.algorithm == "ml-dsa-65"
    assert key.stem == f"gotm:key:{role}:e1:{ROLE_STEMS[role]}"
    assert ROLE_DAYS[role] == (30 if role == "approver" else 90)


def test_a_changed_envelope_is_refused() -> None:
    """Each field counts, and so does each of the two signatures."""
    key = HybridKey.generate("release", 1)
    good: dict[str, Any] = key.sign("text/x-test", {"a": 1}, trial=False)
    assert verify(good, key.bundle, "text/x-test", trial=False) == b'{"a":1}'
    other = HybridKey.generate("release", 1)
    for signer, kind in ((other, "text/x-test"), (key, "text/x-other")):
        with pytest.raises(HybridKeyError, match="another key signed this"):
            verify(good, signer.bundle, kind, trial=False)
    for half in (0, 1):
        changed = copy.deepcopy(good)
        size = len(base64.b64decode(changed["signatures"][half]["sig"]))
        changed["signatures"][half]["sig"] = base64.b64encode(bytes(size)).decode()
        with pytest.raises(HybridKeyError, match="a signature is wrong"):
            verify(changed, key.bundle, "text/x-test", trial=False)
        with pytest.raises(HybridKeyError, match="another key signed this"):
            verify(
                good | {"signatures": [good["signatures"][half]]},
                key.bundle,
                "text/x-test",
                trial=False,
            )
    for change in ({"signatures": None}, {"signatures": ["x"]}, {"payload": "?"}):
        with pytest.raises(HybridKeyError, match="malformed"):
            verify(good | change, key.bundle, "text/x-test", trial=False)
    with pytest.raises(HybridKeyError, match="not a public key bundle"):
        verify(good, key.bundle | {"pubkeys": {}}, "text/x-test", trial=False)


def test_a_role_key_asks_only_for_what_its_role_may_have(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The scope and the days are checked when the key is made; nothing is left behind."""
    for number, (scope, days) in enumerate(
        (("group", "1"), ("GROUP-A/a/b", "1"), ("*", "0"), ("*", str(ROLE_DAYS["reviewer"] + 1)))
    ):
        folder = tmp_path / str(number)
        asked = ["--role", "reviewer", "--scope", scope, "--days", days, "--out", str(folder)]
        assert _run("role-key", *asked) == 2
        assert "refused: " in capsys.readouterr().out
        assert not folder.exists()
    _request(tmp_path / "taken")
    with pytest.raises(FileExistsError):
        _request(tmp_path / "taken")


def test_a_request_is_signed_by_the_key_it_names(tmp_path: Path) -> None:
    """Nobody gets a certificate for a key that they do not hold."""
    mine, other = HybridKey.generate("release", 1), HybridKey.generate("release", 1)
    asked = {"bundle": other.bundle, "delegation_scope": "*", "valid_days": 1}
    file = tmp_path / "request.json"
    for claim, reason in (
        (asked, "another key signed this"),
        (asked | {"bundle": "text"}, "not a request"),
        (asked | {"more": 1}, "not a request"),
        (asked | {"bundle": mine.bundle, "delegation_scope": 5}, "the scope is"),
        (asked | {"bundle": mine.bundle, "valid_days": True}, "holds from 1 to 180 days"),
    ):
        file.write_text(json.dumps(mine.sign(REQUEST_TYPE, claim, trial=True)), encoding="utf-8")
        with pytest.raises(HybridKeyError, match=reason):
            read_request(file, trial=True)
    file.write_text("[]", encoding="utf-8")
    with pytest.raises(HybridKeyError, match="not a document"):
        read_document(file)


def test_a_library_without_the_signatures_is_named(tmp_path: Path) -> None:
    """The child removes the installed packages from its own path before it starts."""
    script = """
import sys
sys.path = [entry for entry in sys.path if not entry.endswith(("site-packages", "dist-packages"))]
sys.path.insert(0, sys.argv[1])
import argparse
from synapse_channel.cli_root_keys import add_root_key_parsers
parser = argparse.ArgumentParser()
add_root_key_parsers(parser.add_subparsers())
args = parser.parse_args(sys.argv[2:])
sys.exit(args.func(args))
"""
    source = Path(cli.__file__).resolve().parents[1]
    folder = tmp_path / "key"
    asked = ["role-key", "--role", "release", "--scope", "*", "--out", str(folder)]
    child = subprocess.run(
        [sys.executable, "-c", script, str(source), *asked],
        capture_output=True,
        text=True,
        check=False,
    )
    assert child.returncode == 2, child.stderr
    assert "OpenSSL 3.5" in child.stdout
    assert not folder.exists()
