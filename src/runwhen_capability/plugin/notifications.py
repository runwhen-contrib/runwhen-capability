"""One-way plugin notification definitions, bindings and harness inputs."""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING

import yaml
from jsonschema.exceptions import SchemaError

from ..contracts import load_yaml, validate
from ..custom.diagnostics import Diagnostic
from .conversations import _abi_inputs, _task_credentials, conversation_task_inputs

if TYPE_CHECKING:
    from .tree import PluginTree, SkillTree


def notification_document(unit: SkillTree) -> dict:
    doc = load_yaml(unit.files["notification.yaml"].decode("utf-8"))
    if not isinstance(doc, dict):
        raise ValueError("notification.yaml must be a mapping")
    return doc


def notification_task_inputs(unit: SkillTree, task: dict) -> dict | None:
    return conversation_task_inputs(unit, task, notification_document(unit))


def validate_notifications(tree: PluginTree) -> list[Diagnostic]:
    problems = []
    for unit in tree.units.values():
        if unit.kind != "notification":
            continue
        file = unit.base + "notification.yaml"

        def bad(message):
            problems.append(Diagnostic(code="E_NOTIFICATION", file=file, message=message))

        try:
            doc = notification_document(unit)
            violations = validate("notification", doc)
            if violations:
                for violation in violations:
                    bad(violation.message)
                continue
            _abi_inputs("send", {"target": doc["target"]})
            connector = tree.connectors.get(doc["connector"], {})
            tasks = {task["name"]: task for task in (unit.tasks or {}).get("tasks", [])}
            credentials = set()
            names = set()
            for binding in doc["send"]:
                name = binding["task"]
                if name in names:
                    bad(f"send task {name!r} is listed twice")
                names.add(name)
                task = tasks.get(name)
                if task is None:
                    bad(f"send task {name!r} is absent from tasks.yaml")
                    continue
                required = _task_credentials(unit, task)
                if len(required) != 1 or required[0] not in (
                    connector.get("credentialTypes") or {}
                ):
                    bad(f"send task {name!r} must require exactly one connector credential")
                elif required[0] in credentials:
                    bad(f"send has duplicate credential type {required[0]!r}")
                else:
                    credentials.add(required[0])
                if task.get("readOnly") is not False or not task.get("effects"):
                    bad("send must bind a write task with nonempty task effects")
                notification_task_inputs(unit, task)
            if not any(
                method["produces"] in credentials
                for method in (connector.get("authMethods") or {}).values()
            ):
                bad("at least one auth method must be able to send the notification")
        except (KeyError, TypeError, ValueError, UnicodeError, yaml.YAMLError, SchemaError) as exc:
            bad(str(exc))
    return problems


def compile_notifications(tree: PluginTree, plugin_name: str) -> dict:
    out = {}
    for unit in sorted(tree.units.values(), key=lambda unit: unit.dir):
        if unit.kind != "notification":
            continue
        doc = notification_document(unit)
        tasks = {task["name"]: task for task in unit.tasks["tasks"]}
        out[unit.dir.split("/", 1)[1]] = {
            "notification": copy.deepcopy(doc),
            "operations": {
                "send": [
                    {
                        "taskRef": f"{plugin_name}:{unit.name}/{binding['task']}",
                        "credentialType": _task_credentials(unit, tasks[binding["task"]])[0],
                        "inputs": {},
                    }
                    for binding in doc["send"]
                ]
            },
        }
    return out
