"""Validate every flat item and resolve connector ownership through required plugins."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from _plugin_fixtures import TreeEntry, dir_entries

from runwhen_capability.plugin import PluginInvalid, compile_entries, validate_entries
from runwhen_capability.plugin.deps import from_compiled

FIXTURE = Path(__file__).parent / "fixtures" / "v2-mini"


def update(entries, path, fn):
    return [
        TreeEntry(
            entry.path,
            (
                json.dumps(fn(json.loads(entry.data)))
                if entry.path.endswith(".json")
                else yaml.safe_dump(fn(yaml.safe_load(entry.data)))
            ).encode(),
            entry.executable,
        )
        if entry.path == path
        else entry
        for entry in entries
    ]


def base():
    return dir_entries(FIXTURE)


def two_owned():
    entries = base()
    other = [
        TreeEntry(
            entry.path.replace("connectors/demo/", "connectors/other/"),
            entry.data.replace(b"demo/token", b"other/token"),
            entry.executable,
        )
        for entry in entries
        if entry.path.startswith("connectors/demo/")
    ]
    return entries + other


def errors(entries, **kwargs):
    return [
        problem for problem in validate_entries(entries, **kwargs) if problem.severity == "error"
    ]


def dependency(name="demo"):
    entries = base()
    if name != "demo":
        entries = [
            TreeEntry(
                entry.path.replace("demo", name),
                entry.data.replace(b"demo", name.encode()),
                entry.executable,
            )
            for entry in entries
        ]
    entries = update(entries, "plugin.yaml", lambda doc: {**doc, "name": "vendor-suite"})
    return from_compiled(compile_entries(entries))


def require_remote(entries, binding="remote", *, missing_script=False):
    entries = update(
        entries, "plugin.yaml", lambda doc: {**doc, "requires": {"vendor-suite": "^0.1"}}
    )
    # Keep actual frontmatter and script files; change the authored connector binding.
    entries = [
        TreeEntry(
            e.path, e.data.replace(b"demo/widget", binding.encode() + b"/widget"), e.executable
        )
        if e.path.endswith("/SKILL.md")
        else e
        for e in entries
    ]

    def tasks(doc):
        doc["connector"] = binding
        doc["defaults"]["credentials"] = f"{binding}/token"
        if missing_script:
            doc["tasks"][0]["script"] = "scripts/not-there.py"
        return doc

    return update(entries, "skills/demo-ops/tasks.yaml", tasks)


def test_unresolved_binding_does_not_hide_missing_script_in_multi_connector_plugin():
    entries = require_remote(two_owned(), "nonexistent", missing_script=True)
    problems = errors(entries)
    assert any(p.code == "E_UNKNOWN_CONNECTOR" for p in problems)
    assert any(p.code == "E_SCRIPT_MISSING" for p in problems)
    with pytest.raises(PluginInvalid):
        compile_entries(entries)


@pytest.mark.parametrize("missing_script", [False, True])
def test_external_bound_skill_is_validated_in_multi_connector_plugin(missing_script):
    entries = require_remote(two_owned(), missing_script=missing_script)
    problems = errors(entries, dependencies={"vendor-suite": dependency("remote")})
    if missing_script:
        assert any(p.code == "E_SCRIPT_MISSING" for p in problems)
    else:
        assert problems == []


def consumer():
    entries = [e for e in base() if e.path == "plugin.yaml" or e.path.startswith("skills/")]
    return require_remote(entries, "demo")


def test_required_plugin_authorizes_exported_connector_namespace():
    dep = dependency()
    assert errors(consumer(), dependencies={"vendor-suite": dep}) == []
    compile_entries(consumer(), dependencies={"vendor-suite": dep})


@pytest.mark.parametrize("reference", ["demo/missing", "unrequired/widget"])
def test_required_connector_still_rejects_unknown_types(reference):
    entries = [
        TreeEntry(e.path, e.data.replace(b"demo/widget", reference.encode()), e.executable)
        if e.path.endswith("/SKILL.md")
        else e
        for e in consumer()
    ]
    assert any(
        p.code in {"E_UNKNOWN_TYPE", "E_UNKNOWN_PLATFORM"}
        for p in errors(entries, dependencies={"vendor-suite": dependency()})
    )


def test_required_connector_still_rejects_unknown_credentials():
    entries = update(
        consumer(),
        "skills/demo-ops/tasks.yaml",
        lambda doc: {**doc, "defaults": {"credentials": "demo/missing"}},
    )
    assert any(
        p.code == "E_CREDENTIAL_TYPE_UNKNOWN"
        for p in errors(entries, dependencies={"vendor-suite": dependency()})
    )


def two_export_dependency():
    entries = update(two_owned(), "plugin.yaml", lambda doc: {**doc, "name": "vendor-suite"})
    for connector, resource in (("demo", "widgets"), ("other", "other-widgets")):
        path = f"connectors/{connector}/schemas/rule.json"
        entries = update(
            entries,
            path,
            lambda doc, value=resource: {
                **doc,
                "properties": {**doc["properties"], "resource": {"const": value}},
                "required": ["scopes", "resource"],
            },
        )
        if connector == "other":
            entries = update(
                entries,
                "connectors/other/tasks.yaml",
                lambda doc: {
                    **doc,
                    "tasks": [
                        {**task, "permissions": [{"scopes": ["read"], "resource": "other-widgets"}]}
                        for task in doc["tasks"]
                    ],
                },
            )
    return from_compiled(compile_entries(entries))


def multi_consumer(*, wrong_other=False):
    entries = consumer()
    other = [
        TreeEntry(
            e.path.replace("skills/demo-ops/", "skills/other-ops/"),
            e.data.replace(b"demo-ops", b"other-ops")
            .replace(b"demo/widget", b"other/connection")
            .replace(b"demo/token", b"other/token"),
            e.executable,
        )
        for e in entries
        if e.path.startswith("skills/demo-ops/")
    ]
    entries += other
    return update(
        entries,
        "skills/other-ops/tasks.yaml",
        lambda doc: {
            **doc,
            "connector": "other",
            "tasks": [
                {
                    **task,
                    "permissions": [
                        {
                            "scopes": ["read"],
                            "resource": "widgets" if wrong_other else "other-widgets",
                        }
                    ],
                }
                for task in doc["tasks"]
            ],
        },
    )


@pytest.mark.parametrize("reverse", [False, True])
def test_permission_validators_are_cached_per_plugin_and_exported_connector(reverse):
    deps = {"vendor-suite": two_export_dependency()}
    valid = multi_consumer()
    invalid = multi_consumer(wrong_other=True)
    if reverse:
        valid = [
            TreeEntry(
                e.path.replace("skills/demo-ops/", "skills/z-demo-ops/"),
                e.data.replace(b"name: demo-ops", b"name: z-demo-ops"),
                e.executable,
            )
            for e in valid
        ]
        invalid = [
            TreeEntry(
                e.path.replace("skills/demo-ops/", "skills/z-demo-ops/"),
                e.data.replace(b"name: demo-ops", b"name: z-demo-ops"),
                e.executable,
            )
            for e in invalid
        ]
    assert errors(valid, dependencies=deps) == []
    problems = errors(invalid, dependencies=deps)
    assert any(
        p.code == "E_PERMISSION_SCHEMA" and p.file == "skills/other-ops/tasks.yaml"
        for p in problems
    )


def test_all_declared_discovery_tasks_may_use_sync_credentials():
    entries = base()
    entries += [
        TreeEntry(e.path.replace("discovery/inventory/", "discovery/second/"), e.data, e.executable)
        for e in entries
        if e.path.startswith("discovery/inventory/")
        and e.path.rsplit("/", 1)[-1] not in {"types.yaml", "attributes.yaml", "relationships.yaml"}
    ]
    assert errors(entries) == []
    compiled = compile_entries(entries)
    assert [item["name"] for item in compiled["connectors"]["demo"]["definition"]["discovery"]] == [
        "inventory",
        "second",
    ]


def test_workspace_discovery_on_required_connector_can_use_only_its_declared_sync_task():
    entries = [e for e in base() if e.path.startswith("discovery/")]
    deps = {"vendor-suite": dependency()}
    assert errors(entries, dependencies=deps) == []
    compile_entries(entries, workspace_revision=1, dependencies=deps)

    def extra_task(doc):
        doc["tasks"].append({**doc["tasks"][0], "name": "unrelated"})
        return doc

    invalid = update(entries, "discovery/inventory/tasks.yaml", extra_task)
    assert any(
        p.code == "E_CREDENTIAL_TYPE_UNKNOWN" and "sync" in p.message
        for p in errors(invalid, dependencies=deps)
    )


def test_required_plugin_authorizes_only_existing_external_parent_types():
    entries = [
        TreeEntry(e.path.replace("demo", "local"), e.data.replace(b"demo", b"local"), e.executable)
        for e in base()
    ]
    entries = update(
        entries, "plugin.yaml", lambda doc: {**doc, "requires": {"vendor-suite": "^0.1"}}
    )

    def parent(doc, type_name):
        doc["types"]["widget"]["parent"] = f"demo/{type_name}"
        return doc

    valid = update(entries, "discovery/inventory/types.yaml", lambda doc: parent(doc, "widget"))
    invalid = update(entries, "discovery/inventory/types.yaml", lambda doc: parent(doc, "missing"))
    deps = {"vendor-suite": dependency()}
    assert errors(valid, dependencies=deps) == []
    assert any(p.code == "E_TYPE_CHAIN" for p in errors(invalid, dependencies=deps))


def test_external_bound_skill_still_uses_task_schema_validation():
    entries = require_remote(two_owned())
    entries = update(
        entries,
        "skills/demo-ops/tasks.yaml",
        lambda doc: {**doc, "tasks": [{**task, "readOnly": "invalid"} for task in doc["tasks"]]},
    )
    problems = errors(entries, dependencies={"vendor-suite": dependency("remote")})
    assert any(p.code == "E_SCHEMA" and p.file == "skills/demo-ops/tasks.yaml" for p in problems)


@pytest.mark.parametrize("surface", ["type", "credential", "binding"])
def test_required_plugin_name_is_not_an_exported_connector_alias(surface):
    entries = consumer()
    if surface == "type":
        entries = [
            TreeEntry(e.path, e.data.replace(b"demo/widget", b"vendor-suite/widget"), e.executable)
            if e.path.endswith("/SKILL.md")
            else e
            for e in entries
        ]
        expected = "E_UNKNOWN_PLATFORM"
    elif surface == "credential":
        entries = update(
            entries,
            "skills/demo-ops/tasks.yaml",
            lambda doc: {**doc, "defaults": {"credentials": "vendor-suite/token"}},
        )
        expected = "E_CREDENTIAL_TYPE_UNKNOWN"
    else:
        entries = update(
            entries, "skills/demo-ops/tasks.yaml", lambda doc: {**doc, "connector": "vendor-suite"}
        )
        expected = "E_UNKNOWN_CONNECTOR"
    assert any(
        p.code == expected for p in errors(entries, dependencies={"vendor-suite": dependency()})
    )
