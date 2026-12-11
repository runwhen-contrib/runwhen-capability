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
open: {task: open, inputs: {target: string}}
post: {task: post}
update: {task: update}
replies: {event: widget.changed}
effects: [Post messages to the widget conversation]
"""
FIXTURE = """open:
  outputs: {instance: demo, id: '123'}
reply:
  payload: {instance: demo, id: '123'}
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


def test_compiles_conversation_and_marks_all_tasks():
    doc = compile_entries(entries())
    check("compiled-plugin", doc)
    conversation = doc["conversations"]["thread"]
    assert conversation["conversation"] == load_yaml(CONVERSATION)
    assert conversation["replyable"] is True
    assert conversation["taskRefs"] == {
        op: f"demo:conversation-thread/{op}" for op in ("open", "post", "update")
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
            plugin = next(e.data.decode() for e in out if e.path == "plugin.yaml")
            out = put(out, "plugin.yaml", plugin + "\nrequires: {other: '*'}\n")
    elif change == "payload":
        out = put(out, "events/widget-changed/schemas/widget.v1.json", "{}")
    else:
        data = next(e.data for e in out if e.path == BASE + "tasks.yaml")
        tasks = load_yaml(data.decode())
        del tasks["tasks"][0]["outputs"]["id"]
        out = put(out, BASE + "tasks.yaml", json.dumps(tasks))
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
    out = [e for e in entries() if e.path.startswith(("conversations/", "events/"))]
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
        contract = CONVERSATION.replace("connector: demo", "connector: other")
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
