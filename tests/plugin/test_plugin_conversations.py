"""Conversation contracts and recorded, offline round-trip validation (RB8/CN9)."""

import json

import pytest
from _plugin_fixtures import drop, put
from test_plugin_layout_v2 import v2_entries

from runwhen_capability.contracts import archive, check, load_yaml
from runwhen_capability.plugin import PluginInvalid, compile_entries
from runwhen_capability.plugin.layout import task_dir

BASE = "conversations/thread/"
CONVERSATION = """apiVersion: runwhen.com/conversation/v1
connector: demo
subject: widget
key: '{{instance}}/{{id}}'
open: [{task: open, inputs: {target: string}}]
post: [{task: post}]
update: [{task: update}]
replies: {event: widget.changed}
effects: [Post messages to the widget conversation]
"""
FIXTURE = """open:
  outputs: {instance: demo, id: '123'}
reply:
  payload: {instance: demo, id: '123'}
"""


POST_FIXTURE = """inputs:
  subject: {type: widget, key: demo/123}
  state: {}
  message: {text: Reply, kind: final}
  operationId: example/post
  operationStartedAt: '2026-12-01T12:00:00Z'
calls: []
expect: {status: ok}
"""


def entries():
    out = put(v2_entries(), BASE + "conversation.yaml", CONVERSATION)
    tasks = {"apiVersion": "runwhen.com/tasks/v1", "runtime": "demo@1", "tasks": []}
    for name in ("open", "post", "update"):
        task = {
            "name": name,
            "title": name.title(),
            "description": "Post to the conversation.",
            "script": f"scripts/{name}.py",
            "credentials": ["demo/token"],
            "readOnly": False,
            "destructive": False,
            "effects": ["Post a message"],
        }
        if name == "open":
            task["outputs"] = {"instance": {"schema": "string"}, "id": {"schema": "string"}}
        tasks["tasks"].append(task)
        out = put(out, BASE + f"scripts/{name}.py", "def main(ctx):\n    return {}\n")
    out = put(out, BASE + "tasks.yaml", json.dumps(tasks))
    out = put(out, BASE + "tests/roundtrip/thread.yaml", FIXTURE)
    out = put(out, BASE + "tests/post/empty-state.yaml", POST_FIXTURE)
    return put(
        out,
        "events/widget-changed/schemas/widget.v1.json",
        json.dumps(
            {
                "type": "object",
                "properties": {"instance": {"type": "string"}, "id": {"type": "string"}},
            }
        ),
    )


@pytest.mark.parametrize(
    "fixture",
    [
        None,
        POST_FIXTURE.replace("state: {}", "state: {id: '123'}"),
        POST_FIXTURE.replace("  state: {}\n", ""),
        POST_FIXTURE.replace("status: ok", "status: failed"),
        "inputs: {state: {}}",
        "inputs: [",
    ],
)
def test_replyable_conversation_requires_successful_recorded_empty_state_post(fixture):
    out = drop(entries(), BASE + "tests/post/empty-state.yaml")
    if fixture is not None:
        out = put(out, BASE + "tests/post/empty-state.yaml", fixture)
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_POST_FIXTURE"):
        compile_entries(out)


def test_nonreplyable_conversation_does_not_require_empty_state_post():
    out = drop(entries(), BASE + "tests/post/empty-state.yaml")
    out = put(
        out,
        BASE + "conversation.yaml",
        CONVERSATION.replace("replies: {event: widget.changed}\n", ""),
    )
    assert compile_entries(out)["conversations"]["thread"]["replyable"] is False


def test_compiles_conversation_and_marks_all_tasks():
    doc = compile_entries(entries())
    check("compiled-plugin", doc)
    conversation = doc["conversations"]["thread"]
    assert conversation["conversation"] == load_yaml(CONVERSATION)
    assert conversation["replyable"] is True
    assert conversation["operations"] == {
        op: [
            {
                "taskRef": f"demo:conversation-thread/{op}",
                "credentialType": "demo/token",
                "inputs": {"target": "string"} if op == "open" else {},
            }
        ]
        for op in ("open", "post", "update")
    }
    tasks = [t for t in doc["tasks"] if t.get("dir") == BASE.rstrip("/")]
    assert len(tasks) == 3
    assert all(t["role"] == "conversation" for t in tasks)
    assert all(t["connector"] == "demo" for t in tasks)
    assert task_dir(tasks[0]) == "conversations/thread"
    assert all(t["ref"].startswith("demo:conversation-thread/") for t in tasks)
    # Recorded proofs travel with the contract so a loaded archive is gated too.
    packaged = archive.read(archive.build(entries()))
    assert compile_entries(packaged)["conversations"] == doc["conversations"]


@pytest.mark.parametrize("change", ["subject", "connector", "event", "payload", "outputs"])
def test_incompatible_reply_contract_is_post_only(change):
    out = entries()
    if change in ("subject", "connector", "event"):
        before, after = {
            "subject": ("subject: widget", "subject: thread"),
            "connector": ("connector: demo", "connector: other"),
            "event": ("event: widget.changed", "event: absent"),
        }[change]
        out = put(out, BASE + "conversation.yaml", CONVERSATION.replace(before, after))
        if change == "connector":
            # Keep task credentials owned by the conversation connector; mismatch the event.
            out = put(out, BASE + "conversation.yaml", CONVERSATION)
            event_path = "events/widget-changed/event.yaml"
            event = load_yaml(next(e.data.decode() for e in out if e.path == event_path))
            event["connector"] = "other"
            out = put(out, event_path, json.dumps(event))
            plugin = next(e.data.decode() for e in out if e.path == "plugin.yaml")
            out = put(out, "plugin.yaml", plugin + "\nrequires: {other: '*'}\n")
    elif change == "payload":
        out = put(out, "events/widget-changed/schemas/widget.v1.json", "{}")
    else:
        data = next(e.data for e in out if e.path == BASE + "tasks.yaml")
        tasks = load_yaml(data.decode())
        del tasks["tasks"][0]["outputs"]["id"]
        out = put(out, BASE + "tasks.yaml", json.dumps(tasks))
    if change == "connector":
        # An unresolved event connector is rejected by the plugin gate; exercise
        # the conversation replyability rule separately from that ownership check.
        from runwhen_capability.plugin import load_entries
        from runwhen_capability.plugin.conversations import compile_conversations

        conversation = compile_conversations(load_entries(out), "demo")["thread"]
    else:
        conversation = compile_entries(out)["conversations"]["thread"]
    assert conversation["replyable"] is False
    assert conversation["postOnlyReason"]


@pytest.mark.parametrize(
    "fixture", [None, "{}", "open: [", FIXTURE.replace("id: '123'}\n", "id: 'ABC'}\n", 1)]
)
def test_missing_invalid_or_mismatched_roundtrip_refuses_load(fixture):
    out = drop(entries(), BASE + "tests/roundtrip/thread.yaml")
    if fixture is not None:
        out = put(out, BASE + "tests/roundtrip/thread.yaml", fixture)
    with pytest.raises(PluginInvalid) as error:
        compile_entries(out)
    assert "E_CONVERSATION_ROUNDTRIP" in str(error.value)


@pytest.mark.parametrize(
    "replacement", ["key: '{{id | lower}}'", "key: '{{missing}}'", "key: '{{id}}/{{'"]
)
def test_invalid_or_missing_key_fields_fail_recorded_roundtrip(replacement):
    out = put(
        entries(),
        BASE + "conversation.yaml",
        CONVERSATION.replace("key: '{{instance}}/{{id}}'", replacement),
    )
    with pytest.raises(PluginInvalid):
        compile_entries(out)


def test_unknown_task_and_missing_conversation_document_refuse_load():
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_TASK_UNKNOWN"):
        compile_entries(
            put(
                entries(),
                BASE + "conversation.yaml",
                CONVERSATION.replace("task: post", "task: absent"),
            )
        )
    with pytest.raises(PluginInvalid, match="E_CONVERSATION"):
        compile_entries(drop(entries(), BASE + "conversation.yaml"))


def test_every_recording_must_pass():
    out = put(entries(), BASE + "tests/roundtrip/second.yaml", "{}")
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_ROUNDTRIP"):
        compile_entries(out)


def test_workspace_conversation_uses_the_same_compile_gate():
    out = [e for e in entries() if e.path.startswith(("conversations/", "events/", "connectors/"))]
    doc = compile_entries(out, workspace_revision=1)
    assert doc["plugin"]["name"] == "workspace"
    assert doc["conversations"]["thread"]["replyable"] is True


def test_directory_load_keeps_only_recorded_roundtrip_fixtures(tmp_path):
    from runwhen_capability.plugin import compile_tree, load_dir

    for entry in entries():
        path = tmp_path / entry.path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(entry.data)
    ignored = tmp_path / BASE / "tests/test_vendor.py"
    ignored.write_text("raise RuntimeError('must not execute')\n")
    tree = load_dir(tmp_path)
    assert BASE + "tests/roundtrip/thread.yaml" in tree.files
    assert BASE + "tests/post/empty-state.yaml" in tree.files
    assert BASE + "tests/test_vendor.py" not in tree.files
    assert compile_tree(tree)["conversations"]["thread"]["replyable"] is True


def test_no_reply_event_is_post_only_but_still_requires_recording():
    out = put(
        entries(),
        BASE + "conversation.yaml",
        CONVERSATION.replace("replies: {event: widget.changed}\n", ""),
    )
    assert compile_entries(out)["conversations"]["thread"]["replyable"] is False
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_ROUNDTRIP"):
        compile_entries(drop(out, BASE + "tests/roundtrip/thread.yaml"))


@pytest.mark.parametrize(
    "bad",
    [
        "{id: null, instance: demo}",
        "{id: [123], instance: demo}",
        "{instance: demo}",
        "{id: true, instance: demo}",
    ],
)
def test_roundtrip_rejects_missing_or_nonscalar_fields(bad):
    out = put(
        entries(),
        BASE + "tests/roundtrip/thread.yaml",
        f"open: {{outputs: {bad}}}\nreply: {{payload: {bad}}}\n",
    )
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_ROUNDTRIP"):
        compile_entries(out)


@pytest.mark.parametrize("bad", ["effects: []", "effects: [null]"])
def test_effects_are_required(bad):
    out = put(
        entries(),
        BASE + "conversation.yaml",
        CONVERSATION.replace("effects: [Post messages to the widget conversation]", bad),
    )
    with pytest.raises(PluginInvalid, match="E_CONVERSATION"):
        compile_entries(out)


def test_dotted_key_fields_use_nested_schema_and_payload():
    out = entries()
    out = put(out, BASE + "conversation.yaml", CONVERSATION.replace("{{id}}", "{{object.id}}"))
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "tasks.yaml"))
    tasks["tasks"][0]["outputs"] = {
        "instance": {"schema": "string"},
        "object": {"schema": "./schemas/object.v1.json"},
    }
    out = put(out, BASE + "tasks.yaml", json.dumps(tasks))
    out = put(
        out,
        BASE + "schemas/object.v1.json",
        json.dumps({"type": "object", "properties": {"id": {"type": "integer"}}}),
    )
    out = put(
        out,
        "events/widget-changed/schemas/widget.v1.json",
        json.dumps(
            {
                "type": "object",
                "properties": {
                    "instance": {"type": "string"},
                    "object": {"type": "object", "properties": {"id": {"type": "integer"}}},
                },
            }
        ),
    )
    fixture = (
        "open: {outputs: {instance: demo, object: {id: 123}}}\n"
        "reply: {payload: {instance: demo, object: {id: 123}}}\n"
    )
    out = put(out, BASE + "tests/roundtrip/thread.yaml", fixture)
    assert compile_entries(out)["conversations"]["thread"]["replyable"] is True


def _with_open_schema(out, field, schema):
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "tasks.yaml"))
    tasks["tasks"][0]["outputs"][field] = {"schema": "./schemas/key.v1.json"}
    out = put(out, BASE + "tasks.yaml", json.dumps(tasks))
    return put(out, BASE + "schemas/key.v1.json", json.dumps(schema))


@pytest.mark.parametrize("post_only", [False, True])
@pytest.mark.parametrize("read_only,effects", [(True, None), (True, ["Post"]), (False, [])])
def test_post_binding_requires_write_and_task_effects(post_only, read_only, effects):
    out = entries()
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "tasks.yaml"))
    post = tasks["tasks"][1]
    post["readOnly"] = read_only
    if effects is None:
        post.pop("effects")
    else:
        post["effects"] = effects
    out = put(out, BASE + "tasks.yaml", json.dumps(tasks))
    if post_only:
        out = put(
            out,
            BASE + "conversation.yaml",
            CONVERSATION.replace("replies: {event: widget.changed}\n", ""),
        )
    with pytest.raises(PluginInvalid, match="E_CONVERSATION"):
        compile_entries(out)


@pytest.mark.parametrize("side", ["open", "reply"])
def test_recording_must_match_key_field_declared_type(side):
    out = entries()
    if side == "open":
        out = _with_open_schema(out, "id", {"type": "object"})
    else:
        out = put(
            out,
            "events/widget-changed/schemas/widget.v1.json",
            json.dumps(
                {
                    "type": "object",
                    "properties": {"instance": {"type": "string"}, "id": {"type": "object"}},
                }
            ),
        )
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_ROUNDTRIP"):
        compile_entries(out)


@pytest.mark.parametrize("side", ["open", "reply"])
def test_recording_must_satisfy_resolved_key_schema_constraints(side):
    out = entries()
    schema = {"$defs": {"id": {"type": "string", "pattern": "^ABC$"}}, "$ref": "#/$defs/id"}
    if side == "open":
        out = _with_open_schema(out, "id", schema)
    else:
        schema = {
            "type": "object",
            "properties": {"instance": {"type": "string"}, "id": {"$ref": "#/$defs/id"}},
            "$defs": schema["$defs"],
        }
        out = put(out, "events/widget-changed/schemas/widget.v1.json", json.dumps(schema))
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_ROUNDTRIP"):
        compile_entries(out)


@pytest.mark.parametrize("properties", [None, [], "invalid"])
def test_malformed_reply_schema_is_diagnostic_not_attribute_error(properties):
    out = put(
        entries(),
        "events/widget-changed/schemas/widget.v1.json",
        json.dumps({"type": "object", "properties": properties}),
    )
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_SCHEMA"):
        compile_entries(out)


def test_payload_required_fields_are_checked_in_recording():
    out = put(
        entries(),
        "events/widget-changed/schemas/widget.v1.json",
        json.dumps(
            {
                "type": "object",
                "properties": {
                    "instance": {"type": "string"},
                    "id": {"type": "string"},
                    "message": {"type": "string"},
                },
                "required": ["message"],
            }
        ),
    )
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_ROUNDTRIP"):
        compile_entries(out)


@pytest.mark.parametrize("side", ["open", "reply"])
@pytest.mark.parametrize("schema", [{}, {"type": ["string", "object"]}])
def test_key_fields_without_scalar_guarantee_are_post_only(side, schema):
    out = entries()
    if side == "open":
        out = _with_open_schema(out, "id", schema)
    else:
        out = put(
            out,
            "events/widget-changed/schemas/widget.v1.json",
            json.dumps(
                {"type": "object", "properties": {"instance": {"type": "string"}, "id": schema}}
            ),
        )
    conversation = compile_entries(out)["conversations"]["thread"]
    assert conversation["replyable"] is False
    assert "scalar" in conversation["postOnlyReason"]


def test_dangling_schema_reference_is_diagnostic():
    out = _with_open_schema(entries(), "id", {"$ref": "#/$defs/absent"})
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_ROUNDTRIP"):
        compile_entries(out)


def _mismatched_reply_contract(mismatch):
    out = entries()
    if mismatch == "subject":
        contract = CONVERSATION.replace("subject: widget", "subject: thread")
    else:
        contract = CONVERSATION
        event_path = "events/widget-changed/event.yaml"
        event = load_yaml(next(e.data.decode() for e in out if e.path == event_path))
        event["connector"] = "other"
        out = put(out, event_path, json.dumps(event))
        plugin = next(e.data.decode() for e in out if e.path == "plugin.yaml")
        out = put(out, "plugin.yaml", plugin + "\nrequires: {other: '*'}\n")
    return put(out, BASE + "conversation.yaml", contract)


@pytest.mark.parametrize("mismatch", ["subject", "connector"])
def test_unrelated_reply_payload_constraints_preserve_post_only_downgrade(mismatch):
    out = put(
        _mismatched_reply_contract(mismatch),
        "events/widget-changed/schemas/widget.v1.json",
        json.dumps(
            {
                "type": "object",
                "required": ["unrelated"],
                "properties": {"unrelated": {"type": "string"}},
                "additionalProperties": False,
            }
        ),
    )
    if mismatch == "connector":
        from runwhen_capability.plugin import load_entries
        from runwhen_capability.plugin.conversations import compile_conversations

        conversation = compile_conversations(load_entries(out), "demo")["thread"]
    else:
        conversation = compile_entries(out)["conversations"]["thread"]
    assert conversation["replyable"] is False
    assert "connector or subject differs" in conversation["postOnlyReason"]


@pytest.mark.parametrize("mismatch", ["subject", "connector"])
def test_mismatched_reply_event_still_checks_schema_structure(mismatch):
    out = put(
        _mismatched_reply_contract(mismatch),
        "events/widget-changed/schemas/widget.v1.json",
        json.dumps({"type": "object", "properties": None}),
    )
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_SCHEMA"):
        compile_entries(out)


def _conversation_task(compiled, operation):
    ref = compiled["conversations"]["thread"]["operations"][operation][0]["taskRef"]
    return next(task for task in compiled["tasks"] if task["ref"] == ref)


def _harness_inputs(operation):
    payload = {
        "message": {"text": "Report ready", "kind": "final"},
        "operationId": "run/episode/output/0",
        "operationStartedAt": "2026-12-13T14:15:00.123456Z",
    }
    if operation == "open":
        payload["target"] = {"target": "C1"}
    else:
        payload["subject"] = {"type": "widget", "key": "demo/123"}
        payload["state"] = {"vendor": {"thread_id": "123"}}
    return payload


@pytest.mark.parametrize("operation", ["open", "post", "update"])
def test_compiled_conversation_input_schema_accepts_real_harness_envelope(operation):
    from jsonschema import Draft202012Validator

    task = _conversation_task(compile_entries(entries()), operation)
    validator = Draft202012Validator(task["inputSchema"])
    payload = _harness_inputs(operation)
    validator.validate(payload)
    payload["message"]["messageId"] = "status-1"
    validator.validate(payload)
    assert set(task["inputs"]) == set(payload)
    assert all(spec["required"] is True for spec in task["inputs"].values())


@pytest.mark.parametrize("operation", ["open", "post", "update"])
@pytest.mark.parametrize("missing", ["message", "operationId", "operationStartedAt"])
def test_conversation_abi_requires_harness_fields(operation, missing):
    from jsonschema import Draft202012Validator

    schema = _conversation_task(compile_entries(entries()), operation)["inputSchema"]
    payload = _harness_inputs(operation)
    del payload[missing]
    assert not Draft202012Validator(schema).is_valid(payload)


@pytest.mark.parametrize("bad_target", ["C1", {}, {"target": 123}])
def test_open_abi_validates_target_from_conversation_binding(bad_target):
    from jsonschema import Draft202012Validator

    schema = _conversation_task(compile_entries(entries()), "open")["inputSchema"]
    payload = _harness_inputs("open")
    payload["target"] = bad_target
    assert not Draft202012Validator(schema).is_valid(payload)


@pytest.mark.parametrize("operation", ["open", "post", "update"])
@pytest.mark.parametrize("change", ["empty_operation", "no_text", "bad_kind"])
def test_conversation_abi_rejects_invalid_message_or_operation(operation, change):
    from jsonschema import Draft202012Validator

    schema = _conversation_task(compile_entries(entries()), operation)["inputSchema"]
    payload = _harness_inputs(operation)
    if change == "empty_operation":
        payload["operationId"] = ""
    elif change == "no_text":
        del payload["message"]["text"]
    else:
        payload["message"]["kind"] = "report"
    assert not Draft202012Validator(schema).is_valid(payload)


def test_open_target_schema_is_nested_and_changes_compiled_task_hash():
    first = _conversation_task(compile_entries(entries()), "open")
    out = put(
        entries(),
        BASE + "conversation.yaml",
        CONVERSATION.replace("inputs: {target: string}", "inputs: {channel: string}"),
    )
    second = _conversation_task(compile_entries(out), "open")
    assert second["inputSchema"]["properties"]["target"]["properties"] == {
        "channel": {"type": "string"}
    }
    assert "channel" not in second["inputs"]
    assert first["hash"] != second["hash"]


@pytest.mark.parametrize("operation", ["open", "post", "update"])
@pytest.mark.parametrize("field", ["extra", "message", "operationId", "operationStartedAt"])
def test_conflicting_task_inputs_are_rejected_for_reserved_abi(operation, field):
    out = entries()
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "tasks.yaml"))
    task = next(task for task in tasks["tasks"] if task["name"] == operation)
    task["inputs"] = {field: {"type": "integer", "required": False}}
    out = put(out, BASE + "tasks.yaml", json.dumps(tasks))
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_ABI"):
        compile_entries(out)


def test_matching_explicit_reserved_inputs_keep_documentation():
    from copy import deepcopy

    compiled = compile_entries(entries())
    out = entries()
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "tasks.yaml"))
    for task in tasks["tasks"]:
        task["inputs"] = deepcopy(_conversation_task(compiled, task["name"])["inputs"])
        task["inputs"]["message"]["description"] = "The harness message."
    out = put(out, BASE + "tasks.yaml", json.dumps(tasks))
    for task in compile_entries(out)["tasks"]:
        if task.get("role") == "conversation":
            assert task["inputs"]["message"]["description"] == "The harness message."


@pytest.mark.parametrize("operation", ["open", "post", "update"])
@pytest.mark.parametrize("change", ["extra", "extra_message", "blank_text", "long_message_id"])
def test_conversation_abi_envelope_and_message_are_strict(operation, change):
    from jsonschema import Draft202012Validator

    schema = _conversation_task(compile_entries(entries()), operation)["inputSchema"]
    payload = _harness_inputs(operation)
    if change == "extra":
        payload["extra"] = "not part of the ABI"
    elif change == "extra_message":
        payload["message"]["extra"] = "not part of the ABI"
    elif change == "blank_text":
        payload["message"]["text"] = " \n\t"
    else:
        payload["message"]["messageId"] = "x" * 256
    assert not Draft202012Validator(schema).is_valid(payload)


def test_open_target_optional_fields_and_strict_properties():
    from jsonschema import Draft202012Validator

    out = put(
        entries(),
        BASE + "conversation.yaml",
        CONVERSATION.replace(
            "inputs: {target: string}", "inputs: {target: string, region: 'string?'}"
        ),
    )
    schema = _conversation_task(compile_entries(out), "open")["inputSchema"]
    validator = Draft202012Validator(schema)
    payload = _harness_inputs("open")
    validator.validate(payload)
    payload["target"]["region"] = "us-west"
    validator.validate(payload)
    payload["target"]["extra"] = "no"
    assert not validator.is_valid(payload)


def test_open_without_target_fields_accepts_only_empty_target_object():
    from jsonschema import Draft202012Validator

    out = put(
        entries(),
        BASE + "conversation.yaml",
        CONVERSATION.replace(", inputs: {target: string}", ""),
    )
    schema = _conversation_task(compile_entries(out), "open")["inputSchema"]
    payload = _harness_inputs("open")
    payload["target"] = {}
    Draft202012Validator(schema).validate(payload)
    payload["target"]["extra"] = "no"
    assert not Draft202012Validator(schema).is_valid(payload)


@pytest.mark.parametrize("operation", ["post", "update"])
def test_subject_is_strict_and_state_is_opaque(operation):
    from jsonschema import Draft202012Validator

    schema = _conversation_task(compile_entries(entries()), operation)["inputSchema"]
    validator = Draft202012Validator(schema)
    payload = _harness_inputs(operation)
    validator.validate(payload)
    payload["subject"]["extra"] = "no"
    assert not validator.is_valid(payload)
    del payload["subject"]["extra"]
    payload["state"] = "not an object"
    assert not validator.is_valid(payload)


def test_invalid_open_target_schema_notation_is_a_diagnostic():
    out = put(
        entries(),
        BASE + "conversation.yaml",
        CONVERSATION.replace("inputs: {target: string}", "inputs: {target: invalid}"),
    )
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_ABI"):
        compile_entries(out)


@pytest.mark.parametrize(
    "operation,missing",
    [
        ("open", "target"),
        ("post", "subject"),
        ("post", "state"),
        ("update", "subject"),
        ("update", "state"),
    ],
)
def test_conversation_operation_specific_fields_are_required(operation, missing):
    from jsonschema import Draft202012Validator

    schema = _conversation_task(compile_entries(entries()), operation)["inputSchema"]
    payload = _harness_inputs(operation)
    del payload[missing]
    assert not Draft202012Validator(schema).is_valid(payload)


@pytest.mark.parametrize(
    "bad", [{"required": False}, {"default": "fallback"}, {"pattern": "^wrong$"}]
)
def test_explicit_operation_identity_cannot_weaken_or_change_abi(bad):
    out = entries()
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "tasks.yaml"))
    tasks["tasks"][0]["inputs"] = {"operationId": {"type": "string", **bad}}
    out = put(out, BASE + "tasks.yaml", json.dumps(tasks))
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_ABI"):
        compile_entries(out)


def test_same_task_cannot_bind_incompatible_open_and_post_abis():
    out = put(
        entries(),
        BASE + "conversation.yaml",
        CONVERSATION.replace("post: [{task: post}]", "post: [{task: open}]"),
    )
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_ABI"):
        compile_entries(out)


def test_documentation_property_name_is_still_part_of_abi_shape():
    from copy import deepcopy

    out = put(
        entries(),
        BASE + "conversation.yaml",
        CONVERSATION.replace("inputs: {target: string}", "inputs: {description: string}"),
    )
    task = _conversation_task(compile_entries(out), "open")
    declared = deepcopy(task["inputs"]["target"])
    declared["schema"]["properties"]["description"] = {"type": "integer"}
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "tasks.yaml"))
    tasks["tasks"][0]["inputs"] = {"target": declared}
    out = put(out, BASE + "tasks.yaml", json.dumps(tasks))
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_ABI"):
        compile_entries(out)


def test_whole_conversation_replays_tasks_without_treating_roundtrip_as_task(tmp_path, capsys):
    from runwhen_capability.cli import main

    for entry in entries():
        path = tmp_path / entry.path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(entry.data)
    scenario = tmp_path / BASE / "tests/post/message.yaml"
    scenario.parent.mkdir(exist_ok=True)
    scenario.write_text(
        "inputs:\n"
        "  message: {text: Hello, kind: final}\n"
        "  operationId: operation-1\n"
        "  operationStartedAt: '2026-12-13T14:15:00Z'\n"
        "  subject: {type: widget, key: demo/123}\n"
        "  state: {}\n"
        "expect: {status: ok, errorCodes: []}\n"
    )
    assert main(["test", "conversation-thread", "--plugin-dir", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    assert "PASS conversation-thread/post/message" in output
    assert "2 passed, 0 failed" in output

    orphan = tmp_path / BASE / "tests/renamed-task/message.yaml"
    orphan.parent.mkdir()
    orphan.write_text(scenario.read_text())
    assert main(["test", "conversation-thread", "--plugin-dir", str(tmp_path)]) == 1
    assert "conversation-thread/renamed-task: no such task" in capsys.readouterr().out


def test_skill_task_named_roundtrip_is_still_replayed(tmp_path, capsys):
    from runwhen_capability.cli import main

    out = entries()
    tasks_path = "skills/demo-ops/tasks.yaml"
    data = next(entry.data for entry in out if entry.path == tasks_path)
    tasks = load_yaml(data.decode())
    tasks["tasks"][0]["name"] = "roundtrip"
    out = put(out, tasks_path, json.dumps(tasks))
    out = put(
        out,
        "skills/demo-ops/SKILL.md",
        "---\nname: demo-ops\ndescription: Reports demo status.\n---\nRun roundtrip.\n",
    )
    out = put(
        out, "skills/demo-ops/scripts/status.py", 'def main(ctx):\n    return {"state": "ok"}\n'
    )
    out = put(
        out,
        "skills/demo-ops/tests/roundtrip/basic.yaml",
        "expect: {status: ok, outputs: {state: ok}}\n",
    )
    for entry in out:
        path = tmp_path / entry.path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(entry.data)
    assert main(["test", "demo-ops", "--plugin-dir", str(tmp_path)]) == 0
    assert "PASS demo-ops/roundtrip/basic" in capsys.readouterr().out


def credential_entries():
    out = entries()
    connector_path = "connectors/demo/connector.yaml"
    connector = load_yaml(next(e.data.decode() for e in out if e.path == connector_path))
    connector["credentialTypes"]["demo/webhook"] = {
        "title": "Webhook",
        "materialize": {"env": ["DEMO_WEBHOOK"]},
    }
    connector["authMethods"]["webhook"] = {
        "produces": "demo/webhook",
        "accepts": ["k8s-secret"],
        "native": "passthrough",
        "supports": [],
    }
    out = put(out, connector_path, json.dumps(connector))
    contract = load_yaml(CONVERSATION)
    contract["open"].append({"task": "open-webhook", "inputs": {}})
    out = put(out, BASE + "conversation.yaml", json.dumps(contract))
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "tasks.yaml"))
    for task in tasks["tasks"]:
        task["credentials"] = ["demo/token"]
    tasks["tasks"].append(
        {
            **tasks["tasks"][0],
            "name": "open-webhook",
            "credentials": ["demo/webhook"],
            "outputs": {},
        }
    )
    return put(out, BASE + "tasks.yaml", json.dumps(tasks))


def test_credential_lists_compile_refs_and_selected_target_abi():
    from jsonschema import Draft202012Validator

    compiled = compile_entries(credential_entries())
    entry = compiled["conversations"]["thread"]
    assert entry["operations"]["open"][0]["taskRef"] == "demo:conversation-thread/open"
    assert entry["operations"]["open"][1] == {
        "credentialType": "demo/webhook",
        "taskRef": "demo:conversation-thread/open-webhook",
        "inputs": {},
    }
    task = next(
        t
        for t in compiled["tasks"]
        if t["name"] == "open-webhook" and t.get("role") == "conversation"
    )
    validator = Draft202012Validator(task["inputSchema"])
    payload = {**_harness_inputs("open"), "target": {}}
    validator.validate(payload)
    payload["target"] = {"target": "C1"}
    assert list(validator.iter_errors(payload))
    check("compiled-plugin", compiled)


@pytest.mark.parametrize(
    "change, message",
    [
        ("no-credential", "exactly one credential"),
        ("many-credentials", "exactly one credential"),
        ("unknown-credential", "declared by connector"),
        ("same-type", "duplicate credential type"),
        ("same-task", "listed twice"),
        ("empty", "non-empty"),
        ("missing-task", "absent from tasks.yaml"),
        ("partial", "partial operation availability"),
        ("no-method", "at least one auth method"),
    ],
)
def test_invalid_operation_task_lists_refuse_compile(change, message):
    out = credential_entries()
    contract = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "conversation.yaml"))
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "tasks.yaml"))
    connector_path = "connectors/demo/connector.yaml"
    connector = load_yaml(next(e.data.decode() for e in out if e.path == connector_path))
    if change == "no-credential":
        tasks["tasks"][-1]["credentials"] = []
    elif change == "many-credentials":
        tasks["tasks"][-1]["credentials"] = ["demo/token", "demo/webhook"]
    elif change == "unknown-credential":
        tasks["tasks"][-1]["credentials"] = ["other/token"]
    elif change == "same-type":
        tasks["tasks"][-1]["credentials"] = ["demo/token"]
    elif change == "same-task":
        contract["open"].append(contract["open"][0])
    elif change == "empty":
        contract["open"] = []
    elif change == "missing-task":
        contract["open"][-1]["task"] = "absent"
    elif change == "partial":
        tasks["tasks"][1]["credentials"] = ["demo/webhook"]
    else:
        connector["authMethods"] = {}
    out = put(out, BASE + "conversation.yaml", json.dumps(contract))
    out = put(out, BASE + "tasks.yaml", json.dumps(tasks))
    out = put(out, connector_path, json.dumps(connector))
    with pytest.raises(PluginInvalid, match=message):
        compile_entries(out)


@pytest.mark.parametrize("operation", ["open", "post", "update"])
def test_message_summary_and_continue_link_are_optional_and_bounded(operation):
    from runwhen_capability.contracts import validator_for_plugin_schema

    schema = _conversation_task(compile_entries(entries()), operation)["inputSchema"]
    validator = validator_for_plugin_schema(schema)
    payload = _harness_inputs(operation)
    validator.validate(payload)
    payload["message"].update(
        summary="Two sentence summary.",
        links={"continue": "https://example.com/session?continue=1"},
    )
    validator.validate(payload)
    for invalid in (
        {"summary": "x" * 4001},
        {"links": {"continue": "http://example.com/session"}},
        {"links": {"continue": "https://" + "x" * 2048}},
        {"links": {"other": "https://example.com"}},
    ):
        bad = _harness_inputs(operation)
        bad["message"].update(invalid)
        assert list(validator.iter_errors(bad))


def test_post_and_update_lists_compile_and_receive_the_subject_abi():
    from runwhen_capability.contracts import validator_for_plugin_schema

    out = credential_entries()
    contract = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "conversation.yaml"))
    for operation in ("post", "update"):
        contract[operation].append({"task": "webhook-post"})
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "tasks.yaml"))
    tasks["tasks"][-1]["outputs"] = tasks["tasks"][0]["outputs"]
    tasks["tasks"].append({**tasks["tasks"][-1], "name": "webhook-post"})
    out = put(out, BASE + "tests/webhook-post/empty-state.yaml", POST_FIXTURE)
    out = put(out, BASE + "conversation.yaml", json.dumps(contract))
    out = put(out, BASE + "tasks.yaml", json.dumps(tasks))
    compiled = compile_entries(out)
    for operation in ("post", "update"):
        selected = compiled["conversations"]["thread"]["operations"][operation][1]
        task = next(t for t in compiled["tasks"] if t["ref"] == selected["taskRef"])
        validator_for_plugin_schema(task["inputSchema"]).validate(_harness_inputs(operation))


def test_auth_method_matching_nothing_does_not_require_an_open_task():
    out = credential_entries()
    contract = load_yaml(CONVERSATION)
    compiled = compile_entries(put(out, BASE + "conversation.yaml", json.dumps(contract)))
    assert len(compiled["conversations"]["thread"]["operations"]["open"]) == 1


@pytest.mark.parametrize("form", ["string", "object", "defaults"])
def test_binding_credentials_accept_existing_task_contract_forms(form):
    out = credential_entries()
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "tasks.yaml"))
    for task in tasks["tasks"]:
        credential = task["credentials"][0]
        if form == "string":
            task["credentials"] = credential
        elif form == "object":
            task["credentials"] = [{"type": credential}]
        elif credential == "demo/token":
            del task["credentials"]
    if form == "defaults":
        tasks["defaults"] = {"credentials": "demo/token"}
    assert compile_entries(put(out, BASE + "tasks.yaml", json.dumps(tasks)))["conversations"][
        "thread"
    ]["replyable"]


def test_reply_capable_open_list_requires_scalar_key_outputs():
    out = credential_entries()
    contract = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "conversation.yaml"))
    for operation in ("post", "update"):
        contract[operation].append({"task": "webhook-post"})
    out = put(out, BASE + "conversation.yaml", json.dumps(contract))
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "tasks.yaml"))
    tasks["tasks"].append({**tasks["tasks"][-1], "name": "webhook-post"})
    out = put(out, BASE + "tests/webhook-post/empty-state.yaml", POST_FIXTURE)
    out = put(out, BASE + "tasks.yaml", json.dumps(tasks))
    conversation = compile_entries(out)["conversations"]["thread"]
    assert conversation["replyable"] is False
    assert "key field" in conversation["postOnlyReason"]
    tasks["tasks"][-2]["outputs"] = {"instance": {"schema": "string"}, "id": {"schema": "string"}}
    assert compile_entries(put(out, BASE + "tasks.yaml", json.dumps(tasks)))["conversations"][
        "thread"
    ]["replyable"]


@pytest.mark.parametrize(
    "url",
    [
        "https://",
        "https:///session?continue=1",
        "https://?continue=1",
        "https://#session",
        "https://:443/session",
        "https://user@/session",
    ],
)
def test_continue_link_requires_https_authority(url):
    from runwhen_capability.contracts import validator_for_plugin_schema

    schema = _conversation_task(compile_entries(entries()), "open")["inputSchema"]
    payload = _harness_inputs("open")
    payload["message"]["links"] = {"continue": url}
    assert list(validator_for_plugin_schema(schema).iter_errors(payload))


def test_conversation_snake_case_key_outputs_survive_compilation():
    from runwhen_capability.contracts.models.compiled_plugin import CompiledPlugin
    from runwhen_capability.contracts.models.tasks import TasksFile

    out = entries()
    contract = load_yaml(CONVERSATION)
    contract["key"] = "{{team}}/{{channel}}/{{root_ts}}"
    out = put(out, BASE + "conversation.yaml", json.dumps(contract))
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "tasks.yaml"))
    tasks["tasks"][0]["outputs"] = {
        name: {"schema": "string"} for name in ("team", "channel", "root_ts")
    }
    out = put(out, BASE + "tasks.yaml", json.dumps(tasks))
    payload = {"team": "T1", "channel": "C1", "root_ts": "123.456"}
    out = put(
        out,
        BASE + "tests/roundtrip/thread.yaml",
        json.dumps({"open": {"outputs": payload}, "reply": {"payload": payload}}),
    )
    out = put(
        out,
        "events/widget-changed/schemas/widget.v1.json",
        json.dumps(
            {"type": "object", "properties": {name: {"type": "string"} for name in payload}}
        ),
    )
    compiled = compile_entries(out)
    check("compiled-plugin", compiled)
    TasksFile.model_validate(tasks)
    CompiledPlugin.model_validate(compiled)
    assert compiled["conversations"]["thread"]["replyable"] is True
    assert "root_ts" in _conversation_task(compiled, "open")["outputs"]
    # The same scalar names cross the lease and result transport unchanged.
    from pathlib import Path

    from runwhen_capability.contracts.models.lease import Lease
    from runwhen_capability.contracts.models.result_envelope import ResultEnvelope

    example = Path(__file__).parents[2] / "contracts/examples/lease/synthetic-rollout-status.yaml"
    lease = load_yaml(example.read_text())
    lease["outputs"] = _conversation_task(compiled, "open")["outputs"]
    check("lease", lease)
    Lease.model_validate(lease)
    result = {
        "status": "ok",
        "startedAt": "2026-01-01T00:00:00Z",
        "finishedAt": "2026-01-01T00:00:01Z",
        "outputs": payload,
        "errors": [],
    }
    check("result-envelope", result)
    ResultEnvelope.model_validate(result)


@pytest.mark.parametrize("name", ["root-ts", "_root_ts", "status", "errors"])
def test_output_name_relaxation_keeps_other_output_constraints(name):
    out = entries()
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "tasks.yaml"))
    tasks["tasks"][1]["outputs"] = {name: {"schema": "string"}}
    with pytest.raises(PluginInvalid):
        compile_entries(put(out, BASE + "tasks.yaml", json.dumps(tasks)))


def test_output_name_relaxation_does_not_allow_underscores_in_inputs():
    out = entries()
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == "skills/demo-ops/tasks.yaml"))
    tasks["tasks"][0]["inputs"] = {"root_ts": {"type": "string"}}
    with pytest.raises(PluginInvalid):
        compile_entries(put(out, "skills/demo-ops/tasks.yaml", json.dumps(tasks)))


@pytest.mark.parametrize("operation", ["open", "post", "update"])
@pytest.mark.parametrize(
    "value,valid",
    [
        ("2026-12-13T14:15:00Z", True),
        ("2026-12-13T14:15:00.123456Z", True),
        ("2026-12-13T14:15:00+00:00", False),
        ("2026-12-13T14:15:00-05:00", False),
        ("2026-12-13t14:15:00z", False),
        ("2026-12-13T14:15:00", False),
        ("2026-02-30T14:15:00Z", False),
        ("2026-12-13T24:15:00Z", False),
        ("2026-12-13T14:15:00Z\n", False),
        ("", False),
        (123, False),
    ],
)
def test_operation_start_is_a_required_utc_rfc3339_timestamp(operation, value, valid):
    from runwhen_capability.contracts import validator_for_plugin_schema

    task = _conversation_task(compile_entries(entries()), operation)
    assert task["inputs"]["operationStartedAt"]["type"] == "datetime"
    payload = _harness_inputs(operation)
    payload["operationStartedAt"] = value
    assert validator_for_plugin_schema(task["inputSchema"]).is_valid(payload) is valid


@pytest.mark.parametrize("operation", ["open", "post", "update"])
@pytest.mark.parametrize(
    "bad", [{"required": False}, {"default": "2026-12-13T14:15:00Z"}, {"pattern": "Z$"}]
)
def test_operation_start_declaration_cannot_weaken_or_change_abi(operation, bad):
    out = entries()
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "tasks.yaml"))
    task = next(task for task in tasks["tasks"] if task["name"] == operation)
    task["inputs"] = {"operationStartedAt": {"type": "datetime", **bad}}
    out = put(out, BASE + "tasks.yaml", json.dumps(tasks))
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_ABI"):
        compile_entries(out)


def test_send_only_open_first_does_not_downgrade_full_conversation():
    out = credential_entries()
    path = BASE + "conversation.yaml"
    contract = load_yaml(next(e.data.decode() for e in out if e.path == path))
    contract["open"].reverse()
    conversation = compile_entries(put(out, path, json.dumps(contract)))["conversations"]["thread"]
    assert conversation["replyable"] is True
    assert conversation["operations"]["open"][0]["credentialType"] == "demo/webhook"


@pytest.mark.parametrize("reference", ["conversations/thread:post", "conversations/thread:reply"])
def test_auth_supports_no_longer_accepts_conversations(reference):
    out = entries()
    path = "connectors/demo/connector.yaml"
    connector = load_yaml(next(e.data.decode() for e in out if e.path == path))
    connector["authMethods"]["token"]["supports"] = [reference]
    with pytest.raises(PluginInvalid, match="E_SCHEMA"):
        compile_entries(put(out, path, json.dumps(connector)))


@pytest.mark.parametrize("operation", ["open", "post", "update"])
def test_operations_reject_single_binding_objects(operation):
    out = entries()
    contract = load_yaml(CONVERSATION)
    contract[operation] = contract[operation][0]
    with pytest.raises(PluginInvalid, match="is not of type 'array'"):
        compile_entries(put(out, BASE + "conversation.yaml", json.dumps(contract)))


@pytest.mark.parametrize("missing", ["open", "post", "update"])
def test_auth_methods_reject_incomplete_operation_sets(missing):
    out = credential_entries()
    path = BASE + "conversation.yaml"
    contract = load_yaml(next(e.data.decode() for e in out if e.path == path))
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "tasks.yaml"))
    # Removing only open leaves post+update; removing post or update leaves open
    # plus one other operation. All are invalid partial matches.
    if missing == "open":
        contract["open"] = [contract["open"][-1]]
    else:
        next(task for task in tasks["tasks"] if task["name"] == missing)["credentials"] = [
            "demo/webhook"
        ]
    out = put(out, path, json.dumps(contract))
    out = put(out, BASE + "tasks.yaml", json.dumps(tasks))
    with pytest.raises(PluginInvalid, match="partial operation availability"):
        compile_entries(out)


def _two_reply_open_tasks(*, task_defaults=False, second_auth=True):
    out = credential_entries()
    contract = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "conversation.yaml"))
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == BASE + "tasks.yaml"))
    tasks["tasks"][-1]["outputs"] = tasks["tasks"][0]["outputs"]
    tasks["tasks"].append(
        {**tasks["tasks"][1], "name": "webhook-post", "credentials": ["demo/webhook"]}
    )
    tasks["tasks"].append(
        {**tasks["tasks"][2], "name": "webhook-update", "credentials": ["demo/webhook"]}
    )
    contract["post"].append({"task": "webhook-post"})
    out = put(out, BASE + "tests/webhook-post/empty-state.yaml", POST_FIXTURE)
    contract["update"].append({"task": "webhook-update"})
    if task_defaults:
        tasks["defaults"] = {"credentials": "demo/webhook"}
        for task in tasks["tasks"]:
            if task["credentials"] == ["demo/webhook"]:
                del task["credentials"]
    out = put(out, BASE + "conversation.yaml", json.dumps(contract))
    out = put(out, BASE + "tasks.yaml", json.dumps(tasks))
    if not second_auth:
        path = "connectors/demo/connector.yaml"
        connector = load_yaml(next(e.data.decode() for e in out if e.path == path))
        del connector["authMethods"]["webhook"]
        out = put(out, path, json.dumps(connector))
    return out


@pytest.mark.parametrize("index", [0, 3])
@pytest.mark.parametrize("task_defaults", [False, True])
def test_every_reply_open_checks_key_outputs_even_without_auth_method(index, task_defaults):
    out = _two_reply_open_tasks(task_defaults=task_defaults, second_auth=False)
    path = BASE + "tasks.yaml"
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == path))
    tasks["tasks"][index]["outputs"] = {"instance": {"schema": "string"}}
    conversation = compile_entries(put(out, path, json.dumps(tasks)))["conversations"]["thread"]
    assert conversation["replyable"] is False
    assert "key field 'id'" in conversation["postOnlyReason"]


@pytest.mark.parametrize("index", [0, 3])
@pytest.mark.parametrize("task_defaults", [False, True])
def test_every_reply_open_validates_recorded_output_evidence(index, task_defaults):
    out = _two_reply_open_tasks(task_defaults=task_defaults)
    path = BASE + "tasks.yaml"
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == path))
    tasks["tasks"][index]["outputs"] = {
        "instance": {"schema": "string"},
        "id": {"schema": "./schemas/recorded-id.v1.json"},
    }
    out = put(
        out,
        BASE + "schemas/recorded-id.v1.json",
        json.dumps({"type": "string", "const": "different-id"}),
    )
    with pytest.raises(PluginInvalid, match="E_CONVERSATION_ROUNDTRIP") as error:
        compile_entries(put(out, path, json.dumps(tasks)))
    assert "E_SCHEMA" not in str(error.value)


def test_send_only_open_skips_recorded_output_schema_checks():
    out = credential_entries()
    path = BASE + "tasks.yaml"
    tasks = load_yaml(next(e.data.decode() for e in out if e.path == path))
    tasks["tasks"][-1]["outputs"] = {"id": {"schema": "./schemas/send-only-id.v1.json"}}
    out = put(
        out,
        BASE + "schemas/send-only-id.v1.json",
        json.dumps({"type": "string", "const": "not-a-thread-key"}),
    )
    contract_path = BASE + "conversation.yaml"
    contract = load_yaml(next(e.data.decode() for e in out if e.path == contract_path))
    contract["open"].reverse()
    out = put(out, contract_path, json.dumps(contract))
    assert compile_entries(put(out, path, json.dumps(tasks)))["conversations"]["thread"][
        "replyable"
    ]


def test_default_credentials_select_every_compiled_operation_task():
    compiled = compile_entries(_two_reply_open_tasks(task_defaults=True))
    operations = compiled["conversations"]["thread"]["operations"]
    for operation in ("open", "post", "update"):
        selected = next(
            binding
            for binding in operations[operation]
            if binding["credentialType"] == "demo/webhook"
        )
        assert selected["taskRef"].endswith(
            "/open-webhook" if operation == "open" else f"/webhook-{operation}"
        )


def test_every_bound_post_task_requires_empty_state_proof_with_inherited_credentials():
    out = _two_reply_open_tasks(task_defaults=True)
    compile_entries(out)
    out = drop(out, BASE + "tests/webhook-post/empty-state.yaml")
    with pytest.raises(PluginInvalid, match="webhook-post.*state"):
        compile_entries(out)


@pytest.mark.parametrize("operation", ["open", "post", "update"])
def test_review_message_fields_are_optional_and_preserved_in_compiled_abi(operation):
    from runwhen_capability.contracts import validator_for_plugin_schema

    schema = _conversation_task(compile_entries(entries()), operation)["inputSchema"]
    validator = validator_for_plugin_schema(schema)
    payload = _harness_inputs(operation)
    validator.validate(payload)
    payload["message"].update(
        outcome="success", revision="a" * 255, author={"id": "review-agent", "name": "Review agent"}
    )
    validator.validate(payload)
    payload["message"]["author"] = {"id": "review-agent"}
    for outcome in ("success", "neutral", "cancelled"):
        payload["message"]["outcome"] = outcome
        validator.validate(payload)
    payload["message"]["kind"] = "progress"
    del payload["message"]["outcome"]
    validator.validate(payload)


@pytest.mark.parametrize("operation", ["open", "post", "update"])
@pytest.mark.parametrize(
    "fields",
    [
        {"kind": "progress", "outcome": "success"},
        {"outcome": "failure"},
        {"outcome": None},
        {"revision": "a" * 256},
        {"revision": 12},
        {"author": {}},
        {"author": {"id": ""}},
        {"author": {"id": 1}},
        {"author": {"id": "agent", "name": 1}},
        {"author": {"id": "agent", "extra": "value"}},
    ],
)
def test_review_message_fields_reject_invalid_values(operation, fields):
    from runwhen_capability.contracts import validator_for_plugin_schema

    schema = _conversation_task(compile_entries(entries()), operation)["inputSchema"]
    payload = _harness_inputs(operation)
    payload["message"].update(fields)
    assert list(validator_for_plugin_schema(schema).iter_errors(payload))
