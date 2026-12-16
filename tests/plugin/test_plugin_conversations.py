"""Conversation contracts and recorded, offline round-trip validation (RB8/CN9)."""

import json

import pytest
from _plugin_fixtures import drop, put
from test_plugin_layout_v2 import v2_entries

from runwhen_capability.contracts import load_yaml
from runwhen_capability.plugin import PluginInvalid, compile_entries

BASE = "conversations/thread/"
CONVERSATION = """apiVersion: runwhen.com/conversation/v2
connector: demo
subject: widget
title: Widget conversation
target: {target: {type: string}}
open: [{task: open}]
post: [{task: post}]
update: [{task: update}]
effects: [Post messages to the widget conversation]
"""
FIXTURE = """open:
  outputs: {keyFields: {instance: demo, id: '123'}}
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
    connector_path = "connectors/demo/connector.yaml"
    connector = load_yaml(next(e.data.decode() for e in out if e.path == connector_path))
    connector["subjects"] = {"widget": {"title": "Widget", "key": ["instance", "id"]}}
    out = put(out, connector_path, json.dumps(connector))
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
            task["outputs"] = {"keyFields": {"schema": "./schemas/key-fields.v1.json"}}
            out = put(
                out,
                BASE + "schemas/key-fields.v1.json",
                json.dumps(
                    {
                        "type": "object",
                        "properties": {"instance": {"type": "string"}, "id": {"type": "string"}},
                        "required": ["instance", "id"],
                    }
                ),
            )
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
    assert set(task["inputs"]) - {"inReplyTo"} == set(payload)
    assert all(
        spec["required"] is True for name, spec in task["inputs"].items() if name != "inReplyTo"
    )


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
