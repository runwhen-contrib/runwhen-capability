"""The builtin webhook integration (contracts/builtin/webhook, D143 D149): an integration with
credential type webhook/secret, no tasks and no discovery, and one trigger whose webhook body
fields come from the connection's inputs."""

from __future__ import annotations

from pathlib import Path

from runwhen_capability.contracts import TreeEntry, check, load_yaml
from runwhen_capability.plugin import validate_entries

BUILTIN = Path(__file__).resolve().parents[2] / "contracts" / "builtin" / "webhook"
PLUGIN = (
    "apiVersion: runwhen.com/plugin/v1\nname: webhook\nversion: 1.0.0\n"
    "description: The builtin webhook integration.\n"
)


def doc() -> dict:
    return load_yaml((BUILTIN / "integration.yaml").read_text(encoding="utf-8"))


def test_it_validates_against_the_integration_schema():
    check("integration", doc())


def test_it_validates_as_a_plugin_with_no_errors_or_warnings():
    entries = [
        TreeEntry("plugin.yaml", PLUGIN.encode()),
        TreeEntry("integration/integration.yaml", (BUILTIN / "integration.yaml").read_bytes()),
    ]
    assert validate_entries(entries) == []


def test_the_secret_is_a_platform_generated_credential_type():
    d = doc()
    assert list(d["credentialTypes"]) == ["webhook/secret"]
    assert d["triggers"]["webhook"]["webhook"]["secret"] == "generated"
    assert d["authMethods"]["generated"]["produces"] == "webhook/secret"


def test_it_has_no_tasks_and_no_discovery():
    d = doc()
    assert d["entryPoints"] == {}
    assert "types" not in d and "poll" not in d["triggers"]["webhook"]


def test_the_trigger_is_an_hmac_webhook_with_the_rw_headers():
    t = doc()["triggers"]["webhook"]
    assert t["deliveries"] == ["webhook"]
    assert t["subject"] == {"type": "event"}
    assert t["webhook"] == {
        "secret": "generated",
        "scheme": {
            "type": "hmac-sha256",
            "signatureHeader": "X-RW-Signature",
            "prefix": "sha256=",
            "encoding": "hex",
        },
        "eventIdHeader": "X-RW-Event-Id",
        "eventTypeHeader": "X-RW-Event-Type",
    }


def test_the_field_paths_are_the_connection_inputs_and_only_the_subject_key_is_required():
    d = doc()
    inputs = d["authMethods"]["generated"]["inputs"]
    paths = d["triggers"]["webhook"]["fieldPaths"]
    assert set(paths) == {"subjectKey", "externalId", "title", "state", "kind", "version"}
    for template in paths.values():
        assert template.startswith("{{inputs.") and template[9:-2] in inputs
    assert inputs["subjectType"]["default"] == "event"
    required = [
        n for n, spec in inputs.items() if "default" not in spec and spec.get("required", True)
    ]
    assert required == ["subjectKeyPath"]
