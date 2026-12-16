"""Flat plugin kinds and their connector definitions.

Each connectors/<name>/, discovery/<name>/ and events/<name>/ folder is a task
unit. Skills remain under skills/, and every item keeps its own lib/ (D162).
Connector declarations retain connector/v1; optional metadata, principal and auth
supports are additive. A plugin may ship one or more connectors. Discovery data
is folded into the connector it names, while compiled connectors remain keyed by
canonical folder name. The singular tree projection serves validation of one
connector at a time and is never emitted in a compiled document.

Conversations are reserved by tree.py for the next schema lane.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass, field
from typing import Any

from ..custom.diagnostics import Diagnostic
from .tree import (
    TEMPLATE_AGENTS,
    AgentTemplateTree,
    SkillTree,
    _diag,
    _load_mapping,
)

E_LAYOUT_MIXED = "E_LAYOUT_MIXED"
E_LAYOUT = "E_LAYOUT"

CONNECTOR_API_VERSION = "runwhen.com/connector/v1"
CONNECTION_TYPE = "connection"  # D160: the synthesised root type of every connector
DISCOVERY_API_VERSION = "runwhen.com/discovery/v1"

# folder -> unit kind (the prefix of the unit name)
UNIT_KINDS = {
    "connectors": "connector",
    "discovery": "discovery",
    "events": "event",
    "conversations": "conversation",
    "notifications": "notification",
}
_TASK_DIR = re.compile(
    r"(skills|connectors|discovery|events|conversations|notifications)/[a-z0-9][a-z0-9-]*"
)
_SLUG = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
_MAX_SLUG = 64
_CONNECTOR_KEYS = frozenset(
    {
        "apiVersion",
        "name",
        "icon",
        "labels",
        "principal",
        "title",
        "description",
        "docs",
        "credentialTypes",
        "authMethods",
        "permissions",
        "check",
        "recognizers",
        "subjects",
    }
)
_DISCOVERY_KEYS = frozenset({"apiVersion", "connector", "task", "schedule"})
# discovery file -> (the connector keys it may carry)
_DISCOVERY_DECLARATIONS = ("types.yaml", "attributes.yaml", "relationships.yaml")


def task_dir(task: Mapping[str, Any]) -> str:
    """The plugin-root folder of a compiled or leased `task`: its `dir`, else
    `skills/<skill>`. ValueError for a `dir` that is not `<kind>/<slug>` with kind one of
    skills, connectors, discovery, events (so no `..`, no absolute path, nothing that leaves the
    archive)."""
    value = task.get("dir")
    if value is None:
        return f"skills/{task['skill']}"
    if not isinstance(value, str) or not _TASK_DIR.fullmatch(value):
        raise ValueError(
            f"task dir {value!r} is not "
            "skills|connectors|discovery|events|conversations|notifications/<name>"
        )
    return value


@dataclass
class V2Layout:
    """What `fold_v2` found. `connector` is None when there is no connector to fold (or
    the plugin mixes layouts); `present` says whether any v2 path exists."""

    present: bool = False
    connector: dict | None = None
    sources: dict[str, str] = field(default_factory=dict)
    entry_point_files: dict[str, str] = field(default_factory=dict)
    units: dict[str, SkillTree] = field(default_factory=dict)
    agents: dict[str, AgentTemplateTree] = field(default_factory=dict)
    connector_dir: str | None = None
    connectors: dict[str, dict] = field(default_factory=dict)
    sources_by_connector: dict[str, dict[str, str]] = field(default_factory=dict)
    entry_points_by_connector: dict[str, dict[str, str]] = field(default_factory=dict)


def unit_name(head: str, folder: str) -> str:
    """`connectors`, `linear` -> `connector-linear`."""
    return f"{UNIT_KINDS[head]}-{folder}"


def fold_v2(
    files: Mapping[str, bytes], plugin: Mapping | None, diags: list[Diagnostic]
) -> V2Layout:
    """Fold the v2 folders of `files` (already layout-checked) as described above.
    Problems are appended to `diags`; nothing raises."""
    out = V2Layout()
    folders: dict[str, dict[str, dict[str, bytes]]] = {head: {} for head in UNIT_KINDS}
    templates: dict[str, dict[str, bytes]] = {}
    for path, data in files.items():
        parts = path.split("/")
        if parts[0] in folders:
            folders[parts[0]].setdefault(parts[1], {})["/".join(parts[2:])] = data
        elif parts[0] == "templates":
            templates.setdefault(parts[2], {})[parts[3]] = data
    out.present = any(folders.values()) or bool(templates)
    if not out.present:
        return out

    legacy_connector = any(p.startswith("connector/") for p in files)
    legacy_agents = any(p.startswith("agents/") for p in files)
    # events/ does not conflict with connector/ (a legacy connector may carry events).
    if legacy_connector and (folders["connectors"] or folders["discovery"]):
        used = ", ".join(h for h in ("connectors", "discovery") if folders[h])
        diags.append(
            _diag(
                E_LAYOUT_MIXED,
                "connector/",
                f"connector/ cannot be mixed with {used}/: a plugin uses one layout "
                "(the v2 layout replaces connector/)",
            )
        )
    if legacy_agents and templates:
        diags.append(
            _diag(
                E_LAYOUT_MIXED,
                "agents/",
                f"agents/ cannot be mixed with {TEMPLATE_AGENTS}/: a plugin uses one layout",
            )
        )

    for head, by_name in folders.items():
        for folder, folder_files in sorted(by_name.items()):
            name = unit_name(head, folder)
            if not _SLUG.fullmatch(folder) or len(name) > _MAX_SLUG:
                diags.append(
                    _diag(
                        E_LAYOUT,
                        f"{head}/{folder}/",
                        f"folder name {folder!r} must be lowercase words joined by '-' "
                        f"({_MAX_SLUG - len(UNIT_KINDS[head]) - 1} characters at most)",
                    )
                )
                continue
            base = f"{head}/{folder}/"
            tasks = None
            if "tasks.yaml" in folder_files:
                tasks = _load_mapping(base + "tasks.yaml", folder_files["tasks.yaml"], diags)
            out.units[name] = SkillTree(
                name, {}, "", tasks, dict(folder_files), UNIT_KINDS[head], f"{head}/{folder}"
            )

    if templates and not legacy_agents:
        for name in sorted(templates):
            out.agents[name] = AgentTemplateTree(name, templates[name], f"{TEMPLATE_AGENTS}/{name}")

    if not legacy_connector:
        _fold_connector(out, folders, plugin, diags)
    return out


def _fold_connector(
    out: V2Layout,
    folders: Mapping[str, dict[str, dict[str, bytes]]],
    plugin: Mapping | None,
    diags: list[Diagnostic],
) -> None:
    for name, docs in sorted(folders["connectors"].items()):
        if not _SLUG.fullmatch(name) or len(unit_name("connectors", name)) > _MAX_SLUG:
            continue
        file = f"connectors/{name}/connector.yaml"
        if "connector.yaml" not in docs:
            diags.append(_diag(E_LAYOUT, file, "a connector needs a connector.yaml"))
            continue
        doc = _load_mapping(file, docs["connector.yaml"], diags)
        if doc is None:
            continue
        _check_header(doc, file, CONNECTOR_API_VERSION, _CONNECTOR_KEYS, diags)
        definition = {"apiVersion": CONNECTOR_API_VERSION, "platform": name}
        sources = {}
        for key, value in doc.items():
            if key in _CONNECTOR_KEYS and key not in ("apiVersion", "check"):
                definition[key] = value
                sources[key] = file
        _plugin_root_auth_scripts(definition, f"connectors/{name}")
        entry_points = {}
        projection = V2Layout()
        check = doc.get("check")
        if isinstance(check, str):
            entry_points["permissionCheck"] = {"task": f"connector-{name}/{check}"}
            projection.entry_point_files["permissionCheck"] = file
        elif "check" in doc:
            diags.append(_diag("E_SCHEMA", file, "check must be a task name", path="/check"))
        principal = doc.get("principal")
        if isinstance(principal, dict) and isinstance(principal.get("task"), str):
            entry_points["principal"] = {"task": f"connector-{name}/{principal['task']}"}
            projection.entry_point_files["principal"] = file
        matched = False
        for folder, discovery_files in sorted(folders["discovery"].items()):
            if not _SLUG.fullmatch(folder) or len(unit_name("discovery", folder)) > _MAX_SLUG:
                continue
            raw = discovery_files.get("discovery.yaml")
            discovery = (
                _load_mapping(f"discovery/{folder}/discovery.yaml", raw, diags)
                if raw is not None
                else None
            )
            if discovery is not None and discovery.get("connector") == name:
                matched = True
                _fold_discovery(
                    projection,
                    folders,
                    folder,
                    name,
                    plugin,
                    definition,
                    sources,
                    entry_points,
                    diags,
                )
        if not matched:
            _synthesise_root(definition, name, plugin)
        if entry_points:
            definition["entryPoints"] = entry_points
            sources["entryPoints"] = file
        out.connectors[name] = definition
        out.sources_by_connector[name] = sources
        out.entry_points_by_connector[name] = projection.entry_point_files
    for folder, docs in sorted(folders["discovery"].items()):
        if not _SLUG.fullmatch(folder) or len(unit_name("discovery", folder)) > _MAX_SLUG:
            continue
        file = f"discovery/{folder}/discovery.yaml"
        raw = docs.get("discovery.yaml")
        doc = _load_mapping(file, raw, diags) if raw is not None else None
        if raw is None:
            diags.append(_diag(E_LAYOUT, file, "a discovery needs a discovery.yaml"))
        elif doc is not None and doc.get("connector") not in out.connectors:
            # Required/plugin-provided connectors can be supplied by the caller as dependencies.
            required = set((plugin or {}).get("requires") or {}) | set(
                (plugin or {}).get("extends") or {}
            )
            _check_header(doc, file, DISCOVERY_API_VERSION, _DISCOVERY_KEYS, diags)
            if not isinstance(doc.get("connector"), str) or not _SLUG.fullmatch(doc["connector"]):
                diags.append(
                    _diag("E_SCHEMA", file, "connector must be a connector name", path="/connector")
                )
            task = doc.get("task")
            unit = out.units.get(unit_name("discovery", folder))
            tasks = ((unit.tasks or {}).get("tasks") or []) if unit is not None else []
            if not isinstance(task, str):
                diags.append(_diag("E_SCHEMA", file, "task must be a task name", path="/task"))
            elif task not in {item.get("name") for item in tasks if isinstance(item, Mapping)}:
                diags.append(
                    _diag(
                        "E_ENTRY_POINT_UNKNOWN",
                        file,
                        f"{task!r} is not a task of this discovery",
                        path="/task",
                    )
                )
            if plugin is not None and not required:
                diags.append(
                    _diag(
                        E_LAYOUT,
                        file,
                        "discovery names no connector of this plugin or its requirements",
                        path="/connector",
                    )
                )
    if out.connectors:
        first = next(iter(out.connectors))
        out.connector = out.connectors[first]
        out.sources = out.sources_by_connector[first]
        out.entry_point_files = out.entry_points_by_connector[first]
        out.connector_dir = f"connectors/{first}"


def _plugin_root_auth_scripts(connector: MutableMapping, folder: str) -> None:
    """A connector.yaml auth method's `script` is relative to the connector folder; the
    connector (and the auth plan built from it) names it by its plugin-root path
    `connectors/<n>/<script>`. A script that leaves the folder is left as written, for
    validation to refuse."""
    methods = connector.get("authMethods")
    if not isinstance(methods, dict):
        return
    out = {}
    for name, method in methods.items():
        ref = method.get("script") if isinstance(method, dict) else None
        if isinstance(ref, str) and ref:
            normal = posixpath.normpath(ref)
            if not normal.startswith(("/", "..")) and normal != ".":
                method = {**method, "script": f"{folder}/{normal}"}
        out[name] = method
    connector["authMethods"] = out


def _fold_discovery(
    out: V2Layout,
    folders: Mapping[str, dict[str, dict[str, bytes]]],
    folder: str,
    connector_name: str,
    plugin: Mapping | None,
    connector: dict[str, Any],
    sources: dict[str, str],
    entry_points: dict[str, Any],
    diags: list[Diagnostic],
) -> None:
    base = f"discovery/{folder}/"
    docs = folders["discovery"][folder]
    file = base + "discovery.yaml"
    if "discovery.yaml" not in docs:
        diags.append(_diag(E_LAYOUT, file, "a discovery needs a discovery.yaml"))
    else:
        doc = _load_mapping(file, docs["discovery.yaml"], diags)
        if doc is not None:
            _check_header(doc, file, DISCOVERY_API_VERSION, _DISCOVERY_KEYS, diags)
            if doc.get("connector") != connector_name:
                diags.append(
                    _diag(
                        E_LAYOUT,
                        file,
                        f"connector must be {connector_name!r}, the plugin's connector "
                        f"(found {doc.get('connector')!r})",
                        path="/connector",
                    )
                )
            task = doc.get("task")
            if not isinstance(task, str):
                diags.append(_diag("E_SCHEMA", file, "task must be a task name", path="/task"))
            else:
                entry: dict[str, Any] = {"task": f"{unit_name('discovery', folder)}/{task}"}
                if "schedule" in doc:
                    entry["schedule"] = doc["schedule"]
                connector.setdefault("discovery", []).append({"name": folder, **entry})
                entry_points.setdefault("discovery", entry)
                out.entry_point_files["discovery"] = file
                sources["entryPoints"] = sources.get("entryPoints", file)
    for fname in _DISCOVERY_DECLARATIONS:
        if fname not in docs:
            continue
        path = base + fname
        part = _load_mapping(path, docs[fname], diags)
        if part is None:
            continue
        if fname == "attributes.yaml":
            _qualify_populator_tasks(part, unit_name("discovery", folder))
        for key, value in part.items():
            if key in sources and key != "entryPoints":
                diags.append(
                    _diag(
                        "E_DUPLICATE_KEY",
                        path,
                        f"top-level key {key!r} is also in {sources[key]}; "
                        "a key may be in only one file",
                        path=f"/{key}",
                    )
                )
                continue
            connector[key] = value
            sources[key] = path
    _synthesise_root(connector, connector_name, plugin)


def _qualify_populator_tasks(attributes: Mapping, unit: str) -> None:
    """A rollup populator names a task of this folder (`discover`); the connector wants
    `<unit>/<task>`, the ref the folded tasks have."""
    for facet in attributes.get("facets") or []:
        populator = facet.get("populator") if isinstance(facet, dict) else None
        task = populator.get("task") if isinstance(populator, dict) else None
        if isinstance(task, str) and "/" not in task:
            populator["task"] = f"{unit}/{task}"


def _synthesise_root(
    connector: MutableMapping, connector_name: str, plugin: Mapping | None
) -> None:
    """D160: a connection's root type is `<connector>/connection` (plural `connections`).
    Add it whenever the plugin has a connector (even with no discovery), unless the plugin
    extends another one (its types chain to that plugin's), declares a `connection` type
    itself, or still declares a root of its own (deprecated, kept this release). A type with
    no parent then hangs under the synthesised root."""
    types = connector.get("types")
    types = types if isinstance(types, dict) else {}
    if any(isinstance(d, dict) and d.get("root") is True for d in types.values()):
        return
    if (plugin or {}).get("extends") or CONNECTION_TYPE in types:
        return
    connector["types"] = {
        CONNECTION_TYPE: {"root": True, "rootKey": "connection", "plural": "connections"},
        **{
            name: (
                {**d, "parent": CONNECTION_TYPE} if isinstance(d, dict) and "parent" not in d else d
            )
            for name, d in types.items()
        },
    }


def _check_header(
    doc: Mapping, file: str, api_version: str, allowed: frozenset[str], diags: list[Diagnostic]
) -> None:
    if doc.get("apiVersion") != api_version:
        diags.append(
            _diag(
                "E_SCHEMA",
                file,
                f"apiVersion must be {api_version!r}",
                path="/apiVersion",
            )
        )
    for key in sorted(set(doc) - allowed):
        diags.append(_diag("E_SCHEMA", file, f"{key!r} is not a key of this file", path=f"/{key}"))


def bound_connector(tree, unit: SkillTree, task: Mapping[str, Any] | None = None) -> str | None:
    """The connector a flat sibling unit binds to, without crossing item libraries."""
    if unit.kind == "connector":
        return unit.dir.split("/", 1)[1]
    if unit.kind in ("discovery", "event", "conversation", "notification"):
        data = unit.files.get(f"{unit.kind}.yaml")
        if data is not None:
            doc = _load_mapping(unit.base + f"{unit.kind}.yaml", data, [])
            if isinstance(doc, Mapping) and isinstance(doc.get("connector"), str):
                return doc["connector"]
    doc = unit.tasks or {}
    explicit = doc.get("connector") or (unit.frontmatter.get("runwhen") or {}).get("connector")
    if isinstance(explicit, str):
        return explicit
    defaults = doc.get("defaults") or {}
    tasks = [task] if task is not None else doc.get("tasks") or []
    names = set()
    for item in tasks:
        credentials = item.get("credentials", defaults.get("credentials", []))
        credentials = [credentials] if isinstance(credentials, str) else credentials
        for credential in credentials or []:
            name = (
                credential
                if isinstance(credential, str)
                else credential.get("type")
                if isinstance(credential, Mapping)
                else None
            )
            if isinstance(name, str) and name.partition("/")[0] not in {"generic", "runwhen"}:
                names.add(name.partition("/")[0])
    return next(iter(names)) if len(names) == 1 else None
