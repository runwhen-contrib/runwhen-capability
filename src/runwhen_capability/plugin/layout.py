"""The v2 plugin layout, folded into the v1 in-memory shape.

    connectors/<n>/  connector.yaml tasks.yaml scripts/ lib/ auth/ schemas/ tests/
    discovery/<n>/   discovery.yaml tasks.yaml types.yaml attributes.yaml relationships.yaml
                     scripts/ lib/ schemas/ tests/
    events/<n>/      event.yaml tasks.yaml scripts/ lib/ schemas/ tests/
    templates/agents/<n>/   agent.md subscriptions.yaml params.yaml   (was agents/<n>/)

`fold_v2` (called by `tree.load_entries`) turns that into what validate and compile already
understand, so their rules stay in one place:

- connector.yaml becomes the integration (`platform` is the connector folder name; `check`
  becomes `entryPoints.permissionCheck`); discovery.yaml's `task` and `schedule` become
  `entryPoints.discovery`; types / attributes / relationships become `types` / `facets` /
  `edgeTypes` + `rules`. The root is synthesised (D160): every connector gets a
  `connection` type (plural `connections`) that parentless types hang under.
- Each connector, discovery and event folder is a *unit*: a `SkillTree` without a SKILL.md,
  in `PluginTree.units` (never in `skills`, so it never reaches the agent skill index). Its
  name is `<kind>-<folder>` (`connector-linear`, `discovery-kubernetes`, `event-issue-changed`),
  and that is the `<skill>` half of its task refs (`linear:connector-linear/check`) and its
  compiled `skill`; `dir` is the folder. A skill may not be named like a unit.
- templates/agents/<n>/ are the agent templates.

One connector and at most one discovery per plugin for now (E_LAYOUT otherwise). A plugin
uses one layout: `integration/` with connectors/ or discovery/ (events/ may sit beside it),
or `agents/` with `templates/agents/`, is E_LAYOUT_MIXED (the v2 folders are then not folded).

`task_dir` is the folder of a compiled or leased task: its `dir`, else `skills/<skill>`.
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

INTEGRATION_API_VERSION = "runwhen.com/integration/v1"
CONNECTOR_API_VERSION = "runwhen.com/connector/v1"
CONNECTION_TYPE = "connection"  # D160: the synthesised root type of every connector
DISCOVERY_API_VERSION = "runwhen.com/discovery/v1"

# folder -> unit kind (the prefix of the unit name)
UNIT_KINDS = {"connectors": "connector", "discovery": "discovery", "events": "event"}
_TASK_DIR = re.compile(r"(skills|connectors|discovery|events)/[a-z0-9][a-z0-9-]*")
_SLUG = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
_MAX_SLUG = 64
_CONNECTOR_KEYS = frozenset(
    {
        "apiVersion",
        "title",
        "description",
        "docs",
        "credentialTypes",
        "authMethods",
        "permissions",
        "check",
        "recognizers",
    }
)
_DISCOVERY_KEYS = frozenset({"apiVersion", "connector", "task", "schedule"})
# discovery file -> (the integration keys it may carry)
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
        raise ValueError(f"task dir {value!r} is not skills|connectors|discovery|events/<name>")
    return value


@dataclass
class V2Layout:
    """What `fold_v2` found. `integration` is None when there is no connector to fold (or
    the plugin mixes layouts); `present` says whether any v2 path exists."""

    present: bool = False
    integration: dict | None = None
    sources: dict[str, str] = field(default_factory=dict)
    entry_point_files: dict[str, str] = field(default_factory=dict)
    units: dict[str, SkillTree] = field(default_factory=dict)
    agents: dict[str, AgentTemplateTree] = field(default_factory=dict)
    connector_dir: str | None = None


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

    legacy_integration = any(p.startswith("integration/") for p in files)
    legacy_agents = any(p.startswith("agents/") for p in files)
    # events/ does not conflict with integration/ (a legacy integration may carry events).
    if legacy_integration and (folders["connectors"] or folders["discovery"]):
        used = ", ".join(h for h in ("connectors", "discovery") if folders[h])
        diags.append(
            _diag(
                E_LAYOUT_MIXED,
                "integration/",
                f"integration/ cannot be mixed with {used}/: a plugin uses one layout "
                "(the v2 layout replaces integration/)",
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

    if not legacy_integration:
        _fold_integration(out, folders, plugin, diags)
    return out


def _folder_names(
    folders: Mapping[str, dict], head: str, diags: list[Diagnostic], what: str
) -> list[str]:
    """The folders of `head` that loaded as units, sorted; E_LAYOUT when there are several."""
    names = sorted(
        n for n in folders[head] if _SLUG.fullmatch(n) and len(unit_name(head, n)) <= _MAX_SLUG
    )
    if len(names) > 1:
        listed = ", ".join(f"{head}/{n}/" for n in names)
        diags.append(
            _diag(
                E_LAYOUT,
                f"{head}/",
                f"a plugin has one {what} for now, found {len(names)}: {listed}",
            )
        )
    return names


def _fold_integration(
    out: V2Layout,
    folders: Mapping[str, dict[str, dict[str, bytes]]],
    plugin: Mapping | None,
    diags: list[Diagnostic],
) -> None:
    connectors = _folder_names(folders, "connectors", diags, "connector")
    discoveries = _folder_names(folders, "discovery", diags, "discovery folder")
    if not connectors:
        for folder in discoveries:
            diags.append(
                _diag(
                    E_LAYOUT,
                    f"discovery/{folder}/discovery.yaml",
                    "a discovery needs a connector: this plugin has no connectors/<name>/",
                )
            )
        return
    connector = connectors[0]
    base = f"connectors/{connector}/"
    docs = folders["connectors"][connector]
    if "connector.yaml" not in docs:
        diags.append(_diag(E_LAYOUT, base + "connector.yaml", "a connector needs a connector.yaml"))
        return
    doc = _load_mapping(base + "connector.yaml", docs["connector.yaml"], diags)
    if doc is None:
        return
    out.connector_dir = f"connectors/{connector}"
    integration: dict[str, Any] = {"apiVersion": INTEGRATION_API_VERSION, "platform": connector}
    sources: dict[str, str] = {}
    file = base + "connector.yaml"
    _check_header(doc, file, CONNECTOR_API_VERSION, _CONNECTOR_KEYS, diags)
    for key, value in doc.items():
        if key in ("apiVersion", "check") or key not in _CONNECTOR_KEYS:
            continue
        integration[key] = value
        sources[key] = file
    _plugin_root_auth_scripts(integration, f"connectors/{connector}")
    entry_points: dict[str, Any] = {}
    check = doc.get("check")
    if isinstance(check, str):
        entry_points["permissionCheck"] = {"task": f"{unit_name('connectors', connector)}/{check}"}
        out.entry_point_files["permissionCheck"] = file
        sources["entryPoints"] = file
    elif "check" in doc:
        diags.append(_diag("E_SCHEMA", file, "check must be a task name", path="/check"))

    if discoveries:
        _fold_discovery(
            out,
            folders,
            discoveries[0],
            connector,
            plugin,
            integration,
            sources,
            entry_points,
            diags,
        )
    if not discoveries:
        _synthesise_root(integration, connector, plugin)
    if entry_points:
        integration["entryPoints"] = entry_points
        sources.setdefault("entryPoints", file)
    out.integration = integration
    out.sources = sources


def _plugin_root_auth_scripts(integration: MutableMapping, folder: str) -> None:
    """A connector.yaml auth method's `script` is relative to the connector folder; the
    integration (and the auth plan built from it) names it by its plugin-root path
    `connectors/<n>/<script>`. A script that leaves the folder is left as written, for
    validation to refuse."""
    methods = integration.get("authMethods")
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
    integration["authMethods"] = out


def _fold_discovery(
    out: V2Layout,
    folders: Mapping[str, dict[str, dict[str, bytes]]],
    folder: str,
    connector: str,
    plugin: Mapping | None,
    integration: dict[str, Any],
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
            if doc.get("connector") != connector:
                diags.append(
                    _diag(
                        E_LAYOUT,
                        file,
                        f"connector must be {connector!r}, the plugin's connector "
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
                entry_points["discovery"] = entry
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
            integration[key] = value
            sources[key] = path
    _synthesise_root(integration, connector, plugin)


def _qualify_populator_tasks(attributes: Mapping, unit: str) -> None:
    """A rollup populator names a task of this folder (`discover`); the integration wants
    `<unit>/<task>`, the ref the folded tasks have."""
    for facet in attributes.get("facets") or []:
        populator = facet.get("populator") if isinstance(facet, dict) else None
        task = populator.get("task") if isinstance(populator, dict) else None
        if isinstance(task, str) and "/" not in task:
            populator["task"] = f"{unit}/{task}"


def _synthesise_root(integration: MutableMapping, connector: str, plugin: Mapping | None) -> None:
    """D160: a connection's root type is `<connector>/connection` (plural `connections`).
    Add it whenever the plugin has a connector (even with no discovery), unless the plugin
    extends another one (its types chain to that plugin's), declares a `connection` type
    itself, or still declares a root of its own (deprecated, kept this release). A type with
    no parent then hangs under the synthesised root."""
    types = integration.get("types")
    types = types if isinstance(types, dict) else {}
    if any(isinstance(d, dict) and d.get("root") is True for d in types.values()):
        return
    if (plugin or {}).get("extends") or CONNECTION_TYPE in types:
        return
    integration["types"] = {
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
