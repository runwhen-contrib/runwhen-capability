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
        {"kind": "k8s-secret", "ref": "s", "key": "p"},
        {"kind": "none", "fieldRefs": {"password": {"store": "runwhen-store", "entry": "x"}}},
    ],
)
def test_malformed_and_retired_references_are_refused(reference):
    assert errors(reference)


@pytest.mark.parametrize("kind", ["in-cluster-sa", "cloud-identity", "none"])
def test_identity_references_need_no_secret(kind):
    assert errors({"kind": kind}) == []


HOST_LOGIN = {
    "type": "kubernetes/kubeconfig",
    "connection": "sut-online-boutique",
    "authPlan": {
        "connection": "sut-online-boutique",
        "connector": "kubernetes@0.11.0",
        "authMethod": "kubeconfig",
        "credentialType": "kubernetes/kubeconfig",
        "reference": {"kind": "file", "ref": "host:kube-context/sut-online-boutique"},
        "method": {"native": "passthrough"},
        "inputs": {"context": "sut-online-boutique"},
        "materialize": {"file": {"env": "KUBECONFIG", "mode": "0600"}},
    },
}


def test_host_login_lease_validates():
    from pathlib import Path

    from runwhen_capability.contracts import check, load_yaml

    example = (
        Path(__file__).resolve().parents[2]
        / "contracts"
        / "examples"
        / "lease"
        / "synthetic-rollout-status.yaml"
    )
    doc = load_yaml(example.read_text(encoding="utf-8"))
    doc["credentials"] = [HOST_LOGIN]
    check("lease", doc)


@pytest.mark.parametrize("ref", ["host:kube-context/dev", "kube-context/dev", "x"])
def test_file_reference_needs_only_a_ref(ref):
    assert errors({"kind": "file", "ref": ref}) == []


@pytest.mark.parametrize(
    "reference",
    [
        {"kind": "file"},
        {"kind": "file", "ref": ""},
        {"kind": "file", "ref": "x" * 1025},
        {
            "kind": "file",
            "ref": "x",
            "fieldRefs": {"password": {"store": "runwhen-store", "entry": "x"}},
        },
        {"kind": "files", "ref": "x"},
    ],
)
def test_malformed_file_references_are_refused(reference):
    assert errors(reference)
