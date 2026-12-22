# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — spend-ledger review findings on real ledgers
"""Exact arithmetic, expiry at the use boundary, window scope and migration."""

from __future__ import annotations

import contextlib
import hashlib
import json
import multiprocessing
import os
import re
import shlex
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Context, Decimal, localcontext
from pathlib import Path
from typing import Any

import pytest

from cli_e2e_helpers import run_cli
from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.core.spend_epoch import SpendEpochError, usable_grant
from synapse_channel.core.spend_ledger import (
    NOT_ADMITTED,
    VERSION_1_TO_2_MIGRATION,
    SpendLedger,
    SpendLedgerError,
)
from synapse_channel.core.spend_ledger_storage import enable_wal_durability
from test_spend_ledger import OWNER, PEER, T0, _config, _ledger, _request, _settle

NEXT_WINDOW = {
    "window_starts_at": "2026-11-01T00:00:00Z",
    "window_ends_at": "2026-12-01T00:00:00Z",
}
IN_NEXT = T0 + timedelta(days=31)


def _reasons(ledger: SpendLedger) -> list[str]:
    return [e["body"]["reason"] for e in ledger.audit("pool-a") if e["kind"] == "refusal"]


def test_a_fee_that_default_precision_would_round_away_is_counted(tmp_path: Path) -> None:
    """At precision 28, 100000000000 + 1E-18 rounds to the bound; exactly, it exceeds it."""
    ledger = _ledger(
        tmp_path,
        hard_bound="100000000000",
        cost_basis={"tax": "pre_tax", "fixed_fee": "0.000000000000000001", "minimum_charge": "0"},
    )
    refused = ledger.reserve(PEER, _request(upper_bound="100000000000"), now=T0)
    assert refused == {"admitted": False, "reason": NOT_ADMITTED}
    assert _reasons(ledger) == ["bound_exceeded"]
    fits = ledger.reserve(
        PEER, _request(key="k2", upper_bound="99999999999.999999999999999999"), now=T0
    )
    assert fits["admitted"] is True and fits["exposure"] == "100000000000.000000000000000000"
    status = SpendLedger(ledger.path, owner_hub_id=OWNER).status("pool-a", now=T0)  # reopened
    assert Decimal(str(status["headroom"])) == 0  # exactly zero, not a rounded remainder


@pytest.mark.parametrize(
    ("value", "match"),
    [
        ("1E-28", "18 decimals"),
        ("1" * 31, "at most 30 digits"),
        ("1E+19", "magnitude below"),
        ("0." + "0" * 17 + "12", "18 decimals"),
    ],
)
def test_quantities_outside_the_exact_domain_are_refused(
    tmp_path: Path, value: str, match: str
) -> None:
    ledger = _ledger(tmp_path)
    with pytest.raises(SpendLedgerError, match=match):
        ledger.configure(_config(hard_bound=value, cause="out of domain"), now=T0)
    assert ledger.reserve(PEER, _request(upper_bound=value), now=T0)["reason"] == NOT_ADMITTED


def test_fine_settlements_aggregate_exactly_across_a_reopen(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    grant = ledger.reserve(PEER, _request(upper_bound="10"), now=T0)
    for index in range(7):
        ledger.settle(
            PEER,
            _settle(
                str(grant["reservation_id"]),
                usage_ref=f"u{index}",
                amount="0.000000000000000001",
                final=False,
            ),
            now=T0,
        )
    status = SpendLedger(ledger.path, owner_hub_id=OWNER).status("pool-a", now=T0)
    assert status["settled"] == "7E-18"
    assert status["outstanding"] == "10.999999999999999993"


def test_a_legacy_row_outside_the_domain_fails_closed(tmp_path: Path) -> None:
    """A 0.99.35 ledger could hold an unbounded amount; evaluating it must refuse, not round."""
    ledger = _ledger(tmp_path)
    with contextlib.closing(sqlite3.connect(ledger.path)) as connection, connection:
        body = {
            "reservation_id": "rsv-legacy",
            "caller": PEER,
            "seat": "PROJ/old",
            "exposure": "1E+200",
            "epoch": 1,
            "expires_at": "2026-10-01T13:00:00+00:00",
        }
        connection.execute(
            "INSERT INTO events (pool_id, kind, recorded_at, body) VALUES (?, ?, ?, ?)",
            ("pool-a", "grant", T0.isoformat(), json.dumps(body)),
        )
    with pytest.raises(SpendLedgerError, match="cannot evaluate exactly|round"):
        ledger.status("pool-a", now=T0)
    with pytest.raises(SpendLedgerError, match="cannot evaluate exactly|round"):
        ledger.reserve(PEER, _request(key="k9"), now=T0)
    legacy_config = _config(hard_bound="1E-28")
    with contextlib.closing(sqlite3.connect(ledger.path)) as connection, connection:
        connection.execute(
            "INSERT INTO events (pool_id, kind, recorded_at, body) VALUES (?, ?, ?, ?)",
            (
                "pool-b",
                "pool_config",
                T0.isoformat(),
                json.dumps({**legacy_config, "pool_id": "pool-b"}),
            ),
        )
    with pytest.raises(SpendLedgerError, match="cannot evaluate exactly"):
        ledger.checkpoint("pool-b")


def test_an_expired_grant_is_never_usable_to_start_work(tmp_path: Path) -> None:
    """Expiry blocks new consumption even when the answer is replayed or queried later."""
    ledger = _ledger(tmp_path)
    grant = ledger.reserve(PEER, _request(wall_seconds=60), now=T0)
    late = T0 + timedelta(seconds=120)
    replay = ledger.reserve(PEER, _request(wall_seconds=60), now=late)
    assert replay == grant  # idempotent: the stored answer, byte for byte
    assert usable_grant(grant, [], now=T0) is True
    assert usable_grant(grant, [], now=T0, min_remaining_seconds=59) is True
    assert usable_grant(grant, [], now=T0, min_remaining_seconds=60) is False  # skew margin
    assert usable_grant(replay, [], now=late) is False
    assert ledger.status("pool-a", now=late)["outstanding"] == "11"  # expiry keeps exposure
    assert usable_grant({**grant, "expires_at": "soon"}, [], now=T0) is False
    assert (
        usable_grant({key: v for key, v in grant.items() if key != "expires_at"}, [], now=T0)
        is False
    )
    with pytest.raises(SpendEpochError, match="UTC offset"):
        usable_grant(grant, [], now=T0.replace(tzinfo=None))
    with pytest.raises(SpendEpochError, match="non-negative"):
        usable_grant(grant, [], now=T0, min_remaining_seconds=float("nan"))


def test_a_new_window_has_its_own_bound_keys_and_keeps_old_open_exposure(tmp_path: Path) -> None:
    """Idempotency and settled usage are per window; unresolved exposure carries over."""
    ledger = _ledger(tmp_path)
    spent = ledger.reserve(PEER, _request(key="k1", upper_bound="50"), now=T0)
    ledger.settle(PEER, _settle(str(spent["reservation_id"]), amount="45"), now=T0)
    held = ledger.reserve(PEER, _request(seat="PROJ/bob", key="k2", upper_bound="20"), now=T0)
    ledger.configure(_config(**NEXT_WINDOW, cause="next month"), now=IN_NEXT)

    reused = ledger.reserve(PEER, _request(key="k1", upper_bound="70"), now=IN_NEXT)
    assert reused["admitted"] is True and reused["reservation_id"] != spent["reservation_id"]
    status = ledger.status("pool-a", now=IN_NEXT)
    assert status["settled"] == "0"  # October's 45 is not charged to November
    assert status["outstanding"] == str(21 + 71)  # October's open grant still counts
    assert (
        ledger.reserve(PEER, _request(key="k3", upper_bound="9"), now=IN_NEXT)["admitted"] is False
    )
    query = {
        "pool_id": "pool-a",
        "seat": "PROJ/bob",
        "task": "t1",
        "operation": "call-1",
        "key": "k2",
    }
    assert ledger.query(PEER, query) == {"found": False}  # scoped to its own window
    old = ledger.settle(
        PEER, _settle(str(held["reservation_id"]), usage_ref="u9", amount="3"), now=IN_NEXT
    )
    assert old["settled"] is True
    assert ledger.status("pool-a", now=IN_NEXT)["outstanding"] == "71"


def test_the_pool_identity_cannot_change_once_a_reservation_was_granted(tmp_path: Path) -> None:
    """No silent unit or billing change while old amounts are open, nor once they settle."""
    ledger = _ledger(tmp_path)
    grant = ledger.reserve(PEER, _request(), now=T0)
    for change in (
        {"unit": "EUR"},
        {"billing_surface": "batch"},
        {"account_ref": "acct-ref-2"},
        {"cost_basis": {"tax": "post_tax", "fixed_fee": "1", "minimum_charge": "2"}},
    ):
        with pytest.raises(SpendLedgerError, match="once the pool has granted"):
            ledger.configure(_config(cause="change", **change), now=T0)
    ledger.configure(
        _config(hard_bound="90", cause="lower only"), now=T0
    )  # other fields may change
    ledger.settle(PEER, _settle(str(grant["reservation_id"])), now=T0)
    with pytest.raises(SpendLedgerError, match="configure a new pool instead"):
        ledger.configure(_config(unit="EUR", cause="now resolved"), now=T0)
    assert ledger.status("pool-a", now=T0)["revision"] == 2


def test_a_legacy_grant_without_a_window_belongs_to_the_window_it_was_decided_in(
    tmp_path: Path,
) -> None:
    ledger = _ledger(tmp_path)
    grant = ledger.reserve(PEER, _request(upper_bound="30"), now=T0)
    ledger.settle(PEER, _settle(str(grant["reservation_id"]), amount="30"), now=T0)
    with contextlib.closing(sqlite3.connect(ledger.path)) as connection, connection:
        row = connection.execute("SELECT seq, body FROM events WHERE kind = 'grant'").fetchone()
        body: dict[str, Any] = json.loads(row[1])
        body.pop("window")
        connection.execute("UPDATE events SET body = ? WHERE seq = ?", (json.dumps(body), row[0]))
    assert ledger.status("pool-a", now=T0)["settled"] == "30"
    ledger.configure(_config(**NEXT_WINDOW, cause="next month"), now=IN_NEXT)
    assert ledger.status("pool-a", now=IN_NEXT)["settled"] == "0"  # October's charge


@pytest.mark.parametrize(
    ("configured", "match"),
    [(False, "precedes its pool"), (True, "KeyError")],
)
def test_a_malformed_grant_record_fails_closed(
    tmp_path: Path, configured: bool, match: str
) -> None:
    """A grant before any configuration, or one missing fields, refuses the pool."""
    home = tmp_path / "spend"
    home.mkdir(mode=0o700)
    ledger = SpendLedger(home / "ledger.sqlite3", owner_hub_id=OWNER)
    if configured:
        ledger.configure(_config(), now=T0)
    with contextlib.closing(sqlite3.connect(ledger.path)) as connection, connection:
        connection.execute(
            "INSERT INTO events (pool_id, kind, recorded_at, body) VALUES (?, ?, ?, ?)",
            ("pool-a", "grant", T0.isoformat(), json.dumps({"reservation_id": "rsv-x"})),
        )
    with pytest.raises(SpendLedgerError, match=match):
        ledger.status("pool-a", now=T0)


TINY = Context(prec=3)  # an ambient context that rounds almost everything
BIG = "100000000000"
TINY_FEE = "0.000000000000000001"


def test_headroom_is_exact_even_under_a_rounding_ambient_context(tmp_path: Path) -> None:
    """The sign of an operand must not round outside EXACT."""
    ledger = _ledger(
        tmp_path,
        hard_bound=BIG + ".000000000000000001",
        cost_basis={"tax": "pre_tax", "fixed_fee": TINY_FEE, "minimum_charge": "0"},
    )
    with localcontext(TINY):
        grant = ledger.reserve(PEER, _request(upper_bound=BIG), now=T0)
        status = ledger.status("pool-a", now=T0)
        refused = ledger.reserve(PEER, _request(key="k2", upper_bound="0"), now=T0)
    assert grant["admitted"] is True
    assert status["outstanding"] == status["hard_bound"] == BIG + ".000000000000000001"
    assert Decimal(str(status["headroom"])) == 0
    assert refused == {"admitted": False, "reason": NOT_ADMITTED}  # the fee alone exceeds


def test_a_settlement_overrun_is_reported_exactly_and_replayed_identically(
    tmp_path: Path,
) -> None:
    """The stored settle answer agrees with the folded overrun."""
    ledger = _ledger(
        tmp_path,
        hard_bound=BIG,
        cost_basis={"tax": "pre_tax", "fixed_fee": "0", "minimum_charge": "0"},
    )
    with localcontext(TINY):
        grant = ledger.reserve(PEER, _request(upper_bound=BIG), now=T0)
        rid = str(grant["reservation_id"])
        first = ledger.settle(PEER, _settle(rid, amount=BIG, final=False), now=T0)
        over = _settle(rid, usage_ref="u2", amount=TINY_FEE, final=True)
        answer = ledger.settle(PEER, over, now=T0)
        replay = ledger.settle(PEER, over, now=T0)
        status = ledger.status("pool-a", now=T0)
    assert first["overrun"] is False
    assert answer["overrun"] is True and replay == answer
    assert status["overruns"] == [rid]
    assert status["settled"] == BIG + ".000000000000000001"


FIXTURE = Path(__file__).parent / "fixtures" / "spend_ledger_core_0_99_35.json"
K1 = (
    "('reserve' || char(0) || 'hub-peer' || char(0) || 'pool-a' || char(0) || 'PROJ/alice'"
    " || char(0) || 't1' || char(0) || 'call-1' || char(0) || 'k1')"
)


def _open_handles(path: Path) -> int:
    """Count this process's open descriptors on ``path`` (0 where /proc is absent)."""
    fds = Path("/proc/self/fd")
    if not fds.is_dir():
        return 0
    count = 0
    for entry in fds.iterdir():
        with contextlib.suppress(OSError):
            count += os.readlink(entry) == str(path)
    return count


def _legacy_ledger(tmp_path: Path) -> tuple[SpendLedger, dict[str, Any]]:
    """Restore the rows a released Core 0.99.35 ledger wrote, byte for byte, and open it."""
    path, dump = _restored_legacy_ledger(tmp_path)
    return SpendLedger(path, owner_hub_id=OWNER), dump


def _restored_legacy_ledger(tmp_path: Path) -> tuple[Path, dict[str, Any]]:
    """Restore the rows a released Core 0.99.35 ledger wrote, byte for byte, unopened."""
    dump: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    home = tmp_path / "legacy"
    home.mkdir(mode=0o700)
    path = home / "ledger.sqlite3"
    with contextlib.closing(sqlite3.connect(path)) as connection, connection:
        for statement in dump["schema"]:
            connection.execute(statement)
        connection.executemany(
            "INSERT INTO events (seq, pool_id, kind, recorded_at, body) VALUES (?, ?, ?, ?, ?)",
            dump["events"],
        )
        connection.executemany(
            "INSERT INTO operations (scope, digest, response) VALUES (?, ?, ?)",
            dump["operations"],
        )
        connection.execute(f"PRAGMA user_version={dump['user_version']}")
    path.chmod(0o600)
    return path, dump


def test_a_core_0_99_35_ledger_is_migrated_without_losing_an_answer(tmp_path: Path) -> None:
    """A retry after the upgrade replays; it never grants twice."""
    ledger, dump = _legacy_ledger(tmp_path)
    answers = dump["answers"]
    assert dump["user_version"] == 1
    with contextlib.closing(sqlite3.connect(ledger.path)) as connection, connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
    base = {"pool_id": "pool-a", "seat": "PROJ/alice", "task": "t1", "operation": "call-1"}
    assert ledger.query(PEER, {**base, "key": "k1"}) == {"found": True, "response": answers["k1"]}
    later = T0 + timedelta(minutes=5)
    assert ledger.reserve(PEER, _request(), now=later) == answers["k1"]
    assert ledger.reserve(PEER, _request(key="k2", upper_bound="200"), now=later) == answers["k2"]
    assert ledger.reserve(PEER, _request(pool_id="pool-z", key="kz"), now=later) == answers["kz"]
    bob = _request(seat="PROJ/bob", key="k3", upper_bound="5")
    assert ledger.reserve(PEER, bob, now=later) == answers["k3"]
    settle = _settle(str(answers["k1"]["reservation_id"]), final=False)
    assert ledger.settle(PEER, settle, now=later) == answers["settle_u1"]
    events = ledger.audit("pool-a")
    assert len([e for e in events if e["kind"] == "grant"]) == 2  # nothing new was granted
    assert len(events) == len([e for e in dump["events"] if e[1] == "pool-a"])
    status = ledger.status("pool-a", now=later)
    assert (status["settled"], status["outstanding"]) == ("5", "12")  # (11 - 5) + 6
    SpendLedger(ledger.path, owner_hub_id=OWNER)  # a second open finds version 2: no-op

    ledger.configure(_config(**NEXT_WINDOW, hard_bound="90", cause="next month"), now=IN_NEXT)
    fresh = ledger.reserve(PEER, _request(), now=IN_NEXT)
    assert fresh["admitted"] is True and fresh["reservation_id"] != answers["k1"]["reservation_id"]
    assert ledger.status("pool-a", now=IN_NEXT)["settled"] == "0"


@pytest.mark.parametrize(
    ("statement", "match"),
    [
        (
            "INSERT INTO operations (scope, digest, response) VALUES "
            "('reserve' || char(0) || 'hub-peer' || char(0) || 'pool-a' || char(0) || 'PROJ/x'"
            " || char(0) || 't' || char(0) || 'o' || char(0) || 'k', 'd',"
            ' \'{"admitted": false, "reason": "not-admitted"}\')',
            "no matching ledger event",
        ),
        (
            'UPDATE events SET body = \'{"pool_id": "pool-a"}\' WHERE seq = 1',
            "cannot be read for migration",
        ),
        ("UPDATE events SET body = '[]' WHERE kind = 'refusal'", "cannot be read for migration"),
        (f"UPDATE operations SET response = '[]' WHERE scope = {K1}", "answer is malformed"),
        (
            f"UPDATE operations SET response = '{{\"admitted\": true}}' WHERE scope = {K1}",
            "answer is malformed",
        ),
        (f"UPDATE operations SET response = '{{' WHERE scope = {K1}", "answer is malformed"),
        (f"UPDATE operations SET response = x'00' WHERE scope = {K1}", "answer is malformed"),
    ],
)
def test_a_legacy_ledger_that_cannot_be_matched_is_refused(
    tmp_path: Path, statement: str, match: str
) -> None:
    dump: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    home = tmp_path / "legacy"
    home.mkdir(mode=0o700)
    path = home / "ledger.sqlite3"
    with contextlib.closing(sqlite3.connect(path)) as connection, connection:
        for sql in dump["schema"]:
            connection.execute(sql)
        connection.executemany("INSERT INTO events VALUES (?, ?, ?, ?, ?)", dump["events"])
        connection.executemany("INSERT INTO operations VALUES (?, ?, ?)", dump["operations"])
        connection.execute(statement)
        connection.execute("PRAGMA user_version=1")
    path.chmod(0o600)
    assert _open_handles(path) == 0
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(SpendLedgerError, match=match):
        SpendLedger(path, owner_hub_id=OWNER)
    assert _open_handles(path) == 0  # the refused open closed its connection
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before  # nothing changed
    with contextlib.closing(sqlite3.connect(path)) as connection, connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1


def _documented_verification(ledger: Path) -> list[str]:
    """Return the CLI guide's ledger migration check as arguments, pointed at ``ledger``."""
    guide = (Path(__file__).resolve().parents[1] / "docs" / "cli.md").read_text(encoding="utf-8")
    block = re.search(
        r"```bash\n\s*(synapse verify-result migration --database LEDGER .*?)\n\s*```",
        guide,
        re.DOTALL,
    )
    assert block is not None, "the CLI guide shows how to verify a migrated ledger"
    words = shlex.split(block.group(1).replace("\\\n", " "))
    words[words.index("--database") + 1] = str(ledger)
    return words[1:]


def test_a_migrated_0_99_35_ledger_verifies_against_the_documented_digest(
    tmp_path: Path,
) -> None:
    """The guide's own command confirms the declared migration on the released rows."""
    ledger, _dump = _legacy_ledger(tmp_path)
    with contextlib.closing(sqlite3.connect(ledger.path)) as connection:
        assert connection.execute("SELECT version FROM schema_migrations").fetchall() == [
            ("spend-ledger-2",)
        ]
        assert connection.execute("SELECT * FROM store_migration_attempts").fetchall() == [
            ("spend-ledger-2", "spend-ledger-2", "applied")
        ]
    documented = _documented_verification(ledger.path)
    assert documented[documented.index("--migration") + 1] == VERSION_1_TO_2_MIGRATION.identity
    assert (
        documented[documented.index("--schema-sha256") + 1]
        == VERSION_1_TO_2_MIGRATION.schema_sha256
    )

    verified = run_cli(*documented)

    assert verified.returncode == 0, verified.output
    assert json.loads(verified.stdout)["result"] == "verified"


def test_a_0_99_35_ledger_with_a_changed_schema_is_refused_unchanged(tmp_path: Path) -> None:
    """An added index is not the layout the migration was declared for."""
    path, _dump = _restored_legacy_ledger(tmp_path)
    with contextlib.closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE INDEX operations_by_digest ON operations (digest)")
    before = hashlib.sha256(path.read_bytes()).hexdigest()

    with pytest.raises(SpendLedgerError, match="cannot migrate the spend ledger: .*base_schema"):
        SpendLedger(path, owner_hub_id=OWNER)

    assert _open_handles(path) == 0
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_an_empty_ledger_file_becomes_a_ledger(tmp_path: Path) -> None:
    """The empty file a racing first open created is completed, not refused."""
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    path = home / "ledger.sqlite3"
    path.touch(mode=0o600)

    SpendLedger(path, owner_hub_id=OWNER)

    with contextlib.closing(sqlite3.connect(path)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2


def test_a_dangling_symlink_at_the_ledger_path_is_refused_and_not_followed(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    target = home / "elsewhere.sqlite3"
    (home / "ledger.sqlite3").symlink_to(target)

    with pytest.raises(SpendLedgerError, match="symlink"):
        SpendLedger(home / "ledger.sqlite3", owner_hub_id=OWNER)

    assert not target.exists()


@pytest.fixture()
def rollback_mode_ledger(tmp_path: Path) -> Path:
    """Prepare a recognised ledger awaiting the transition to WAL mode."""
    home = tmp_path / "private"
    home.mkdir(mode=0o700)
    path = home / "ledger.sqlite3"
    SpendLedger(path, owner_hub_id=OWNER)
    with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as connection:
        assert connection.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",)
    return path


def test_wal_switch_retries_while_a_writer_holds_a_real_lock(rollback_mode_ledger: Path) -> None:
    """Activate WAL after a competing SQLite writer releases its lock."""
    ready = threading.Event()
    attempts = 0

    def trace(statement: str) -> None:
        """Signal the second actual WAL statement before the holder releases."""
        nonlocal attempts
        if statement == "PRAGMA journal_mode=WAL":
            attempts += 1
            if attempts == 2:
                ready.set()

    def switch() -> tuple[str, int, int]:
        """Use the durability entry point on a separate, real connection."""
        with contextlib.closing(
            sqlite3.connect(rollback_mode_ledger, timeout=3.0, isolation_level=None)
        ) as connection:
            connection.set_trace_callback(trace)
            try:
                enable_wal_durability(connection, rollback_mode_ledger)
                return (
                    str(connection.execute("PRAGMA journal_mode").fetchone()[0]),
                    int(connection.execute("PRAGMA synchronous").fetchone()[0]),
                    int(connection.execute("PRAGMA busy_timeout").fetchone()[0]),
                )
            finally:
                ready.set()

    with (
        contextlib.closing(sqlite3.connect(rollback_mode_ledger, isolation_level=None)) as holder,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        holder.execute("BEGIN IMMEDIATE")
        result = pool.submit(switch)
        try:
            assert ready.wait(timeout=HANG_GUARD_SECONDS)
        finally:
            holder.rollback()
        assert result.result(timeout=HANG_GUARD_SECONDS) == ("wal", 2, 3000)
    assert attempts >= 2


@pytest.mark.parametrize("budget_ms", (0, 5, 100))
def test_wal_switch_respects_timeout_under_retained_contention(
    rollback_mode_ledger: Path, budget_ms: int
) -> None:
    """Leave rollback mode and the configured timeout intact when contention persists."""
    with (
        contextlib.closing(sqlite3.connect(rollback_mode_ledger, isolation_level=None)) as holder,
        contextlib.closing(
            sqlite3.connect(rollback_mode_ledger, timeout=budget_ms / 1000, isolation_level=None)
        ) as connection,
    ):
        holder.execute("BEGIN IMMEDIATE")
        try:
            with pytest.raises(sqlite3.OperationalError) as failure:
                enable_wal_durability(connection, rollback_mode_ledger)
            assert failure.value.sqlite_errorcode == sqlite3.SQLITE_BUSY
        finally:
            holder.rollback()
        assert connection.execute("PRAGMA busy_timeout").fetchone() == (budget_ms,)
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("delete",)


def test_wal_switch_preserves_non_busy_sqlite_refusals(rollback_mode_ledger: Path) -> None:
    """Keep SQLite's transaction-mode refusal distinct from retryable contention."""
    with contextlib.closing(
        sqlite3.connect(rollback_mode_ledger, isolation_level=None)
    ) as connection:
        connection.execute("BEGIN")
        connection.execute("SELECT count(*) FROM operations").fetchone()
        with pytest.raises(sqlite3.OperationalError, match="within a transaction") as failure:
            enable_wal_durability(connection, rollback_mode_ledger)
        assert failure.value.sqlite_errorcode == sqlite3.SQLITE_ERROR
        assert connection.in_transaction


def _open_concurrently(path: str, barrier: threading.Barrier) -> None:
    barrier.wait()
    SpendLedger(Path(path), owner_hub_id=OWNER)


def _concurrent_opens(path: Path) -> list[int | None]:
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2)
    openers = [
        context.Process(target=_open_concurrently, args=(str(path), barrier)) for _ in range(2)
    ]
    for opener in openers:
        opener.start()
    for opener in openers:
        opener.join(timeout=60)
    return [opener.exitcode for opener in openers]


def test_concurrent_first_opens_of_a_new_ledger_both_succeed(tmp_path: Path) -> None:
    """Before the shared layout step the second open failed on an existing table."""
    for round_number in range(3):
        home = tmp_path / f"home-{round_number}"
        home.mkdir(mode=0o700)
        path = home / "ledger.sqlite3"

        assert _concurrent_opens(path) == [0, 0]
        with contextlib.closing(sqlite3.connect(path)) as connection:
            assert connection.execute("PRAGMA user_version").fetchone()[0] == 2


def test_concurrent_opens_of_a_0_99_35_ledger_migrate_it_once(tmp_path: Path) -> None:
    for round_number in range(3):
        root = tmp_path / f"round-{round_number}"
        root.mkdir()
        path, _dump = _restored_legacy_ledger(root)

        assert _concurrent_opens(path) == [0, 0]
        with contextlib.closing(sqlite3.connect(path)) as connection:
            assert connection.execute(
                "SELECT count(*) FROM store_migration_attempts"
            ).fetchone() == (1,)
