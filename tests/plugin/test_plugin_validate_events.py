"""runwhen_capability.plugin.validate on a plugin with events/<n>/ (D165): E_EVENT,
E_EVENT_TASK_UNKNOWN, E_EVENT_CONTRACT, E_EVENT_SCHEMA_MISSING; legacy triggers unchanged."""

from __future__ import annotations

import json

from _plugin_fixtures import data_of, drop, kube_entries, put
from test_events import ASSIGNED, HOOK_TASKS, POLL_TASKS

from runwhen_capability.contracts import load_yaml
from runwhen_capability.plugin import compile_entries, load_entries, tree, validate_entries

BASE = "events/incident-assigned/"


# kube_entries() is the `kubernetes` connector: its events name that connector.
KUBE_ASSIGNED = ASSIGNED.replace("connector: servicenow", "connector: kubernetes")


def with_event(entries=None, *, event=KUBE_ASSIGNED, tasks=POLL_TASKS, schema="{}"):
    entries = entries or kube_entries()
    entries = put(entries, BASE + "event.yaml", event)
    if tasks is not None:
        entries = put(entries, BASE + "tasks.yaml", tasks)
    if schema is not None:
        entries = put(entries, BASE + "schemas/incident.v1.json", schema)
    entries = put(entries, BASE + "scripts/poll.py", "def main(ctx):\n    pass\n")
    return entries


def tasks_yaml():
    return load_yaml(POLL_TASKS)


def codes(entries):
    return [d.code for d in validate_entries(entries) if d.severity == "error"]


def test_a_good_event_folder_validates():
    assert codes(with_event()) == []


def test_the_kube_mini_baseline_has_no_errors():
    assert codes(kube_entries()) == []


def test_schema_violation_is_e_event():
    assert codes(with_event(event=KUBE_ASSIGNED + "bogus: 1\n")) == ["E_EVENT"]


def test_unknown_task():
    # event tasks are real tasks (D158): their scripts must exist too
    entries = with_event(tasks=HOOK_TASKS)
    entries = put(entries, BASE + "scripts/get.py", "def main(ctx):\n    pass\n")
    assert codes(entries) == ["E_EVENT_TASK_UNKNOWN"]


def test_contract_mismatch():
    assert codes(with_event(tasks=POLL_TASKS.replace("{cursor:", "{since:"))) == [
        "E_EVENT_CONTRACT"
    ]


def test_payload_schema_missing():
    assert codes(with_event(schema=None)) == ["E_EVENT_SCHEMA_MISSING"]


def test_payload_schema_must_be_a_json_object():
    assert codes(with_event(schema="[1]")) == ["E_SCHEMA_FILE_INVALID"]


def test_event_files_outside_the_layout_are_refused():
    entries = put(with_event(), BASE + "stray.txt", "x")
    assert codes(entries) == ["E_PATH_NOT_ALLOWED"]


def test_legacy_triggers_still_validate_beside_events():
    assert "triggers:" not in data_of(kube_entries(), "connector/connector.yaml")
    assert codes(with_event()) == []


def test_events_beside_connector_keep_the_v1_layout():
    # no v2 deprecation warnings (root type, runwhen.role) for a legacy connector with events
    assert load_entries(with_event()).layout == "v1"
    assert [d.code for d in validate_entries(with_event())] == []


def test_connector_must_be_the_connector_platform():
    # The general binding check and event contract each diagnose this invalid reference.
    assert codes(with_event(event=ASSIGNED)) == ["E_UNKNOWN_CONNECTOR", "E_EVENT"]


def test_connector_must_be_a_connectors_folder_when_there_are_any(monkeypatch):
    # The connectors/ layout is not allowed yet (plugin-format-v2 adds it); let it through.
    allows = tree.layout_allows
    monkeypatch.setattr(
        tree, "layout_allows", lambda path: path.startswith("connectors/") or allows(path)
    )
    entries = put(with_event(event=ASSIGNED), "connectors/servicenow/connector.yaml", "x: 1\n")
    assert "E_EVENT" not in codes(entries)
    entries = put(with_event(), "connectors/servicenow/connector.yaml", "x: 1\n")
    assert "E_EVENT" in codes(entries)


def test_connector_is_not_checked_without_connectors_or_connector():
    entries = drop(with_event(event=ASSIGNED), "connector/connector.yaml")
    assert "E_EVENT" not in codes(entries)


def test_duplicate_event_name_is_e_event():
    entries = with_event()
    other = "events/incident-assigned-2/"
    entries = put(entries, other + "event.yaml", KUBE_ASSIGNED)
    entries = put(entries, other + "tasks.yaml", POLL_TASKS)
    entries = put(entries, other + "schemas/incident.v1.json", "{}")
    entries = put(entries, other + "scripts/poll.py", "def main(ctx):\n    pass\n")
    found = [(d.code, d.file, d.path) for d in validate_entries(entries) if d.severity == "error"]
    assert found == [("E_EVENT", other + "event.yaml", "/name")]


def template(event_key: str, event_type: str, match: str = ""):
    entries = with_event()
    for name, text in {
        "agent.md": "---\ntitle: T\ndescription: D\nmodels: { primary: chat }\n"
        "connections: [{{params.connection}}]\n---\nHandle.\n",
        "subscriptions.yaml": f'- {event_key}: "{{{{params.connection}}}}/{event_type}"\n{match}',
        "params.yaml": "params:\n  - { name: connection, title: Cluster, type: connection }\n",
    }.items():
        entries = put(entries, f"agents/inc/{name}", text)
    return entries


def test_agent_template_subscribes_to_a_plugin_event_by_event_or_trigger_key():
    assert codes(template("event", "incident.assigned")) == []
    assert codes(template("trigger", "incident.assigned")) == []


def test_agent_template_event_must_be_one_of_the_plugins():
    assert codes(template("event", "incident.gone")) == ["E_AGENT_TEMPLATE_TRIGGER"]


def test_agent_template_match_keys_must_be_declared_match_fields():
    ok = "  match: {assignment_group: [DB-Ops], priority: 1}\n"
    assert codes(template("event", "incident.assigned", ok)) == []
    bad = "  match: {queue: DB-Ops}\n"
    assert codes(template("event", "incident.assigned", bad)) == ["E_AGENT_TEMPLATE_TRIGGER"]
    assert codes(template("trigger", "incident.assigned", bad)) == ["E_AGENT_TEMPLATE_TRIGGER"]


def test_a_broken_event_tasks_yaml_is_reported_once():
    assert codes(with_event(tasks="tasks: [\n")) == ["E_YAML"]


def test_events_beside_a_legacy_connector_compile_into_the_events_block():
    doc = compile_entries(with_event())
    block = doc["events"]["incident-assigned"]
    assert block["event"]["connector"] == "kubernetes"
    assert block["tasks"] == tasks_yaml()
    assert block["schemas"] == {"schemas/incident.v1.json": json.loads("{}")}
    assert not any(k.startswith(("scripts/", "lib/")) for k in block["schemas"])
    assert "events" not in compile_entries(kube_entries())
