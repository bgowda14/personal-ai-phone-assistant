"""The routing rule engine, with the rules table replaced by a dict."""
from datetime import datetime, timedelta, timezone

import pytest

import main

MODES = ["available", "busy", "sleeping"]
TYPES = main.CALLER_TYPES


@pytest.fixture
def rules(monkeypatch):
    table = {}
    monkeypatch.setattr(main, "get_rule", lambda mode, caller: table.get((mode, caller)))
    return table


@pytest.mark.parametrize("mode", MODES + ["driving", ""])
@pytest.mark.parametrize("priority", ["normal", "high"])
def test_spam_is_always_rejected(rules, mode, priority):
    rules[(mode, "spam")] = "TRANSFER"  # even a bad saved rule cannot override this
    assert main.decide_action("spam", priority, mode) == "REJECT"


@pytest.mark.parametrize("caller", [t for t in TYPES if t != "spam"])
def test_urgent_caller_always_transfers_when_available(rules, caller):
    rules[("available", caller)] = "TAKE_MESSAGE"
    assert main.decide_action(caller, "high", "available") == "TRANSFER"


def test_urgent_family_transfers_while_sleeping(rules):
    rules[("sleeping", "family")] = "TAKE_MESSAGE"
    assert main.decide_action("family", "high", "sleeping") == "TRANSFER"


def test_urgent_friend_does_not_override_sleeping(rules):
    rules[("sleeping", "friend")] = "TAKE_MESSAGE"
    assert main.decide_action("friend", "high", "sleeping") == "TAKE_MESSAGE"


def test_saved_rule_decides_the_normal_case(rules):
    rules[("busy", "recruiter")] = "SCREEN"
    assert main.decide_action("recruiter", "normal", "busy") == "SCREEN"


def test_mode_is_case_and_whitespace_insensitive(rules):
    rules[("busy", "friend")] = "TAKE_MESSAGE"
    assert main.decide_action("friend", "normal", " BUSY ") == "TAKE_MESSAGE"


def test_unknown_mode_is_treated_as_busy(rules):
    rules[("busy", "friend")] = "TAKE_MESSAGE"
    assert main.decide_action("friend", "normal", "driving") == "TAKE_MESSAGE"
    assert main.decide_action("friend", "normal", None) == "TAKE_MESSAGE"


def test_missing_rule_falls_back_to_the_unknown_rule(rules):
    rules[("busy", "unknown")] = "SCREEN"
    assert main.decide_action("delivery", "normal", "busy") == "SCREEN"


def test_no_rules_at_all_takes_a_message(rules):
    assert main.decide_action("delivery", "normal", "busy") == "TAKE_MESSAGE"


def _status(monkeypatch, mode="busy", expires_in=None, transfer_types=None, urgent=False):
    expires = None if expires_in is None else datetime.now(timezone.utc) + timedelta(minutes=expires_in)
    monkeypatch.setattr(
        main, "get_full_status", lambda: (mode, "custom", expires, transfer_types, urgent)
    )


def test_active_custom_rule_lets_listed_types_through(rules, monkeypatch):
    _status(monkeypatch, expires_in=30, transfer_types=["recruiter", "family"])
    assert main.decide_action_for_call("recruiter", "normal") == "TRANSFER"


def test_active_custom_rule_blocks_unlisted_types(rules, monkeypatch):
    _status(monkeypatch, expires_in=30, transfer_types=["family"])
    rules[("busy", "friend")] = "TRANSFER"  # the normal matrix must be bypassed
    assert main.decide_action_for_call("friend", "normal") == "TAKE_MESSAGE"


def test_active_custom_rule_can_let_urgent_calls_through(rules, monkeypatch):
    _status(monkeypatch, expires_in=30, transfer_types=[], urgent=True)
    assert main.decide_action_for_call("friend", "high") == "TRANSFER"


def test_expired_custom_rule_falls_back_to_the_matrix(rules, monkeypatch):
    _status(monkeypatch, expires_in=-5, transfer_types=["recruiter"])
    rules[("busy", "recruiter")] = "SCREEN"
    assert main.decide_action_for_call("recruiter", "normal") == "SCREEN"


def test_custom_rule_never_lets_spam_through(rules, monkeypatch):
    _status(monkeypatch, expires_in=30, transfer_types=["spam"], urgent=True)
    assert main.decide_action_for_call("spam", "high") == "REJECT"
