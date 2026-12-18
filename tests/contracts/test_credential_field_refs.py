"""Secret references address each plugin field independently."""

import pytest

from runwhen_capability.contracts import validate


def connection(reference):
    return {
        "name": "example",
        "runner": "runner-a",
        "root": "example/resources/example",
        "connector": "example@1.0.0",
        "authMethod": "password",
        "credentialRef": reference,
    }


def errors(reference):
    return validate("connection", connection(reference))


def test_independent_secret_fields_and_content():
    assert (
        errors(
            {
                "kind": "secret",
                "content": "aws-access-key",
                "fieldRefs": {
                    "username": {"store": "k8s-secret", "secret": "user", "field": "login"},
                    "password": {
                        "store": "runwhen-store",
                        "entry": "workspaces/example/connections/example/password",
                    },
                    "AWS_ACCESS_KEY_ID": {"store": "k8s-secret", "secret": "aws", "field": "id"},
                },
            }
        )
        == []
    )


@pytest.mark.parametrize(
    "reference",
    [
        {"kind": "secret"},
        {"kind": "secret", "fieldRefs": {}},
        {
            "kind": "secret",
            "fieldRefs": {"../password": {"store": "k8s-secret", "secret": "s", "field": "p"}},
        },
        {"kind": "secret", "fieldRefs": {"password": {"store": "k8s-secret", "secret": "s"}}},
        {
            "kind": "secret",
            "fieldRefs": {"password": {"store": "runwhen-store", "entry": "x", "field": "p"}},
        },
        {"kind": "secret", "fieldRefs": {"password": {"store": "vault", "entry": "x"}}},
        {"kind": "vault", "ref": "x"},
        {"kind": "papi", "ref": "x"},
        {"kind": "file", "ref": "x"},
        {"kind": "k8s-secret", "ref": "s", "key": "p"},
        {"kind": "none", "fieldRefs": {"password": {"store": "runwhen-store", "entry": "x"}}},
    ],
)
def test_malformed_and_retired_references_are_refused(reference):
    assert errors(reference)


@pytest.mark.parametrize("kind", ["in-cluster-sa", "cloud-identity", "none"])
def test_identity_references_need_no_secret(kind):
    assert errors({"kind": kind}) == []
