"""Current agent authoring fields accepted by papi's package parser."""

import pytest

from runwhen_capability.contracts import validate


@pytest.mark.parametrize("count", [0, 1, 4])
def test_starter_cards_are_optional_and_bounded(count):
    assert (
        validate(
            "agent-frontmatter",
            {"starters": [{"title": "Investigate", "hint": "Check evidence"}] * count},
        )
        == []
    )


@pytest.mark.parametrize(
    "starters",
    [
        [{"title": "x", "hint": "y"}] * 5,
        [{"title": " ", "hint": "y"}],
        [{"title": "x", "hint": "\t\n"}],
        [{"title": "x" * 121, "hint": "y"}],
        [{"title": "x", "hint": "y" * 1001}],
        [{"title": "x"}],
        [{"title": "x", "hint": "y", "extra": True}],
    ],
)
def test_invalid_starter_cards_are_rejected(starters):
    assert validate("agent-frontmatter", {"starters": starters})


@pytest.mark.parametrize("params", [[], [{"name": "topic", "title": "Topic", "type": "string"}]])
def test_templates_can_be_connectionless(params):
    assert validate("agent-template-params", {"params": params}) == []


@pytest.mark.parametrize("access", ["members", "admins"])
@pytest.mark.parametrize("enabled", [True, False])
def test_chat_access_and_enablement(access, enabled):
    assert validate("agent-subscriptions", [{"chat": {"access": access}, "enabled": enabled}]) == []


@pytest.mark.parametrize("chat", [{"users": []}, {"groups": []}, {"access": "everyone"}])
def test_retired_or_invalid_chat_access_is_rejected(chat):
    assert validate("agent-subscriptions", [{"chat": chat}])


def test_starter_cards_accept_exact_maximum_lengths():
    assert (
        validate("agent-frontmatter", {"starters": [{"title": "x" * 120, "hint": "y" * 1000}]})
        == []
    )


def test_chat_access_may_use_platform_default():
    assert validate("agent-subscriptions", [{"chat": {}}]) == []


def test_current_agent_fields_work_together_with_starter_cards():
    front = {
        "avatar": "robot",
        "models": {"primary": "chat", "helpers": "fast"},
        "writes_without_approval": ["workspace:notify/page"],
        "starters": [{"title": "Investigate", "hint": "Check workspace evidence"}],
    }
    assert validate("agent-frontmatter", front) == []


def test_templates_allow_multiple_typed_connection_slots():
    params = [
        {"name": name, "title": name, "type": "connection", "plugin": name}
        for name in ("servicenow", "dynatrace")
    ]
    assert validate("agent-template-params", {"params": params}) == []
