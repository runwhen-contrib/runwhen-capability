"""Subscription coalescing is an explicit boolean opt-in for event sources."""

import pytest

from runwhen_capability.contracts import ContractError, check


def test_event_subscription_accepts_explicit_coalescing():
    check(
        "agent-subscriptions", [{"event": "github-prod/activity.received", "coalesceUpdates": True}]
    )
    check(
        "agent-subscriptions",
        [{"event": "github-prod/activity.received", "coalesceUpdates": False}],
    )
    check("agent-subscriptions", [{"event": "github-prod/activity.received"}])


@pytest.mark.parametrize("value", ["true", 1, None, [], {}])
def test_subscription_coalescing_rejects_nonbooleans(value):
    with pytest.raises(ContractError):
        check(
            "agent-subscriptions",
            [{"event": "github-prod/activity.received", "coalesceUpdates": value}],
        )
