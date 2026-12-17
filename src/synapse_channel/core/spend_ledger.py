# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the pool owner's durable, serialized spend ledger
"""Decide shared-pool reservations in one owner-only, serialized SQLite ledger.

The pool owner's hub keeps this ledger apart from its replicated event journal, so
no balance ever reaches a peer's mirror. Every decision runs in one ``BEGIN
IMMEDIATE`` transaction: it replays the pool's events, checks the invariant of
:mod:`synapse_channel.core.spend_pool`, appends the outcome and stores the response
under the request's idempotency scope before committing. Any number of processes
may share the file, and SQLite serializes them.

- **Idempotency.** A reservation's scope is (caller hub, pool, quota window, seat,
  task, operation, key). An identical retry returns the stored response; changed
  content is refused as ``idempotency_conflict``. :meth:`SpendLedger.query` returns
  the stored response for a scope without creating anything, which is how a caller
  recovers a lost reply.
- **Exact amounts.** Every public method runs in the
  :data:`~synapse_channel.core.spend_pool.EXACT` context, so no sum, difference,
  sign or comparison of an amount can round; one that would fails closed.
- **Schema.** Version 2 adds the window to reservation scopes. A version 1 ledger
  (Core 0.99.35) takes the declared migration :data:`VERSION_1_TO_2_MIGRATION` when
  first opened: each stored reservation answer is re-keyed to the window in effect
  when it was decided, so a retry still replays it. A record that cannot be matched
  refuses the ledger, and a schema other than the released one is refused unchanged.
- **Uniform refusal.** A refused requester sees only
  ``{"admitted": false, "reason": "not-admitted"}``. The detailed reason is an audit
  row that only the operator reads. A request for an unknown pool, from a caller the
  pool does not grant, or a settlement of a reservation the caller does not hold
  writes nothing: no event, no stored answer and no cached state, so a peer cannot
  change another pool's chain digest or grow the ledger with invented pools. A hub that
  does not own the pool, such as a standby holding a copy before it fails over, writes
  nothing for a peer's reservation or settlement either: its copy must keep reproducing
  the checkpoint a signed revocation names, and no refusal may be stored under a key the
  peer retries once that hub is the owner. All these refusals are counted in memory
  instead (:meth:`SpendLedger.unrecorded_refusals`).
- **Operator acts.** Configuring a pool and reconciling a reservation are local
  operations on the owner host. They are never exposed over the wire.
"""

from __future__ import annotations

import functools
import hashlib
import json
import sqlite3
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import DecimalException, localcontext
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, ParamSpec, TypeVar, cast

from synapse_channel.core.errors import SynapseError
from synapse_channel.core.protocol import loads_document
from synapse_channel.core.secure_path import (
    SecurePathError,
    assert_owner_only_dir_path,
    assert_owner_only_file_path,
    create_owner_only_file,
)
from synapse_channel.core.spend_epoch import (
    OwnerRevocation,
    SpendEpochError,
    failover_cause,
    pool_ledger_digest,
    verify_owner_revocation,
)
from synapse_channel.core.spend_ledger_storage import (
    CachedPool,
    StorageStamp,
    capture_storage_stamp,
    enable_wal_durability,
    refuse_symlink_sidecars,
    restrict_wal_sidecars,
    stamp_matches_live,
)
from synapse_channel.core.spend_pool import (
    EXACT,
    PROVENANCES,
    PoolConfig,
    PoolState,
    Reservation,
    ReservationRequest,
    SpendPoolError,
    apply_event,
    fold,
    quantity,
    token,
    validate_config,
    validate_request,
)
from synapse_channel.core.spend_refusal_counts import UnrecordedRefusals
from synapse_channel.core.spend_seal_release import (
    find_journal_seal_document,
    parse_seal_release_request,
)
from synapse_channel.core.store_migration import (
    DeclaredMigration,
    MigrationRefused,
    apply_declared_migration,
    create_layout,
)

if TYPE_CHECKING:
    from synapse_channel.core.persistence import EventStore

SCHEMA_VERSION: Final = 2
"""SQLite schema version written by this implementation; version 1 is migrated."""

_LEGACY_SCHEMA_VERSION: Final = 1
"""Core 0.99.35 ledgers: reservation scopes without the quota window."""

NOT_ADMITTED: Final = "not-admitted"
"""The only refusal reason a requester ever sees."""

_SCHEMA = (
    """CREATE TABLE events (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        pool_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        body TEXT NOT NULL
    )""",
    "CREATE INDEX events_by_pool ON events (pool_id, seq)",
    """CREATE TABLE operations (
        scope TEXT PRIMARY KEY,
        digest TEXT NOT NULL,
        response TEXT NOT NULL
    )""",
)
_SETTLE_FIELDS = frozenset(
    {"pool_id", "reservation_id", "usage_ref", "amount", "provenance", "final"}
)
_RECONCILE_FIELDS = frozenset({"pool_id", "reservation_id", "amount", "evidence_ref", "cause"})
_QUERY_FIELDS = frozenset({"pool_id", "seat", "task", "operation", "key"})
_VERIFY_FIELDS = frozenset({"pool_id", "reservation_id"})


def _checked_fold(events: list[dict[str, Any]]) -> PoolState:
    """Fold a pool's events, failing closed on a malformed record or one outside the domain."""
    try:
        return fold(events)
    except (DecimalException, KeyError, TypeError, ValueError) as exc:  # SpendPoolError too
        raise SpendLedgerError(
            f"the ledger holds a record this version cannot evaluate exactly: {exc!r}"
        ) from exc


def _checked_apply(state: PoolState, event: Mapping[str, Any]) -> None:
    """Apply one committed ledger event to ``state``, failing closed on domain errors."""
    try:
        apply_event(state, event)
    except (DecimalException, KeyError, TypeError, ValueError) as exc:  # SpendPoolError too
        raise SpendLedgerError(
            f"the ledger holds a record this version cannot evaluate exactly: {exc!r}"
        ) from exc


@dataclass
class _TxSession:
    """Track pool state snapshots and staged appends within one write transaction."""

    connection: sqlite3.Connection
    pre_stamp: StorageStamp | None
    loaded: dict[str, tuple[PoolState, int, int]] = field(default_factory=dict)
    appended: dict[str, list[tuple[int, str, dict[str, Any]]]] = field(default_factory=dict)


_P = ParamSpec("_P")
_R = TypeVar("_R")


def _exact(method: Callable[_P, _R]) -> Callable[_P, _R]:
    """Run ``method`` with every amount operation in ``EXACT``; rounding fails closed."""

    @functools.wraps(method)
    def run(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        try:
            with localcontext(EXACT):
                return method(*args, **kwargs)
        except DecimalException as exc:
            raise SpendLedgerError("exact arithmetic would have to round") from exc

    return run


class SpendLedgerError(SynapseError, ValueError):
    """Raised when the ledger is unavailable or an operator act is invalid."""

    code = "spend_ledger"


def _canonical(document: Mapping[str, Any]) -> str:
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _digest(document: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical(document).encode("ascii")).hexdigest()


def _scope(*parts: str) -> str:
    return "\x00".join(parts)


def _refusal(field: str) -> dict[str, object]:
    return {field: False, "reason": NOT_ADMITTED}


def _require_aware(now: datetime) -> None:
    if now.tzinfo is None:
        raise SpendLedgerError("the evaluation time must include a UTC offset")


def _legacy_decision(scope: str, response: object) -> str:
    """Return the grant id of a stored grant, or ``scope`` for a stored refusal."""
    try:
        answer = loads_document(response) if isinstance(response, str) else None
    except ValueError:
        answer = None
    if isinstance(answer, dict) and answer.get("admitted") is not True:
        return scope
    grant_id = answer.get("reservation_id") if isinstance(answer, dict) else None
    if not isinstance(grant_id, str):
        raise SpendLedgerError(
            "a version 1 reservation answer is malformed; "
            "the ledger needs operator repair before it can be used"
        )
    return grant_id


def _legacy_windows(connection: sqlite3.Connection) -> dict[str, str]:
    """Map each grant id and each refused scope to the window it was decided in."""
    windows: dict[str, str] = {}
    current: dict[str, str] = {}
    rows = connection.execute("SELECT pool_id, kind, body FROM events ORDER BY seq")
    try:
        for pool_id, kind, raw in rows:
            body = loads_document(raw)
            if kind == "pool_config":
                current[pool_id] = validate_config(body).window_id
            elif kind == "grant":
                windows[body["reservation_id"]] = current.get(pool_id, "")
            elif kind == "refusal" and "key" in body["request"]:
                request = body["request"]
                scope = _scope(
                    "reserve",
                    body["caller"],
                    pool_id,
                    request["seat"],
                    request["task"],
                    request["operation"],
                    request["key"],
                )
                windows[scope] = current.get(pool_id, "")
    except (SpendPoolError, KeyError, TypeError, ValueError) as exc:
        raise SpendLedgerError(
            f"a version 1 ledger event cannot be read for migration: {exc}"
        ) from exc
    return windows


def _rekey_window_scopes(connection: sqlite3.Connection) -> None:
    """Re-key version 1 reservation answers to their window, losing none.

    Core 0.99.35 stored a reservation's answer under a scope without the quota
    window. Each such answer is moved to the scope of the window in effect when it
    was decided, so an identical retry or a query still finds it. A record it cannot
    match raises instead of dropping an answer, which rolls the migration back.
    """
    windows = _legacy_windows(connection)
    rows = connection.execute("SELECT scope, response FROM operations").fetchall()
    for scope, response in rows:
        parts = scope.split("\x00")
        if parts[0] != "reserve" or len(parts) != 7:
            continue
        window = windows.get(_legacy_decision(scope, response))
        if window is None:
            raise SpendLedgerError(
                "a version 1 reservation answer has no matching ledger event; "
                "the ledger needs operator repair before it can be used"
            )
        connection.execute(
            "UPDATE operations SET scope = ? WHERE scope = ?",
            (_scope(*parts[:3], window, *parts[3:]), scope),
        )


VERSION_1_TO_2_MIGRATION: Final = DeclaredMigration(
    identity="spend-ledger-2",
    # The layout released Core 0.99.35 wrote; version 2 keeps it and re-keys rows.
    base_schema_sha256="627b9c335c67e3fcfbc54764d719ba3577d1113ae512004a6b6852594d1514c9",
    statements=(),
    # Version 2 as migrated, with the migration bookkeeping tables.
    schema_sha256="4a4f6e31d16d55ac1eb3057a3fb2eb6e0933f1fd617144aa78445a702bb847d0",
    user_version=SCHEMA_VERSION,
    step=_rekey_window_scopes,
)
"""The migration a version 1 (Core 0.99.35) ledger takes when it is opened.

``synapse verify-result migration --database LEDGER --migration spend-ledger-2
--schema-sha256`` with this declaration's ``schema_sha256`` verifies a migrated
ledger; a ledger created at version 2 has no migration to verify.
"""


class SpendLedger:
    """The owner-only spend ledger of one pool-owner hub.

    Parameters
    ----------
    path : str | Path
        The ledger file. Its directory must already be owner-only; the file is
        created owner-only.
    owner_hub_id : str
        This hub's id. A pool configured for another owner grants nothing here.
    """

    def __init__(self, path: str | Path, *, owner_hub_id: str) -> None:
        self.path = Path(path).expanduser()
        self.owner_hub_id = owner_hub_id
        self._cache_lock = threading.RLock()
        self._pool_cache: dict[str, CachedPool] = {}
        self._unrecorded = UnrecordedRefusals()
        with closing(self._connect()):
            pass

    def unrecorded_refusals(self) -> dict[str, int]:
        """Return this process's totals of the requests refused without any ledger write.

        The totals live in memory only: they reset when the process restarts, and another
        ``SpendLedger`` opened on the same file counts from zero.
        """
        return self._unrecorded.totals()

    def _unrecorded_refusal(
        self, field: str, caller: str, state: PoolState, reason: str
    ) -> dict[str, object]:
        """Count a refusal that writes nothing, then return the uniform refusal.

        ``reason`` names it for a configured pool; for an unconfigured one it is
        ``unknown_pool``.
        """
        self._unrecorded.record(reason if state.config is not None else "unknown_pool", caller)
        return _refusal(field)

    def _connect(self) -> sqlite3.Connection:
        """Open the version-checked WAL ledger inside its owner-only directory."""
        try:
            assert_owner_only_dir_path(self.path.parent, purpose="spend ledger directory")
            refuse_symlink_sidecars(self.path)
            if not create_owner_only_file(self.path):
                if self.path.is_symlink():
                    raise SpendLedgerError("the spend ledger must not be a symlink")
                assert_owner_only_file_path(self.path, purpose="spend ledger")
            connection = sqlite3.connect(self.path, timeout=10.0, isolation_level=None)
        except SecurePathError as exc:
            raise SpendLedgerError(str(exc)) from exc
        except (sqlite3.Error, OSError) as exc:
            if "symlink" in str(exc):
                raise SpendLedgerError(str(exc)) from exc
            raise SpendLedgerError("cannot open the spend ledger") from exc
        try:
            connection.execute("PRAGMA busy_timeout=10000")
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version == 0:
                # An empty file is new; a version 0 file with tables is someone else's.
                if not create_layout(connection, _SCHEMA, user_version=SCHEMA_VERSION):
                    raise SpendLedgerError("an unversioned spend ledger is refused")
                version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version == _LEGACY_SCHEMA_VERSION:
                apply_declared_migration(
                    connection, VERSION_1_TO_2_MIGRATION, attempt=VERSION_1_TO_2_MIGRATION.identity
                )
            elif version != SCHEMA_VERSION:
                raise SpendLedgerError(f"unsupported spend ledger version {version}")
            enable_wal_durability(connection, self.path)
        except BaseException as exc:
            connection.close()  # on every failure, interrupts included; only these map
            if isinstance(exc, MigrationRefused):
                raise SpendLedgerError(f"cannot migrate the spend ledger: {exc}") from exc
            if isinstance(exc, (RuntimeError, OSError)):
                raise SpendLedgerError(str(exc)) from exc
            if isinstance(exc, sqlite3.Error):
                raise SpendLedgerError("the spend ledger is not a valid database") from exc
            raise
        return connection

    @contextmanager
    def _transaction(self) -> Iterator[_TxSession]:
        """Hold the ledger's write lock for one decision; roll back on any error."""
        with self._cache_lock:
            with closing(self._connect()) as connection:
                connection.execute("BEGIN IMMEDIATE")
                session = _TxSession(
                    connection=connection,
                    pre_stamp=capture_storage_stamp(self.path),
                )
                try:
                    yield session
                    restrict_wal_sidecars(self.path)
                except BaseException as exc:
                    connection.execute("ROLLBACK")
                    self._invalidate_pools(set(session.loaded) | set(session.appended))
                    if isinstance(exc, OSError):
                        raise SpendLedgerError(str(exc)) from exc
                    raise
                connection.execute("COMMIT")
                try:
                    restrict_wal_sidecars(self.path)
                except OSError as exc:
                    self._invalidate_pools(set(session.loaded) | set(session.appended))
                    raise SpendLedgerError(str(exc)) from exc
            self._commit_cache(session)

    def _invalidate_pools(self, pool_ids: set[str]) -> None:
        """Drop cached state for every pool named in ``pool_ids``."""
        for pool_id in pool_ids:
            self._pool_cache.pop(pool_id, None)

    def _commit_cache(self, session: _TxSession) -> None:
        """Update the in-memory pool cache strictly after ``COMMIT`` and close."""
        post_stamp = capture_storage_stamp(self.path)
        touched = set(session.loaded) | set(session.appended)
        if post_stamp is None:
            self._invalidate_pools(touched)
            return
        for pool_id, events in session.appended.items():
            base = session.loaded.get(pool_id)
            if base is None:
                self._pool_cache.pop(pool_id, None)
                continue
            state, row_count, max_seq = base
            for seq, kind, body in events:
                _checked_apply(state, {"seq": seq, "kind": kind, "body": body})
                row_count += 1
                max_seq = seq
            self._pool_cache[pool_id] = CachedPool(post_stamp, row_count, max_seq, state)
        for pool_id, (state, row_count, max_seq) in session.loaded.items():
            if pool_id not in session.appended and state.config is not None:
                self._pool_cache[pool_id] = CachedPool(post_stamp, row_count, max_seq, state)
        if session.appended:
            for other_id, entry in list(self._pool_cache.items()):
                if other_id in touched:
                    continue
                if stamp_matches_live(entry.stamp, session.pre_stamp):
                    self._pool_cache[other_id] = CachedPool(
                        post_stamp, entry.row_count, entry.max_seq, entry.state
                    )
                else:
                    self._pool_cache.pop(other_id, None)

    @staticmethod
    def _reserve_scope(state: PoolState, caller: str, request: Mapping[str, Any]) -> str:
        """Return the idempotency scope: caller, pool, window, seat, task, operation, key."""
        window = state.config.window_id if state.config is not None else ""
        return _scope(
            "reserve",
            caller,
            str(request["pool_id"]),
            window,
            str(request["seat"]),
            str(request["task"]),
            str(request["operation"]),
            str(request["key"]),
        )

    @staticmethod
    def _events(connection: sqlite3.Connection, pool_id: str) -> list[dict[str, Any]]:
        rows = connection.execute(
            "SELECT seq, kind, body FROM events WHERE pool_id = ? ORDER BY seq", (pool_id,)
        ).fetchall()
        return [
            {"seq": seq, "kind": kind, "body": loads_document(body)} for seq, kind, body in rows
        ]

    @staticmethod
    def _pool_summary(connection: sqlite3.Connection, pool_id: str) -> tuple[int, int]:
        row = connection.execute(
            "SELECT COUNT(*), COALESCE(MAX(seq), 0) FROM events WHERE pool_id = ?", (pool_id,)
        ).fetchone()
        return int(row[0]), int(row[1])

    def _resolve_pool(
        self,
        connection: sqlite3.Connection,
        pool_id: str,
        live_stamp: StorageStamp | None,
    ) -> tuple[PoolState, int, int]:
        """Return an isolated ``PoolState`` from cache when valid, else fold SQLite."""
        row_count, max_seq = self._pool_summary(connection, pool_id)
        cached = self._pool_cache.get(pool_id)
        if (
            cached is not None
            and cached.row_count == row_count
            and cached.max_seq == max_seq
            and stamp_matches_live(cached.stamp, live_stamp)
        ):
            return cached.state.clone(), row_count, max_seq
        events = self._events(connection, pool_id)
        state = _checked_fold(events)
        actual_max = int(events[-1]["seq"]) if events else 0
        return state, len(events), actual_max

    def _session_pool(self, session: _TxSession, pool_id: str) -> PoolState:
        """Load ``pool_id`` inside ``session`` without mutating the shared cache."""
        existing = session.loaded.get(pool_id)
        if existing is not None:
            return existing[0]
        state, row_count, max_seq = self._resolve_pool(
            session.connection, pool_id, session.pre_stamp
        )
        session.loaded[pool_id] = (state, row_count, max_seq)
        return state

    def _load_pool(self, pool_id: str) -> PoolState:
        """Read ``pool_id`` in one connection and refresh its post-close cache entry."""
        with self._cache_lock:
            with closing(self._connect()) as connection:
                live_stamp = capture_storage_stamp(self.path)
                state, row_count, max_seq = self._resolve_pool(connection, pool_id, live_stamp)
            post_stamp = capture_storage_stamp(self.path)
            if post_stamp is not None and state.config is not None:
                self._pool_cache[pool_id] = CachedPool(post_stamp, row_count, max_seq, state)
            return state.clone()

    @classmethod
    def _pool(cls, connection: sqlite3.Connection, pool_id: str) -> PoolState:
        return _checked_fold(cls._events(connection, pool_id))

    @staticmethod
    def _append(
        connection: sqlite3.Connection,
        pool_id: str,
        kind: str,
        body: Mapping[str, Any],
        now: datetime,
    ) -> int:
        cursor = connection.execute(
            "INSERT INTO events (pool_id, kind, recorded_at, body) VALUES (?, ?, ?, ?)",
            (pool_id, kind, now.isoformat(), _canonical(body)),
        )
        return int(cursor.lastrowid or 0)

    def _stage_append(
        self,
        session: _TxSession,
        pool_id: str,
        kind: str,
        body: Mapping[str, Any],
        now: datetime,
    ) -> int:
        """Append one event inside ``session`` and queue it for post-commit cache fold."""
        sequence = self._append(session.connection, pool_id, kind, body, now)
        session.appended.setdefault(pool_id, []).append((sequence, kind, dict(body)))
        return sequence

    @staticmethod
    def _stored(
        connection: sqlite3.Connection, scope: str, digest: str, field: str
    ) -> dict[str, object] | None:
        """Return the stored response for ``scope``; a changed request is a conflict."""
        row = connection.execute(
            "SELECT digest, response FROM operations WHERE scope = ?", (scope,)
        ).fetchone()
        if row is None:
            return None
        if row[0] != digest:
            return {field: False, "reason": "idempotency_conflict"}
        stored: dict[str, object] = loads_document(row[1])
        return stored

    @staticmethod
    def _store(
        connection: sqlite3.Connection, scope: str, digest: str, response: Mapping[str, object]
    ) -> None:
        connection.execute(
            "INSERT INTO operations (scope, digest, response) VALUES (?, ?, ?)",
            (scope, digest, _canonical(response)),
        )

    @_exact
    def configure(self, document: object, *, now: datetime) -> dict[str, object]:
        """Append one operator configuration of a pool; return its pool id and revision.

        The unit, billing surface, account and tax basis are fixed once the pool has
        granted a reservation, in any window, so the ledger never sums unlike amounts.

        Parameters
        ----------
        document : object
            Untrusted pool configuration document.
        now : datetime
            Current time; it must be timezone-aware.

        Returns
        -------
        dict[str, object]
            The pool id and its new revision.

        Raises
        ------
        SpendLedgerError
            When the document is invalid, lowers the owner epoch, or changes the pool's
            unit, billing surface, account or tax basis after a grant.
        """
        _require_aware(now)
        try:
            config = validate_config(document)
        except SpendPoolError as exc:
            raise SpendLedgerError(str(exc)) from exc
        body = dict(cast("Mapping[str, Any]", document))  # validate_config proved the shape
        with self._transaction() as session:
            state = self._session_pool(session, config.pool_id)
            if state.config is not None and config.epoch < state.config.epoch:
                raise SpendLedgerError("the owner epoch cannot go backwards")
            if state.config is not None and state.reservations:
                previous = state.config
                identity = ("unit", "billing_surface", "account_ref", "tax")
                if any(getattr(previous, name) != getattr(config, name) for name in identity):
                    raise SpendLedgerError(
                        "the unit, billing surface, account or tax basis cannot change "
                        "once the pool has granted a reservation; configure a new pool instead"
                    )
            revision = state.revision + 1
            self._stage_append(session, config.pool_id, "pool_config", body, now)
        return {"pool_id": config.pool_id, "revision": revision}

    @_exact
    def reserve(self, caller: str, document: object, *, now: datetime) -> dict[str, object]:
        """Decide one reservation for ``caller`` (the verified peer hub).

        Parameters
        ----------
        caller : str
            The verified peer hub asking for the reservation.
        document : object
            Untrusted reservation request document.
        now : datetime
            Current time; it must be timezone-aware.

        Returns
        -------
        dict[str, object]
            A grant (``admitted`` true, with the reservation id, epoch, configuration
            revision, sequence, expiry, exposure and unit), the uniform refusal, or
            ``idempotency_conflict`` for a changed request under a used key.
        """
        _require_aware(now)
        try:
            request = validate_request(document)
        except SpendPoolError:
            return _refusal("admitted")
        digest = _digest({"caller": caller, **request.document()})
        with self._transaction() as session:
            state = self._session_pool(session, request.pool_id)
            scope = self._reserve_scope(state, caller, request.document())
            stored = self._stored(session.connection, scope, digest, "admitted")
            if stored is not None:
                return stored
            if state.config is None or (caller, request.project) not in state.config.grantees:
                # Nothing is written for a pool the caller may not use (an unknown pool
                # included): its chain digest and the ledger's size stay out of reach.
                return self._unrecorded_refusal("admitted", caller, state, "caller_not_granted")
            if state.config.owner_hub_id != self.owner_hub_id:
                # A non-owner's copy stays the checkpointed one.
                return self._unrecorded_refusal("admitted", caller, state, "not_owner")
            reason = self._refusal_reason(state, caller, request, now)
            if reason is not None:
                self._stage_append(
                    session,
                    request.pool_id,
                    "refusal",
                    {"caller": caller, "reason": reason, "request": request.document()},
                    now,
                )
                response = _refusal("admitted")
            else:
                response = self._grant(session, state, caller, request, scope, now)
            self._store(session.connection, scope, digest, response)
        return response

    def _refusal_reason(
        self, state: PoolState, caller: str, request: ReservationRequest, now: datetime
    ) -> str | None:
        config = cast("PoolConfig", state.config)  # reserve answered an unknown pool already
        checks = (
            (config.epoch in state.revoked_epochs, "epoch_revoked"),
            (request.unit != config.unit, "unit_mismatch"),
            (request.tax != config.tax, "tax_basis_mismatch"),
            (request.price_revision != config.price_revision, "price_revision_mismatch"),
            (not config.window_starts_at <= now < config.window_ends_at, "outside_window"),
            (request.depth > config.max_depth, "depth_exceeded"),
            (request.wall_seconds > config.max_wall_seconds, "wall_time_exceeded"),
            (bool(state.overruns()), "unreconciled_overrun"),
            (
                len(state.active_seats(now) | {request.seat}) > config.max_agents,
                "agents_exceeded",
            ),
            (
                state.settled(config.window_id)
                + state.outstanding()
                + config.exposure(request.upper_bound)
                > config.hard_bound,
                "bound_exceeded",
            ),
        )
        return next((reason for failed, reason in checks if failed), None)

    def _grant(
        self,
        session: _TxSession,
        state: PoolState,
        caller: str,
        request: ReservationRequest,
        scope: str,
        now: datetime,
    ) -> dict[str, object]:
        config = cast("PoolConfig", state.config)  # _refusal_reason refused an unconfigured pool
        reservation_id = "rsv-" + hashlib.sha256(scope.encode()).hexdigest()[:32]
        expires_at = min(now + timedelta(seconds=request.wall_seconds), config.window_ends_at)
        exposure = config.exposure(request.upper_bound)
        body: dict[str, Any] = {
            "reservation_id": reservation_id,
            "caller": caller,
            "seat": request.seat,
            "project": request.project,
            "task": request.task,
            "operation": request.operation,
            "depth": request.depth,
            "requested_upper": str(request.upper_bound),
            "exposure": str(exposure),
            "epoch": config.epoch,
            "config_revision": state.revision,
            "expires_at": expires_at.isoformat(),
            "window": config.window_id,
        }
        if request.attempt_id:
            body["attempt_id"] = request.attempt_id
        sequence = self._stage_append(session, request.pool_id, "grant", body, now)
        return {
            "admitted": True,
            "reservation_id": reservation_id,
            "pool_id": request.pool_id,
            "epoch": config.epoch,
            "config_revision": state.revision,
            "sequence": sequence,
            "expires_at": expires_at.isoformat(),
            "exposure": str(exposure),
            "unit": config.unit,
        }

    @_exact
    def settle(self, caller: str, document: object, *, now: datetime) -> dict[str, object]:
        """Record usage against ``caller``'s own reservation, idempotently per usage ref.

        A final settlement closes the reservation and releases its remaining exposure.
        A running total above the reservation's exposure is an overrun, which blocks
        new grants until the operator reconciles it.

        Only the pool's current owner settles, and not in a revoked epoch: a fenced old
        owner refuses, so settlements cannot diverge from the new owner's ledger. A
        settlement of a reservation that ``caller`` does not hold writes nothing, and
        neither does one sent to a hub that does not own the pool.
        """
        _require_aware(now)
        try:
            if not isinstance(document, Mapping) or set(document) != _SETTLE_FIELDS:
                raise SpendPoolError("settlement has the wrong fields")
            pool_id = token(document["pool_id"], "pool_id")
            reservation_id = token(document["reservation_id"], "reservation_id")
            usage_ref = token(document["usage_ref"], "usage_ref")
            amount = quantity(document["amount"], "amount")
            if document["provenance"] not in PROVENANCES or not isinstance(document["final"], bool):
                raise SpendPoolError("settlement provenance or final flag is invalid")
        except SpendPoolError:
            return _refusal("settled")
        scope = _scope("settle", caller, pool_id, reservation_id, usage_ref)
        digest = _digest({"caller": caller, **document})
        with self._transaction() as session:
            stored = self._stored(session.connection, scope, digest, "settled")
            if stored is not None:
                return stored
            state = self._session_pool(session, pool_id)
            reservation = state.reservations.get(reservation_id)
            if reservation is None or reservation.caller != caller:
                return self._unrecorded_refusal("settled", caller, state, "foreign_reservation")
            if cast("PoolConfig", state.config).owner_hub_id != self.owner_hub_id:
                # A non-owner's copy stays the checkpointed one.
                return self._unrecorded_refusal("settled", caller, state, "not_owner")
            reason = self._settlement_refusal(state, reservation)
            if reason is not None:
                self._stage_append(
                    session,
                    pool_id,
                    "refusal",
                    {"caller": caller, "reason": reason, "request": dict(document)},
                    now,
                )
                response = _refusal("settled")
            else:
                body = {
                    "reservation_id": reservation_id,
                    "usage_ref": usage_ref,
                    "amount": str(amount),
                    "provenance": document["provenance"],
                    "final": document["final"],
                }
                self._stage_append(session, pool_id, "settlement", body, now)
                response = {
                    "settled": True,
                    "reservation_id": reservation_id,
                    "usage_ref": usage_ref,
                    "overrun": reservation.settled + amount > reservation.exposure,
                }
            self._store(session.connection, scope, digest, response)
        return response

    def _settlement_refusal(self, state: PoolState, reservation: Reservation) -> str | None:
        """Return why this hub may not settle ``reservation`` now, or ``None``."""
        config = cast("PoolConfig", state.config)  # a grant follows its configuration
        checks = (
            (config.epoch in state.revoked_epochs, "epoch_revoked"),
            (reservation.closed, "settlement_not_accepted"),
        )
        return next((reason for failed, reason in checks if failed), None)

    @_exact
    def reconcile(self, document: object, *, now: datetime) -> dict[str, object]:
        """Close a reservation with the operator's evidenced final amount.

        Parameters
        ----------
        document : object
            Untrusted reconciliation: pool, reservation, amount and evidence.
        now : datetime
            Current time; it must be timezone-aware.

        Returns
        -------
        dict[str, object]
            Confirmation naming the closed reservation.

        Raises
        ------
        SpendLedgerError
            When the document is invalid, the reservation is unknown, or it is already
            closed with no open overrun.
        """
        _require_aware(now)
        if not isinstance(document, Mapping) or set(document) != _RECONCILE_FIELDS:
            raise SpendLedgerError("a reconciliation has exactly the documented fields")
        try:
            pool_id = token(document["pool_id"], "pool_id")
            reservation_id = token(document["reservation_id"], "reservation_id")
            amount = quantity(document["amount"], "amount")
            evidence_ref = token(document["evidence_ref"], "evidence_ref")
        except SpendPoolError as exc:
            raise SpendLedgerError(str(exc)) from exc
        cause = document["cause"]
        if not isinstance(cause, str) or not cause.strip():
            raise SpendLedgerError("a reconciliation needs a cause")
        with self._transaction() as session:
            reservation = self._session_pool(session, pool_id).reservations.get(reservation_id)
            if reservation is None:
                raise SpendLedgerError("no such reservation")
            if reservation.closed and not reservation.overrun_open:
                raise SpendLedgerError("the reservation is already closed")
            body = {
                "reservation_id": reservation_id,
                "amount": str(amount),
                "evidence_ref": evidence_ref,
                "cause": cause.strip(),
            }
            self._stage_append(session, pool_id, "reconciliation", body, now)
        return {"reconciled": True, "reservation_id": reservation_id}

    @_exact
    def query(self, caller: str, document: object) -> dict[str, object]:
        """Return the stored reservation response for ``caller``'s scope, creating nothing."""
        if not isinstance(document, Mapping) or set(document) != _QUERY_FIELDS:
            return {"found": False}
        try:
            parts = [token(document[name], name) for name in sorted(_QUERY_FIELDS)]
        except SpendPoolError:
            return {"found": False}
        values = dict(zip(sorted(_QUERY_FIELDS), parts, strict=True))
        pool_id = values["pool_id"]
        with self._cache_lock:
            with closing(self._connect()) as connection:
                live_stamp = capture_storage_stamp(self.path)
                state, row_count, max_seq = self._resolve_pool(connection, pool_id, live_stamp)
                scope = self._reserve_scope(state, caller, values)
                row = connection.execute(
                    "SELECT response FROM operations WHERE scope = ?", (scope,)
                ).fetchone()
            post_stamp = capture_storage_stamp(self.path)
            if post_stamp is not None and state.config is not None:
                self._pool_cache[pool_id] = CachedPool(post_stamp, row_count, max_seq, state)
        if row is None:
            return {"found": False}
        return {"found": True, "response": loads_document(row[0])}

    @_exact
    def verify_reservation(
        self, caller: str, document: object, *, now: datetime
    ) -> dict[str, object]:
        """Return the live folded state of ``caller``'s reservation, writing nothing.

        An invalid document, an unknown pool, an unknown reservation id, or a
        reservation belonging to another caller all return ``{"found": False}``,
        so membership is never leaked. State precedence is ``settled`` or
        ``reconciled`` (from the last closing event), then ``revoked``, then
        ``expired`` (at ``now >= expires_at``), then ``open``.

        Parameters
        ----------
        caller : str
            Exact caller identity recorded on the grant.
        document : object
            ``{"pool_id": ID, "reservation_id": ID}``.
        now : datetime
            Timezone-aware evaluation time.

        Returns
        -------
        dict[str, object]
            ``{"found": True, "reservation": {...}}`` or ``{"found": False}``.
        """
        _require_aware(now)
        if not isinstance(document, Mapping) or set(document) != _VERIFY_FIELDS:
            return {"found": False}
        try:
            pool_id = token(document["pool_id"], "pool_id")
            reservation_id = token(document["reservation_id"], "reservation_id")
        except SpendPoolError:
            return {"found": False}
        state = self._load_pool(pool_id)
        if state.config is None:
            return {"found": False}
        reservation = state.reservations.get(reservation_id)
        if reservation is None or reservation.caller != caller:
            return {"found": False}
        if reservation.closed:
            if reservation.closed_by == "reconciliation":
                status = "reconciled"
            elif reservation.closed_by == "released_no_effect":
                status = "released_no_effect"
            else:
                status = "settled"
        elif reservation.epoch in state.revoked_epochs:
            status = "revoked"
        elif now >= reservation.expires_at:
            status = "expired"
        else:
            status = "open"
        return {
            "found": True,
            "reservation": {
                "reservation_id": reservation.reservation_id,
                "pool_id": pool_id,
                "state": status,
                "exposure": str(reservation.exposure),
                "settled": str(reservation.settled),
                "remaining_exposure": str(reservation.open_exposure()),
                "requested_upper": str(reservation.requested_upper),
                "minimum_charge": str(reservation.minimum_charge),
                "fixed_fee": str(reservation.fixed_fee),
                "unit": reservation.unit,
                "epoch": reservation.epoch,
                "window": reservation.window,
                "seat": reservation.seat,
                "project": reservation.project,
                "task": reservation.task,
                "operation": reservation.operation,
                "attempt_id": reservation.attempt_id,
                "expires_at": reservation.expires_at.isoformat(),
                "overrun_open": reservation.overrun_open,
            },
        }

    @_exact
    def release_by_seal(self, document: object, *, now: datetime) -> dict[str, object]:
        """Release an unclosed attempt-bound reservation via a verified operation seal.

        A seal proves the attempt can have no further effect, not that it had none: a
        reservation with recorded usage or an open overrun is settled or reconciled
        instead, never released.
        """
        _require_aware(now)
        try:
            req = parse_seal_release_request(document)
        except ValueError as exc:
            raise SpendLedgerError(str(exc)) from exc
        with self._transaction() as session:
            reservation = self._session_pool(session, req.pool_id).reservations.get(
                req.reservation_id
            )
            if reservation is None:
                raise SpendLedgerError("no such reservation")
            if not reservation.attempt_id:
                raise SpendLedgerError("reservation is not bound to an attempt")
            if req.seal.attempt_id != reservation.attempt_id:
                raise SpendLedgerError("seal does not match the reservation's attempt_id")
            if reservation.closed:
                if (
                    reservation.closed_by == "released_no_effect"
                    and reservation.released_seal_object == req.seal.marker_object
                ):
                    return {
                        "released": True,
                        "reservation_id": req.reservation_id,
                        "attempt_id": req.seal.attempt_id,
                        "idempotent": True,
                    }
                raise SpendLedgerError("the reservation is already closed")
            # Only a settlement raises the settled total or opens an overrun before the
            # reservation closes, and each one is in ``usage``.
            if reservation.usage:
                raise SpendLedgerError(
                    "the reservation has recorded usage; settle or reconcile it instead"
                )
            self._stage_append(session, req.pool_id, "release_no_effect", req.event_body(), now)
        return {
            "released": True,
            "reservation_id": req.reservation_id,
            "attempt_id": req.seal.attempt_id,
            "idempotent": False,
        }

    @_exact
    def release_by_journal_seal(
        self,
        pool_id: str,
        reservation_id: str,
        *,
        journal: EventStore,
        now: datetime,
    ) -> dict[str, object]:
        """Release ``reservation_id`` when ``journal`` holds a valid seal for its attempt."""
        _require_aware(now)
        try:
            checked_pool = token(pool_id, "pool_id")
            checked_rid = token(reservation_id, "reservation_id")
        except SpendPoolError as exc:
            raise SpendLedgerError(str(exc)) from exc
        reservation = self._load_pool(checked_pool).reservations.get(checked_rid)
        if reservation is None:
            raise SpendLedgerError("no such reservation")
        if not reservation.attempt_id:
            raise SpendLedgerError("reservation is not bound to an attempt")
        seal_doc = find_journal_seal_document(
            journal,
            pool_id=checked_pool,
            reservation_id=checked_rid,
            attempt_id=reservation.attempt_id,
        )
        if seal_doc is None:
            raise SpendLedgerError("no valid operation seal found in journal for attempt")
        return self.release_by_seal(seal_doc, now=now)

    @staticmethod
    def _status_from_state(pool_id: str, state: PoolState, now: datetime) -> dict[str, object]:
        """Build the operator status projection from a folded ``PoolState``."""
        config = state.config
        if config is None:
            raise SpendLedgerError("no such pool")
        settled, outstanding = state.settled(config.window_id), state.outstanding()
        headroom = config.hard_bound - settled - outstanding  # exact under @_exact
        return {
            "pool_id": pool_id,
            "owner_hub_id": config.owner_hub_id,
            "epoch": config.epoch,
            "revision": state.revision,
            "unit": config.unit,
            "tax": config.tax,
            "hard_bound": str(config.hard_bound),
            "settled": str(settled),
            "outstanding": str(outstanding),
            "headroom": str(headroom),
            "window": config.window_id,
            "overruns": list(state.overruns()),
            "active_agents": len(state.active_seats(now)),
        }

    @_exact
    def status(self, pool_id: str, *, now: datetime) -> dict[str, object]:
        """Return the operator's view of a pool: bound, charged, held and headroom.

        Parameters
        ----------
        pool_id : str
            Pool to report.
        now : datetime
            Current time; it must be timezone-aware.

        Returns
        -------
        dict[str, object]
            The pool's bound, charged, held and headroom amounts.

        Raises
        ------
        SpendLedgerError
            When the pool is not configured.
        """
        _require_aware(now)
        return self._status_from_state(pool_id, self._load_pool(pool_id), now)

    @_exact
    def peer_status(self, caller: str, document: object, *, now: datetime) -> dict[str, object]:
        """Return one pool's headroom reading to ``caller`` when it is a grantee hub of the pool.

        The reading is advisory: it holds nothing, and a reservation still decides alone. It
        leaves out the overruns (they name other callers' reservations) and the active agents.
        An unknown pool, a non-grantee and a malformed document all get ``{"found": False}``,
        so the answer reveals nothing about pools ``caller`` may not use.

        Parameters
        ----------
        caller : str
            The verified peer hub id.
        document : object
            ``{"pool_id": ID}``.
        now : datetime
            Timezone-aware reading time.

        Returns
        -------
        dict[str, object]
            ``{"found": True, "status": {...}}`` or ``{"found": False}``.
        """
        _require_aware(now)
        if not isinstance(document, Mapping) or set(document) != {"pool_id"}:
            return {"found": False}
        try:
            pool_id = token(document["pool_id"], "pool_id")
        except SpendPoolError:
            return {"found": False}
        state = self._load_pool(pool_id)
        config = state.config
        if config is None or all(hub != caller for hub, _project in config.grantees):
            return {"found": False}
        reading = self._status_from_state(pool_id, state, now)
        shared = (
            "pool_id",
            "owner_hub_id",
            "epoch",
            "revision",
            "unit",
            "window",
            "hard_bound",
            "settled",
            "outstanding",
            "headroom",
        )
        view: dict[str, object] = {key: reading[key] for key in shared}
        view["as_of"] = now.isoformat()
        return {"found": True, "status": view}

    def audit(self, pool_id: str) -> list[dict[str, Any]]:
        """Return every recorded event of a pool, oldest first, for the operator."""
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT seq, kind, recorded_at, body FROM events WHERE pool_id = ? ORDER BY seq",
                (pool_id,),
            ).fetchall()
        return [
            {"seq": seq, "kind": kind, "recorded_at": recorded_at, "body": loads_document(body)}
            for seq, kind, recorded_at, body in rows
        ]

    @_exact
    def checkpoint(self, pool_id: str) -> dict[str, object]:
        """Return the pool's last ledger sequence, chain digest and epoch.

        The operator puts these into an owner revocation. The new owner's copy of the
        ledger must reproduce them exactly. Truncates the WAL after computing the
        digest so a single-file failover copy contains every committed event.

        Parameters
        ----------
        pool_id : str
            Pool to report.

        Returns
        -------
        dict[str, object]
            The pool id, its epoch, its last sequence and the chain digest.

        Raises
        ------
        SpendLedgerError
            When the pool is not configured.
        """
        with self._cache_lock:
            with closing(self._connect()) as connection:
                events = self._events(connection, pool_id)
                state = _checked_fold(events)
                if state.config is None:
                    raise SpendLedgerError("no such pool")
                digest = pool_ledger_digest(events)
                connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            post_stamp = capture_storage_stamp(self.path)
            if post_stamp is not None:
                self._pool_cache[pool_id] = CachedPool(
                    post_stamp, len(events), int(events[-1]["seq"]), state
                )
        return {
            "pool_id": pool_id,
            "epoch": state.config.epoch,
            "sequence": events[-1]["seq"],
            "digest": digest,
        }

    def _verified_revocation(
        self, events: list[dict[str, Any]], document: object
    ) -> tuple[PoolState, OwnerRevocation]:
        """Verify a signed revocation against the pool's configured operator keys."""
        state = _checked_fold(events)
        if state.config is None:
            raise SpendLedgerError("no such pool")
        try:
            revocation = verify_owner_revocation(document, state.config.revocation_keys)
        except SpendEpochError as exc:
            raise SpendLedgerError(str(exc)) from exc
        if revocation.pool_id != state.config.pool_id:
            raise SpendLedgerError("the revocation names another pool")
        if revocation.revoked_epoch != state.config.epoch:
            raise SpendLedgerError("the revocation does not name the pool's current epoch")
        return state, revocation

    @_exact
    def record_revocation(
        self, pool_id: str, document: object, *, now: datetime
    ) -> dict[str, object]:
        """Record a verified revocation of the pool's current epoch; that epoch grants no more.

        Any holder of the ledger may record it, including a recovered old owner, whose
        reservations for the revoked epoch are then refused.

        Parameters
        ----------
        pool_id : str
            Pool whose current epoch is revoked.
        document : object
            Signed revocation document; it must verify.
        now : datetime
            Current time; it must be timezone-aware.

        Returns
        -------
        dict[str, object]
            The pool id, the revoked epoch and whether this call recorded it.

        Raises
        ------
        SpendLedgerError
            When the revocation does not verify or does not name the current epoch.
        """
        _require_aware(now)
        with self._transaction() as session:
            events = self._events(session.connection, pool_id)
            state, revocation = self._verified_revocation(events, document)
            session.loaded[pool_id] = (state, len(events), int(events[-1]["seq"]))
            if revocation.revoked_epoch in state.revoked_epochs:
                return {
                    "pool_id": pool_id,
                    "revoked_epoch": revocation.revoked_epoch,
                    "recorded": False,
                }
            self._stage_append(
                session,
                pool_id,
                "owner_revocation",
                self._revocation_row(revocation, document),
                now,
            )
        return {"pool_id": pool_id, "revoked_epoch": revocation.revoked_epoch, "recorded": True}

    @staticmethod
    def _revocation_row(revocation: OwnerRevocation, document: object) -> dict[str, object]:
        signed = cast("Mapping[str, Any]", document)
        return {**revocation.body(), "key_id": revocation.key_id, "signature": signed["signature"]}

    @_exact
    def fail_over(self, pool_id: str, document: object, *, now: datetime) -> dict[str, object]:
        """Take over a pool as its new owner, from a verified copy of the old ledger.

        The revocation must name this hub as the new owner and the current epoch as
        revoked, and this copy of the ledger must reproduce the revocation's sequence
        and digest exactly. The revocation and a configuration for the next epoch are
        then appended together. Grants of the old epoch remain outstanding exposure.
        The next configuration is validated before anything is written, so a refused
        fail-over leaves the ledger as it was.

        Parameters
        ----------
        pool_id : str
            Pool to take over.
        document : object
            Signed revocation of the old owner's epoch; it must verify.
        now : datetime
            Current time; it must be timezone-aware.

        Returns
        -------
        dict[str, object]
            The pool id, the new epoch and the new revision.

        Raises
        ------
        SpendLedgerError
            When any of those checks fails, or the next configuration would be invalid
            (a revocation cause too long to record, for example).
        """
        _require_aware(now)
        with self._transaction() as session:
            events = self._events(session.connection, pool_id)
            state, revocation = self._verified_revocation(events, document)
            session.loaded[pool_id] = (state, len(events), int(events[-1]["seq"]))
            if revocation.new_owner_hub_id != self.owner_hub_id:
                raise SpendLedgerError("the revocation hands the pool to another hub")
            # A configured pool always has at least its configuration event.
            if (
                events[-1]["seq"] != revocation.ledger_sequence
                or pool_ledger_digest(events) != revocation.ledger_digest
            ):
                raise SpendLedgerError("this ledger copy does not match the revoked owner's state")
            config = next(e["body"] for e in reversed(events) if e["kind"] == "pool_config")
            successor = {
                **config,
                "epoch": revocation.new_epoch,
                "owner_hub_id": self.owner_hub_id,
                "cause": failover_cause(revocation.cause),
            }
            try:
                validate_config(successor)
            except SpendPoolError as exc:
                raise SpendLedgerError(
                    f"the next epoch's configuration would be invalid ({exc}); "
                    "sign a revocation with a shorter cause"
                ) from exc
            revision = state.revision + 1
            self._stage_append(
                session,
                pool_id,
                "owner_revocation",
                self._revocation_row(revocation, document),
                now,
            )
            self._stage_append(session, pool_id, "pool_config", successor, now)
        return {"pool_id": pool_id, "epoch": revocation.new_epoch, "revision": revision}
