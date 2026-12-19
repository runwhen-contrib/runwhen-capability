"""Subscription concurrency is an optional whole number from 1 to 20 on run-opening entries."""

import pytest

from runwhen_capability.contracts import ContractError, check


@pytest.mark.parametrize(
    "entry",
    [
        {"event": "snow-prod/incident.assigned"},
        {"schedule": "30m", "prompt": "sweep"},
        {"manual": {}, "name": "sweep", "prompt": "sweep"},
    ],
)
@pytest.mark.parametrize("value", [1, 5, 20])
def test_run_opening_subscriptions_accept_concurrency(entry, value):
    check("agent-subscriptions", [{**entry, "concurrency": value}])


@pytest.mark.parametrize("value", [0, -1, 21, 2.5, "5", True, None, [], {}])
def test_concurrency_rejects_values_outside_one_to_twenty(value):
    with pytest.raises(ContractError):
        check(
            "agent-subscriptions", [{"event": "snow-prod/incident.assigned", "concurrency": value}]
        )


def test_chat_entries_take_no_concurrency():
    with pytest.raises(ContractError):
        check("agent-subscriptions", [{"chat": {"access": "members"}, "concurrency": 2}])
