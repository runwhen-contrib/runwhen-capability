# ruff: noqa: E501
"""`rwtask new <connector|discovery|event|skill> <name>`: a minimal item in the v2 layout.

    connectors/<n>/   connector.yaml tasks.yaml scripts/ lib/ tests/ schemas/
    discovery/<n>/    discovery.yaml tasks.yaml types.yaml attributes.yaml relationships.yaml ...
    events/<n>/       event.yaml tasks.yaml scripts/ lib/ tests/ schemas/
    skills/<n>/       SKILL.md tasks.yaml scripts/ lib/ tests/

`--from <connector>` copies connectors/<connector>/lib/ into the new item (D162: every item owns
its copy of the client code) and names the connector the item belongs to.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

KINDS = ("connector", "discovery", "event", "skill")
_DIRS = {"connector": "connectors", "discovery": "discovery", "event": "events", "skill": "skills"}
_NAME = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")


class ScaffoldError(Exception):
    pass


def _title(name: str) -> str:
    return name.replace("-", " ").title()


def _files(kind: str, name: str, connector: str) -> dict[str, str]:
    pkg = name.replace("-", "_")
    env = pkg.upper()
    lib = {f"lib/{pkg}/__init__.py": '"""This item\'s own client code (copy, don\'t share)."""\n'}
    keep = {"tests/.gitkeep": ""}
    if kind == "connector":
        return {
            "connector.yaml": f"""\
apiVersion: runwhen.com/connector/v1
title: {_title(name)}
docs: https://docs.runwhen.com/integrations/{name}
credentialTypes:
  {name}/api-key:
    title: {_title(name)} API key
    materialize:
      env: [{env}_API_KEY]
authMethods:
  api-key:
    title: API key
    produces: {name}/api-key
    accepts: [k8s-secret, vault, file]
    native: passthrough
permissions:
  schema: ./schemas/permission.json
check: check
""",
            "tasks.yaml": f"""\
apiVersion: runwhen.com/tasks/v1
runtime: universal@1
defaults: {{ credentials: {name}/api-key, timeout: 60s }}
tasks:
  - name: check
    title: Check the credential
    description: Reports, for each rule, whether the credential grants it. Read-only.
    script: scripts/check.py
    readOnly: true
    inputs:
      rules: {{ type: object[], description: "Permissions to test; one verdict per rule, in order" }}
    outputs:
      access: {{ kind: rw.access.v1, description: "One entry per rule, in input order" }}
""",
            "scripts/check.py": """\
from runwhen_capability import permissions


def main(ctx, rules):
    entries = [
        permissions.verdict(rule, "unverified", evidence="TODO: call the API and decide")
        for rule in rules
    ]
    return {"access": {"checkedAt": ctx.now().strftime("%Y-%m-%dT%H:%M:%SZ"), "rules": entries}}
""",
            "schemas/permission.json": """\
{
  "type": "object",
  "properties": { "access": { "enum": ["read", "write"] } },
  "required": ["access"],
  "additionalProperties": false
}
""",
            **lib,
            **keep,
        }
    if kind == "discovery":
        return {
            "discovery.yaml": f"""\
apiVersion: runwhen.com/discovery/v1
connector: {connector}
task: discover
schedule: "*/15 * * * *"
""",
            "types.yaml": "types: {}\n",
            "attributes.yaml": "facets: []\n",
            "relationships.yaml": "rules: []\n",
            "tasks.yaml": f"""\
apiVersion: runwhen.com/tasks/v1
runtime: universal@1
defaults: {{ timeout: 600s }}
tasks:
  - name: discover
    title: Discover {_title(name)}
    description: Lists what lies under the connection and pushes it as an rw.discovery.v1 sync.
    script: scripts/discover.py
    readOnly: true
    outputs:
      summary: {{ kind: rw.discovery.summary.v1, description: "What was synced" }}
""",
            "scripts/discover.py": """\
def main(ctx):
    raise NotImplementedError("TODO: list resources and push them with runwhen_capability.sync")
""",
            "schemas/.gitkeep": "",
            **lib,
            **keep,
        }
    if kind == "event":
        return {
            "event.yaml": f"""\
apiVersion: runwhen.com/event/v1
connector: {connector}
name: {name.replace("-", ".", 1)}
subject: item
payloadSchema: ./schemas/payload.v1.json
matchFields: {{}}
sources:
  poll: {{ task: poll, every: 2m }}
""",
            "tasks.yaml": f"""\
apiVersion: runwhen.com/tasks/v1
runtime: universal@1
defaults: {{ timeout: 60s }}
tasks:
  - name: poll
    title: Poll {_title(name)}
    description: Returns the events since the cursor and the next cursor. Read-only.
    script: scripts/poll.py
    readOnly: true
    idempotent: true
    inputs:
      cursor: {{ type: string, default: "", description: "Where the previous run stopped; empty on the first run" }}
    outputs:
      events: {{ kind: rw.events.v1, description: "One envelope per event, oldest first" }}
      nextCursor: {{ type: string, description: "The cursor for the next run" }}
""",
            "scripts/poll.py": """\
def main(ctx, cursor=""):
    return {"events": [], "nextCursor": cursor}
""",
            "schemas/payload.v1.json": '{ "type": "object" }\n',
            **lib,
            **keep,
        }
    return {
        "SKILL.md": f"""\
---
name: {name}
description: >-
  TODO: what this skill does and when an agent should use it.
runwhen:
  appliesTo:
    types: [{connector}]
  tags: [{connector}]
---

## When to use

TODO.
""",
        "tasks.yaml": """\
apiVersion: runwhen.com/tasks/v1
runtime: universal@1
defaults: { timeout: 60s }
tasks:
  - name: example
    title: Example
    description: TODO. Read-only.
    script: scripts/example.py
    readOnly: true
    outputs:
      result: { type: string, description: "TODO" }
""",
        "scripts/example.py": """\
def main(ctx):
    return {"result": "ok"}
""",
        **lib,
        **keep,
    }


def scaffold(kind: str, name: str, plugin_dir: Path, from_connector: str | None = None) -> Path:
    """Create the item and return its directory. Raises ScaffoldError."""
    if kind not in KINDS:
        raise ScaffoldError(f"unknown kind {kind!r}: expected one of {', '.join(KINDS)}")
    if not _NAME.match(name):
        raise ScaffoldError(f"{name!r} is not a usable name (lowercase letters, digits, '-')")
    if from_connector and kind == "connector":
        raise ScaffoldError("--from names the connector an item belongs to; a connector has none")
    source_lib = None
    if from_connector:
        base = plugin_dir / "connectors" / from_connector
        if not base.is_dir():
            raise ScaffoldError(f"{base} does not exist")
        source_lib = base / "lib"
    target = plugin_dir / _DIRS[kind] / name
    if target.exists():
        raise ScaffoldError(f"{target} already exists")
    connector = from_connector or ("TODO-connector" if kind != "discovery" else name)
    for rel, text in _files(kind, name, connector).items():
        path = target / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    if source_lib is not None and source_lib.is_dir():
        shutil.rmtree(target / "lib", ignore_errors=True)
        shutil.copytree(source_lib, target / "lib")
    return target
