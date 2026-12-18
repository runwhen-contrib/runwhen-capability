"""Subject declarations and the conversation/notification authoring contracts."""

import json

import pytest
from _plugin_fixtures import put
from test_plugin_layout_v2 import v2_entries

from runwhen_capability.contracts import validate
from runwhen_capability.plugin import PluginInvalid, compile_entries
from runwhen_capability.plugin.conversations import render_key


def test_subject_keys_are_ordered_scalar_values():
    assert render_key(["team", "id"], {"id": 42, "team": "demo"}) == "demo/42"


@pytest.mark.parametrize("value", [None, True, {}, [], ""])
def test_subject_keys_reject_nonscalars_and_empty_values(value):
    with pytest.raises(ValueError):
        render_key(["id"], {"id": value})


def test_subject_key_length_is_bounded():
    with pytest.raises(ValueError, match="512"):
        render_key(["id"], {"id": "x" * 513})


def test_conversation_v1_requires_migration():
    assert validate("conversation", {"apiVersion": "runwhen.com/conversation/v1"})


def notification_entries():
    out = v2_entries()
    base = "notifications/webhook/"
    doc = {
        "apiVersion": "runwhen.com/notification/v1",
        "connector": "demo",
        "title": "Webhook",
        "target": {"channel": {"type": "string"}},
        "send": [{"task": "send"}],
        "format": {"style": "summary-then-link", "maxChars": 3500},
    }
    task = {
        "name": "send",
        "title": "Send",
        "description": "Send a notification.",
        "script": "scripts/send.py",
        "credentials": ["demo/token"],
        "readOnly": False,
        "destructive": False,
        "effects": ["Send a message"],
    }
    out = put(out, base + "notification.yaml", json.dumps(doc))
    out = put(
        out,
        base + "tasks.yaml",
        json.dumps({"apiVersion": "runwhen.com/tasks/v1", "runtime": "demo@1", "tasks": [task]}),
    )
    return put(out, base + "scripts/send.py", "def main(ctx):\n    return {}\n")


def test_notification_compiles_one_way_send_with_target_and_message_abi():
    compiled = compile_entries(notification_entries())
    notification = compiled["notifications"]["webhook"]
    assert notification["operations"]["send"][0]["taskRef"] == "demo:notification-webhook/send"
    task = next(task for task in compiled["tasks"] if task.get("role") == "notification")
    assert task["connector"] == "demo"
    assert task["inputSchema"]["properties"]["target"]["properties"]["channel"]["type"] == "string"
    assert "subject" not in task["inputs"]
    assert set(task["inputs"]) == {"target", "message", "operationId", "operationStartedAt"}


def test_notification_unknown_task_is_rejected():
    out = notification_entries()
    path = "notifications/webhook/notification.yaml"
    doc = json.loads(next(entry.data for entry in out if entry.path == path))
    doc["send"] = [{"task": "missing"}]
    with pytest.raises(PluginInvalid, match="E_NOTIFICATION"):
        compile_entries(put(out, path, json.dumps(doc)))


def _replace_document(out, path, change):
    from runwhen_capability.contracts import load_yaml

    doc = load_yaml(next(entry.data.decode() for entry in out if entry.path == path))
    change(doc)
    return put(out, path, json.dumps(doc))


@pytest.mark.parametrize("value", [[], ["id", "id"], ["nested.id"], "{{id}}"])
def test_connector_rejects_invalid_subject_field_lists(value):
    out = _replace_document(
        v2_entries(),
        "connectors/demo/connector.yaml",
        lambda doc: doc["subjects"]["widget"].update(key=value),
    )
    with pytest.raises(PluginInvalid):
        compile_entries(out)


@pytest.mark.parametrize("schema", [{}, {"type": "object"}, {"type": ["string", "null"]}])
def test_event_key_fields_require_scalar_schemas(schema):
    out = _replace_document(
        v2_entries(),
        "events/widget-changed/schemas/widget.v1.json",
        lambda doc: doc["properties"].update(id=schema),
    )
    with pytest.raises(PluginInvalid, match="E_SUBJECT"):
        compile_entries(out)


def test_subject_message_field_must_exist_in_event_payload():
    out = _replace_document(
        v2_entries(),
        "connectors/demo/connector.yaml",
        lambda doc: doc["subjects"]["widget"].update(message="comment_id"),
    )
    with pytest.raises(PluginInvalid, match="message field"):
        compile_entries(out)


def test_conversation_rejects_legacy_fields():
    from test_plugin_conversations import BASE, entries

    out = _replace_document(
        entries(),
        BASE + "conversation.yaml",
        lambda doc: doc.update(replies={"event": "widget.changed"}),
    )
    with pytest.raises(PluginInvalid, match="E_CONVERSATION"):
        compile_entries(out)


def test_v1_load_error_names_v2_and_subjects():
    from test_plugin_conversations import BASE, entries

    out = _replace_document(
        entries(),
        BASE + "conversation.yaml",
        lambda doc: doc.update(apiVersion="runwhen.com/conversation/v1"),
    )
    with pytest.raises(PluginInvalid, match="conversation/v2 with connector subjects"):
        compile_entries(out)


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "object"},
        {
            "type": "object",
            "properties": {"instance": {"type": "string"}, "id": {"type": "object"}},
        },
    ],
)
def test_open_key_fields_schema_is_checked_at_load(schema):
    from test_plugin_conversations import BASE, entries

    out = put(entries(), BASE + "schemas/key-fields.v1.json", json.dumps(schema))
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_SCHEMA"):
        compile_entries(out)


def test_reply_binds_post_task_and_injects_optional_message_identifier():
    from test_plugin_conversations import BASE, entries

    out = _replace_document(
        entries(), BASE + "conversation.yaml", lambda doc: doc.update(reply=[{"task": "post"}])
    )
    doc = compile_entries(out)
    assert doc["conversations"]["thread"]["operations"]["reply"][0]["taskRef"].endswith("/post")
    post = next(task for task in doc["tasks"] if task["ref"] == "demo:conversation-thread/post")
    assert post["inputs"]["inReplyTo"] == {"type": "string", "required": False}


def test_conversation_roundtrip_survives_packaging():
    from test_plugin_conversations import entries

    from runwhen_capability.contracts import archive

    expected = compile_entries(entries())["conversations"]
    assert compile_entries(archive.read(archive.build(entries())))["conversations"] == expected


@pytest.mark.parametrize("readonly,effects", [(True, ["send"]), (False, [])])
def test_notification_requires_a_write_with_effects(readonly, effects):
    out = _replace_document(
        notification_entries(),
        "notifications/webhook/tasks.yaml",
        lambda doc: doc["tasks"][0].update(readOnly=readonly, effects=effects),
    )
    with pytest.raises(PluginInvalid, match="E_NOTIFICATION"):
        compile_entries(out)


@pytest.mark.parametrize(
    "data",
    [
        [{"schedule": "0 11 * * *", "conversations": ["source"]}],
        [{"event": "demo/widget.changed", "outputs": ["reply"]}],
    ],
)
def test_subscriptions_reject_source_outside_events_and_legacy_outputs(data):
    assert validate("agent-subscriptions", data)


def test_subscriptions_expose_conversations_and_explicit_notifications():
    data = [
        {
            "event": "demo/widget.changed",
            "conversations": [
                "source",
                {"source": True, "progress": False},
                {"source": "comments", "progress": False},
                {"demo/thread": {"channel": "C1"}, "replyWindow": "7d"},
            ],
            "notifications": [
                {"email": {"to": ["a@example.com", {"group": "ops"}]}, "when": "failed"}
            ],
        }
    ]
    assert validate("agent-subscriptions", data) == []


@pytest.mark.parametrize("operation", ["open", "post", "update", "reply"])
def test_unknown_conversation_binding_refuses_load(operation):
    from test_plugin_conversations import BASE, entries

    out = _replace_document(
        entries(),
        BASE + "conversation.yaml",
        lambda doc: doc.update({operation: [{"task": "absent"}]}),
    )
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_TASK_UNKNOWN"):
        compile_entries(out)


@pytest.mark.parametrize("operation", ["open", "post", "update"])
def test_duplicate_conversation_binding_is_rejected(operation):
    from test_plugin_conversations import BASE, entries

    out = _replace_document(
        entries(),
        BASE + "conversation.yaml",
        lambda doc: doc[operation].append(dict(doc[operation][0])),
    )
    with pytest.raises(PluginInvalid, match="listed twice"):
        compile_entries(out)


def test_recorded_event_schema_constraints_are_checked():
    from test_plugin_conversations import entries

    out = _replace_document(
        entries(),
        "events/widget-changed/schemas/widget.v1.json",
        lambda doc: doc["properties"]["id"].update(const="different"),
    )
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_ROUNDTRIP"):
        compile_entries(out)


@pytest.mark.parametrize("operation", ["open", "post", "update"])
def test_missing_credential_operation_is_not_send_only_conversation(operation):
    from test_plugin_conversations import BASE, entries

    out = _replace_document(
        entries(),
        BASE + "tasks.yaml",
        lambda doc: next(task for task in doc["tasks"] if task["name"] == operation).update(
            credentials=[]
        ),
    )
    with pytest.raises(PluginInvalid, match="E_CONVERSATION"):
        compile_entries(out)


def test_malformed_notification_target_schema_is_diagnostic():
    out = _replace_document(
        notification_entries(),
        "notifications/webhook/notification.yaml",
        lambda doc: doc.update(target={"channel": {"type": "invalid"}}),
    )
    with pytest.raises(PluginInvalid, match="E_NOTIFICATION"):
        compile_entries(out)


@pytest.mark.parametrize("subjects", [["bad"], "bad", {"widget": "bad"}])
def test_malformed_subject_declarations_are_diagnostics(subjects):
    out = _replace_document(
        v2_entries(), "connectors/demo/connector.yaml", lambda doc: doc.update(subjects=subjects)
    )
    with pytest.raises(PluginInvalid):
        compile_entries(out)


def test_malformed_event_yaml_stays_a_load_diagnostic():
    out = put(v2_entries(), "events/widget-changed/event.yaml", "subject: [")
    with pytest.raises(PluginInvalid):
        compile_entries(out)


@pytest.mark.parametrize(
    "entries",
    [
        {"conversations": [{"slack/thread": {}, "other/thread": {}}]},
        {"conversations": [{"slack/thread": {}, "other/thread": {}, "progress": False}]},
        {"notifications": [{"email": {"to": ["sre@example.com"]}, "slack/webhook": {}}]},
        {"notifications": [{"slack/webhook": {}, "other/webhook": {}}]},
    ],
)
def test_subscription_entries_reject_multiple_destination_selectors(entries):
    assert validate("agent-subscriptions", [{"event": "linear/issue.changed", **entries}])
