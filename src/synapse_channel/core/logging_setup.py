# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — opt-in text/JSON logging configuration for the daemon commands
"""Logging configuration for the long-running ``synapse`` commands.

The library never configures logging — attaching handlers is the application's
choice, not a library's. The long-running entry points (``synapse hub`` and
``synapse worker``) call :func:`configure_logging` to attach exactly one stream
handler to the ``synapse`` logger, in either a human-readable text format or
line-delimited JSON suited to a log aggregator. Short-lived query commands print
their result to stdout and need no logging at all.
"""

from __future__ import annotations

import json
import logging
from typing import IO, Any

from websockets.exceptions import ConnectionClosedError

ROOT_LOGGER_NAME = "synapse"
"""The logger namespace every module logs under (``synapse.hub``, ``synapse.worker``)."""

LOG_FORMATS = ("text", "json")
"""Accepted ``--log-format`` values."""

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
"""Accepted ``--log-level`` values."""

DEFAULT_LOG_FORMAT = "text"
"""Format used when none is requested."""

DEFAULT_LOG_LEVEL = "INFO"
"""Level used when none is requested; a hub is a server, so it logs its activity."""

_TEXT_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
"""Human-readable single-line layout."""

# Attributes present on every freshly-made LogRecord. Anything else on a record is
# caller-supplied structured context (e.g. ``logger.info(..., extra={"agent": "A"})``)
# and is merged into the JSON output rather than dropped.
_RESERVED_RECORD_KEYS = frozenset(logging.makeLogRecord({}).__dict__) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    """Render a log record as one JSON object per line.

    The base fields are the timestamp, level, logger name, and message. An
    exception, when attached, is rendered into an ``exc_info`` string, and any
    non-reserved attribute supplied via ``extra=`` is merged in, so structured
    context survives into the aggregator instead of being flattened into the
    message text.
    """

    def format(self, record: logging.LogRecord) -> str:
        """Return the record serialised as a compact JSON object."""
        payload: dict[str, Any] = {
            "ts": round(record.created, 3),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _RESERVED_RECORD_KEYS:
                payload[key] = value
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


_BENIGN_HANDSHAKE_ABORTS = (EOFError, ConnectionError, TimeoutError)


def _is_frameless_close(exc: BaseException) -> bool:
    """Whether ``exc`` is a connection closed with no close frame either way.

    During a reconnect storm websockets raises ``ConnectionClosedError`` with
    both ``rcvd`` and ``sent`` unset when the peer vanishes mid-handshake —
    before any close frame exists. That class subclasses ``WebSocketException``
    rather than ``ConnectionError`` and carries no cause chain, so the plain
    abort tuple cannot match it. A framed close (a real close code in either
    direction) is a genuine event and stays loggable.
    """
    return isinstance(exc, ConnectionClosedError) and exc.rcvd is None and exc.sent is None


def _is_benign_disconnect(exc: BaseException | None) -> bool:
    """Whether ``exc`` or any exception it chains from is a plain connection abort.

    websockets wraps the underlying cause of a failed handshake in its own
    exception (e.g. an ``InvalidMessage`` raised ``from`` an ``EOFError`` when a
    peer drops the connection mid-request), so the benign case must be recognised
    through the ``__cause__``/``__context__`` chain, not just the top exception.
    A frameless ``ConnectionClosedError`` (no close frame received or sent) is
    the same benign mid-handshake disconnect and is matched exactly as such.
    """
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        if isinstance(exc, _BENIGN_HANDSHAKE_ABORTS) or _is_frameless_close(exc):
            return True
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__
    return False


class HandshakeAbortFilter(logging.Filter):
    """Drop the websockets server's full-traceback log for a benign aborted handshake.

    A load-balancer TCP health check, a port scan, or a client that drops the
    connection before completing the WebSocket handshake makes the websockets
    server log ``opening handshake failed`` at ``ERROR`` with a full traceback. On
    a production hub these are frequent and benign — a peer disconnected mid-
    handshake — so the tracebacks are log spam that buries real errors and grows
    the log without bound. This drops exactly those records (a handshake failure
    whose cause chain is a plain connection abort) and keeps every other log,
    including a genuine handshake error from a completed-but-invalid request.

    It is installed on the handler, not a logger, on purpose: websockets logs a
    connection through a logger whose records must reach the app's single handler
    regardless of the logger's own filters, and a handler sees every propagated
    record.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        """Return ``False`` only for a handshake failed by a benign disconnect."""
        if record.getMessage() != "opening handshake failed":
            return True
        exc = record.exc_info[1] if record.exc_info else None
        return not _is_benign_disconnect(exc)


class ConnectionLineFilter(logging.Filter):
    """Keep the lines about each opened and closed connection for debugging.

    The websockets server writes them at ``INFO``. A waiter that connects again fills
    the log with them, and they name no seat. Everything else that the server says,
    such as a rejected connection or an error, passes.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        """Return ``False`` for such a line unless the ``synapse`` logger is at ``DEBUG``."""
        if record.getMessage() not in {"connection open", "connection closed"}:
            return True
        return logging.getLogger(ROOT_LOGGER_NAME).isEnabledFor(logging.DEBUG)


def configure_logging(
    *,
    log_format: str = DEFAULT_LOG_FORMAT,
    level: str = DEFAULT_LOG_LEVEL,
    stream: IO[str] | None = None,
) -> logging.Logger:
    """Attach a single stream handler to the ``synapse`` logger and return it.

    Idempotent: each call replaces the logger's handlers with exactly one, so a
    re-invocation never stacks duplicates. Propagation is turned off so the record
    is emitted once by this handler even when the embedding process also configures
    the root logger.

    Parameters
    ----------
    log_format : str, default=DEFAULT_LOG_FORMAT
        ``"text"`` (human-readable) or ``"json"`` (one JSON object per line); an
        unrecognised value falls back to text.
    level : str, default=DEFAULT_LOG_LEVEL
        A standard logging level name. Defaults to :data:`DEFAULT_LOG_LEVEL`.
    stream : IO[str] | None, default=None
        Destination stream; ``None`` uses ``sys.stderr`` (the handler default).

    Returns
    -------
    logging.Logger
        The configured ``synapse`` logger.
    """
    logger = logging.getLogger(ROOT_LOGGER_NAME)
    logger.setLevel(level)
    logger.handlers.clear()
    handler: logging.Handler = logging.StreamHandler(stream)
    handler.setFormatter(
        JsonFormatter() if log_format == "json" else logging.Formatter(_TEXT_FORMAT)
    )
    handler.addFilter(HandshakeAbortFilter())
    handler.addFilter(ConnectionLineFilter())
    logger.addHandler(handler)
    logger.propagate = False
    return logger
