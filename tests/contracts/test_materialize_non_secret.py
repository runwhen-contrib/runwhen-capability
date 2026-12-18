"""contracts-v5 `materialize.nonSecret`: the credential type's (connector schema) and the
auth plan's. Absent, a document means what it did under contracts-v4."""

from __future__ import annotations

import pytest

from runwhen_capability.contracts import validate

PLAN = {
    "connection": "prod-db",
    "connector": "postgres@1.0.0",
    "authMethod": "password",
    "credentialType": "postgres/connection",
    "reference": {
        "kind": "secret",
        "fieldRefs": {"value": {"store": "k8s-secret", "secret": "pg-creds", "field": "password"}},
        "content": "postgres",
    },
    "method": {"native": "passthrough"},
}
ENV = ["PGHOST", "PGPASSWORD"]


def connector(materialize: dict) -> dict:
    return {
        "platform": "postgres",
        "credentialTypes": {"postgres/connection": {"materialize": materialize}},
    }


def plan(materialize: dict) -> dict:
    return {**PLAN, "materialize": materialize}


def paths(name: str, doc: dict) -> list[str]:
    return [v.path for v in validate(name, doc)]


@pytest.mark.parametrize(
    "materialize",
    [
        {"env": ENV},
        {"env": ENV, "nonSecret": ["PGHOST"]},
        {"env": ENV, "nonSecret": ENV},
        {"file": {"env": "KUBECONFIG"}},
    ],
)
def test_valid_materialize(materialize):
    assert validate("connector", connector(materialize)) == []
    if len(materialize) == 1 or "file" not in materialize:
        assert validate("auth-plan", plan(materialize)) == []


@pytest.mark.parametrize(
    "materialize",
    [
        {"file": {"env": "KUBECONFIG"}, "nonSecret": ["KUBECONFIG"]},
        {"nonSecret": ["PGHOST"]},
        {"env": {"fromTaskVars": True}, "nonSecret": ["REGION"]},
        {"file": {"env": "KUBECONFIG"}, "env": ENV, "nonSecret": ["PGHOST"]},
        {"env": ENV, "nonSecret": []},
        {"env": ENV, "nonSecret": ["PGHOST", "PGHOST"]},
        {"env": ENV, "nonSecret": ["not-a-name"]},
    ],
)
def test_invalid_connector_materialize(materialize):
    assert paths("connector", connector(materialize))


@pytest.mark.parametrize(
    "materialize",
    [
        {"file": {"env": "KUBECONFIG"}, "nonSecret": ["KUBECONFIG"]},
        {"nonSecret": ["PGHOST"]},
        {"file": {"env": "KUBECONFIG"}, "env": ENV},
        {"file": {"env": "KUBECONFIG"}, "env": ENV, "nonSecret": ["PGHOST"]},
        {"env": ENV, "nonSecret": []},
        {"env": ENV, "nonSecret": ["PGHOST", "PGHOST"]},
        {"env": ENV, "nonSecret": ["PGHOST"], "other": 1},
    ],
)
def test_invalid_plan_materialize(materialize):
    assert paths("auth-plan", plan(materialize))
