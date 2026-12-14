"""An explicit credential-free reference is valid; an absent selection is not."""

import pytest
from pydantic import ValidationError

from runwhen_capability.contracts import validate
from runwhen_capability.contracts.models.auth_plan import AuthPlan


def public_plan():
    return {
        "connection": "public-git",
        "connector": "git@2.2.0",
        "authMethod": "public",
        "credentialType": "git/https-token",
        "reference": {"kind": "none"},
        "method": {
            "script": {
                "path": "auth/public.py",
                "archive": {"sha256": "sha256:" + "a" * 64, "size": 128},
            }
        },
        "materialize": {"env": ["GIT_AUTH_METHOD", "GIT_TOKEN"]},
    }


def test_explicit_no_credential_auth_plan_validates():
    plan = public_plan()
    assert validate("auth-plan", plan) == []
    parsed = AuthPlan.model_validate(plan)
    assert parsed.reference.kind.value == "none"


@pytest.mark.parametrize("reference", [{}, {"kind": ""}, {"kind": "unknown"}])
def test_an_unselected_reference_is_invalid(reference):
    plan = {**public_plan(), "reference": reference}
    assert validate("auth-plan", plan)
    with pytest.raises(ValidationError):
        AuthPlan.model_validate(plan)


def test_a_missing_reference_is_invalid():
    plan = public_plan()
    del plan["reference"]
    assert validate("auth-plan", plan)
    with pytest.raises(ValidationError):
        AuthPlan.model_validate(plan)
