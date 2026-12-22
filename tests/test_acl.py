# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the deny-by-default ACL model and shadow evaluator

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from synapse_channel.core.acl import (
    CLAIM,
    MAILBOX,
    MESSAGE,
    METRICS,
    OBSERVE,
    PERMISSIONS,
    ROLE_CLAIM,
    WOULD_ALLOW,
    WOULD_DENY,
    AclDecision,
    AclError,
    AclPolicy,
    AclRule,
    Target,
    evaluate_access,
    load_acl_policy,
    scope_grant,
    task_grant,
)


def _eval(policy: AclPolicy, permission: str, target: Target, project: str = "P") -> str:
    return evaluate_access(
        subject="P/agent", project=project, permission=permission, target=target, policy=policy
    ).decision


def test_allow_when_a_rule_matches_permission_kind_pattern_and_namespace() -> None:
    policy = AclPolicy([AclRule(CLAIM, "path", "src/*", "P", "core claim")])
    decision = evaluate_access(
        subject="P/agent",
        project="P",
        permission=CLAIM,
        target=Target("path", "src/a.py"),
        policy=policy,
    )
    assert decision.decision == WOULD_ALLOW
    assert decision.matched_rule == 0
    assert decision.reason == "core claim"


def test_deny_by_default_when_no_rule_matches() -> None:
    policy = AclPolicy([AclRule(CLAIM, "path", "src/*")])
    assert _eval(policy, METRICS, Target("metrics", "live")) == WOULD_DENY


def test_observe_is_part_of_the_permission_vocabulary() -> None:
    assert OBSERVE in PERMISSIONS


def test_mailbox_and_role_claim_are_part_of_the_permission_vocabulary() -> None:
    assert MAILBOX in PERMISSIONS
    assert ROLE_CLAIM in PERMISSIONS


def test_observe_grant_allows_within_its_namespace() -> None:
    policy = AclPolicy([AclRule(OBSERVE, "agent", "*", "OPS", "live monitor")])
    assert _eval(policy, OBSERVE, Target("agent", "BETA"), project="OPS") == WOULD_ALLOW


def test_observe_grant_is_denied_outside_its_namespace() -> None:
    policy = AclPolicy([AclRule(OBSERVE, "agent", "*", "OPS")])
    assert _eval(policy, OBSERVE, Target("agent", "BETA"), project="X") == WOULD_DENY


def test_mailbox_grant_allows_agent_target_in_namespace() -> None:
    policy = AclPolicy([AclRule(MAILBOX, "agent", "proj/*", "proj", "monitor backlog")])
    assert _eval(policy, MAILBOX, Target("agent", "proj/claude"), project="proj") == WOULD_ALLOW
    assert _eval(policy, MAILBOX, Target("agent", "other/claude"), project="proj") == WOULD_DENY


def test_role_claim_grant_allows_role_target() -> None:
    policy = AclPolicy([AclRule(ROLE_CLAIM, "role", "proj/coordinator", "proj", "coord")])
    assert (
        _eval(policy, ROLE_CLAIM, Target("role", "proj/coordinator"), project="proj") == WOULD_ALLOW
    )
    assert _eval(policy, ROLE_CLAIM, Target("role", "proj/reviewer"), project="proj") == WOULD_DENY


def test_pattern_must_match_target_value() -> None:
    policy = AclPolicy([AclRule(CLAIM, "path", "src/*")])
    assert _eval(policy, CLAIM, Target("path", "tests/a.py")) == WOULD_DENY
    assert _eval(policy, CLAIM, Target("path", "src/a.py")) == WOULD_ALLOW


def test_target_kind_must_match() -> None:
    policy = AclPolicy([AclRule(MESSAGE, "agent", "*")])
    assert _eval(policy, MESSAGE, Target("channel", "ops")) == WOULD_DENY
    assert _eval(policy, MESSAGE, Target("agent", "anyone")) == WOULD_ALLOW


def test_namespace_constraint_scopes_a_rule() -> None:
    policy = AclPolicy([AclRule(CLAIM, "path", "*", "P")])
    assert _eval(policy, CLAIM, Target("path", "x"), project="P") == WOULD_ALLOW
    assert _eval(policy, CLAIM, Target("path", "x"), project="OTHER") == WOULD_DENY


def test_blank_namespace_matches_any_project() -> None:
    policy = AclPolicy([AclRule(CLAIM, "path", "*")])
    assert _eval(policy, CLAIM, Target("path", "x"), project="ANYTHING") == WOULD_ALLOW


def test_unknown_permission_is_denied() -> None:
    decision = evaluate_access(
        subject="P/a",
        project="P",
        permission="teleport",
        target=Target("path", "x"),
        policy=AclPolicy([]),
    )
    assert decision.decision == WOULD_DENY
    assert "unknown permission" in decision.reason


def test_first_matching_rule_wins_and_default_reason() -> None:
    policy = AclPolicy([AclRule(CLAIM, "path", "src/*"), AclRule(CLAIM, "path", "src/a.py")])
    decision = evaluate_access(
        subject="P/a",
        project="P",
        permission=CLAIM,
        target=Target("path", "src/a.py"),
        policy=policy,
    )
    assert decision.matched_rule == 0
    assert decision.reason == "granted by rule 0"


def test_decision_serialises_to_json() -> None:
    decision = evaluate_access(
        subject="P/a",
        project="P",
        permission=CLAIM,
        target=Target("path", "x"),
        policy=AclPolicy([]),
    )
    payload = decision.as_dict()
    assert json.loads(json.dumps(payload)) == payload
    assert payload["target"] == {"kind": "path", "value": "x"}


def test_load_acl_policy_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "acl.json"
    path.write_text(
        json.dumps(
            {
                "rules": [
                    {
                        "permission": "claim",
                        "target_kind": "path",
                        "target_pattern": "src/*",
                        "namespace": "P",
                        "reason": "core",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    policy = load_acl_policy(path)
    assert len(policy.rules) == 1
    assert policy.rules[0].reason == "core"


@pytest.mark.parametrize(
    ("content", "match"),
    [
        ("{}", "object with a 'rules' list"),
        ('{"rules": [1]}', "must be an object"),
        (
            '{"rules": [{"permission": "nope", "target_kind": "path", "target_pattern": "x"}]}',
            "unknown permission",
        ),
        (
            '{"rules": [{"permission": "claim", "target_kind": "", "target_pattern": "x"}]}',
            "non-empty target_kind",
        ),
        ("{not json", "invalid ACL JSON"),
    ],
)
def test_load_acl_policy_rejects_bad_files(tmp_path: Path, content: str, match: str) -> None:
    path = tmp_path / "acl.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(AclError, match=match):
        load_acl_policy(path)


def test_load_acl_policy_missing_file(tmp_path: Path) -> None:
    with pytest.raises(AclError, match="does not exist"):
        load_acl_policy(tmp_path / "absent.json")


@pytest.mark.parametrize(
    ("pattern", "value", "granted"),
    [
        ("P/*", "P/*", True),
        ("P/a?", "P/a?", True),
        ("P/*", "P/a*", True),
        ("P/a*", "P/*", False),
        ("P/a", "P/*", False),
        ("P/?", "P/*", False),
        ("P/?x*", "P/?xy*", False),
        ("*", "?", True),
        ("P/*", "P/name", True),
        ("P/n*", "P/name", True),
        ("P/x*", "P/name", False),
    ],
)
def test_a_glob_target_is_granted_only_by_containment(
    pattern: str, value: str, granted: bool
) -> None:
    """A rule must reach every address that the requested pattern can reach."""
    rule = AclRule(MESSAGE, "agent", pattern)
    target = Target("agent", value, glob=True)
    assert rule.matches(project="P", permission=MESSAGE, target=target) is granted


def test_a_literal_target_is_compared_with_the_pattern_of_the_rule() -> None:
    """A value that is not a glob is matched as text, also when it holds an asterisk."""
    rule = AclRule(MESSAGE, "agent", "P/?")
    assert rule.matches(project="P", permission=MESSAGE, target=Target("agent", "P/*"))
    glob = Target("agent", "P/*", glob=True)
    assert not rule.matches(project="P", permission=MESSAGE, target=glob)


@pytest.mark.parametrize("subject", ["P/agent", "Q/agent"])
def test_a_claim_grant_follows_the_project_of_the_subject(subject: str) -> None:
    """The grant names one project and one task, and no policy grants nothing."""
    policy = AclPolicy([AclRule(CLAIM, "claim", "task-1", namespace="P")])
    assert task_grant(policy, subject, "task-1", CLAIM) is (subject == "P/agent")
    assert not task_grant(policy, subject, "task-2", CLAIM)
    assert task_grant(None, subject, "task-1", CLAIM) is False


@pytest.mark.parametrize("subject", ["P/agent", "Q/agent"])
def test_a_scope_grant_follows_the_project_and_the_kind_of_scope(subject: str) -> None:
    """A grant for one kind of scope does not reach another kind."""
    policy = AclPolicy([AclRule(CLAIM, "stop-scope", "P/*", namespace="P")])
    assert scope_grant(policy, subject, "P/deploy", CLAIM) is (subject == "P/agent")
    assert not scope_grant(policy, subject, "R/deploy", CLAIM)
    assert not scope_grant(policy, subject, "P/deploy", CLAIM, target_kind="level-scope")
    assert scope_grant(None, subject, "P/deploy", CLAIM) is False


@pytest.mark.parametrize(
    ("record", "field"),
    [
        (Target("agent", "P/a"), "value"),
        (AclRule(CLAIM, "claim", "task-1"), "permission"),
        (AclPolicy(), "rules"),
        (AclDecision(WOULD_DENY, "P/a", CLAIM, Target("claim", "t"), "no rule"), "decision"),
    ],
)
def test_a_policy_and_its_decisions_cannot_be_changed(record: object, field: str) -> None:
    """Every session of a hub reads the same rules, so none may alter them."""
    with pytest.raises(FrozenInstanceError):
        setattr(record, field, "changed")
