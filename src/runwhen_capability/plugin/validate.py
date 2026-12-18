"""Validate a loaded plugin tree: every document against its contracts-v1 schema,
then the rules a schema cannot express (CONTRACTS.md "Plugin format").

`validate_tree(tree)` returns the loader's diagnostics first, then:

Schema
- E_SCHEMA -- a document breaks its schema; `file` is the document's file (for the
  merged connector, the file the offending top-level key came from) and `path`
  the JSON pointer into the document.

Semantic (errors unless noted)
- E_PLUGIN_MISSING -- no plugin.yaml in a tree that is more than a workspace tree (skills/,
  connectors/, discovery/ and events/ only).
- E_SKILL_NAME_MISMATCH / E_FILE_NAME_MISMATCH -- frontmatter `name` differs from
  the skill folder / the rule or knowledge file stem.
- E_TASK_NAME_DUPLICATE -- two tasks of one skill share a name.
- E_SCRIPT_MISSING -- a task's `script` is not a file under the skill's scripts/.
- E_OUTPUT_SCHEMA_MISSING / E_SCHEMA_FILE_NAME / E_SCHEMA_NOTATION -- an output's
  `./schemas/...` file is absent, not named `schemas/<name>.v<N>.json`, or its
  compact notation does not compile.
- E_ENTRY_POINT_UNKNOWN -- an connector entry point names a task this plugin
  does not have.
- E_UNKNOWN_TYPE -- an `appliesTo` type of this plugin's own platform that its
  `types` do not declare. W_TYPE_UNCHECKED (warning) -- a type or credential type
  of a `requires`/`extends` platform, which cannot be checked without the other
  connector (a workspace skill, with no plugin.yaml, is unchecked throughout) --
  unless the caller supplies that connector as a dependency (`--with`), in which
  case it is checked exactly like the plugin's own: an unknown type is E_UNKNOWN_TYPE.
  E_UNKNOWN_PLATFORM -- a platform that is neither this connector's nor named in
  `requires`/`extends`.
- E_REQUIRES_RANGE -- a supplied dependency whose version is outside the
  `requires`/`extends` range (npm-style; `requires.platform` is not a dependency).
  W_DEPENDENCY_UNUSED (warning) -- a supplied dependency the plugin neither requires
  nor extends.
- E_CREDENTIAL_TYPE_UNKNOWN -- a credential type this connector does not
  declare (`generic/*` is always known; `runwhen/sync` only on the connector's
  discovery entry-point task).
- E_PERMISSION_SCHEMA -- a task permission fails the connector's own permission
  schema, or that schema cannot be loaded. Only tasks that use one of this
  connector's credential types are checked; the others are checked against the
  permission schema of the supplied dependency that owns their credential type, and
  otherwise rely on a required
  connector (INT-2 adds that lookup).
- E_TYPE_CHAIN -- an connector type whose parent chain does not end at the one
  root (unknown parent, cycle), or the connector does not have exactly one root.
  An connector that `extends` another may have none: its types chain to a
  qualified parent of the extended platform.
- E_FACET_SCHEMA_MISSING / E_AUTH_SCRIPT_MISSING -- a facet `schema` or an auth
  method `script` is not a file under connector/.
- E_SCHEMA_FILE_INVALID -- a schema file an output, an object input or a facet
  refers to is not a JSON object. E_INPUT_SCHEMA_MISSING -- an object input's
  `./schemas/...` file is absent. A non-`./` string `schema` is compact notation
  (E_SCHEMA_NOTATION when it does not compile).
- E_SCHEMA_PATTERN -- a plugin-authored JSON Schema (an input's or setting's `pattern`, an
  object input's or an output's schema, a facet schema, the permission schema) has a
  `pattern` or `patternProperties` key RE2 cannot compile (lookaround, backreferences):
  the host evaluates these with RE2 so a pattern cannot hang it (S13). E_SCHEMA_REF -- such
  a schema has a `$ref` that does not point inside the schema (it would never be fetched).
- E_NON_SECRET_UNKNOWN -- a credential type's `materialize.nonSecret` names a variable
  that its `materialize.env` list does not (contracts-v5; the schema already requires
  `env` to be that list).
- E_SETUP_STEP -- a setup step (an auth method's `setup`, or a trigger's) breaks a rule
  the schema cannot express: a repeated step id; a `when` that does not name an earlier
  choose or secret step; a second `verify`; an `input` step naming an input the method
  lacks or one that is `derived`; `store: event-edge` outside a trigger, or a trigger
  secret step that lacks it or has not exactly one key; a `when.equals` / `when.in`
  value that is not an option of a fixed-list choose step. E_SETUP_TEMPLATE -- a `{{ }}`
  in a step's text that is not one of the fixed variables (INTERFACE 1.3), pads its path
  with anything but spaces, or opens with `{{{`; an unclosed `{{`; an `inputs.<x>`
  naming no declared input; an `answers.<x>` naming no earlier choose step (a secret is
  shown only through `secret.kind` / `secret.ref`).
- E_EVENT, E_EVENT_TASK_UNKNOWN, E_EVENT_CONTRACT, E_EVENT_SCHEMA_MISSING -- an
  `events/<n>/event.yaml` (D165): breaks event.schema.json; a source
  names a task its folder's tasks.yaml lacks; a source task declares inputs/outputs that differ
  from the source's fixed contract (events.py); the `payloadSchema` is not a file of the folder.
  E_EVENT also when `connector` is not one of the plugin's `connectors/<n>/` folders (or, with
  none, the legacy connector's `platform`), or the event name is taken by another
  `events/<n>/` or an connector.yaml trigger.
- E_TRIGGER_TASK_UNKNOWN -- a trigger's `poll` or `refetch` names a task this plugin
  does not have. E_TRIGGER -- a trigger breaks a rule of its own: a schedule delivery
  without a schedule (at least 60s) and a poll task, a webhook delivery without a
  webhook block, a webhook block without a webhook delivery, `webhook.secret: provided`
  without exactly one event-edge secret step, `webhook.secret: generated` with one, or
  both `timestampField` and `timestampHeader`.
  A trigger's `subject`, `updates`, `parse`, `fieldPaths` and `payloadSchema` (INTERFACE 3,
  D143 D144): `updates` names another trigger of this connector; `parse` and `fieldPaths`
  need a webhook delivery, and a webhook delivery needs `refetch`, `parse` or `fieldPaths`; a
  `{{inputs.<x>}}` field path names a declared auth-method input; a poll or parse task
  without an output of kind rw.events.v1 is an E_TRIGGER (a `refetch`, or a poll with a plain
  `schema:` output named `events`, is W_TRIGGER_EVENTS_OUTPUT, a warning). `parse` is also
  checked by E_TRIGGER_TASK_UNKNOWN. E_TRIGGER_SCHEMA_MISSING -- a `payloadSchema` that is
  not a file under connector/.
- E_TASK_CREATES_READONLY -- a `readOnly: true` task declares `creates`.
  W_TASK_CREATES_OBJECTS (warning) -- a task with `creates` has no output of kind
  rw.objects.v1 (D147).
- E_AGENT_TEMPLATE -- an `agents/<name>/` whose name is not a slug (63 characters at most)
  or that lacks one of agent.md, subscriptions.yaml and params.yaml. The three files are
  checked against agent-frontmatter, agent-subscriptions and agent-template-params (E_SCHEMA;
  agent.md and subscriptions.yaml after `{{params.*}}` is replaced by a placeholder).
  E_AGENT_TEMPLATE_PARAM -- a `{{params.<x>}}` naming no declared param, a `{{params.`
  reference that is not of that form, or two params of one name. E_AGENT_TEMPLATE_TRIGGER --
  a subscription's `event` / `trigger` that is not `{{params.<connection param>}}/<type>` of a
  trigger or event of this plugin, or a `match` key that is not a `matchFields` name of the
  plugin's `events/<n>/` event it names.
  E_MODEL_TIER -- a `models.primary` / `models.helpers` value that is a single lowercase
  word (`^[a-z]+$`) but not one of the platform tiers chat | reasoning | fast | judge |
  summarize (anything else is a model id and passes); `standard` hints `chat`, `deep` hints
  `reasoning`.
  E_AGENT_TEMPLATE_REF -- a `writes_without_approval`, `filter`, `values_from` or
  `approvals` task of this plugin that it does not have (refs to other plugins and to the
  workspace are not checked).
- E_SKILL_BODY_TOO_LONG -- a SKILL.md body is over 500 lines.
- W_SCRIPT_READS_TESTS (warning) -- a .py or .sh file under a skill's scripts/ or lib/
  mentions a `tests/` path; a skill's tests/ are not packaged, so a script must not read
  them at run time.
- E_RULE_BUDGET -- more than 10 rules, or a rule body over 80 words (whitespace-
  separated tokens).

The v2 layout (layout.py) is folded into the same shape before these run, so the rules above
apply to its connectors/, discovery/, events/ and templates/agents/ too, with the folder in
place of `skills/<skill>/` and `connector/`. On top:
- E_LAYOUT_MIXED / E_LAYOUT -- reported by the loader (see tree.py).
- E_UNIT_NAME_CLASH -- a skill named like a v2 folder (`connector-<n>`, `discovery-<n>`,
  `event-<n>`): they would share task refs.
- E_TASK_EXPLORE_READONLY -- a task with `explore: true` that is not `readOnly: true`.
- W_ROOT_DEPRECATED (warning) -- a v2 plugin's types.yaml declares a `root: true` type: D160
  makes the root `<connector>/connection`, synthesised; still accepted this release.
- W_ROLE_DEPRECATED (warning) -- `runwhen.role` in a SKILL.md of a v2 plugin: the folder gives
  a task its role.
"""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import yaml
from jsonschema import exceptions as jsonschema_exceptions

from ..contracts import (
    TreeEntry,
    load_yaml,
    split_frontmatter,
    validate,
    validator_for_plugin_schema,
)
from ..contracts.plugin_schema import iter_schema_problems
from ..custom.diagnostics import Diagnostic
from ..custom.schema_notation import SchemaNotationError, compile_schema_notation
from ..events import E_EVENT, EVENT_FILE, EventSpec, load_event_files
from .conversations import validate_conversations
from .layout import UNIT_KINDS, bound_connector
from .notifications import validate_notifications
from .semver import satisfies
from .tree import (
    AGENT_FILES,
    CONNECTOR_FILES,
    E_SKILL_MD_MISSING,
    E_YAML,
    PluginTree,
    SkillTree,
    load_entries,
)

E_SCHEMA = "E_SCHEMA"
# A workspace item is a tree with no plugin.yaml and files only under these folders.
_WORKSPACE_HEADS = tuple(f"{head}/" for head in ("skills", *UNIT_KINDS))

E_PLUGIN_MISSING = "E_PLUGIN_MISSING"
E_SKILL_NAME_MISMATCH = "E_SKILL_NAME_MISMATCH"
E_FILE_NAME_MISMATCH = "E_FILE_NAME_MISMATCH"
E_SCRIPT_MISSING = "E_SCRIPT_MISSING"
E_OUTPUT_SCHEMA_MISSING = "E_OUTPUT_SCHEMA_MISSING"
E_SCHEMA_NOTATION = "E_SCHEMA_NOTATION"
E_SCHEMA_FILE_NAME = "E_SCHEMA_FILE_NAME"
E_ENTRY_POINT_UNKNOWN = "E_ENTRY_POINT_UNKNOWN"
E_UNKNOWN_TYPE = "E_UNKNOWN_TYPE"
W_TYPE_UNCHECKED = "W_TYPE_UNCHECKED"
E_UNKNOWN_PLATFORM = "E_UNKNOWN_PLATFORM"
E_CREDENTIAL_TYPE_UNKNOWN = "E_CREDENTIAL_TYPE_UNKNOWN"
E_PERMISSION_SCHEMA = "E_PERMISSION_SCHEMA"
E_TYPE_CHAIN = "E_TYPE_CHAIN"
E_FACET_SCHEMA_MISSING = "E_FACET_SCHEMA_MISSING"
E_AUTH_SCRIPT_MISSING = "E_AUTH_SCRIPT_MISSING"
E_RULE_BUDGET = "E_RULE_BUDGET"
E_SCHEMA_FILE_INVALID = "E_SCHEMA_FILE_INVALID"
E_INPUT_SCHEMA_MISSING = "E_INPUT_SCHEMA_MISSING"
E_SKILL_BODY_TOO_LONG = "E_SKILL_BODY_TOO_LONG"
E_SCHEMA_PATTERN = "E_SCHEMA_PATTERN"
E_SCHEMA_REF = "E_SCHEMA_REF"
E_TASK_NAME_DUPLICATE = "E_TASK_NAME_DUPLICATE"
E_REQUIRES_RANGE = "E_REQUIRES_RANGE"
E_NON_SECRET_UNKNOWN = "E_NON_SECRET_UNKNOWN"
E_SETUP_STEP = "E_SETUP_STEP"
E_SETUP_TEMPLATE = "E_SETUP_TEMPLATE"
E_TRIGGER = "E_TRIGGER"
E_TRIGGER_TASK_UNKNOWN = "E_TRIGGER_TASK_UNKNOWN"
E_TRIGGER_SCHEMA_MISSING = "E_TRIGGER_SCHEMA_MISSING"
E_TASK_CREATES_READONLY = "E_TASK_CREATES_READONLY"
E_AGENT_TEMPLATE = "E_AGENT_TEMPLATE"
E_AGENT_TEMPLATE_PARAM = "E_AGENT_TEMPLATE_PARAM"
E_AGENT_TEMPLATE_TRIGGER = "E_AGENT_TEMPLATE_TRIGGER"
E_AGENT_TEMPLATE_REF = "E_AGENT_TEMPLATE_REF"
E_MODEL_TIER = "E_MODEL_TIER"
MODEL_TIERS = ("chat", "reasoning", "fast", "judge", "summarize")
_TIER_HINTS = {"standard": "chat", "deep": "reasoning"}
_TIER_WORD = re.compile(r"[a-z]+")
E_UNIT_NAME_CLASH = "E_UNIT_NAME_CLASH"
E_TASK_EXPLORE_READONLY = "E_TASK_EXPLORE_READONLY"
W_ROLE_DEPRECATED = "W_ROLE_DEPRECATED"
W_ROOT_DEPRECATED = "W_ROOT_DEPRECATED"
W_TRIGGER_EVENTS_OUTPUT = "W_TRIGGER_EVENTS_OUTPUT"
W_TASK_CREATES_OBJECTS = "W_TASK_CREATES_OBJECTS"
W_DEPENDENCY_UNUSED = "W_DEPENDENCY_UNUSED"
W_SCRIPT_READS_TESTS = "W_SCRIPT_READS_TESTS"

if TYPE_CHECKING:
    from .deps import CompiledDependency

MAX_RULES = 10
MAX_RULE_WORDS = 80
MAX_SKILL_BODY_LINES = 500

_OUTPUT_SCHEMA_FILE = re.compile(r"schemas/[^/]+\.v[0-9]+\.json")
_TESTS_PATH = re.compile(r"\btests/")
_DEFAULT_CONNECTOR_FILE = "connector/connector.yaml"
# v2 files whose content is folded into the connector: if one is unreadable the types stay unknown
_V2_DECLARED = frozenset(
    {"connector.yaml", "discovery.yaml", "types.yaml", "attributes.yaml", "relationships.yaml"}
)

# `{{ path }}` in a setup step's text (INTERFACE 1.3): spaces optional, no filters or blocks.
_TEMPLATE = re.compile(r"\{\{([^{}]*)\}\}")
# A segment after the root may start with a digit: `answers.<stepId>` takes a slug.
_TEMPLATE_PATH = re.compile(r"[a-z][A-Za-z0-9]*(?:\.[A-Za-z0-9][A-Za-z0-9-]*)*")
_TEMPLATE_FIXED = frozenset(
    {
        "connection.name",
        "connection.scope",
        "runner.name",
        "runner.kind",
        "runner.namespace",
        "runner.serviceAccount",
        "runner.cluster",
        "runner.cloudIdentity.provider",
        "runner.cloudIdentity.principal",
        "secret.kind",
        "secret.ref",
        "platform.egressIps",
    }
)
# An event's (or legacy trigger's) webhook setup: `event.*` is the D165 name and `trigger.*` the
# legacy one (papi resolves both for one release).
_TEMPLATE_TRIGGER_ONLY = frozenset(
    {"trigger.webhook.url", "trigger.webhook.scheme", "event.webhook.url", "event.webhook.scheme"}
)
_SCHEDULE = re.compile(r"([1-9][0-9]*)(s|m|h)")
_MIN_SCHEDULE_SECONDS = 60
EVENTS_KIND = "rw.events.v1"
OBJECTS_KIND = "rw.objects.v1"
# A trigger field path that is a template: `{{inputs.<name>}}` (the name of an auth-method input).
_FIELD_PATH_INPUT = re.compile(r"\{\{inputs\.([A-Za-z0-9]+)\}\}")
_AGENT_NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
MAX_AGENT_NAME = 63
# `{{params.<name>}}` in an agent template's agent.md / subscriptions.yaml.
_PARAM = re.compile(r"\{\{\s*params\.([A-Za-z0-9_-]+)\s*\}\}")
# Any `{{params.` left after substitution is a reference `_PARAM` cannot read (`{{params.a.b}}`,
# `{{ params.a | x }}`): it would reach the platform unchecked.
_PARAM_LEFT = re.compile(r"\{\{\s*params\.[^}]*\}?\}?")
# What a param is replaced by to validate a template: the connection placeholder is a slug that
# a subscription's `trigger` must start with; the others fit any scalar position.
_CONNECTION_PLACEHOLDER = "connection-placeholder"
_CONNECTION_PROBE = "connection-reference-probe"
_PARAM_PLACEHOLDER = {"int": "1", "bool": "true"}


def validate_entries(
    entries: Iterable[TreeEntry],
    *,
    dependencies: Mapping[str, CompiledDependency] | None = None,
) -> list[Diagnostic]:
    """`validate_tree(load_entries(entries), dependencies=dependencies)`."""
    return validate_tree(load_entries(entries), dependencies=dependencies)


def validate_tree(
    tree: PluginTree, *, dependencies: Mapping[str, CompiledDependency] | None = None
) -> list[Diagnostic]:
    """Every finding for `tree`: the loader's diagnostics, then schema violations
    and the semantic checks above. Errors and warnings alike.

    `dependencies` maps a `requires`/`extends` plugin name to its compiled connector
    (see deps.load_dependency); a supplied one is checked like the plugin's own."""
    if not tree.connectors or len(tree.connectors) == 1:
        return _Validator(tree, dependencies or {}).run()
    out = []
    seen = set()
    first = next(iter(sorted(tree.connectors)))
    # Assign every item to exactly one context. External and unresolved bindings
    # still get all structural checks, without treating vendor source as local.
    groups = {name: {"skills": {}, "units": {}} for name in tree.connectors}
    groups[None] = {"skills": {}, "units": {}}
    for kind, units in (("skills", tree.skills), ("units", tree.units)):
        for key, unit in units.items():
            binding = bound_connector(tree, unit)
            context = binding if binding in tree.connectors else first if binding is None else None
            groups[context][kind][key] = unit
    for name in [*sorted(tree.connectors), None]:
        if name is None and not any(groups[name].values()):
            continue
        projection = replace(
            tree,
            connector=tree.connectors.get(name),
            connector_sources=tree.sources_by_connector.get(name, {}),
            entry_point_files=tree.entry_points_by_connector.get(name, {}),
            connector_dir=f"connectors/{name}" if name is not None else None,
            skills=groups[name]["skills"],
            units=groups[name]["units"],
        )
        validator = _Validator(projection, dependencies or {})
        validator.template_task_names = {
            f"{unit.name}/{task['name']}"
            for unit in (*tree.skills.values(), *tree.units.values())
            for task in _sequence((unit.tasks or {}).get("tasks"))
            if isinstance(task, dict) and isinstance(task.get("name"), str)
        }
        for diagnostic in validator.run():
            key = (diagnostic.code, diagnostic.file, diagnostic.path, diagnostic.message)
            if key not in seen:
                seen.add(key)
                out.append(diagnostic)
    return out


def _pointer(*parts: object) -> str:
    return "".join("/" + str(p).replace("~", "~0").replace("/", "~1") for p in parts)


def _mapping(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _sequence(value: Any) -> list:
    return value if isinstance(value, list) else []


def _resolve(base: str, ref: str) -> str | None:
    """`ref` (a path relative to the directory `base`, "" or ending in "/") as a
    tree-relative path, or None when it leaves that directory."""
    normal = posixpath.normpath(ref)
    if normal.startswith(("/", "..")) or normal == ".":
        return None
    return base + normal


class _Validator:
    def __init__(self, tree: PluginTree, dependencies: Mapping[str, CompiledDependency]) -> None:
        self.tree = tree
        # every folder that holds tasks: the skills and, in the v2 layout, the units
        self.units: dict[str, SkillTree] = {**tree.units, **tree.skills}
        self.out: list[Diagnostic] = list(tree.diagnostics)
        self.plugin = tree.plugin
        self.connector = tree.connector
        self.sources = tree.connector_sources
        self._event_specs: dict[str, EventSpec] | None = None
        # Files whose content did not load: their documents are not checked again.
        self.broken = {
            d.file for d in tree.diagnostics if d.code in (E_YAML, E_SKILL_MD_MISSING) and d.file
        }
        connector = _mapping(self.connector)
        platform = connector.get("platform")
        self.platform = platform if isinstance(platform, str) else None
        self.own_types = set(_mapping(connector.get("types")))
        self.own_credentials = set(_mapping(connector.get("credentialTypes")))
        plugin = _mapping(self.plugin)
        requires, extends = _mapping(plugin.get("requires")), _mapping(plugin.get("extends"))
        self.external = set(requires) | set(extends)
        self.dependencies = dependencies
        # The supplied dependency of each external platform (a plugin is named after its
        # platform; a dependency whose connector says otherwise answers to both).
        self.dependency_for: dict[str, CompiledDependency] = {}
        for name, dep in dependencies.items():
            if name not in self.external:
                continue
            if dep.connectors:
                for connector_name in dep.connectors:
                    self.dependency_for.setdefault(
                        connector_name, dep.for_connector(connector_name)
                    )
            elif dep.connector is not None:
                self.dependency_for.setdefault(dep.platform, dep)
        # A resolved dependency authorizes its exports, never an invented alias
        # named after the owner plugin. Unsupplied requirements remain unchecked.
        self.external.difference_update(dependencies)
        if tree.connectors:
            from .deps import CompiledDependency

            for connector_name, definition in tree.connectors.items():
                permission_schema = None
                ref = _mapping(definition.get("permissions")).get("schema")
                source = tree.sources_by_connector.get(connector_name, {}).get("permissions")
                if isinstance(ref, str) and isinstance(source, str):
                    path = _resolve(source.rpartition("/")[0] + "/", ref)
                    if path is not None and path in tree.files:
                        try:
                            permission_schema = json.loads(tree.files[path].decode("utf-8"))
                        except (ValueError, UnicodeError):
                            pass  # The connector declaration reports invalid schema files.
                self.dependency_for[connector_name] = CompiledDependency(
                    name=plugin.get("name", "workspace"),
                    version=plugin.get("version", "0.0.0"),
                    connector=definition,
                    permission_schema=permission_schema,
                )
        self.external.update(self.dependency_for)
        self.dependency_pointer = {
            **{name: _pointer("extends", name) for name in extends},
            **{name: _pointer("requires", name) for name in requires},
        }
        self.dependency_validators: dict[tuple[str, str], Any] = {}
        discovery = _mapping(_mapping(connector.get("entryPoints")).get("discovery"))
        task = discovery.get("task")
        self.discovery_tasks = {task} if isinstance(task, str) else set()
        for path, data in tree.files.items():
            if not path.startswith("discovery/") or not path.endswith("/discovery.yaml"):
                continue
            try:
                declaration = load_yaml(data.decode("utf-8"))
            except (yaml.YAMLError, ValueError, UnicodeError):
                continue  # The loader reports broken declarations.
            if not isinstance(declaration, Mapping):
                continue
            binding, task_name = declaration.get("connector"), declaration.get("task")
            if (
                isinstance(binding, str)
                and isinstance(task_name, str)
                and (
                    self.plugin is None
                    or binding in self.dependency_for
                    or binding in self.external
                )
            ):
                folder = path.split("/")[1]
                self.discovery_tasks.add(f"discovery-{folder}/{task_name}")

        # A plugin.yaml or connector file that did not load leaves the platform
        # and its types unknown: type and credential checks would only cascade.
        self.types_unknowable = (
            "plugin.yaml" in self.broken
            or any(f in self.broken for f in CONNECTOR_FILES)
            or any(
                f.startswith(("connectors/", "discovery/")) and f.rpartition("/")[2] in _V2_DECLARED
                for f in self.broken
            )
        )
        self.permission_validator: Any = None
        self.seen: set[tuple] = set()
        self.template_task_names: set[str] | None = None

    # -- output ---------------------------------------------------------------

    def add(self, code: str, file: str | None, path: str | None, message: str) -> None:
        severity = "warning" if code.startswith("W_") else "error"
        key = (code, file, path, message)
        if key in self.seen:
            return
        self.seen.add(key)
        self.out.append(
            Diagnostic(code=code, severity=severity, file=file, path=path, message=message)
        )

    def schema(self, name: str, doc: Any, file: str, *, file_of=None) -> None:
        for violation in validate(name, doc):
            where = file_of(violation.path) if file_of else file
            self.add(E_SCHEMA, where, violation.path, violation.message)

    def check_patterns(self, file: str, pointer: str, schema: Any) -> int:
        """E_SCHEMA_PATTERN / E_SCHEMA_REF for what RE2 cannot run in the plugin-authored
        `schema` found at `pointer` of `file`; how many there were."""
        found = 0
        for where, kind, message in iter_schema_problems(schema):
            code = E_SCHEMA_PATTERN if kind == "pattern" else E_SCHEMA_REF
            self.add(code, file, pointer + where, message)
            found += 1
        return found

    def check_param_patterns(self, file: str, pointer: str, spec: Any) -> None:
        """An input's or a setting's `pattern`, and an inline object `schema`."""
        spec = _mapping(spec)
        if "pattern" in spec:
            self.check_patterns(file, pointer, {"pattern": spec["pattern"]})
        if isinstance(spec.get("schema"), dict):
            self.check_patterns(file, pointer + "/schema", spec["schema"])

    # -- driver -----------------------------------------------------------------

    def run(self) -> list[Diagnostic]:
        tree = self.tree
        self.check_plugin()
        self.check_dependencies()
        self.check_connector()
        for name in sorted(tree.skills):
            self.check_binding(tree.skills[name])
            self.check_skill(name)
        for name in sorted(tree.units):
            self.check_binding(tree.units[name])
            self.check_unit(name)
        self.check_collection("rules", tree.rules, "rule-frontmatter")
        self.check_collection("knowledge", tree.knowledge, "knowledge-frontmatter")
        self.check_rule_budget()
        self.check_events()
        self.out.extend(validate_conversations(tree))
        self.out.extend(validate_notifications(tree))
        self.check_agents()
        self.check_connections()
        return self.out

    def check_binding(self, unit: SkillTree) -> None:
        """A declared connector must be owned or authorized through a required plugin.

        Workspace references are resolved by the platform; their item still goes
        through the same schema, script and task checks here.
        """
        binding = bound_connector(self.tree, unit)
        if self.plugin is None or binding is None or binding in self.external:
            return
        if binding == self.platform:
            return
        self.add(
            "E_UNKNOWN_CONNECTOR",
            unit.base + "tasks.yaml",
            "/connector",
            f"connector {binding!r} is not owned or exported by a required plugin",
        )

    # -- plugin.yaml ----------------------------------------------------------

    def check_plugin(self) -> None:
        if self.plugin is not None:
            self.schema("plugin", self.plugin, "plugin.yaml")
            return
        if "plugin.yaml" in self.broken:
            return
        only_workspace = all(path.startswith(_WORKSPACE_HEADS) for path in self.tree.files)
        if not only_workspace:
            self.add(
                E_PLUGIN_MISSING,
                "plugin.yaml",
                None,
                "a plugin needs a plugin.yaml (only a workspace tree of skills, connectors, "
                "discovery and events has none)",
            )

    def check_dependencies(self) -> None:
        """E_REQUIRES_RANGE for a supplied dependency outside its range;
        W_DEPENDENCY_UNUSED for one the plugin does not require or extend."""
        if self.plugin is None:
            return
        ranges = {**_mapping(self.plugin.get("extends")), **_mapping(self.plugin.get("requires"))}
        ranges.pop("platform", None)  # a CalVer range for papi features, not a plugin
        for name, dep in sorted(self.dependencies.items()):
            if name not in ranges:
                self.add(
                    W_DEPENDENCY_UNUSED,
                    "plugin.yaml",
                    None,
                    f"dependency {name!r} is supplied but this plugin neither requires "
                    "nor extends it",
                )
                continue
            wanted = ranges[name]
            try:
                fits = satisfies(dep.version, wanted)
            except ValueError as exc:
                self.add(
                    E_REQUIRES_RANGE,
                    "plugin.yaml",
                    self.dependency_pointer[name],
                    f"cannot check {name}@{dep.version} against {wanted!r}: {exc}",
                )
                continue
            if not fits:
                self.add(
                    E_REQUIRES_RANGE,
                    "plugin.yaml",
                    self.dependency_pointer[name],
                    f"{name}@{dep.version} does not satisfy the required range {wanted!r}",
                )

    # -- connector ------------------------------------------------------------

    def connector_file(self, pointer: str) -> str:
        first = pointer.lstrip("/").split("/", 1)[0].replace("~1", "/").replace("~0", "~")
        if first in self.sources:
            return self.sources[first]
        return _DEFAULT_CONNECTOR_FILE

    def key_file(self, key: str) -> str:
        return self.sources.get(key, _DEFAULT_CONNECTOR_FILE)

    def check_connector(self) -> None:
        if self.connector is None:
            return
        self.schema(
            "connector",
            self.connector,
            _DEFAULT_CONNECTOR_FILE,
            file_of=self.connector_file,
        )
        self.check_type_chains()
        self.check_facets()
        self.check_auth_scripts()
        self.check_setup()
        self.check_triggers()
        self.check_non_secret()
        self.load_permission_validator()
        self.check_entry_points()
        self.check_principal_schema()

    def check_principal_schema(self) -> None:
        principal = _mapping(self.connector.get("principal"))
        ref = principal.get("schema")
        if not isinstance(ref, str):
            return
        path = self.connector_path("principal", ref)
        file = self.key_file("principal")
        if path is None or path not in self.tree.files:
            self.add(
                "E_PRINCIPAL_SCHEMA_MISSING",
                file,
                "/principal/schema",
                f"principal schema {ref!r} is not a file of the connector",
            )
            return
        self.check_json_object(file, "/principal/schema", path)

    def check_type_chains(self) -> None:
        types = self.connector.get("types")
        if not isinstance(types, dict) or not types:
            return
        file = self.key_file("types")
        roots = [n for n, d in types.items() if isinstance(d, dict) and d.get("root") is True]
        if self.tree.layout == "v2":
            for n in roots:
                if n != "connection":  # `connection` is the synthesised root
                    self.add(
                        W_ROOT_DEPRECATED,
                        file,
                        _pointer("types", n, "root"),
                        f"type {n!r}: `root: true` is deprecated (D160): the root is the "
                        "synthesised `connection` type; drop it and the root type",
                    )
        external_parent = False
        for name, definition in types.items():
            if not isinstance(definition, dict) or definition.get("root") is True:
                continue
            parent = definition.get("parent")
            if not isinstance(parent, str):
                continue
            where = _pointer("types", name, "parent")
            seen = {name}
            current = parent
            while True:
                platform, slash, bare = current.partition("/")
                if slash:
                    if platform == self.platform:
                        current = bare
                        continue
                    if platform in self.external:
                        external_parent = True
                        owner = self.dependency_for.get(platform)
                        if owner is not None and bare not in owner.types():
                            self.add(
                                E_TYPE_CHAIN,
                                file,
                                where,
                                f"type {name!r}: parent {parent!r} is not declared by "
                                f"{owner.name}/{owner.platform}",
                            )
                    else:
                        self.add(
                            E_UNKNOWN_PLATFORM,
                            file,
                            where,
                            f"type {name!r}: parent {parent!r} is of platform {platform!r}, "
                            "which is neither this connector nor in requires/extends",
                        )
                    break
                if current in seen:
                    self.add(E_TYPE_CHAIN, file, where, f"type {name!r}: parent chain is a cycle")
                    break
                target = types.get(current)
                if not isinstance(target, dict):
                    self.add(
                        E_TYPE_CHAIN,
                        file,
                        where,
                        f"type {name!r}: parent {current!r} is not a type of this connector",
                    )
                    break
                if target.get("root") is True:
                    break
                seen.add(current)
                following = target.get("parent")
                if not isinstance(following, str):
                    break
                current = following
        if len(roots) > 1:
            self.add(
                E_TYPE_CHAIN,
                file,
                _pointer("types"),
                f"exactly one root type is required, found {len(roots)}: {', '.join(roots)}",
            )
        elif not roots and not external_parent:
            self.add(
                E_TYPE_CHAIN,
                file,
                _pointer("types"),
                "exactly one root type is required, found none",
            )

    def check_facets(self) -> None:
        file = self.key_file("facets")
        for i, facet in enumerate(_sequence(self.connector.get("facets"))):
            ref = _mapping(facet).get("schema")
            if not isinstance(ref, str):
                continue
            where = _pointer("facets", i, "schema")
            path = self.connector_path("facets", ref)
            if path not in self.tree.files:
                self.add(
                    E_FACET_SCHEMA_MISSING,
                    file,
                    where,
                    f"facet schema {ref!r} is not a file under {self.under('facets')}",
                )
            else:
                self.check_json_object(file, where, path)

    def check_auth_scripts(self) -> None:
        file = self.key_file("authMethods")
        for name, method in _mapping(self.connector.get("authMethods")).items():
            ref = _mapping(method).get("script")
            if self.tree.layout == "v2" and self.tree.connector_dir:
                # the fold made it the plugin-root path; it must be a file of the connector's auth/
                under = f"{self.tree.connector_dir}/auth/"
                if isinstance(ref, str) and not (ref.startswith(under) and ref in self.tree.files):
                    self.add(
                        E_AUTH_SCRIPT_MISSING,
                        file,
                        _pointer("authMethods", name, "script"),
                        f"auth script {ref!r} is not a file under {under}",
                    )
                continue
            if (
                isinstance(ref, str)
                and self.connector_path("authMethods", ref) not in self.tree.files
            ):
                self.add(
                    E_AUTH_SCRIPT_MISSING,
                    file,
                    _pointer("authMethods", name, "script"),
                    f"auth script {ref!r} is not a file under {self.under('authMethods')}",
                )

    # -- setup steps and triggers ------------------------------------------------

    def task_names(self) -> set[str]:
        """`<skill>/<task>` of every task of this plugin whose tasks.yaml loaded."""
        names = set()
        for skill_name, skill in self.units.items():
            if f"{skill.base}tasks.yaml" in self.broken:
                continue
            for task in _sequence(_mapping(skill.tasks).get("tasks")):
                if isinstance(task, dict) and isinstance(task.get("name"), str):
                    names.add(f"{skill_name}/{task['name']}")
        return names

    def check_setup(self) -> None:
        file = self.key_file("authMethods")
        for name, method in _mapping(self.connector.get("authMethods")).items():
            method = _mapping(method)
            steps = _sequence(_mapping(method.get("setup")).get("steps"))
            inputs = {k: _mapping(v) for k, v in _mapping(method.get("inputs")).items()}
            self.check_steps(file, _pointer("authMethods", name, "setup", "steps"), steps, inputs)

    def all_auth_inputs(self) -> dict[str, dict]:
        found: dict[str, dict] = {}
        for method in _mapping(self.connector.get("authMethods")).values():
            for k, v in _mapping(_mapping(method).get("inputs")).items():
                found.setdefault(k, _mapping(v))
        return found

    def check_steps(
        self, file: str, base: str, steps: list, inputs: dict[str, dict], *, trigger=False
    ) -> None:
        """The rules of INTERFACE 1.3-1.4 for one ordered list of steps. `inputs` are the
        names `inputs.<x>` may use (a trigger has none of its own: any auth method's)."""
        earlier: dict[str, str] = {}  # id -> type of the steps before this one
        options: dict[str, set] = {}  # id -> option values of an earlier fixed-list choose
        verify_seen = False
        for i, step in enumerate(steps):
            if not isinstance(step, dict):
                continue
            where, kind, step_id = f"{base}/{i}", step.get("type"), step.get("id")
            if isinstance(step_id, str) and step_id in earlier:
                self.add(E_SETUP_STEP, file, f"{where}/id", f"duplicate step id {step_id!r}")
            when = _mapping(step.get("when"))
            ref = when.get("step")
            if isinstance(ref, str) and earlier.get(ref) not in ("choose", "secret"):
                why = (
                    "is not an earlier step"
                    if ref not in earlier
                    else f"is a {earlier[ref]} step, not a choose or secret step"
                )
                self.add(
                    E_SETUP_STEP,
                    file,
                    f"{where}/when/step",
                    f"when.step {ref!r} {why}; it must name an earlier choose or secret step",
                )
            elif isinstance(ref, str) and ref in options:
                self.check_when_values(file, f"{where}/when", when, ref, options[ref])
            if kind == "verify":
                if verify_seen:
                    self.add(E_SETUP_STEP, file, where, "a verify step may appear at most once")
                verify_seen = True
            if kind == "input":
                for j, name in enumerate(_sequence(step.get("inputs"))):
                    if name not in inputs:
                        self.add(
                            E_SETUP_STEP,
                            file,
                            f"{where}/inputs/{j}",
                            f"{name!r} is not an input of this auth method",
                        )
                    elif inputs[name].get("derived") is True:
                        self.add(
                            E_SETUP_STEP,
                            file,
                            f"{where}/inputs/{j}",
                            f"input {name!r} is derived, so it cannot be asked for",
                        )
            if kind == "secret":
                self.check_secret_store(file, where, step, trigger=trigger)
            chosen = {k for k, v in earlier.items() if v == "choose"}
            self.check_step_templates(file, where, step, chosen, inputs, trigger=trigger)
            if isinstance(step_id, str) and step_id not in earlier:
                earlier[step_id] = kind if isinstance(kind, str) else ""
                if kind == "choose" and isinstance(step.get("options"), list):
                    options[step_id] = {
                        o.get("value") for o in step["options"] if isinstance(o, dict)
                    }

    def check_when_values(self, file: str, where: str, when: dict, ref: str, values: set) -> None:
        """`when.equals` / `when.in` against the options of a fixed-list choose step (an
        `optionsFrom` step's values are only known at setup time, so it is not checked)."""
        found = [("equals", when.get("equals"))]
        found += [(f"in/{k}", v) for k, v in enumerate(_sequence(when.get("in")))]
        for at, value in found:
            if isinstance(value, str) and value not in values:
                self.add(
                    E_SETUP_STEP,
                    file,
                    f"{where}/{at}",
                    f"{value!r} is not an option of choose step {ref!r} "
                    f"(options: {', '.join(sorted(map(str, values)))})",
                )

    def check_secret_store(self, file: str, where: str, step: dict, *, trigger: bool) -> None:
        store = step.get("store")
        if not trigger:
            if store is not None:
                self.add(
                    E_SETUP_STEP,
                    file,
                    f"{where}/store",
                    "store: event-edge is only allowed under triggers (a trigger's secret steps)",
                )
            return
        if store != "event-edge":
            self.add(
                E_SETUP_STEP,
                file,
                f"{where}/store",
                "a secret step of a trigger must set store: event-edge",
            )
        keys = step.get("keys")
        if not isinstance(keys, list) or len(keys) != 1:
            self.add(
                E_SETUP_STEP,
                file,
                f"{where}/keys",
                "a secret step of a trigger has exactly one entry in keys",
            )

    def check_step_templates(
        self, file: str, where: str, step: dict, earlier: set[str], inputs, *, trigger: bool
    ) -> None:
        fields: list[tuple[str, Any]] = [
            (key, step.get(key)) for key in ("title", "actor", "instructions", "confirm")
        ]
        for j, command in enumerate(_sequence(step.get("commands"))):
            for key in ("title", "template"):
                fields.append((f"commands/{j}/{key}", _mapping(command).get(key)))
        for field, text in fields:
            if not isinstance(text, str) or "{{" not in text:
                continue
            if "{{{" in text:
                self.add(
                    E_SETUP_TEMPLATE,
                    file,
                    f"{where}/{field}",
                    "{{{ is not allowed; a variable is written {{ path }}",
                )
                continue
            # Only an unclosed `{{` is an error: a lone `}}` is plain text (a JSON
            # argument in a command, `-p '{"a":{"b":"{{ x }}"}}'`, ends in one).
            if "{{" in _TEMPLATE.sub("", text):
                self.add(
                    E_SETUP_TEMPLATE,
                    file,
                    f"{where}/{field}",
                    "an unclosed {{; a variable is written {{ path }}",
                )
            for match in _TEMPLATE.finditer(text):
                problem = self.template_problem(match.group(1), earlier, inputs, trigger)
                if problem:
                    self.add(E_SETUP_TEMPLATE, file, f"{where}/{field}", problem)

    @staticmethod
    def template_problem(inner: str, chosen: set[str], inputs, trigger: bool) -> str | None:
        """`chosen` are the ids of the earlier choose steps, the only ones with answers."""
        path = inner.strip(" ")
        if path.strip() != path:
            return f"{{{{{inner}}}}}: only spaces may pad a variable (no tabs or newlines)"
        if not _TEMPLATE_PATH.fullmatch(path):
            return f"{{{{{path}}}}} is not a variable (no filters or blocks, only {{{{ path }}}})"
        root, _, rest = path.partition(".")
        if root == "inputs" and rest:
            if rest not in inputs:
                return f"{{{{{path}}}}}: {rest!r} is not a declared input"
            return None
        if root == "answers" and rest:
            if rest not in chosen:
                return (
                    f"{{{{{path}}}}}: {rest!r} is not an earlier choose step of this setup "
                    "(only a choose step has an answer; use secret.kind / secret.ref for a secret)"
                )
            return None
        if path in _TEMPLATE_FIXED:
            return None
        if path in _TEMPLATE_TRIGGER_ONLY:
            if trigger:
                return None
            return f"{{{{{path}}}}} is only available in an event's (or trigger's) webhook setup"
        return f"{{{{{path}}}}} is not a known template variable"

    # -- events (D165) ------------------------------------------------------------

    def event_folders(self) -> dict[str, dict[str, bytes]]:
        """`events/<name>/` of the tree: folder name -> its files by folder-relative path."""
        folders: dict[str, dict[str, bytes]] = {}
        for path, data in self.tree.files.items():
            parts = path.split("/", 2)
            if parts[0] == "events" and len(parts) == 3:
                folders.setdefault(parts[1], {})[parts[2]] = data
        return folders

    def event_specs(self) -> dict[str, EventSpec]:
        """Folder name -> the `EventSpec` of each `events/<n>/` whose event.yaml loads."""
        if self._event_specs is None:
            self._event_specs = {}
            for folder, files in sorted(self.event_folders().items()):
                spec, _ = load_event_files(files)
                if spec is not None:
                    self._event_specs[folder] = spec
        return self._event_specs

    def event_names(self) -> set[str]:
        """The names the plugin's `events/<n>/event.yaml` files declare."""
        return {spec.name for spec in self.event_specs().values()}

    def event_connectors(self) -> tuple[set[str], str] | None:
        """The connector names an event may declare, and how to say so; None skips the check.
        `connectors/<n>/` folders when there are any, else the legacy connector's `platform`
        (the name papi keys its connector by)."""
        folders = {
            parts[1]
            for parts in (path.split("/", 2) for path in self.tree.files)
            if parts[0] == "connectors" and len(parts) == 3
        }
        if folders:
            return folders, f"one of the plugin's connectors/ folders {sorted(folders)}"
        platform = _mapping(self.connector).get("platform")
        if isinstance(platform, str) and platform:
            return {platform}, f"the connector's platform {platform!r}"
        return None

    def check_events(self) -> None:
        """Each `events/<n>/`: event.yaml against its schema (E_EVENT), the source tasks exist in
        the folder's tasks.yaml (E_EVENT_TASK_UNKNOWN) and fit their fixed contracts
        (E_EVENT_CONTRACT), the payloadSchema is a JSON object file (E_EVENT_SCHEMA_MISSING); the
        connector is the plugin's and the name is not taken by another event or trigger (E_EVENT,
        as papi's loader)."""
        connectors = self.event_connectors()
        triggers = _mapping(self.connector.get("triggers")) if self.connector else {}
        named: dict[str, str] = {}
        for folder, files in sorted(self.event_folders().items()):
            base = f"events/{folder}/"
            if base + EVENT_FILE in self.broken:
                continue
            spec, problems = load_event_files(files)
            for p in problems:
                if base + p.file in self.broken:  # a broken tasks.yaml: the loader said E_YAML
                    continue
                self.add(p.code, base + p.file, p.path or None, p.message)
            if spec is None:
                continue
            if connectors is not None and spec.connector.root not in connectors[0]:
                self.add(
                    E_EVENT,
                    base + EVENT_FILE,
                    "/connector",
                    f"connector {spec.connector.root!r} must be {connectors[1]}",
                )
            if spec.name in triggers:
                self.add(
                    E_EVENT,
                    base + EVENT_FILE,
                    "/name",
                    f"event {spec.name!r} is also a trigger of connector.yaml",
                )
            elif spec.name in named:
                self.add(
                    E_EVENT,
                    base + EVENT_FILE,
                    "/name",
                    f"event {spec.name!r} is also defined in events/{named[spec.name]}/",
                )
            named.setdefault(spec.name, folder)
            ref = spec.payloadSchema.root if spec.payloadSchema is not None else None
            target = _resolve(base, ref) if ref else None
            if target in self.tree.files:
                self.check_json_object(base + EVENT_FILE, "/payloadSchema", target)
            hook = spec.sources.webhook
            if hook is not None and hook.setup is not None:
                steps = [s.model_dump(mode="json", exclude_none=True) for s in hook.setup.steps]
                self.check_steps(
                    base + EVENT_FILE,
                    "/sources/webhook/setup/steps",
                    steps,
                    self.all_auth_inputs() if self.connector else {},
                    trigger=True,
                )

    def check_triggers(self) -> None:
        file = self.key_file("triggers")
        tasks = self.task_names()
        auth_inputs = self.all_auth_inputs()
        for name, trigger in _mapping(self.connector.get("triggers")).items():
            trigger = _mapping(trigger)
            base = _pointer("triggers", name)
            deliveries = _sequence(trigger.get("deliveries"))
            for key in ("poll", "refetch", "parse"):
                ref = trigger.get(key)
                if isinstance(ref, str) and ref not in tasks and self.tasks_loaded(ref):
                    self.add(
                        E_TRIGGER_TASK_UNKNOWN,
                        file,
                        f"{base}/{key}",
                        f"trigger {name!r} {key} names task {ref!r}, which this plugin lacks",
                    )
                elif isinstance(ref, str) and ref in tasks:
                    self.check_events_output(file, f"{base}/{key}", name, key, ref)
            self.check_event_source(file, base, name, trigger, deliveries, auth_inputs)
            if "schedule" in deliveries:
                self.check_schedule(file, base, name, trigger)
            webhook = trigger.get("webhook")
            if "webhook" in deliveries and not isinstance(webhook, dict):
                self.add(
                    E_TRIGGER,
                    file,
                    f"{base}/webhook",
                    f"trigger {name!r} delivers by webhook, so it needs a webhook block",
                )
            if (
                isinstance(webhook, dict)
                and isinstance(trigger.get("deliveries"), list)
                and "webhook" not in deliveries
            ):
                self.add(
                    E_TRIGGER,
                    file,
                    f"{base}/webhook",
                    f"trigger {name!r} has a webhook block but deliveries lacks webhook",
                )
            scheme = _mapping(_mapping(webhook).get("scheme"))
            if "timestampField" in scheme and "timestampHeader" in scheme:
                self.add(
                    E_TRIGGER,
                    file,
                    f"{base}/webhook/scheme/timestampHeader",
                    "timestampField and timestampHeader are mutually exclusive",
                )
            steps = _sequence(_mapping(trigger.get("setup")).get("steps"))
            self.check_steps(file, f"{base}/setup/steps", steps, auth_inputs, trigger=True)
            stored = [
                s
                for s in steps
                if isinstance(s, dict)
                and s.get("type") == "secret"
                and s.get("store") == "event-edge"
            ]
            secret_mode = _mapping(webhook).get("secret")
            if secret_mode == "generated" and stored:
                self.add(
                    E_TRIGGER,
                    file,
                    f"{base}/webhook/secret",
                    f"trigger {name!r} has webhook.secret: generated, so its setup takes no "
                    f"secret step with store: event-edge (found {len(stored)})",
                )
            if secret_mode == "provided":
                if len(stored) != 1:
                    self.add(
                        E_TRIGGER,
                        file,
                        f"{base}/webhook/secret",
                        f"trigger {name!r} has webhook.secret: provided, so its setup needs "
                        f"exactly one secret step with store: event-edge (found {len(stored)})",
                    )

    def check_event_source(
        self, file: str, base: str, name: str, trigger: dict, deliveries: list, auth_inputs: dict
    ) -> None:
        """`updates`, `parse`, `fieldPaths` and `payloadSchema` of one trigger, and where a
        webhook delivery gets its envelopes (INTERFACE 3)."""
        updates = trigger.get("updates")
        if isinstance(updates, str):
            if updates == name:
                self.add(
                    E_TRIGGER,
                    file,
                    f"{base}/updates",
                    f"trigger {name!r} updates itself; updates names another trigger",
                )
            elif updates not in _mapping(self.connector.get("triggers")):
                self.add(
                    E_TRIGGER,
                    file,
                    f"{base}/updates",
                    f"trigger {name!r} updates {updates!r}, not a trigger of this connector",
                )
        by_webhook = "webhook" in deliveries
        for key in ("parse", "fieldPaths"):
            if key in trigger and isinstance(trigger.get("deliveries"), list) and not by_webhook:
                self.add(
                    E_TRIGGER,
                    file,
                    f"{base}/{key}",
                    f"trigger {name!r} has {key}, which reads a webhook body, but deliveries "
                    "lacks webhook",
                )
        if by_webhook and not any(k in trigger for k in ("refetch", "parse", "fieldPaths")):
            self.add(
                E_TRIGGER,
                file,
                base,
                f"trigger {name!r} delivers by webhook, so it needs refetch, parse or "
                "fieldPaths to turn a delivery into events",
            )
        paths = _mapping(trigger.get("fieldPaths"))
        for key, value in paths.items():
            if key == "match":
                for match_key, item in _mapping(value).items():
                    self.check_field_path(
                        file, f"{base}/fieldPaths/match/{match_key}", item, auth_inputs
                    )
            else:
                self.check_field_path(file, f"{base}/fieldPaths/{key}", value, auth_inputs)
        ref = trigger.get("payloadSchema")
        if isinstance(ref, str):
            where = f"{base}/payloadSchema"
            path = self.connector_path("triggers", ref)
            if path is None or path not in self.tree.files:
                self.add(
                    E_TRIGGER_SCHEMA_MISSING,
                    file,
                    where,
                    f"payload schema {ref!r} is not a file under {self.under('triggers')}",
                )
            else:
                self.check_json_object(file, where, path)

    def check_field_path(self, file: str, where: str, value: Any, auth_inputs: dict) -> None:
        match = _FIELD_PATH_INPUT.fullmatch(value) if isinstance(value, str) else None
        if match and match.group(1) not in auth_inputs:
            self.add(
                E_TRIGGER,
                file,
                where,
                f"{value} names {match.group(1)!r}, which no auth method declares as an input",
            )

    def find_task(self, ref: str) -> dict | None:
        skill_name, _, task_name = ref.partition("/")
        skill = self.units.get(skill_name)
        for task in _sequence(_mapping(skill.tasks if skill else None).get("tasks")):
            if isinstance(task, dict) and task.get("name") == task_name:
                return task
        return None

    def check_events_output(self, file: str, where: str, name: str, key: str, ref: str) -> None:
        """A trigger's poll, refetch and parse tasks return rw.events.v1 (D144). Tasks written
        before the kind existed return the envelopes through a plain `schema:` output named
        `events`, and a refetch may return the record itself: both are warnings."""
        task = self.find_task(ref)
        if task is None:
            return
        outputs = _mapping(task.get("outputs"))
        if any(_mapping(spec).get("kind") == EVENTS_KIND for spec in outputs.values()):
            return
        plain = isinstance(_mapping(outputs.get("events")).get("schema"), str)
        if key == "refetch" or plain:
            self.add(
                W_TRIGGER_EVENTS_OUTPUT,
                file,
                where,
                f"trigger {name!r} {key} task {ref!r} has no output of kind {EVENTS_KIND}"
                + (" (its `events` output has a plain schema)" if plain else ""),
            )
        else:
            self.add(
                E_TRIGGER,
                file,
                where,
                f"trigger {name!r} {key} task {ref!r} must declare an output of kind {EVENTS_KIND}",
            )

    def tasks_loaded(self, ref: str) -> bool:
        """False when the skill `ref` names has a tasks.yaml that failed to load."""
        unit = self.units.get(ref.partition("/")[0])
        return unit is None or f"{unit.base}tasks.yaml" not in self.broken

    def check_schedule(self, file: str, base: str, name: str, trigger: dict) -> None:
        schedule = trigger.get("schedule")
        match = _SCHEDULE.fullmatch(schedule) if isinstance(schedule, str) else None
        if schedule is None:
            self.add(
                E_TRIGGER,
                file,
                f"{base}/schedule",
                f"trigger {name!r} delivers by schedule, so it needs a schedule",
            )
        elif match:
            seconds = int(match.group(1)) * {"s": 1, "m": 60, "h": 3600}[match.group(2)]
            if seconds < _MIN_SCHEDULE_SECONDS:
                self.add(
                    E_TRIGGER,
                    file,
                    f"{base}/schedule",
                    f"schedule {schedule!r} is under {_MIN_SCHEDULE_SECONDS}s",
                )
        if "poll" not in trigger:
            self.add(
                E_TRIGGER,
                file,
                f"{base}/poll",
                f"trigger {name!r} delivers by schedule, so it needs a poll task",
            )

    def check_non_secret(self) -> None:
        file = self.key_file("credentialTypes")
        for name, ctype in _mapping(self.connector.get("credentialTypes")).items():
            materialize = _mapping(_mapping(ctype).get("materialize"))
            env, non_secret = materialize.get("env"), materialize.get("nonSecret")
            if not isinstance(env, list) or not isinstance(non_secret, list):
                continue  # not the list form: the schema reports it
            for i, var in enumerate(non_secret):
                if var not in env:
                    self.add(
                        E_NON_SECRET_UNKNOWN,
                        file,
                        _pointer("credentialTypes", name, "materialize", "nonSecret", i),
                        f"nonSecret {var!r} is not in the credential type's materialize.env",
                    )

    def check_json_object(self, file: str, where: str, path: str) -> None:
        """`path` must be a JSON object; it is a plugin-authored schema, so its patterns
        are checked too (reported against the schema file itself)."""
        try:
            doc = json.loads(self.tree.files[path].decode("utf-8"))
        except ValueError:
            doc = None
        if not isinstance(doc, dict):
            self.add(E_SCHEMA_FILE_INVALID, file, where, f"{path} is not a JSON object")
            return
        self.check_patterns(path, "", doc)

    def connector_path(self, key: str, ref: str) -> str | None:
        """`ref`, a file ref of the top-level connector `key`, as a tree path: relative to the
        folder of the file that key came from (connector/, or a v2 connector/discovery folder)."""
        source = self.sources.get(key, _DEFAULT_CONNECTOR_FILE)
        return _resolve(source.rpartition("/")[0] + "/", ref)

    def under(self, key: str) -> str:
        return self.sources.get(key, _DEFAULT_CONNECTOR_FILE).rpartition("/")[0] + "/"

    def load_permission_validator(self) -> None:
        ref = _mapping(self.connector.get("permissions")).get("schema")
        if not isinstance(ref, str):
            return
        file, where = self.key_file("permissions"), _pointer("permissions", "schema")
        path = self.connector_path("permissions", ref)
        if path is None or path not in self.tree.files:
            self.add(
                E_PERMISSION_SCHEMA,
                file,
                where,
                f"permission schema {ref!r} is not a file under {self.under('permissions')}",
            )
            return
        try:
            schema = json.loads(self.tree.files[path].decode("utf-8"))
        except ValueError as exc:
            self.add(E_PERMISSION_SCHEMA, file, where, f"{path} is not a valid JSON Schema: {exc}")
            return
        if self.check_patterns(path, "", schema):
            return  # no point evaluating task permissions against it
        try:
            validator = validator_for_plugin_schema(schema)
            validator.check_schema(schema, format_checker=validator.format_checker)
        except jsonschema_exceptions.SchemaError as exc:
            self.add(
                E_PERMISSION_SCHEMA,
                file,
                where,
                f"{path} is not a valid JSON Schema: {exc.message}",
            )
            return
        self.permission_validator = validator

    def check_entry_points(self) -> None:
        for kind, entry in _mapping(self.connector.get("entryPoints")).items():
            file = self.tree.entry_point_files.get(kind) or self.key_file("entryPoints")
            ref = _mapping(entry).get("task")
            if not isinstance(ref, str):
                continue
            skill_name, _, task_name = ref.partition("/")
            skill = self.units.get(skill_name)
            if skill is not None and f"{skill.base}tasks.yaml" in self.broken:
                continue
            names = {
                t.get("name")
                for t in _sequence(_mapping(skill.tasks if skill else None).get("tasks"))
                if isinstance(t, dict)
            }
            if task_name not in names:
                self.add(
                    E_ENTRY_POINT_UNKNOWN,
                    file,
                    _pointer("entryPoints", kind, "task"),
                    f"entry point {kind!r} names task {ref!r}, which this plugin does not have",
                )

    # -- skills -----------------------------------------------------------------

    def check_skill(self, name: str) -> None:
        skill = self.tree.skills[name]
        md = f"skills/{name}/SKILL.md"
        if md not in self.broken:
            self.schema("skill-frontmatter", skill.frontmatter, md)
            declared = skill.frontmatter.get("name")
            if isinstance(declared, str) and declared != name:
                self.add(
                    E_SKILL_NAME_MISMATCH,
                    md,
                    "/name",
                    f"name {declared!r} must equal the skill folder {name!r}",
                )
            runwhen = _mapping(skill.frontmatter.get("runwhen"))
            if self.tree.layout == "v2" and "role" in runwhen:
                self.add(
                    W_ROLE_DEPRECATED,
                    md,
                    "/runwhen/role",
                    "runwhen.role is ignored in the v2 layout: the folder a task is in "
                    "(connectors/, discovery/, events/, skills/) gives it its role",
                )
            applies = _mapping(runwhen.get("appliesTo"))
            self.check_types(md, "/runwhen/appliesTo/types", applies.get("types"))
            lines = len(skill.body.splitlines())
            if lines > MAX_SKILL_BODY_LINES:
                self.add(
                    E_SKILL_BODY_TOO_LONG,
                    md,
                    None,
                    f"SKILL.md body is {lines} lines; the limit is {MAX_SKILL_BODY_LINES}",
                )
        if name in self.tree.units:
            self.add(
                E_UNIT_NAME_CLASH,
                md,
                None,
                f"skill {name!r} has the name of a v2 folder ({self.tree.units[name].dir}/); "
                "their task refs would be the same",
            )
        if skill.tasks is not None:
            self.check_tasks(name, skill)
        self.check_tests_not_read(name, skill)

    def check_unit(self, name: str) -> None:
        """A v2 connector, discovery or event folder: its tasks.yaml, like a skill's."""
        unit = self.tree.units[name]
        if unit.tasks is not None:
            self.check_tasks(name, unit)
        self.check_tests_not_read(name, unit)

    def check_tests_not_read(self, name: str, skill) -> None:
        for path, data in sorted(skill.files.items()):
            if not path.startswith(("scripts/", "lib/")) or not path.endswith((".py", ".sh")):
                continue
            if _TESTS_PATH.search(data.decode("utf-8", "replace")):
                self.add(
                    W_SCRIPT_READS_TESTS,
                    f"{skill.base}{path}",
                    None,
                    "tests/ are not packaged; a script must not read them at run time",
                )

    def check_types(self, file: str, pointer: str, types: Any) -> None:
        for i, ref in enumerate(_sequence(types)):
            if not isinstance(ref, str) or not ref:
                continue
            # D160: a bare `<platform>` is an alias for `<platform>/connection`
            platform, _, type_name = ref.partition("/") if "/" in ref else (ref, "/", "connection")
            where = f"{pointer}/{i}"
            if self.types_unknowable:
                continue
            if self.plugin is None:
                self.add(
                    W_TYPE_UNCHECKED,
                    file,
                    where,
                    f"type {ref!r} is not checked: there is no plugin.yaml, "
                    "so no connector to check it against",
                )
            elif platform == self.platform:
                if type_name not in self.own_types:
                    self.add(
                        E_UNKNOWN_TYPE,
                        file,
                        where,
                        f"type {ref!r} is not declared by this plugin's connector",
                    )
            elif platform in self.external:
                dep = self.dependency_for.get(platform)
                if dep is None:
                    self.add(
                        W_TYPE_UNCHECKED,
                        file,
                        where,
                        f"type {ref!r} belongs to {platform!r}, a required or extended "
                        "connector; not checked",
                    )
                elif type_name not in dep.types():
                    self.add(
                        E_UNKNOWN_TYPE,
                        file,
                        where,
                        f"type {ref!r} is not declared by the connector of "
                        f"{dep.name}@{dep.version}",
                    )
            else:
                self.add(
                    E_UNKNOWN_PLATFORM,
                    file,
                    where,
                    f"type {ref!r}: platform {platform!r} is neither this plugin's connector "
                    "nor in requires/extends",
                )

    def check_tasks(self, skill_name: str, skill) -> None:
        file = f"{skill.base}tasks.yaml"
        tasks_doc = skill.tasks
        self.schema("tasks", tasks_doc, file)
        defaults = _mapping(tasks_doc.get("defaults"))
        for setting, spec in _mapping(tasks_doc.get("settings")).items():
            self.check_param_patterns(file, _pointer("settings", setting), spec)
        seen_names: set[str] = set()
        for i, task in enumerate(_sequence(tasks_doc.get("tasks"))):
            if not isinstance(task, dict):
                continue
            name = task.get("name")
            if isinstance(name, str):
                if name in seen_names:
                    self.add(
                        E_TASK_NAME_DUPLICATE,
                        file,
                        _pointer("tasks", i, "name"),
                        f"task name {name!r} is used twice in {file}",
                    )
                seen_names.add(name)
            self.check_script(skill_name, skill, file, i, task)
            for setting, spec in _mapping(task.get("settings")).items():
                self.check_param_patterns(file, _pointer("tasks", i, "settings", setting), spec)
            self.check_outputs(skill_name, skill, file, i, task)
            self.check_inputs(skill_name, skill, file, i, task)
            self.check_creates(file, i, task)
            self.check_explore(file, i, task)
            ref = f"{skill_name}/{name}" if isinstance(name, str) else None
            credentials = self.check_credentials(file, i, task, defaults, ref)
            self.check_permissions(file, i, task, credentials)

    def check_script(self, skill_name, skill, file, i, task) -> None:
        script = task.get("script")
        if not isinstance(script, str):
            return
        resolved = _resolve("", script)
        if resolved is None or not resolved.startswith("scripts/") or resolved not in skill.files:
            self.add(
                E_SCRIPT_MISSING,
                file,
                _pointer("tasks", i, "script"),
                f"script {script!r} is not a file under {skill.base}scripts/",
            )

    def check_outputs(self, skill_name, skill, file, i, task) -> None:
        for out_name, spec in _mapping(task.get("outputs")).items():
            value = _mapping(spec).get("schema")
            if not isinstance(value, str):
                continue
            where = _pointer("tasks", i, "outputs", out_name, "schema")
            if value.startswith("./"):
                resolved = _resolve("", value)
                if resolved is None or not _OUTPUT_SCHEMA_FILE.fullmatch(resolved):
                    self.add(
                        E_SCHEMA_FILE_NAME,
                        file,
                        where,
                        f"output schema file {value!r} must be named schemas/<name>.v<N>.json",
                    )
                if resolved is None or resolved not in skill.files:
                    self.add(
                        E_OUTPUT_SCHEMA_MISSING,
                        file,
                        where,
                        f"output schema {value!r} is not a file of skill {skill_name!r}",
                    )
                else:
                    self.check_json_object(file, where, f"{skill.base}{resolved}")
            else:
                self.check_notation(file, where, value)

    def check_creates(self, file: str, i: int, task: dict) -> None:
        """`creates` is for a write task, which should return the objects it made (D147)."""
        if not task.get("creates"):
            return
        where = _pointer("tasks", i, "creates")
        if task.get("readOnly") is True:
            self.add(
                E_TASK_CREATES_READONLY,
                file,
                where,
                f"task {task.get('name')!r} is readOnly: true, so it creates nothing; "
                "creates is for a write task",
            )
        has_objects = any(
            name == "objects" and _mapping(spec).get("kind") == OBJECTS_KIND
            for name, spec in _mapping(task.get("outputs")).items()
        )
        if not has_objects:
            self.add(
                W_TASK_CREATES_OBJECTS,
                file,
                where,
                f"task {task.get('name')!r} declares creates but no output `objects` "
                f"of kind {OBJECTS_KIND}",
            )

    def check_explore(self, file: str, i: int, task: dict) -> None:
        """`explore: true` marks the agent's fallback task, which must not write."""
        if task.get("explore") is True and task.get("readOnly") is not True:
            self.add(
                E_TASK_EXPLORE_READONLY,
                file,
                _pointer("tasks", i, "explore"),
                f"task {task.get('name')!r} has explore: true, so it must be readOnly: true",
            )

    def check_notation(self, file: str, where: str, value: str) -> None:
        try:
            compiled = compile_schema_notation(value)
        except SchemaNotationError as exc:
            self.add(E_SCHEMA_NOTATION, file, where, f"compact schema does not compile: {exc}")
            return
        self.check_patterns(file, where, compiled)

    def check_inputs(self, skill_name, skill, file, i, task) -> None:
        """An input's `pattern`; an object input's `schema`: an inline mapping, a
        `./schemas/...` file or compact notation."""
        for in_name, spec in _mapping(task.get("inputs")).items():
            self.check_param_patterns(file, _pointer("tasks", i, "inputs", in_name), spec)
            value = _mapping(spec).get("schema")
            if not isinstance(value, str):
                continue
            where = _pointer("tasks", i, "inputs", in_name, "schema")
            if value.startswith("./"):
                resolved = _resolve("", value)
                if resolved is None or resolved not in skill.files:
                    self.add(
                        E_INPUT_SCHEMA_MISSING,
                        file,
                        where,
                        f"input schema {value!r} is not a file of skill {skill_name!r}",
                    )
                else:
                    self.check_json_object(file, where, f"{skill.base}{resolved}")
            else:
                self.check_notation(file, where, value)

    # -- credentials and permissions -----------------------------------------------

    @staticmethod
    def credential_types(value: Any) -> list[tuple[str, str]]:
        """(type, pointer suffix) for a credentials value: a name, or a list of
        names and {type, vars}."""
        if isinstance(value, str):
            return [(value, "")]
        found = []
        for j, item in enumerate(_sequence(value)):
            ctype = item if isinstance(item, str) else _mapping(item).get("type")
            if isinstance(ctype, str):
                found.append((ctype, f"/{j}"))
        return found

    def check_credentials(self, file, i, task, defaults, ref) -> list[str]:
        if "credentials" in task:
            declared = self.credential_types(task["credentials"])
            base = _pointer("tasks", i, "credentials")
        else:
            declared = self.credential_types(defaults.get("credentials"))
            base = _pointer("defaults", "credentials")
        for ctype, suffix in declared:
            self.check_credential(ctype, file, base + suffix, ref)
        return [ctype for ctype, _ in declared]

    def check_credential(self, ctype: str, file: str, where: str, task_ref: str | None) -> None:
        platform = ctype.partition("/")[0]
        if self.types_unknowable and ctype != "runwhen/sync":
            return
        if ctype == "runwhen/sync":
            if task_ref is None or task_ref not in self.discovery_tasks:
                self.add(
                    E_CREDENTIAL_TYPE_UNKNOWN,
                    file,
                    where,
                    "runwhen/sync is platform-minted and allowed only on the connector's "
                    "discovery entry-point task",
                )
        elif platform == "generic" or ctype in self.own_credentials:
            return
        elif platform == self.platform:
            self.add(
                E_CREDENTIAL_TYPE_UNKNOWN,
                file,
                where,
                f"credential type {ctype!r} is not declared by this plugin's connector",
            )
        elif self.plugin is None or platform in self.external:
            dep = self.dependency_for.get(platform)
            if dep is None:
                self.add(
                    W_TYPE_UNCHECKED,
                    file,
                    where,
                    f"credential type {ctype!r} belongs to another connector; not checked",
                )
            elif ctype not in dep.credential_types():
                self.add(
                    E_CREDENTIAL_TYPE_UNKNOWN,
                    file,
                    where,
                    f"credential type {ctype!r} is not declared by the connector of "
                    f"{dep.name}@{dep.version}",
                )
        else:
            self.add(
                E_CREDENTIAL_TYPE_UNKNOWN,
                file,
                where,
                f"credential type {ctype!r}: platform {platform!r} is neither this plugin's "
                "connector, generic, nor in requires/extends",
            )

    def dependency_validator(self, dep: CompiledDependency) -> Any:
        """The validator of `dep`'s permission schema, or None when it has none or the
        schema is unusable (reported once, against the plugin.yaml entry naming it)."""
        identity = (dep.name, dep.platform)
        if identity in self.dependency_validators:
            return self.dependency_validators[identity]
        validator = None
        schema = dep.permission_schema
        where = self.dependency_pointer.get(dep.name, _pointer("requires", dep.name))
        if isinstance(schema, dict) and not self.check_patterns("plugin.yaml", where, schema):
            try:
                validator = validator_for_plugin_schema(schema)
                validator.check_schema(schema, format_checker=validator.format_checker)
            except jsonschema_exceptions.SchemaError as exc:
                validator = None
                self.add(
                    E_PERMISSION_SCHEMA,
                    "plugin.yaml",
                    where,
                    f"the permission schema of {dep.name}@{dep.version} is not a valid "
                    f"JSON Schema: {exc.message}",
                )
        self.dependency_validators[identity] = validator
        return validator

    def check_permissions(self, file, i, task, credentials: list[str]) -> None:
        validators: list[tuple[Any, str]] = []
        own = any(
            c in self.own_credentials or c.partition("/")[0] == self.platform for c in credentials
        )
        if own and self.permission_validator is not None:
            validators.append((self.permission_validator, "the connector's"))
        if not own:  # a task relies on the required connector that owns its credential
            owners = {}
            for ctype in credentials:
                dep = self.dependency_for.get(ctype.partition("/")[0])
                if dep is not None:
                    owners[(dep.name, dep.platform)] = dep
            for dep in owners.values():
                validator = self.dependency_validator(dep)
                if validator is not None:
                    validators.append((validator, f"the {dep.name}/{dep.platform} connector's"))
        for j, rule in enumerate(_sequence(task.get("permissions"))):
            for validator, owner in validators:
                self.check_permission_rule(file, i, j, rule, validator, owner)

    def check_permission_rule(self, file, i, j, rule, validator, owner: str) -> None:
        try:
            errors = sorted(validator.iter_errors(rule), key=lambda e: list(e.absolute_path))
        except Exception as exc:  # noqa: BLE001 - an unresolvable $ref in author JSON
            self.add(
                E_PERMISSION_SCHEMA,
                file,
                _pointer("tasks", i, "permissions", j),
                f"cannot evaluate the permission schema: {exc}",
            )
            return
        for err in errors:
            self.add(
                E_PERMISSION_SCHEMA,
                file,
                _pointer("tasks", i, "permissions", j, *err.absolute_path),
                f"fails {owner} permission schema: {err.message}",
            )

    # -- rules, knowledge, connections ---------------------------------------------

    def check_collection(self, directory: str, items: dict, schema_name: str) -> None:
        for stem, (frontmatter, _body) in sorted(items.items()):
            file = f"{directory}/{stem}.md"
            if file in self.broken:
                continue
            self.schema(schema_name, frontmatter, file)
            declared = frontmatter.get("name")
            if isinstance(declared, str) and declared != stem:
                self.add(
                    E_FILE_NAME_MISMATCH,
                    file,
                    "/name",
                    f"name {declared!r} must equal the file name {stem!r}",
                )
            if directory == "knowledge":
                applies = _mapping(frontmatter.get("appliesTo"))
                self.check_types(file, "/appliesTo/types", applies.get("types"))

    def check_rule_budget(self) -> None:
        rules = self.tree.rules
        if len(rules) > MAX_RULES:
            self.add(
                E_RULE_BUDGET,
                "rules/",
                None,
                f"{len(rules)} rules; a plugin has at most {MAX_RULES}",
            )
        for stem, (_fm, body) in sorted(rules.items()):
            words = len(body.split())
            if words > MAX_RULE_WORDS:
                self.add(
                    E_RULE_BUDGET,
                    f"rules/{stem}.md",
                    None,
                    f"rule body is {words} words; the limit is {MAX_RULE_WORDS}",
                )

    # -- agent templates -----------------------------------------------------------------

    def check_agents(self) -> None:
        for name in sorted(self.tree.agents):
            self.check_agent(name)

    def check_agent(self, name: str) -> None:
        agent = self.tree.agents[name]
        base = agent.base
        if not _AGENT_NAME.fullmatch(name) or len(name) > MAX_AGENT_NAME:
            self.add(
                E_AGENT_TEMPLATE,
                base,
                None,
                f"agent template name {name!r} must be lowercase words joined by '-' "
                f"({MAX_AGENT_NAME} characters at most)",
            )
        for fname in AGENT_FILES:
            if fname not in agent.files:
                self.add(
                    E_AGENT_TEMPLATE,
                    base + fname,
                    None,
                    f"agent template {name!r} is missing {fname}",
                )
        declared = self.check_agent_params(base + "params.yaml", agent.files.get("params.yaml"))
        if "agent.md" in agent.files:
            self.check_agent_md(base + "agent.md", agent.files["agent.md"], declared)
        if "subscriptions.yaml" in agent.files:
            self.check_agent_subscriptions(
                base + "subscriptions.yaml", agent.files["subscriptions.yaml"], declared
            )

    def check_agent_params(self, file: str, data: bytes | None) -> dict[str, dict] | None:
        """params.yaml against its schema and the rules it cannot express; the declared
        `{name: declaration}`, or None when missing or unreadable (then no
        `{{params.*}}` reference can be checked)."""
        if data is None:
            return None
        try:
            doc = load_yaml(data.decode("utf-8"))
        except (yaml.YAMLError, ValueError, RecursionError) as exc:
            self.add(E_YAML, file, None, f"not valid YAML 1.2: {exc}")
            return None
        self.schema("agent-template-params", doc, file)
        declared: dict[str, dict] = {}
        for i, param in enumerate(_sequence(_mapping(doc).get("params"))):
            param = _mapping(param)
            pname = param.get("name")
            if isinstance(pname, str):
                if pname in declared:
                    self.add(
                        E_AGENT_TEMPLATE_PARAM,
                        file,
                        _pointer("params", i, "name"),
                        f"duplicate param {pname!r}",
                    )
                declared[pname] = param
            self.check_task_ref(
                E_AGENT_TEMPLATE_REF,
                file,
                _pointer("params", i, "values_from"),
                param.get("values_from"),
            )
        for i, row in enumerate(_sequence(_mapping(doc).get("approvals"))):
            self.check_task_ref(
                E_AGENT_TEMPLATE_REF,
                file,
                _pointer("approvals", i, "task"),
                _mapping(row).get("task"),
            )
        return declared

    def check_task_ref(self, code: str, file: str, where: str, ref: Any) -> None:
        """`ref` is `<skill>/<task>`, or `<plugin>:<skill>/<task>`: when it names this plugin,
        the task must exist (another plugin's, and the workspace's, are not visible here)."""
        if not isinstance(ref, str) or self.plugin is None:
            return
        plugin_name, colon, local = ref.rpartition(":")
        if colon and plugin_name != _mapping(self.plugin).get("name"):
            return
        known = (
            self.template_task_names if self.template_task_names is not None else self.task_names()
        )
        if local not in known and self.tasks_loaded(local):
            self.add(code, file, where, f"{ref!r} is not a task of this plugin")

    def connection_placeholders(
        self, text: str, declared: dict[str, dict] | None
    ) -> dict[str, str]:
        """Short slot identities whose prefix never occurs literally in the authored file."""
        nonce = 0
        while (prefix := f"{_CONNECTION_PLACEHOLDER}-{nonce}-") in text:
            nonce += 1
        return {
            name: f"{prefix}{i}"
            for i, (name, param) in enumerate((declared or {}).items())
            if param.get("type") == "connection"
        }

    def substitute(
        self,
        file: str,
        text: str,
        declared: dict[str, dict] | None,
        *,
        connections: dict[str, str] | None = None,
    ) -> str:
        """`text` with each `{{params.<x>}}` replaced by a placeholder fit for its type; an
        undeclared name is E_AGENT_TEMPLATE_PARAM (when the params are known)."""

        if connections is None:
            connections = self.connection_placeholders(text, declared)

        def fill(match: re.Match) -> str:
            param = (declared or {}).get(match.group(1))
            kind = _mapping(param).get("type")
            kind = kind if isinstance(kind, str) else ""
            if declared is not None and param is None:
                self.add(
                    E_AGENT_TEMPLATE_PARAM,
                    file,
                    None,
                    f"{{{{params.{match.group(1)}}}}} is not a declared param",
                )
            if kind == "connection":
                return connections[match.group(1)]
            return _PARAM_PLACEHOLDER.get(kind or "", "value")

        out = _PARAM.sub(fill, text)
        for left in _PARAM_LEFT.finditer(out):
            self.add(
                E_AGENT_TEMPLATE_PARAM,
                file,
                None,
                f"{left.group(0)!r} is not a param reference; write {{{{params.<name>}}}}",
            )
        return out

    def check_agent_md(self, file: str, data: bytes, declared: dict[str, dict] | None) -> None:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            self.add(E_YAML, file, None, "not valid UTF-8")
            return
        try:
            frontmatter, _body = split_frontmatter(self.substitute(file, text, declared))
        except (yaml.YAMLError, ValueError, RecursionError) as exc:
            self.add(E_YAML, file, None, f"not valid YAML 1.2 frontmatter: {exc}")
            return
        self.schema("agent-frontmatter", frontmatter, file)
        self.check_model_tiers(file, frontmatter)
        for field in ("writes", "writes_require_approval", "writes_without_approval"):
            for i, ref in enumerate(_sequence(frontmatter.get(field))):
                self.check_task_ref(E_AGENT_TEMPLATE_REF, file, _pointer(field, i), ref)

    def check_model_tiers(self, file: str, frontmatter: object) -> None:
        """A `models` value that is one lowercase word is a tier and must be a platform tier;
        anything else is a model id."""
        models = _mapping(_mapping(frontmatter).get("models"))
        values = [(("models", "primary"), models.get("primary"))]
        values.append((("models", "helpers"), models.get("helpers")))
        for path, value in values:
            if not isinstance(value, str) or not _TIER_WORD.fullmatch(value):
                continue
            if value in MODEL_TIERS:
                continue
            hint = _TIER_HINTS.get(value)
            self.add(
                E_MODEL_TIER,
                file,
                _pointer(*path),
                f"unknown model tier {value!r}; the tiers are {' | '.join(MODEL_TIERS)} "
                "(any other value is taken as a model id)"
                + (f"; use {hint!r} instead of {value!r}" if hint else ""),
            )

    def check_agent_subscriptions(
        self, file: str, data: bytes, declared: dict[str, dict] | None
    ) -> None:
        try:
            authored = data.decode("utf-8")
            placeholders = self.connection_placeholders(authored, declared)
            text = self.substitute(file, authored, declared)
            doc = load_yaml(text)
            # A second substitution proves provenance after YAML unescapes scalars:
            # actual slot references change, while authored literal sentinels do not.
            probe = load_yaml(
                self.substitute(
                    file,
                    authored,
                    declared,
                    connections={name: _CONNECTION_PROBE for name in placeholders},
                )
            )
        except (yaml.YAMLError, ValueError, RecursionError) as exc:
            self.add(E_YAML, file, None, f"not valid YAML 1.2: {exc}")
            return
        self.schema("agent-subscriptions", doc, file)
        plugin_name = _mapping(self.plugin).get("name", self.platform)
        requires = _mapping(_mapping(self.plugin).get("requires"))
        searched = [plugin_name, *sorted(requires)]
        # Keep the connector on every event: identical event names in different plugins
        # must not make a subscription valid for the wrong connection slot.
        events = [
            (spec.name, spec.connector.root, set(spec.matchFields or {}))
            for spec in self.event_specs().values()
        ]
        for owner, wanted in requires.items():
            dependency = self.dependencies.get(owner)
            if dependency is None or dependency.name != owner:
                continue
            try:
                compatible = satisfies(dependency.version, wanted)
            except ValueError:
                compatible = False  # check_dependencies reports the invalid range.
            if not compatible:
                continue
            for block in dependency.events.values():
                event = _mapping(_mapping(block).get("event"))
                events.append(
                    (event.get("name"), event.get("connector"), set(event.get("matchFields") or {}))
                )
        connectors = self.tree.connectors or {self.platform: self.connector}
        legacy = {
            (connector, name)
            for connector, definition in connectors.items()
            for name in _mapping(_mapping(definition).get("triggers"))
        }
        slots = {
            placeholders[name]: param.get("plugin", plugin_name)
            for name, param in (declared or {}).items()
            if param.get("type") == "connection"
            and isinstance(param.get("plugin", plugin_name), str)
        }
        for i, item in enumerate(_sequence(doc)):
            item = _mapping(item)
            flt = item.get("filter")
            if isinstance(flt, dict):
                self.check_task_ref(
                    E_AGENT_TEMPLATE_REF, file, _pointer(i, "filter", "task"), flt.get("task")
                )
            else:
                self.check_task_ref(E_AGENT_TEMPLATE_REF, file, _pointer(i, "filter"), flt)
            key = "event" if "event" in item else "trigger"
            ref = item.get(key)
            if not isinstance(ref, str):
                continue
            where = _pointer(i, key)
            connection, _, trigger_type = ref.partition("/")
            probe_items = _sequence(probe)
            probe_item = _mapping(probe_items[i]) if i < len(probe_items) else {}
            if (
                connection not in slots
                or probe_item.get(key) != f"{_CONNECTION_PROBE}/{trigger_type}"
            ):
                self.add(
                    E_AGENT_TEMPLATE_TRIGGER,
                    file,
                    where,
                    f"trigger {ref!r} must be {{{{params.<connection param>}}}}/<trigger type>, "
                    "with a template connection param as the connection",
                )
                continue
            connector = slots[connection]
            matching = [
                fields
                for name, binding, fields in events
                if name == trigger_type and binding == connector
            ]
            if not matching and (connector, trigger_type) not in legacy:
                self.add(
                    E_AGENT_TEMPLATE_TRIGGER,
                    file,
                    where,
                    f"event {trigger_type!r} for connector {connector!r} was not found in "
                    f"plugins {searched!r}; required plugin event definitions must be supplied "
                    "at a compatible version",
                )
            elif matching:
                declared_fields = matching[0]
                for field in _mapping(item.get("match")):
                    if field not in declared_fields:
                        self.add(
                            E_AGENT_TEMPLATE_TRIGGER,
                            file,
                            _pointer(i, "match", field),
                            f"match key {field!r} is not a matchFields name of event "
                            f"{trigger_type!r} {sorted(declared_fields)}",
                        )

    def check_connections(self) -> None:
        data = self.tree.files.get("connections.yaml")
        if data is None:
            return
        try:
            doc = load_yaml(data.decode("utf-8"))
        except (yaml.YAMLError, ValueError, RecursionError) as exc:
            self.add(E_YAML, "connections.yaml", None, f"not valid YAML 1.2: {exc}")
            return
        self.schema("connections-file", doc, "connections.yaml")
