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


def _target_schema(binding: dict) -> dict:
    properties = {}
    required = []
    for name, notation in (binding.get("inputs") or {}).items():
        notation = notation.strip()
        optional = notation.endswith("?")
        properties[name] = compile_schema_notation(notation[:-1] if optional else notation)
        if not optional:
            required.append(name)
    schema = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        schema["required"] = required
    return schema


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
    if operation == "open":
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
    for operation in ("open", "post", "update"):
        binding = doc.get(operation)
        if binding is None:
            continue
        for selected in binding:
            if selected["task"] != task.get("name"):
                continue
            inputs = _abi_inputs(operation, selected)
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
        if spec.get("type") != contract["type"] or spec.get("required", True) is not True:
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


def _reply_open_tasks(unit: SkillTree, doc: dict) -> list[dict]:
    """Open tasks whose resolved credential also has a listed post task.

    Proofs apply to every such task, regardless of list order or auth methods.
    Send-only tasks do not have conversation key outputs to prove.
    """
    tasks = {task["name"]: task for task in (unit.tasks or {}).get("tasks", [])}
    post_types = {
        credential
        for binding in doc["post"]
        if binding["task"] in tasks
        for credential in _task_credentials(unit, tasks[binding["task"]])
    }
    return [
        tasks[binding["task"]]
        for binding in doc["open"]
        if binding["task"] in tasks
        and len(required := _task_credentials(unit, tasks[binding["task"]])) == 1
        and required[0] in post_types
    ]


def _open_key_outputs(unit: SkillTree, doc: dict, task: dict) -> str | None:
    outputs = task.get("outputs") or {}
    for field in key_fields(doc["key"]):
        name, _, nested = field.partition(".")
        if name not in outputs:
            return f"key field {field!r} is absent from open outputs"
        output = outputs[name]
        if "schema" not in output:
            return f"key field {field!r} has no open output schema"
        value = _output_schema(unit, output)
        value = _property_schema(value, nested) if nested else value
        if value is None:
            return f"key field {field!r} is absent from open output schema"
        if not _scalar_schema(value):
            return f"key field {field!r} is not scalar in open output schema"
    return None


def validate_conversations(tree: PluginTree) -> list[Diagnostic]:
    """Validate definitions, task bindings and every required recorded fixture."""
    problems = []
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
            task.get("name"): task
            for task in (task_items if isinstance(task_items, list) else [])
            if isinstance(task, dict)
        }
        connector = tree.connectors.get(doc["connector"], {})
        credential_types = connector.get("credentialTypes") or {}
        operation_credentials = {}
        for operation in ("open", "post", "update"):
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
            elif matched == {"open"} and "post" in operation_credentials:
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
        reply_validator = None
        try:
            for opened_task in _reply_open_tasks(unit, doc):
                _open_key_outputs(unit, doc, opened_task)
                outputs = opened_task.get("outputs") or {}
                if isinstance(outputs, dict):
                    for name, output in outputs.items():
                        if isinstance(output, dict) and "schema" in output:
                            open_validators.append(
                                (name, _checked_validator(_output_schema(unit, output)))
                            )
            event_unit, event = _reply_event(tree, doc)
            if event_unit is not None and event.get("payloadSchema"):
                payload = json.loads(event_unit.files[posixpath.normpath(event["payloadSchema"])])
                validator = _checked_validator(payload)
                if (
                    event.get("connector") == doc["connector"]
                    and event.get("subject") == doc["subject"]
                ):
                    reply_validator = validator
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
                if reply_validator is not None:
                    reply_validator.validate(reply)
                if render_key(doc["key"], opened) != render_key(doc["key"], reply):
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

    inputs = _abi_inputs("post", binding)
    schema = {
        "type": "object",
        "properties": {
            name: declaration["schema"]
            if "schema" in declaration
            else compile_schema_notation(declaration["type"])
            for name, declaration in inputs.items()
        },
        "required": list(inputs),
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


def _reply_event(tree: PluginTree, doc: dict) -> tuple[SkillTree | None, dict]:
    name = (doc.get("replies") or {}).get("event")
    for unit in tree.units.values():
        if unit.kind != "event" or "event.yaml" not in unit.files:
            continue
        event = load_yaml(unit.files["event.yaml"].decode("utf-8"))
        if isinstance(event, dict) and event.get("name") == name:
            return unit, event
    return None, {}


def _replyability(tree: PluginTree, unit: SkillTree, doc: dict) -> str | None:
    replies = doc.get("replies")
    if not replies:
        return "no reply event declared"
    event_unit, event = _reply_event(tree, doc)
    if event_unit is None:
        return "reply event is absent"
    if event["connector"] != doc["connector"] or event["subject"] != doc["subject"]:
        return "reply event connector or subject differs"
    payload_path = event.get("payloadSchema")
    if not payload_path:
        return "reply event has no payload schema"
    payload = json.loads(event_unit.files[posixpath.normpath(payload_path)])
    for field in key_fields(doc["key"]):
        reply_schema = _property_schema(payload, field)
        if reply_schema is None:
            return f"key field {field!r} is absent from reply payload schema"
        if not _scalar_schema(reply_schema):
            return f"key field {field!r} is not scalar in reply payload schema"
    opened = _reply_open_tasks(unit, doc)
    if not opened:
        return "no open task has a matching post credential type"
    for task in opened:
        reason = _open_key_outputs(unit, doc, task)
        if reason:
            return reason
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
                for operation in ("open", "post", "update")
                if operation in doc
            },
        }
        if reason is not None:
            entry["postOnlyReason"] = reason
        out[unit.dir.split("/", 1)[1]] = entry
    return out
