"""Conversation contracts and offline recorded round trips (RB8/CN9).

Recordings never execute plugin scripts or contact the vendor. They contain the key
fields returned by open and a recorded reply payload; both join the same ordered fields.
"""

from __future__ import annotations

import copy
import json
import posixpath
import re
from typing import TYPE_CHECKING, Any

import yaml
from jsonschema.exceptions import SchemaError, ValidationError
from referencing.exceptions import Unresolvable

from ..contracts import (
    check_plugin_schema,
    load_yaml,
    validate,
    validator_for_plugin_schema,
)
from ..custom.diagnostics import Diagnostic
from ..custom.schema_notation import compile_schema_notation

if TYPE_CHECKING:
    from .tree import PluginTree, SkillTree

E_CONVERSATION = "E_CONVERSATION"
E_CONVERSATION_TASK_UNKNOWN = "E_CONVERSATION_TASK_UNKNOWN"
E_CONVERSATION_ROUNDTRIP = "E_CONVERSATION_ROUNDTRIP"
E_CONVERSATION_SCHEMA = "E_CONVERSATION_SCHEMA"
E_CONVERSATION_ABI = "E_CONVERSATION_ABI"
E_CONVERSATION_POST_FIXTURE = "E_CONVERSATION_POST_FIXTURE"
_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def key_fields(fields: list[str]) -> list[str]:
    """Validate the connector's ordered top-level subject field names."""
    if (
        not isinstance(fields, list)
        or not fields
        or any(not isinstance(field, str) or not _FIELD.fullmatch(field) for field in fields)
        or len(set(fields)) != len(fields)
    ):
        raise ValueError(
            "subject key must be a nonempty ordered list of unique top-level field names"
        )
    return fields


def render_key(fields: list[str], values: dict) -> str:
    """Join scalar subject fields in connector order, without vendor-specific rules."""
    parts = []
    for field in key_fields(fields):
        value = values.get(field)
        if not isinstance(value, (str, int, float)) or isinstance(value, bool) or value == "":
            raise ValueError(f"key field {field!r} must be a nonempty string or number")
        parts.append(str(value))
    key = "/".join(parts)
    if len(key) > 512:
        raise ValueError("subject key exceeds 512 characters")
    return key


def _document(unit: SkillTree) -> dict:
    doc = load_yaml(unit.files["conversation.yaml"].decode("utf-8"))
    if not isinstance(doc, dict):
        raise ValueError("conversation.yaml must be a mapping")
    return doc


def _target_schema(binding: dict) -> dict:
    properties = copy.deepcopy(binding.get("target") or {})
    for schema in properties.values():
        _checked_validator(schema)
    return {
        "type": "object",
        "properties": properties,
        "required": [
            name for name, schema in properties.items() if not schema.get("optional", False)
        ],
        "additionalProperties": False,
    }


def _abi_inputs(operation: str, binding: dict) -> dict:
    message = {
        "type": "object",
        "properties": {
            "text": {"type": "string", "pattern": r"\S"},
            "kind": {"type": "string", "enum": ["progress", "final"]},
            "messageId": {"type": "string", "maxLength": 255},
            "summary": {"type": "string", "maxLength": 4000},
            "outcome": {"type": "string", "enum": ["success", "neutral", "cancelled"]},
            "revision": {"type": "string", "maxLength": 255},
            "author": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "minLength": 1},
                    "name": {"type": "string"},
                },
                "required": ["id"],
                "additionalProperties": False,
            },
            "links": {
                "type": "object",
                "properties": {
                    "continue": {
                        "type": "string",
                        "format": "uri",
                        "pattern": r"^https://(?:[^/?#@\s]+@)?(?:\[[^\]\s]+\]|[^:/?#@\s]+)(?::[0-9]+)?(?:[/?#]|$)",
                        "maxLength": 2048,
                    }
                },
                "additionalProperties": False,
            },
        },
        "required": ["text", "kind"],
        "additionalProperties": False,
        "allOf": [
            {
                "if": {"properties": {"kind": {"const": "progress"}}, "required": ["kind"]},
                "then": {"not": {"required": ["outcome"]}},
            }
        ],
    }
    inputs = {
        "message": {"type": "object", "schema": message, "required": True},
        "operationId": {"type": "string", "pattern": r"[\s\S]", "required": True},
        "operationStartedAt": {
            "type": "datetime",
            "pattern": r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?Z$",
            "required": True,
        },
    }
    if operation in ("open", "send"):
        inputs["target"] = {"type": "object", "schema": _target_schema(binding), "required": True}
    else:
        subject = {
            "type": "object",
            "properties": {"type": {"type": "string"}, "key": {"type": "string"}},
            "required": ["type", "key"],
            "additionalProperties": False,
        }
        inputs["subject"] = {"type": "object", "schema": subject, "required": True}
        inputs["state"] = {
            "type": "object",
            "schema": {"type": "object", "additionalProperties": True},
            "required": True,
        }
    if operation in ("post", "update", "reply"):
        inputs["inReplyTo"] = {"type": "string", "required": False}
    return inputs


def _without_annotations(value: Any) -> Any:
    if isinstance(value, list):
        return [_without_annotations(item) for item in value]
    if not isinstance(value, dict):
        return value
    out = {}
    for key, item in value.items():
        if key in ("description", "examples", "title", "$comment", "$schema"):
            continue
        if key in ("properties", "patternProperties", "$defs", "definitions"):
            out[key] = {name: _without_annotations(schema) for name, schema in item.items()}
        elif key == "required":
            if item:
                out[key] = sorted(item)
        else:
            out[key] = _without_annotations(item)
    if out.get("type") == "object":
        out.setdefault("additionalProperties", True)
        if out.get("properties") == {}:
            out.pop("properties")
    return out


def conversation_task_inputs(unit: SkillTree, task: dict, doc: dict | None = None) -> dict | None:
    """Inject the harness ABI for a bound operation, rejecting conflicting declarations.

    Target fields belong inside open.target; other task knobs belong in settings.
    Only matching declarations of the reserved envelope fields may document them.
    """
    doc = _document(unit) if doc is None else doc
    expected = None
    for operation in ("open", "post", "update", "reply", "send"):
        binding = doc.get(operation)
        if binding is None:
            continue
        for selected in binding:
            if selected["task"] != task.get("name"):
                continue
            inputs = _abi_inputs(operation, {"target": doc.get("target", {})})
            if expected is not None and expected != inputs:
                raise ValueError(
                    f"task {task.get('name')!r} binds incompatible conversation operations"
                )
            expected = inputs
    if expected is None:
        return None
    declared = task.get("inputs") or {}
    if not isinstance(declared, dict):
        raise ValueError("conversation task inputs must be a mapping")
    for name, spec in declared.items():
        if name not in expected or not isinstance(spec, dict):
            raise ValueError(f"task input {name!r} is not a reserved conversation ABI field")
        contract = expected[name]
        if spec.get("type") != contract["type"] or spec.get("required", True) is not contract.get(
            "required", True
        ):
            raise ValueError(f"task input {name!r} conflicts with the required conversation ABI")
        for key, value in spec.items():
            if key in ("type", "required", "description", "examples"):
                continue
            if key == "schema":
                value = _output_schema(unit, spec)
                _checked_validator(value)
            if key not in contract or _without_annotations(value) != _without_annotations(
                contract[key]
            ):
                raise ValueError(f"task input {name!r}.{key} conflicts with the conversation ABI")
        for key in ("description", "examples"):
            if key in spec:
                contract[key] = copy.deepcopy(spec[key])
    return expected


def _task_credentials(unit: SkillTree, task: dict) -> list[str]:
    defaults = (unit.tasks or {}).get("defaults") or {}
    value = task["credentials"] if "credentials" in task else defaults.get("credentials", [])
    items = [value] if isinstance(value, str) else value or []
    return [item if isinstance(item, str) else item.get("type") for item in items]


def _open_key_outputs(unit: SkillTree, subject: dict, task: dict) -> str | None:
    outputs = task.get("outputs") or {}
    output = outputs.get("keyFields")
    if not isinstance(output, dict) or "schema" not in output:
        return "keyFields is absent from open outputs or has no schema"
    schema = _output_schema(unit, output)
    for field in subject["key"]:
        value = _property_schema(schema, field)
        if value is None:
            return f"key field {field!r} is absent from open keyFields output schema"
        if not _scalar_schema(value):
            return f"key field {field!r} is not scalar in open keyFields output schema"
    return None


def _subject(tree: PluginTree, doc: dict) -> dict:
    subjects = tree.connectors.get(doc.get("connector"), {}).get("subjects")
    if not isinstance(subjects, dict):
        return {}
    subject = subjects.get(doc.get("subject"))
    return subject if isinstance(subject, dict) else {}


def _subject_events(tree: PluginTree, connector: str, subject: str):
    for unit in tree.units.values():
        if unit.kind == "event" and "event.yaml" in unit.files:
            event = load_yaml(unit.files["event.yaml"].decode("utf-8"))
            if (
                isinstance(event, dict)
                and event.get("connector") == connector
                and event.get("subject") == subject
            ):
                yield unit, event


def validate_subjects(tree: PluginTree) -> list[Diagnostic]:
    problems = []
    for unit in tree.units.values():
        if unit.kind != "event" or "event.yaml" not in unit.files:
            continue
        try:
            event = load_yaml(unit.files["event.yaml"].decode("utf-8"))
        except (ValueError, UnicodeError, yaml.YAMLError):
            continue  # The event validator reports malformed documents.
        if not isinstance(event, dict) or not event.get("subject"):
            continue
        subject = _subject(tree, event)
        if not subject:
            # Only locally owned connectors can declare their subjects.
            if event.get("connector") in tree.connectors:
                problems.append(
                    Diagnostic(
                        code="E_SUBJECT",
                        file=unit.base + "event.yaml",
                        message=f"subject {event['subject']!r} is not declared by connector",
                    )
                )
            continue
        try:
            payload = json.loads(unit.files[posixpath.normpath(event["payloadSchema"])])
            _checked_validator(payload)
            for field in subject["key"]:
                value = _property_schema(payload, field)
                if value is None or not _scalar_schema(value):
                    raise ValueError(f"key field {field!r} must be scalar in event payloadSchema")
            if subject.get("message") and _property_schema(payload, subject["message"]) is None:
                raise ValueError(
                    f"message field {subject['message']!r} is absent from event payloadSchema"
                )
        except (KeyError, ValueError, TypeError, UnicodeError, SchemaError) as exc:
            problems.append(
                Diagnostic(code="E_SUBJECT", file=unit.base + "event.yaml", message=str(exc))
            )
    return problems


def validate_conversations(tree: PluginTree) -> list[Diagnostic]:
    """Validate definitions, task bindings and every required recorded fixture."""
    problems = validate_subjects(tree)
    for unit in tree.units.values():
        if unit.kind != "conversation":
            continue
        file = unit.base + "conversation.yaml"
        initial_problems = len(problems)

        def bad(code: str, message: str, *, at: str = file) -> None:
            problems.append(Diagnostic(code=code, file=at, message=message))

        try:
            doc = _document(unit)
        except (KeyError, ValueError, UnicodeError, yaml.YAMLError) as exc:
            bad(E_CONVERSATION, f"cannot load conversation.yaml: {exc}")
            continue
        if doc.get("apiVersion") != "runwhen.com/conversation/v2":
            bad(
                E_CONVERSATION,
                "conversation/v1 is unsupported; use conversation/v2 with connector subjects, "
                "title and target",
            )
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
        subject = _subject(tree, doc)
        if not subject:
            bad(E_CONVERSATION, f"subject {doc['subject']!r} is not declared by connector")
            continue
        task_items = (unit.tasks or {}).get("tasks", [])
        tasks = {
            task.get("name"): task
            for task in (task_items if isinstance(task_items, list) else [])
            if isinstance(task, dict)
        }
        connector = tree.connectors.get(doc["connector"], {})
        credential_types = connector.get("credentialTypes") or {}
        operation_credentials = {}
        for operation in ("open", "post", "update", "reply", "send"):
            bindings = doc.get(operation)
            if bindings is None:
                continue
            names = set()
            credentials = set()
            operation_credentials[operation] = credentials
            for selected in bindings:
                name = selected["task"]
                if name in names:
                    bad(E_CONVERSATION, f"{operation} task {name!r} is listed twice")
                names.add(name)
                task = tasks.get(name)
                if task is None:
                    bad(
                        E_CONVERSATION_TASK_UNKNOWN,
                        f"{operation} task {name!r} is absent from tasks.yaml",
                    )
                    continue
                required = _task_credentials(unit, task)
                if len(required) != 1:
                    bad(
                        E_CONVERSATION,
                        f"{operation} task {name!r} must require exactly one credential",
                    )
                elif required[0] not in credential_types:
                    bad(
                        E_CONVERSATION,
                        f"{operation} task {name!r} credential {required[0]!r} "
                        "must be declared by connector",
                    )
                else:
                    if required[0] in credentials:
                        bad(
                            E_CONVERSATION,
                            f"{operation} has duplicate credential type {required[0]!r}",
                        )
                    credentials.add(required[0])
                if operation == "post" and (
                    task.get("readOnly") is not False
                    or not isinstance(task.get("effects"), list)
                    or not task["effects"]
                    or any(not isinstance(e, str) or not e.strip() for e in task["effects"])
                ):
                    bad(E_CONVERSATION, "post must bind a write task with nonempty task effects")
        usable = False
        for method_name, method in (connector.get("authMethods") or {}).items():
            credential = method["produces"]
            matched = {
                op for op, credentials in operation_credentials.items() if credential in credentials
            }
            if not matched:
                continue
            if matched == set(operation_credentials):
                usable = True
            else:
                bad(
                    E_CONVERSATION,
                    f"auth method {method_name!r} has partial operation availability: "
                    f"{sorted(matched)}",
                )
        if not usable:
            bad(E_CONVERSATION, "at least one auth method must be able to use the conversation")
        for task in tasks.values():
            try:
                conversation_task_inputs(unit, task, doc)
            except (KeyError, TypeError, ValueError, SchemaError) as exc:
                bad(E_CONVERSATION_ABI, str(exc), at=unit.base + "tasks.yaml")
        open_validators = []
        reply_validators = []
        try:
            for binding in doc["open"]:
                opened_task = tasks.get(binding["task"])
                if opened_task is None:
                    continue
                reason = _open_key_outputs(unit, subject, opened_task)
                if reason:
                    bad(E_CONVERSATION_SCHEMA, reason)
                outputs = opened_task.get("outputs") or {}
                if isinstance(outputs, dict):
                    for name, output in outputs.items():
                        if isinstance(output, dict) and "schema" in output:
                            open_validators.append(
                                (name, _checked_validator(_output_schema(unit, output)))
                            )
            matching_events = list(_subject_events(tree, doc["connector"], doc["subject"]))
            reply_validators = []
            for event_unit, event in matching_events:
                if event.get("payloadSchema"):
                    payload = json.loads(
                        event_unit.files[posixpath.normpath(event["payloadSchema"])]
                    )
                    reply_validators.append(_checked_validator(payload))
        except (KeyError, TypeError, ValueError, UnicodeError, yaml.YAMLError, SchemaError) as exc:
            bad(E_CONVERSATION_SCHEMA, f"invalid conversation output or reply schema: {exc}")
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
                for name, validator in open_validators:
                    if name in opened:
                        validator.validate(opened[name])
                if reply_validators and not any(
                    validator.is_valid(reply) for validator in reply_validators
                ):
                    raise ValueError("reply payload does not match a subject event payloadSchema")
                if render_key(subject["key"], opened["keyFields"]) != render_key(
                    subject["key"], reply
                ):
                    raise ValueError("open outputs and reply payload render different keys")
            except (
                KeyError,
                TypeError,
                ValueError,
                UnicodeError,
                yaml.YAMLError,
                ValidationError,
                Unresolvable,
                RecursionError,
            ) as exc:
                bad(E_CONVERSATION_ROUNDTRIP, str(exc), at=unit.base + path)
        if len(problems) == initial_problems and _replyability(tree, unit, doc) is None:
            for binding in doc["post"]:
                name = binding["task"]
                if not _has_empty_state_post(unit, doc, tasks[name], binding):
                    bad(
                        E_CONVERSATION_POST_FIXTURE,
                        f"replyable conversation post task {name!r} requires a successful "
                        f"recorded tests/{name}/*.yaml with inputs.state: {{}}",
                    )
    return problems


def _has_empty_state_post(unit: SkillTree, doc: dict, task: dict, binding: dict) -> bool:
    from .fixtures import SCENARIO_SCHEMA

    inputs = _abi_inputs("post", {"target": doc.get("target", {})})
    schema = {
        "type": "object",
        "properties": {
            name: declaration["schema"]
            if "schema" in declaration
            else compile_schema_notation(declaration["type"])
            for name, declaration in inputs.items()
        },
        "required": [name for name, spec in inputs.items() if spec.get("required", True)],
        "additionalProperties": False,
    }
    for path, data in unit.files.items():
        if not (
            path.startswith(f"tests/{task['name']}/")
            and path.endswith(".yaml")
            and len(path.split("/")) == 3
        ):
            continue
        try:
            recording = load_yaml(data.decode("utf-8"))
            _checked_validator(SCENARIO_SCHEMA).validate(recording)
            values = recording.get("inputs", {})
            if values.get("state") != {} or recording["expect"]["status"] != "ok":
                continue
            _checked_validator(schema).validate(values)
            if values["subject"]["type"] == doc["subject"] and values["subject"]["key"]:
                return True
        except (
            KeyError,
            TypeError,
            ValueError,
            UnicodeError,
            yaml.YAMLError,
            ValidationError,
            SchemaError,
            Unresolvable,
            RecursionError,
        ):
            continue
    return False


def _checked_validator(schema: Any):
    if not isinstance(schema, dict):
        raise ValueError("JSON Schema must be an object")
    problems = check_plugin_schema(schema)
    if problems:
        raise ValueError("; ".join(problems))
    validator = validator_for_plugin_schema(schema)
    validator.check_schema(schema, format_checker=validator.format_checker)
    return validator


def _output_schema(unit: SkillTree, output: dict) -> dict:
    value = output["schema"]
    if isinstance(value, str):
        return (
            json.loads(unit.files[posixpath.normpath(value)])
            if value.startswith("./")
            else compile_schema_notation(value)
        )
    return value


def _property_schema(schema: Any, field: str) -> dict | None:
    node = schema
    for part in field.split("."):
        if not isinstance(node, dict) or not isinstance(node.get("properties"), dict):
            return None
        node = node["properties"].get(part)
    return node if isinstance(node, dict) else None


def _scalar_schema(schema: dict) -> bool:
    kind = schema.get("type")
    kinds = kind if isinstance(kind, list) else [kind]
    return bool(kinds) and all(kind in ("string", "integer", "number") for kind in kinds)


def _replyability(tree: PluginTree, unit: SkillTree, doc: dict) -> str | None:
    if not list(_subject_events(tree, doc["connector"], doc["subject"])):
        return "no event for the conversation subject"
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
            "operations": {
                operation: [
                    {
                        "taskRef": f"{plugin_name}:{unit.name}/{binding['task']}",
                        "credentialType": _task_credentials(
                            unit,
                            next(
                                task
                                for task in unit.tasks["tasks"]
                                if task["name"] == binding["task"]
                            ),
                        )[0],
                        "inputs": copy.deepcopy(binding.get("inputs") or {}),
                    }
                    for binding in doc[operation]
                ]
                for operation in ("open", "post", "update", "reply")
                if operation in doc
            },
        }
        if reason is not None:
            entry["postOnlyReason"] = reason
        out[unit.dir.split("/", 1)[1]] = entry
    return out
