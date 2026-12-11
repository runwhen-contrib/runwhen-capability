"""Additive connector fields preserve every existing connector/v1 declaration."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from _plugin_fixtures import TreeEntry, dir_entries, put

from runwhen_capability.plugin import compile_entries, load_entries, validate_entries

FIXTURES = Path(__file__).parent / "fixtures"


def files():
    return dir_entries(FIXTURES / "v2-mini")


def errors(entries):
    return [d for d in validate_entries(entries) if d.severity == "error"]


def edit(entries, path, update):
    return [
        TreeEntry(e.path, yaml.safe_dump(update(yaml.safe_load(e.data))).encode(), e.executable)
        if e.path == path
        else e
        for e in entries
    ]


def with_fields(entries=None):
    return edit(
        entries or files(),
        "connectors/demo/connector.yaml",
        lambda d: {
            **d,
            "name": "Demo display name",
            "description": "A demo connector",
            "icon": "https://example.test/demo.svg",
            "labels": ["infrastructure"],
            "principal": {"task": "check-permissions", "schema": "./schemas/principal.v1.json"},
            "authMethods": {
                name: {
                    **method,
                    "supports": [
                        "discovery/inventory",
                        "events/widget-changed",
                        "conversations/thread:post",
                    ],
                }
                for name, method in d["authMethods"].items()
            },
        },
    )


def test_current_connector_declaration_loads_without_new_fields():
    assert errors(files()) == []
    tree = load_entries(files())
    assert tree.connector_dir == "connectors/demo"


def test_optional_fields_and_auth_supports_load_and_compile():
    entries = put(
        with_fields(), "connectors/demo/schemas/principal.v1.json", json.dumps({"type": "object"})
    )
    assert errors(entries) == []
    doc = compile_entries(entries)
    connector = doc["connectors"]["demo"]
    assert connector["definition"]["name"] == "Demo display name"
    assert connector["definition"]["labels"] == ["infrastructure"]
    assert connector["definition"]["principal"]["task"] == "check-permissions"
    assert connector["principalSchema"] == {"type": "object"}
    assert connector["definition"]["authMethods"]["token"]["supports"] == [
        "discovery/inventory",
        "events/widget-changed",
        "conversations/thread:post",
    ]


@pytest.mark.parametrize(
    "principal", ["whoami", {"task": "whoami"}, {"schema": "./schemas/principal.v1.json"}]
)
def test_principal_contract_requires_task_and_schema_when_present(principal):
    entries = edit(
        files(), "connectors/demo/connector.yaml", lambda d: {**d, "principal": principal}
    )
    assert errors(entries)


def test_principal_task_must_exist():
    entries = put(with_fields(), "connectors/demo/schemas/principal.v1.json", "{}")
    entries = edit(
        entries,
        "connectors/demo/connector.yaml",
        lambda d: {**d, "principal": {**d["principal"], "task": "missing"}},
    )
    assert any(d.code == "E_ENTRY_POINT_UNKNOWN" for d in errors(entries))


def test_principal_schema_must_exist():
    assert any(d.code == "E_PRINCIPAL_SCHEMA_MISSING" for d in errors(with_fields()))


@pytest.mark.parametrize("supports", ["all", ["invalid"], ["events/a", "events/a"]])
def test_supports_must_be_unique_kind_references(supports):
    entries = edit(
        files(),
        "connectors/demo/connector.yaml",
        lambda d: {
            **d,
            "authMethods": {n: {**m, "supports": supports} for n, m in d["authMethods"].items()},
        },
    )
    assert errors(entries)


def test_conversations_folder_is_reserved_until_its_schema_is_implemented():
    entries = files() + [
        TreeEntry(
            "conversations/thread/conversation.yaml", b"apiVersion: runwhen.com/conversation/v1\n"
        )
    ]
    assert any(d.code == "E_RESERVED_KIND" for d in errors(entries))


def test_explicit_skill_connector_binding_survives_compilation():
    entries = edit(files(), "skills/demo-ops/tasks.yaml", lambda doc: {**doc, "connector": "demo"})
    compiled = compile_entries(entries)
    task = next(task for task in compiled["tasks"] if task["skill"] == "demo-ops")
    assert task["connector"] == "demo"


def test_implicit_existing_task_binding_does_not_change_task_hashes():
    compiled = compile_entries(files())
    assert all("connector" not in task for task in compiled["tasks"])


def test_workspace_discovery_uses_same_header_checks_without_local_connector():
    workspace = [entry for entry in files() if entry.path.startswith("discovery/")]
    entries = edit(
        workspace, "discovery/inventory/discovery.yaml", lambda doc: {**doc, "apiVersion": "bad"}
    )
    assert any(diagnostic.path == "/apiVersion" for diagnostic in errors(entries))


def test_workspace_discovery_task_must_exist_without_local_connector():
    workspace = [entry for entry in files() if entry.path.startswith("discovery/")]
    entries = edit(
        workspace, "discovery/inventory/discovery.yaml", lambda doc: {**doc, "task": "missing"}
    )
    assert any(diagnostic.code == "E_ENTRY_POINT_UNKNOWN" for diagnostic in errors(entries))


def test_agent_template_can_reference_tasks_of_each_owned_connector():
    other = [
        TreeEntry(
            entry.path.replace("connectors/demo/", "connectors/other/"),
            entry.data.replace(b"demo/token", b"other/token"),
            entry.executable,
        )
        for entry in files()
        if entry.path.startswith("connectors/demo/")
    ]
    entries = files() + other
    entries = [
        TreeEntry(
            entry.path,
            entry.data.replace(
                b"models: { primary: chat }",
                b"models: { primary: chat }\n"
                b"writes_without_approval: [demo:connector-other/check-permissions]",
            ),
            entry.executable,
        )
        if entry.path.endswith("/agent.md")
        else entry
        for entry in entries
    ]
    assert errors(entries) == []
