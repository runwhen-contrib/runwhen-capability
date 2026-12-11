"""Conversation contracts and offline recorded round trips (RB8/CN9).

Recordings never execute plugin scripts or contact the vendor. They contain the key
fields returned by open and a recorded reply payload; both render the same template.
"""

from __future__ import annotations

import copy
import json
import posixpath
import re
from typing import TYPE_CHECKING, Any

import yaml

from ..contracts import load_yaml, validate
from ..custom.diagnostics import Diagnostic
from ..custom.schema_notation import compile_schema_notation

if TYPE_CHECKING:
    from .tree import PluginTree, SkillTree

E_CONVERSATION = "E_CONVERSATION"
E_CONVERSATION_TASK_UNKNOWN = "E_CONVERSATION_TASK_UNKNOWN"
E_CONVERSATION_ROUNDTRIP = "E_CONVERSATION_ROUNDTRIP"
_FIELD = re.compile(r"{{ *([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*) *}}")


def key_fields(template: str) -> list[str]:
    """The fields of a literal template; expressions and malformed braces are refused."""
    remainder = _FIELD.sub("", template)
    fields = _FIELD.findall(template)
    if not fields or "{" in remainder or "}" in remainder:
        raise ValueError("key must contain {{field}} placeholders, without expressions")
    return list(dict.fromkeys(fields))


def render_key(template: str, values: dict) -> str:
    """Render an opaque conversation key from scalar fields, without vendor rules."""
    key_fields(template)

    def replace(match: re.Match) -> str:
        value: Any = values
        for part in match[1].split("."):
            if not isinstance(value, dict) or part not in value:
                raise ValueError(f"key field {match[1]!r} is missing")
            value = value[part]
        if value is None or isinstance(value, (dict, list, bool)) or value == "":
            raise ValueError(f"key field {match[1]!r} must be a nonempty string or number")
        return str(value)

    return _FIELD.sub(replace, template)


def _document(unit: SkillTree) -> dict:
    doc = load_yaml(unit.files["conversation.yaml"].decode("utf-8"))
    if not isinstance(doc, dict):
        raise ValueError("conversation.yaml must be a mapping")
    return doc


def validate_conversations(tree: PluginTree) -> list[Diagnostic]:
    """Validate definitions, task bindings and every required recorded fixture."""
    problems = []
    for unit in tree.units.values():
        if unit.kind != "conversation":
            continue
        file = unit.base + "conversation.yaml"

        def bad(code: str, message: str, *, at: str = file) -> None:
            problems.append(Diagnostic(code=code, file=at, message=message))

        try:
            doc = _document(unit)
        except (KeyError, ValueError, UnicodeError, yaml.YAMLError) as exc:
            bad(E_CONVERSATION, f"cannot load conversation.yaml: {exc}")
            continue
        violations = validate("conversation", doc)
        if violations:
            for violation in violations:
                problems.append(
                    Diagnostic(
                        code=E_CONVERSATION,
                        file=file,
                        path=violation.path,
                        message=violation.message,
                    )
                )
            continue
        try:
            key_fields(doc["key"])
        except ValueError as exc:
            bad(E_CONVERSATION, str(exc))
            continue
        task_items = (unit.tasks or {}).get("tasks", [])
        tasks = {
            task.get("name")
            for task in (task_items if isinstance(task_items, list) else [])
            if isinstance(task, dict)
        }
        for operation in ("open", "post", "update"):
            if operation in doc and doc[operation]["task"] not in tasks:
                bad(
                    E_CONVERSATION_TASK_UNKNOWN,
                    f"{operation} task {doc[operation]['task']!r} is absent from tasks.yaml",
                )
        recordings = sorted(
            path
            for path in unit.files
            if path.startswith("tests/roundtrip/") and path.endswith(".yaml")
        )
        if not recordings:
            bad(E_CONVERSATION_ROUNDTRIP, "at least one tests/roundtrip/*.yaml is required")
        for path in recordings:
            try:
                recording = load_yaml(unit.files[path].decode("utf-8"))
                if not isinstance(recording, dict) or set(recording) != {"open", "reply"}:
                    raise ValueError("recording must contain open.outputs and reply.payload")
                opened = recording["open"]["outputs"]
                reply = recording["reply"]["payload"]
                if not isinstance(opened, dict) or not isinstance(reply, dict):
                    raise ValueError("open.outputs and reply.payload must be mappings")
                if render_key(doc["key"], opened) != render_key(doc["key"], reply):
                    raise ValueError("open outputs and reply payload render different keys")
            except (KeyError, TypeError, ValueError, UnicodeError, yaml.YAMLError) as exc:
                bad(E_CONVERSATION_ROUNDTRIP, str(exc), at=unit.base + path)
    return problems


def _schema_has(schema: dict, field: str) -> bool:
    node = schema
    for part in field.split("."):
        node = node.get("properties", {}).get(part)
        if not isinstance(node, dict):
            return False
    return True


def _replyability(tree: PluginTree, unit: SkillTree, doc: dict) -> str | None:
    replies = doc.get("replies")
    if not replies:
        return "no reply event declared"
    event_unit = None
    event = None
    for candidate in tree.units.values():
        if candidate.kind == "event":
            candidate_doc = load_yaml(candidate.files["event.yaml"].decode("utf-8"))
            if candidate_doc.get("name") == replies["event"]:
                event_unit, event = candidate, candidate_doc
                break
    if event is None:
        return "reply event is absent"
    if event["connector"] != doc["connector"] or event["subject"] != doc["subject"]:
        return "reply event connector or subject differs"
    payload_path = event.get("payloadSchema")
    if not payload_path:
        return "reply event has no payload schema"
    payload = json.loads(event_unit.files[posixpath.normpath(payload_path)])
    opened = next(task for task in unit.tasks["tasks"] if task["name"] == doc["open"]["task"])
    outputs = opened.get("outputs") or {}
    for field in key_fields(doc["key"]):
        if not _schema_has(payload, field):
            return f"key field {field!r} is absent from reply payload schema"
        name, _, nested = field.partition(".")
        if name not in outputs:
            return f"key field {field!r} is absent from open outputs"
        if nested:
            value = outputs[name].get("schema")
            if isinstance(value, str):
                value = (
                    json.loads(unit.files[posixpath.normpath(value)])
                    if value.startswith("./")
                    else compile_schema_notation(value)
                )
            if not isinstance(value, dict) or not _schema_has(value, nested):
                return f"key field {field!r} is absent from open output schema"
    return None


def compile_conversations(tree: PluginTree, plugin_name: str) -> dict:
    """Compile validated conversations with derived reply support, keyed by folder slug."""
    out = {}
    for unit in sorted(tree.units.values(), key=lambda unit: unit.dir):
        if unit.kind != "conversation":
            continue
        doc = _document(unit)
        reason = _replyability(tree, unit, doc)
        entry = {
            "conversation": copy.deepcopy(doc),
            "replyable": reason is None,
            "taskRefs": {
                operation: f"{plugin_name}:{unit.name}/{doc[operation]['task']}"
                for operation in ("open", "post", "update")
                if operation in doc
            },
        }
        if reason is not None:
            entry["postOnlyReason"] = reason
        out[unit.dir.split("/", 1)[1]] = entry
    return out
