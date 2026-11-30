"""Validate a loaded plugin tree: every document against its contracts-v1 schema,
then the rules a schema cannot express (CONTRACTS.md "Plugin format").

`validate_tree(tree)` returns the loader's diagnostics first, then:

Schema
- E_SCHEMA -- a document breaks its schema; `file` is the document's file (for the
  merged integration, the file the offending top-level key came from) and `path`
  the JSON pointer into the document.

Semantic (errors unless noted)
- E_PLUGIN_MISSING -- no plugin.yaml in a tree that is more than workspace skills.
- E_SKILL_NAME_MISMATCH / E_FILE_NAME_MISMATCH -- frontmatter `name` differs from
  the skill folder / the rule or knowledge file stem.
- E_TASK_NAME_DUPLICATE -- two tasks of one skill share a name.
- E_SCRIPT_MISSING -- a task's `script` is not a file under the skill's scripts/.
- E_OUTPUT_SCHEMA_MISSING / E_SCHEMA_FILE_NAME / E_SCHEMA_NOTATION -- an output's
  `./schemas/...` file is absent, not named `schemas/<name>.v<N>.json`, or its
  compact notation does not compile.
- E_ENTRY_POINT_UNKNOWN -- an integration entry point names a task this plugin
  does not have.
- E_UNKNOWN_TYPE -- an `appliesTo` type of this plugin's own platform that its
  `types` do not declare. W_TYPE_UNCHECKED (warning) -- a type or credential type
  of a `requires`/`extends` platform, which cannot be checked without the other
  integration (a workspace skill, with no plugin.yaml, is unchecked throughout) --
  unless the caller supplies that integration as a dependency (`--with`), in which
  case it is checked exactly like the plugin's own: an unknown type is E_UNKNOWN_TYPE.
  E_UNKNOWN_PLATFORM -- a platform that is neither this integration's nor named in
  `requires`/`extends`.
- E_REQUIRES_RANGE -- a supplied dependency whose version is outside the
  `requires`/`extends` range (npm-style; `requires.platform` is not a dependency).
  W_DEPENDENCY_UNUSED (warning) -- a supplied dependency the plugin neither requires
  nor extends.
- E_CREDENTIAL_TYPE_UNKNOWN -- a credential type this integration does not
  declare (`generic/*` is always known; `runwhen/sync` only on the integration's
  discovery entry-point task).
- E_PERMISSION_SCHEMA -- a task permission fails the integration's own permission
  schema, or that schema cannot be loaded. Only tasks that use one of this
  integration's credential types are checked; the others are checked against the
  permission schema of the supplied dependency that owns their credential type, and
  otherwise rely on a required
  integration (INT-2 adds that lookup).
- E_TYPE_CHAIN -- an integration type whose parent chain does not end at the one
  root (unknown parent, cycle), or the integration does not have exactly one root.
  An integration that `extends` another may have none: its types chain to a
  qualified parent of the extended platform.
- E_FACET_SCHEMA_MISSING / E_AUTH_SCRIPT_MISSING -- a facet `schema` or an auth
  method `script` is not a file under integration/.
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
- E_TRIGGER_TASK_UNKNOWN -- a trigger's `poll` or `refetch` names a task this plugin
  does not have. E_TRIGGER -- a trigger breaks a rule of its own: a schedule delivery
  without a schedule (at least 60s) and a poll task, a webhook delivery without a
  webhook block, a webhook block without a webhook delivery, `webhook.secret: provided`
  without exactly one event-edge secret step, `webhook.secret: generated` with one, or
  both `timestampField` and `timestampHeader`.
- E_SKILL_BODY_TOO_LONG -- a SKILL.md body is over 500 lines.
- W_SCRIPT_READS_TESTS (warning) -- a .py or .sh file under a skill's scripts/ or lib/
  mentions a `tests/` path; a skill's tests/ are not packaged, so a script must not read
  them at run time.
- E_RULE_BUDGET -- more than 10 rules, or a rule body over 80 words (whitespace-
  separated tokens).
"""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any

import yaml
from jsonschema import exceptions as jsonschema_exceptions

from ..contracts import TreeEntry, load_yaml, validate, validator_for_plugin_schema
from ..contracts.plugin_schema import iter_schema_problems
from ..custom.diagnostics import Diagnostic
from ..custom.schema_notation import SchemaNotationError, compile_schema_notation
from .semver import satisfies
from .tree import E_SKILL_MD_MISSING, E_YAML, INTEGRATION_FILES, PluginTree, load_entries

E_SCHEMA = "E_SCHEMA"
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
W_DEPENDENCY_UNUSED = "W_DEPENDENCY_UNUSED"
W_SCRIPT_READS_TESTS = "W_SCRIPT_READS_TESTS"

if TYPE_CHECKING:
    from .deps import CompiledDependency

MAX_RULES = 10
MAX_RULE_WORDS = 80
MAX_SKILL_BODY_LINES = 500

_OUTPUT_SCHEMA_FILE = re.compile(r"schemas/[^/]+\.v[0-9]+\.json")
_TESTS_PATH = re.compile(r"\btests/")
_DEFAULT_INTEGRATION_FILE = "integration/integration.yaml"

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
_TEMPLATE_TRIGGER_ONLY = frozenset({"trigger.webhook.url", "trigger.webhook.scheme"})
_SCHEDULE = re.compile(r"([1-9][0-9]*)(s|m|h)")
_MIN_SCHEDULE_SECONDS = 60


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

    `dependencies` maps a `requires`/`extends` plugin name to its compiled integration
    (see deps.load_dependency); a supplied one is checked like the plugin's own."""
    return _Validator(tree, dependencies or {}).run()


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
        self.out: list[Diagnostic] = list(tree.diagnostics)
        self.plugin = tree.plugin
        self.integration = tree.integration
        self.sources = tree.integration_sources
        # Files whose content did not load: their documents are not checked again.
        self.broken = {
            d.file for d in tree.diagnostics if d.code in (E_YAML, E_SKILL_MD_MISSING) and d.file
        }
        integration = _mapping(self.integration)
        platform = integration.get("platform")
        self.platform = platform if isinstance(platform, str) else None
        self.own_types = set(_mapping(integration.get("types")))
        self.own_credentials = set(_mapping(integration.get("credentialTypes")))
        plugin = _mapping(self.plugin)
        requires, extends = _mapping(plugin.get("requires")), _mapping(plugin.get("extends"))
        self.external = set(requires) | set(extends)
        self.dependencies = dependencies
        # The supplied dependency of each external platform (a plugin is named after its
        # platform; a dependency whose integration says otherwise answers to both).
        self.dependency_for: dict[str, CompiledDependency] = {}
        for name, dep in dependencies.items():
            if name in self.external:
                self.dependency_for.setdefault(name, dep)
                self.dependency_for.setdefault(dep.platform, dep)
        self.dependency_pointer = {
            **{name: _pointer("extends", name) for name in extends},
            **{name: _pointer("requires", name) for name in requires},
        }
        self.dependency_validators: dict[str, Any] = {}
        discovery = _mapping(_mapping(integration.get("entryPoints")).get("discovery"))
        task = discovery.get("task")
        self.discovery_task = task if isinstance(task, str) else None
        # A plugin.yaml or integration file that did not load leaves the platform
        # and its types unknown: type and credential checks would only cascade.
        self.types_unknowable = "plugin.yaml" in self.broken or any(
            f in self.broken for f in INTEGRATION_FILES
        )
        self.permission_validator: Any = None
        self.seen: set[tuple] = set()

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
        self.check_integration()
        for name in sorted(tree.skills):
            self.check_skill(name)
        self.check_collection("rules", tree.rules, "rule-frontmatter")
        self.check_collection("knowledge", tree.knowledge, "knowledge-frontmatter")
        self.check_rule_budget()
        self.check_connections()
        return self.out

    # -- plugin.yaml ----------------------------------------------------------

    def check_plugin(self) -> None:
        if self.plugin is not None:
            self.schema("plugin", self.plugin, "plugin.yaml")
            return
        if "plugin.yaml" in self.broken:
            return
        only_skills = all(path.startswith("skills/") for path in self.tree.files)
        if not only_skills:
            self.add(
                E_PLUGIN_MISSING,
                "plugin.yaml",
                None,
                "a plugin needs a plugin.yaml (only a workspace skill tree has none)",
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

    # -- integration ------------------------------------------------------------

    def integration_file(self, pointer: str) -> str:
        first = pointer.lstrip("/").split("/", 1)[0].replace("~1", "/").replace("~0", "~")
        if first in self.sources:
            return self.sources[first]
        return _DEFAULT_INTEGRATION_FILE

    def key_file(self, key: str) -> str:
        return self.sources.get(key, _DEFAULT_INTEGRATION_FILE)

    def check_integration(self) -> None:
        if self.integration is None:
            return
        self.schema(
            "integration",
            self.integration,
            _DEFAULT_INTEGRATION_FILE,
            file_of=self.integration_file,
        )
        self.check_type_chains()
        self.check_facets()
        self.check_auth_scripts()
        self.check_setup()
        self.check_triggers()
        self.check_non_secret()
        self.load_permission_validator()
        self.check_entry_points()

    def check_type_chains(self) -> None:
        types = self.integration.get("types")
        if not isinstance(types, dict) or not types:
            return
        file = self.key_file("types")
        roots = [n for n, d in types.items() if isinstance(d, dict) and d.get("root") is True]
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
                    else:
                        self.add(
                            E_UNKNOWN_PLATFORM,
                            file,
                            where,
                            f"type {name!r}: parent {parent!r} is of platform {platform!r}, "
                            "which is neither this integration nor in requires/extends",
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
                        f"type {name!r}: parent {current!r} is not a type of this integration",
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
        for i, facet in enumerate(_sequence(self.integration.get("facets"))):
            ref = _mapping(facet).get("schema")
            if not isinstance(ref, str):
                continue
            where = _pointer("facets", i, "schema")
            path = self.integration_path(ref)
            if path not in self.tree.files:
                self.add(
                    E_FACET_SCHEMA_MISSING,
                    file,
                    where,
                    f"facet schema {ref!r} is not a file under integration/",
                )
            else:
                self.check_json_object(file, where, path)

    def check_auth_scripts(self) -> None:
        file = self.key_file("authMethods")
        for name, method in _mapping(self.integration.get("authMethods")).items():
            ref = _mapping(method).get("script")
            if isinstance(ref, str) and self.integration_path(ref) not in self.tree.files:
                self.add(
                    E_AUTH_SCRIPT_MISSING,
                    file,
                    _pointer("authMethods", name, "script"),
                    f"auth script {ref!r} is not a file under integration/",
                )

    # -- setup steps and triggers ------------------------------------------------

    def task_names(self) -> set[str]:
        """`<skill>/<task>` of every task of this plugin whose tasks.yaml loaded."""
        names = set()
        for skill_name, skill in self.tree.skills.items():
            if f"skills/{skill_name}/tasks.yaml" in self.broken:
                continue
            for task in _sequence(_mapping(skill.tasks).get("tasks")):
                if isinstance(task, dict) and isinstance(task.get("name"), str):
                    names.add(f"{skill_name}/{task['name']}")
        return names

    def check_setup(self) -> None:
        file = self.key_file("authMethods")
        for name, method in _mapping(self.integration.get("authMethods")).items():
            method = _mapping(method)
            steps = _sequence(_mapping(method.get("setup")).get("steps"))
            inputs = {k: _mapping(v) for k, v in _mapping(method.get("inputs")).items()}
            self.check_steps(file, _pointer("authMethods", name, "setup", "steps"), steps, inputs)

    def all_auth_inputs(self) -> dict[str, dict]:
        found: dict[str, dict] = {}
        for method in _mapping(self.integration.get("authMethods")).values():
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
            return f"{{{{{path}}}}} is only available in a trigger's setup"
        return f"{{{{{path}}}}} is not a known template variable"

    def check_triggers(self) -> None:
        file = self.key_file("triggers")
        tasks = self.task_names()
        auth_inputs = self.all_auth_inputs()
        for name, trigger in _mapping(self.integration.get("triggers")).items():
            trigger = _mapping(trigger)
            base = _pointer("triggers", name)
            deliveries = _sequence(trigger.get("deliveries"))
            for key in ("poll", "refetch"):
                ref = trigger.get(key)
                if isinstance(ref, str) and ref not in tasks and self.tasks_loaded(ref):
                    self.add(
                        E_TRIGGER_TASK_UNKNOWN,
                        file,
                        f"{base}/{key}",
                        f"trigger {name!r} {key} names task {ref!r}, which this plugin lacks",
                    )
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

    def tasks_loaded(self, ref: str) -> bool:
        """False when the skill `ref` names has a tasks.yaml that failed to load."""
        return f"skills/{ref.partition('/')[0]}/tasks.yaml" not in self.broken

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
        for name, ctype in _mapping(self.integration.get("credentialTypes")).items():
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

    @staticmethod
    def integration_path(ref: str) -> str | None:
        return _resolve("integration/", ref)

    def load_permission_validator(self) -> None:
        ref = _mapping(self.integration.get("permissions")).get("schema")
        if not isinstance(ref, str):
            return
        file, where = self.key_file("permissions"), _pointer("permissions", "schema")
        path = self.integration_path(ref)
        if path is None or path not in self.tree.files:
            self.add(
                E_PERMISSION_SCHEMA,
                file,
                where,
                f"permission schema {ref!r} is not a file under integration/",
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
        file = self.key_file("entryPoints")
        for kind, entry in _mapping(self.integration.get("entryPoints")).items():
            ref = _mapping(entry).get("task")
            if not isinstance(ref, str):
                continue
            skill_name, _, task_name = ref.partition("/")
            skill = self.tree.skills.get(skill_name)
            if skill is not None and f"skills/{skill_name}/tasks.yaml" in self.broken:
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
            applies = _mapping(_mapping(skill.frontmatter.get("runwhen")).get("appliesTo"))
            self.check_types(md, "/runwhen/appliesTo/types", applies.get("types"))
            lines = len(skill.body.splitlines())
            if lines > MAX_SKILL_BODY_LINES:
                self.add(
                    E_SKILL_BODY_TOO_LONG,
                    md,
                    None,
                    f"SKILL.md body is {lines} lines; the limit is {MAX_SKILL_BODY_LINES}",
                )
        if skill.tasks is not None:
            self.check_tasks(name, skill)
        self.check_tests_not_read(name, skill)

    def check_tests_not_read(self, name: str, skill) -> None:
        for path, data in sorted(skill.files.items()):
            if not path.startswith(("scripts/", "lib/")) or not path.endswith((".py", ".sh")):
                continue
            if _TESTS_PATH.search(data.decode("utf-8", "replace")):
                self.add(
                    W_SCRIPT_READS_TESTS,
                    f"skills/{name}/{path}",
                    None,
                    "skill tests/ are not packaged; a script must not read them at run time",
                )

    def check_types(self, file: str, pointer: str, types: Any) -> None:
        for i, ref in enumerate(_sequence(types)):
            if not isinstance(ref, str) or "/" not in ref:
                continue
            platform, _, type_name = ref.partition("/")
            where = f"{pointer}/{i}"
            if self.types_unknowable:
                continue
            if self.plugin is None:
                self.add(
                    W_TYPE_UNCHECKED,
                    file,
                    where,
                    f"type {ref!r} is not checked: there is no plugin.yaml, "
                    "so no integration to check it against",
                )
            elif platform == self.platform:
                if type_name not in self.own_types:
                    self.add(
                        E_UNKNOWN_TYPE,
                        file,
                        where,
                        f"type {ref!r} is not declared by this plugin's integration",
                    )
            elif platform in self.external:
                dep = self.dependency_for.get(platform)
                if dep is None:
                    self.add(
                        W_TYPE_UNCHECKED,
                        file,
                        where,
                        f"type {ref!r} belongs to {platform!r}, a required or extended "
                        "integration; not checked",
                    )
                elif type_name not in dep.types():
                    self.add(
                        E_UNKNOWN_TYPE,
                        file,
                        where,
                        f"type {ref!r} is not declared by the integration of "
                        f"{dep.name}@{dep.version}",
                    )
            else:
                self.add(
                    E_UNKNOWN_PLATFORM,
                    file,
                    where,
                    f"type {ref!r}: platform {platform!r} is neither this plugin's integration "
                    "nor in requires/extends",
                )

    def check_tasks(self, skill_name: str, skill) -> None:
        file = f"skills/{skill_name}/tasks.yaml"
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
                f"script {script!r} is not a file under skills/{skill_name}/scripts/",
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
                    self.check_json_object(file, where, f"skills/{skill_name}/{resolved}")
            else:
                self.check_notation(file, where, value)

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
                    self.check_json_object(file, where, f"skills/{skill_name}/{resolved}")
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
            if task_ref is None or task_ref != self.discovery_task:
                self.add(
                    E_CREDENTIAL_TYPE_UNKNOWN,
                    file,
                    where,
                    "runwhen/sync is platform-minted and allowed only on the integration's "
                    "discovery entry-point task",
                )
        elif platform == "generic" or ctype in self.own_credentials:
            return
        elif platform == self.platform:
            self.add(
                E_CREDENTIAL_TYPE_UNKNOWN,
                file,
                where,
                f"credential type {ctype!r} is not declared by this plugin's integration",
            )
        elif self.plugin is None or platform in self.external:
            dep = self.dependency_for.get(platform)
            if dep is None:
                self.add(
                    W_TYPE_UNCHECKED,
                    file,
                    where,
                    f"credential type {ctype!r} belongs to another integration; not checked",
                )
            elif ctype not in dep.credential_types():
                self.add(
                    E_CREDENTIAL_TYPE_UNKNOWN,
                    file,
                    where,
                    f"credential type {ctype!r} is not declared by the integration of "
                    f"{dep.name}@{dep.version}",
                )
        else:
            self.add(
                E_CREDENTIAL_TYPE_UNKNOWN,
                file,
                where,
                f"credential type {ctype!r}: platform {platform!r} is neither this plugin's "
                "integration, generic, nor in requires/extends",
            )

    def dependency_validator(self, dep: CompiledDependency) -> Any:
        """The validator of `dep`'s permission schema, or None when it has none or the
        schema is unusable (reported once, against the plugin.yaml entry naming it)."""
        if dep.name in self.dependency_validators:
            return self.dependency_validators[dep.name]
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
        self.dependency_validators[dep.name] = validator
        return validator

    def check_permissions(self, file, i, task, credentials: list[str]) -> None:
        validators: list[tuple[Any, str]] = []
        own = any(
            c in self.own_credentials or c.partition("/")[0] == self.platform for c in credentials
        )
        if own and self.permission_validator is not None:
            validators.append((self.permission_validator, "the integration's"))
        if not own:  # a task relies on the required integration that owns its credential
            owners = {}
            for ctype in credentials:
                dep = self.dependency_for.get(ctype.partition("/")[0])
                if dep is not None:
                    owners[dep.name] = dep
            for dep in owners.values():
                validator = self.dependency_validator(dep)
                if validator is not None:
                    validators.append((validator, f"the {dep.name} integration's"))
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
