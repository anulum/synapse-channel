# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — drift guard between the observability bundle and the registry

"""The committed Grafana/Prometheus bundle must never drift from the registry.

Every metric name a dashboard panel or an alert rule references must exist in
:func:`collect_hub_metrics` — otherwise an operator imports the bundle and gets
silent empty panels or rules that can never fire, which reads as "everything
is fine" when nothing is measured.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from synapse_channel.core.causality_health import run_causal_health
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.message_forward_origin import MAX_RETRY_DELAY_SECONDS
from synapse_channel.core.metrics import collect_hub_metrics
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.reliability import run_reliability_report
from synapse_channel.observability_textfile import (
    render_health_textfile,
    render_reliability_textfile,
    write_collector_textfile,
)

BUNDLE = Path(__file__).resolve().parent.parent / "integrations" / "observability"


def _textfile_metric_names(tmp: Path) -> set[str]:
    """The metric family names the log-derived textfiles emit, for the drift guard."""
    db = tmp / "hub.db"
    store = EventStore(db)
    store.append(
        EventKind.CLAIM,
        {"task_id": "T", "owner": "a", "status": "claimed", "paths": [], "worktree": "w"},
        ts=1.0,
    )
    store.close()
    text = render_reliability_textfile(run_reliability_report(db)) + render_health_textfile(
        run_causal_health(db)
    )
    return _referenced_names(text)


# The live hub registry plus the log-derived textfile families: an alert rule may
# reference either plane, and both are pinned so a renamed metric fails the suite.
EXPORTED = {metric.name for metric in collect_hub_metrics(SynapseHub())}

_METRIC_NAME = re.compile(r"\bsynapse_[a-z_]+\b")


def _referenced_names(text: str) -> set[str]:
    return set(_METRIC_NAME.findall(text))


def test_dashboard_references_only_exported_metrics() -> None:
    document = json.loads((BUNDLE / "grafana-dashboard-synapse-hub.json").read_text("utf-8"))
    exprs = [target["expr"] for panel in document["panels"] for target in panel.get("targets", [])]
    assert exprs, "dashboard has no queries"
    referenced = _referenced_names("\n".join(exprs))
    assert referenced, "no synapse metrics referenced"
    assert referenced <= EXPORTED, f"dashboard references unknown metrics: {referenced - EXPORTED}"


def test_dashboard_panels_are_wired_to_the_datasource_input() -> None:
    document = json.loads((BUNDLE / "grafana-dashboard-synapse-hub.json").read_text("utf-8"))
    assert document["uid"] == "synapse-hub"
    assert any(inp["name"] == "DS_PROMETHEUS" for inp in document["__inputs"])
    for panel in document["panels"]:
        assert panel["datasource"]["uid"] == "${DS_PROMETHEUS}", panel["title"]


def test_alert_rules_reference_only_exported_metrics(tmp_path: Path) -> None:
    document = yaml.safe_load((BUNDLE / "prometheus-alerts.yml").read_text("utf-8"))
    rules = [rule for group in document["groups"] for rule in group["rules"]]
    assert len(rules) >= 8
    known = EXPORTED | _textfile_metric_names(tmp_path)
    for rule in rules:
        referenced = _referenced_names(str(rule["expr"]))
        assert referenced <= known, (
            f"alert {rule['alert']} references unknown metrics: {referenced - EXPORTED}"
        )
        assert rule["annotations"]["summary"]
        assert rule["annotations"]["description"]
        assert rule["labels"]["severity"] in {"critical", "warning"}


def test_persistent_dead_letter_alert_watches_the_targets_gauge() -> None:
    """The persistent-blackhole alert reads the aged-out targets gauge, sustained.

    Distinct from ``SynapseDeadLettersGrowing`` (which fires on ledger growth),
    this fires when a name stays blackholed past a window — meaningful only
    because the ledger now ages quiet names out, so a still-counted target is a
    genuine persistent gap. Pins the gauge, the sustain window, and that the
    gauge is a real exported series.
    """
    document = yaml.safe_load((BUNDLE / "prometheus-alerts.yml").read_text("utf-8"))
    rules = {rule["alert"]: rule for group in document["groups"] for rule in group["rules"]}
    alert = rules["SynapsePersistentDeadLetters"]
    assert "synapse_dead_letter_targets" in alert["expr"]
    assert "synapse_dead_letter_targets" in EXPORTED  # the gauge is really exported
    assert alert["for"] == "1h"  # sustained, not a passing miss
    assert alert["labels"]["severity"] == "warning"


def test_scrape_job_targets_the_metrics_path() -> None:
    document = yaml.safe_load((BUNDLE / "prometheus-scrape.yml").read_text("utf-8"))
    jobs = document["scrape_configs"]
    assert jobs[0]["job_name"] == "synapse-hub"
    assert jobs[0]["metrics_path"] == "/metrics"


def _range_change(function: str, values: list[float]) -> float:
    """Apply a range function the way a gauge series is read.

    ``delta`` is the last sample minus the first. ``increase`` treats a drop as
    a counter reset and counts the samples after it, which is why a gauge that
    drains and refills looks like growth.
    """
    if function == "delta":
        return values[-1] - values[0]
    if function == "increase":
        total = 0.0
        previous = values[0]
        for value in values[1:]:
            total += value if value < previous else value - previous
            previous = value
        return total
    raise AssertionError(f"unexpected range function {function}")


def _alert_rules() -> dict[str, dict[str, object]]:
    document = yaml.safe_load((BUNDLE / "prometheus-alerts.yml").read_text("utf-8"))
    return {rule["alert"]: rule for group in document["groups"] for rule in group["rules"]}


def test_dead_letter_growth_ignores_a_gauge_that_drains_and_refills() -> None:
    """A ledger that empties and fills back must not page; real growth must."""
    expr = str(_alert_rules()["SynapseDeadLettersGrowing"]["expr"])
    function = expr.split("(", 1)[0].strip()
    assert "synapse_dead_letters" in expr
    assert _range_change(function, [5, 0, 5]) <= 0
    assert _range_change(function, [5, 2]) <= 0
    assert _range_change(function, [5, 5, 8]) > 0


def _sustain_seconds(text: str) -> float:
    """Return a Prometheus ``for`` duration in seconds."""
    scale = {"s": 1.0, "m": 60.0, "h": 3600.0}
    unit = text[-1:]
    if unit not in scale:
        raise AssertionError(text)
    return float(text[:-1]) * scale[unit]


def _age_stays_above(samples: list[tuple[float, float]], threshold: float, sustain: float) -> bool:
    """Whether an age series stays over ``threshold`` for ``sustain`` seconds.

    ``samples`` are ``(time_seconds, oldest_pending_seconds)`` in order. One
    sample over the line does not match, which is what a short ``for`` is for.
    """
    started: float | None = None
    for moment, age in samples:
        if age > threshold:
            if started is None:
                started = moment
            if moment - started >= sustain:
                return True
        else:
            started = None
    return False


def test_forward_backlog_pages_on_age_not_on_a_busy_count() -> None:
    """A busy link with a young oldest forward does not page; a stuck one does.

    The pending count can stay at 1–3 for an hour while every forward is
    answered inside the retry cap. The rule reads the oldest forward's age,
    and that age must stay past one hour for five minutes.
    """
    rule = _alert_rules()["SynapseForwardBacklog"]
    expr = str(rule["expr"])
    series, separator, limit = expr.partition(">")
    assert separator == ">"
    assert series.strip() == "synapse_message_forward_oldest_pending_seconds"
    assert "synapse_message_forward_pending" not in expr
    assert series.strip() in EXPORTED
    threshold = float(limit)
    assert threshold == 3600
    sustain = _sustain_seconds(str(rule["for"]))
    assert sustain == 300
    assert MAX_RETRY_DELAY_SECONDS < threshold
    busy_counts = (1, 2, 3, 1, 3, 2, 1)
    busy_ages = (12.0, 40.0, 180.0, 90.0, 250.0, 20.0, 60.0)
    assert all(1 <= count <= 3 for count in busy_counts)
    busy = [(index * 600.0, age) for index, age in enumerate(busy_ages)]
    assert all(age <= MAX_RETRY_DELAY_SECONDS for _, age in busy)
    assert not _age_stays_above(busy, threshold, sustain)
    blip = [(0.0, 20.0), (30.0, threshold + 60.0)]
    assert not _age_stays_above(blip, threshold, sustain)
    stuck = [(0.0, 40.0), (60.0, threshold + 120.0), (60.0 + sustain, threshold + 400.0)]
    assert _age_stays_above(stuck, threshold, sustain)


def test_corrupt_rows_backlog_and_outbox_have_alerts() -> None:
    """Journal corruption, a stuck forward, and a stuck operation outbox page."""
    rules = _alert_rules()
    expected = {
        "SynapseJournalCorrupt": "synapse_journal_corrupt_rows > 0",
        "SynapseForwardBacklog": "synapse_message_forward_oldest_pending_seconds > 3600",
        "SynapseOperationOutbox": "synapse_operation_outbox_pending > 0",
    }
    for name, expr in expected.items():
        rule = rules[name]
        assert rule["expr"] == expr
        labels = rule["labels"]
        assert isinstance(labels, dict)
        assert labels.get("severity") in {"critical", "warning"}


def test_collector_textfile_keeps_the_previous_body_when_the_write_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed write leaves the previous collector document in place."""
    destination = tmp_path / "health.prom"
    destination.write_text("# previous complete body\n", encoding="utf-8")

    def boom(
        self: Path,
        data: str,
        encoding: str | None = None,
        errors: str | None = None,
        newline: str | None = None,
    ) -> int:
        del self, data, encoding, errors, newline
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_text", boom)
    with pytest.raises(OSError, match="disk full"):
        write_collector_textfile(destination, "# new body\n")
    assert destination.read_text(encoding="utf-8") == "# previous complete body\n"
    assert list(tmp_path.glob(".*.tmp")) == []


def test_docs_page_names_every_operational_counter_family() -> None:
    page = (Path(__file__).resolve().parent.parent / "docs" / "observability.md").read_text("utf-8")
    for name in (
        "synapse_claims_denied_total",
        "synapse_dead_letters",
        "synapse_auth_failures_total",
        "synapse_federation_denied_total",
        "synapse_takeover_quarantines_total",
    ):
        assert name in page, name
