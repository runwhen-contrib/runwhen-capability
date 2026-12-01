"""runwhen_capability.plugin.validate on a plugin with events/<n>/ (D165): E_EVENT,
E_EVENT_TASK_UNKNOWN, E_EVENT_CONTRACT, E_EVENT_SCHEMA_MISSING; legacy triggers unchanged."""

from __future__ import annotations

from _plugin_fixtures import data_of, drop, kube_entries, put
from test_events import ASSIGNED, HOOK_TASKS, POLL_TASKS

from runwhen_capability.plugin import validate_entries

BASE = "events/incident-assigned/"


def with_event(entries=None, *, event=ASSIGNED, tasks=POLL_TASKS, schema="{}"):
    entries = entries or kube_entries()
    entries = put(entries, BASE + "event.yaml", event)
    if tasks is not None:
        entries = put(entries, BASE + "tasks.yaml", tasks)
    if schema is not None:
        entries = put(entries, BASE + "schemas/incident.v1.json", schema)
    entries = put(entries, BASE + "scripts/poll.py", "def main(ctx):\n    pass\n")
    return entries


def codes(entries):
    return [d.code for d in validate_entries(entries) if d.severity == "error"]


def test_a_good_event_folder_validates():
    assert codes(with_event()) == []


def test_the_kube_mini_baseline_has_no_errors():
    assert codes(kube_entries()) == []


def test_schema_violation_is_e_event():
    assert codes(with_event(event=ASSIGNED + "bogus: 1\n")) == ["E_EVENT"]


def test_unknown_task():
    assert codes(with_event(tasks=HOOK_TASKS)) == ["E_EVENT_TASK_UNKNOWN"]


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
    assert "triggers:" not in data_of(kube_entries(), "integration/integration.yaml")
    entries = drop(with_event(), BASE + "scripts/poll.py")
    assert codes(entries) == []


def template(event_key: str, event_type: str):
    entries = with_event()
    for name, text in {
        "agent.md": "---\ntitle: T\ndescription: D\nmodels: { primary: standard }\n"
        "connections: [{{params.connection}}]\n---\nHandle.\n",
        "subscriptions.yaml": f'- {event_key}: "{{{{params.connection}}}}/{event_type}"\n',
        "params.yaml": "params:\n  - { name: connection, title: Cluster, type: connection }\n",
    }.items():
        entries = put(entries, f"agents/inc/{name}", text)
    return entries


def test_agent_template_subscribes_to_a_plugin_event_by_event_or_trigger_key():
    assert codes(template("event", "incident.assigned")) == []
    assert codes(template("trigger", "incident.assigned")) == []


def test_agent_template_event_must_be_one_of_the_plugins():
    assert codes(template("event", "incident.gone")) == ["E_AGENT_TEMPLATE_TRIGGER"]
