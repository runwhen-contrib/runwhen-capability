"""The v2 plugin layout (connectors/ discovery/ events/ templates/agents/): the loader folds it
into the v1 shape, `compile` emits the same compiled-plugin document plus `dir` on the moved
tasks, validate has its own rules (one layout, explore, role warning, events seam), and run
resolves a task's lib from `dir`."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest
from _plugin_fixtures import TreeEntry, data_of, dir_entries, drop, edit, put

from runwhen_capability.contracts import validate as validate_contract
from runwhen_capability.plugin import PluginInvalid, compile_entries, load_dir, validate_entries
from runwhen_capability.plugin.layout import task_dir
from runwhen_capability.plugin.run import RunSpec, execute

FIXTURES = Path(__file__).resolve().parent / "fixtures"
V2 = FIXTURES / "v2-mini"
OLD = FIXTURES / "v2-mini-old"
EVENT_DIR = "events/widget-changed/"
SKILL_TASKS = "skills/demo-ops/tasks.yaml"


class FakeEvents(types.ModuleType):
    """Stands in for agent-package's runwhen_capability.events."""

    def __init__(self, *, problems=(), load_error: Exception | None = None):
        super().__init__("runwhen_capability.events")
        self.problems = list(problems)
        self.load_error = load_error
        self.loaded: list[tuple[str, set[str]]] = []
        self.checked: list[dict] = []

    def load_event_dir(self, path):
        path = Path(path)
        self.loaded.append((path.name, {p.name for p in path.rglob("*") if p.is_file()}))
        if self.load_error:
            raise self.load_error
        return types.SimpleNamespace(name="widget.changed")

    def check_event_tasks(self, spec, tasks):
        self.checked.append(tasks)
        return self.problems


@pytest.fixture
def events(monkeypatch):
    fake = FakeEvents()
    monkeypatch.setitem(sys.modules, "runwhen_capability.events", fake)
    return fake


def v2_entries():
    return dir_entries(V2)


def errors(entries):
    return [d for d in validate_entries(entries) if d.severity == "error"]


def codes(entries):
    return sorted({d.code for d in validate_entries(entries) if d.severity == "error"})


def only(entries, code):
    hits = [d for d in validate_entries(entries) if d.code == code]
    assert len(hits) == 1, validate_entries(entries)
    return hits[0]


def without_events(entries):
    return [e for e in entries if not e.path.startswith("events/")]


# -- loading and validating ---------------------------------------------------------------


def test_the_v2_fixture_loads_as_units_and_validates(events):
    tree = load_dir(V2)
    assert tree.layout == "v2"
    assert set(tree.skills) == {"demo-ops"}
    assert set(tree.units) == {"connector-demo", "discovery-inventory", "event-widget-changed"}
    assert tree.units["connector-demo"].dir == "connectors/demo"
    assert tree.units["connector-demo"].kind == "connector"
    assert set(tree.agents) == {"helper"}
    assert tree.agents["helper"].base == "templates/agents/helper/"
    assert validate_entries(v2_entries()) == []


def test_the_old_layout_is_unchanged():
    tree = load_dir(OLD)
    assert tree.layout == "v1"
    assert tree.units == {}
    assert tree.connector_dir is None
    assert validate_entries(dir_entries(OLD)) == []


def test_connector_and_discovery_fold_into_the_integration():
    integration = load_dir(V2).integration
    assert integration["platform"] == "demo"
    assert integration["apiVersion"] == "runwhen.com/integration/v1"
    assert integration["entryPoints"] == {
        "permissionCheck": {"task": "connector-demo/check-permissions"},
        "discovery": {"task": "discovery-inventory/discover", "schedule": "*/15 * * * *"},
    }
    assert "check" not in integration
    assert set(integration["types"]) == {"connection", "widget"}
    assert integration["types"]["connection"]["plural"] == "connections"  # synthesised (D160)
    assert integration["types"]["widget"]["parent"] == "connection"  # no parent: under the root
    assert integration["facets"][0]["populator"]["task"] == "discovery-inventory/discover"
    assert [r["id"] for r in integration["rules"]] == ["demo.widget-owns-widget"]
    tree = load_dir(V2)
    assert tree.integration_sources["types"] == "discovery/inventory/types.yaml"
    assert tree.integration_sources["authMethods"] == "connectors/demo/connector.yaml"


def test_an_explicit_root_is_kept_not_doubled_and_warned(events):
    entries = put(
        v2_entries(),
        "discovery/inventory/types.yaml",
        "types:\n  site: { root: true, rootKey: host, plural: sites }\n"
        "  widget: { parent: site, plural: widgets }\n",
    )
    assert errors(entries) == []
    assert set(load_dir_entries(entries).integration["types"]) == {"site", "widget"}
    assert "W_ROOT_DEPRECATED" in [d.code for d in validate_entries(entries)]


def load_dir_entries(entries):
    from runwhen_capability.plugin import load_entries

    return load_entries(entries)


def test_a_connector_without_discovery_has_no_types(events):
    entries = [e for e in v2_entries() if not e.path.startswith("discovery/")]
    tree = load_dir_entries(entries)
    assert set(tree.integration["types"]) == {"connection"}  # the root even with no discovery
    assert "discovery" not in tree.integration["entryPoints"]
    assert codes(entries) == ["E_UNKNOWN_TYPE"]  # only the skill's appliesTo: it has no type now


def test_two_connectors_are_an_error_for_now(events):
    entries = v2_entries() + [
        TreeEntry(
            "connectors/other/connector.yaml",
            data_of(v2_entries(), "connectors/demo/connector.yaml").encode(),
        ),
    ]
    d = only(entries, "E_LAYOUT")
    assert d.file == "connectors/"
    assert "one connector" in d.message
    assert "connectors/demo/" in d.message and "connectors/other/" in d.message


def test_a_discovery_must_name_the_plugins_connector(events):
    entries = edit(
        v2_entries(), "discovery/inventory/discovery.yaml", "connector: demo", "connector: other"
    )
    d = only(entries, "E_LAYOUT")
    assert d.file == "discovery/inventory/discovery.yaml"


def test_a_connector_yaml_with_an_unknown_key_is_an_error(events):
    entries = edit(v2_entries(), "connectors/demo/connector.yaml", "check:", "chek: x\ncheck:")
    d = only(entries, "E_SCHEMA")
    assert d.file == "connectors/demo/connector.yaml"
    assert d.path == "/chek"


def test_the_check_task_must_be_in_the_connectors_own_tasks(events):
    entries = edit(
        v2_entries(),
        "connectors/demo/connector.yaml",
        "check: check-permissions",
        "check: discover",
    )
    d = only(entries, "E_ENTRY_POINT_UNKNOWN")
    assert d.file == "connectors/demo/connector.yaml"
    assert d.path == "/entryPoints/permissionCheck/task"


def test_the_discovery_task_must_be_in_the_discovery_folders_own_tasks(events):
    entries = edit(
        v2_entries(),
        "discovery/inventory/discovery.yaml",
        "task: discover",
        "task: check-permissions",
    )
    d = only(entries, "E_ENTRY_POINT_UNKNOWN")
    assert d.file == "discovery/inventory/discovery.yaml"


def test_runwhen_sync_is_still_only_for_the_discovery_task(events):
    entries = edit(
        v2_entries(),
        "connectors/demo/tasks.yaml",
        "    readOnly: true\n",
        "    readOnly: true\n    credentials: [demo/token, runwhen/sync]\n",
    )
    assert only(entries, "E_CREDENTIAL_TYPE_UNKNOWN").file == "connectors/demo/tasks.yaml"


def test_a_missing_script_names_the_unit_folder(events):
    entries = drop(v2_entries(), "connectors/demo/scripts/check.py")
    d = only(entries, "E_SCRIPT_MISSING")
    assert d.file == "connectors/demo/tasks.yaml"
    assert "connectors/demo/scripts/" in d.message


def test_a_facet_schema_resolves_against_the_discovery_folder(events):
    entries = drop(v2_entries(), "discovery/inventory/schemas/widgetSize.v1.json")
    d = only(entries, "E_FACET_SCHEMA_MISSING")
    assert "discovery/inventory/" in d.message


def test_the_permission_schema_resolves_against_the_connector_folder(events):
    entries = drop(v2_entries(), "connectors/demo/schemas/rule.json")
    d = only(entries, "E_PERMISSION_SCHEMA")
    assert "connectors/demo/" in d.message


def test_a_permission_rule_is_checked_against_the_connectors_schema(events):
    entries = edit(v2_entries(), "connectors/demo/tasks.yaml", "scopes: [read]", "scopez: [read]")
    found = [d for d in validate_entries(entries) if d.code == "E_PERMISSION_SCHEMA"]
    assert found
    assert {d.file for d in found} == {"connectors/demo/tasks.yaml"}


def test_a_skill_named_like_a_unit_is_an_error(events):
    entries = [
        TreeEntry(e.path.replace("skills/demo-ops/", "skills/connector-demo/"), e.data)
        for e in v2_entries()
    ]
    entries = edit(
        entries, "skills/connector-demo/SKILL.md", "name: demo-ops", "name: connector-demo"
    )
    assert only(entries, "E_UNIT_NAME_CLASH").file == "skills/connector-demo/SKILL.md"


def test_a_folder_name_that_is_not_a_slug_is_an_error(events):
    entries = [TreeEntry("discovery/Bad_Name/tasks.yaml", b"tasks: []\n")] + v2_entries()
    assert only(entries, "E_LAYOUT").file == "discovery/Bad_Name/"


# -- one layout per plugin ----------------------------------------------------------------


@pytest.mark.parametrize("folder", ["connectors", "discovery", "events"])
def test_integration_mixed_with_a_v2_folder_is_an_error(events, folder):
    entries = [e for e in v2_entries() if not e.path.startswith(f"{folder}/")] + dir_entries(OLD)
    # `entries` now has integration/ (from OLD) plus the other two v2 folders
    entries = [e for e in entries if not e.path.startswith(("skills/demo-base/", "agents/"))]
    mixed = [d for d in validate_entries(entries) if d.code == "E_LAYOUT_MIXED"]
    assert len(mixed) == 1
    assert mixed[0].file == "integration/"


def test_integration_with_a_v2_folder_is_not_folded(events):
    entries = v2_entries() + [TreeEntry("integration/integration.yaml", b"platform: demo\n")]
    tree = load_dir_entries(entries)
    assert tree.integration == {
        "platform": "demo"
    }  # the v1 file wins; the v2 folders are not folded
    assert "E_LAYOUT_MIXED" in codes(entries)


def test_agents_mixed_with_templates_agents_is_an_error(events):
    entries = put(
        v2_entries(),
        "agents/helper/agent.md",
        data_of(v2_entries(), "templates/agents/helper/agent.md"),
    )
    d = only(entries, "E_LAYOUT_MIXED")
    assert d.file == "agents/"
    assert "E_LAYOUT_MIXED" in compile_error_codes(entries)


def compile_error_codes(entries):
    with pytest.raises(PluginInvalid) as exc:
        compile_entries(entries)
    return sorted({d.code for d in exc.value.diagnostics})


def test_a_path_outside_both_layouts_is_still_not_allowed(events):
    entries = v2_entries() + [TreeEntry("connectors/demo/extra.txt", b"x")]
    assert only(entries, "E_PATH_NOT_ALLOWED").file == "connectors/demo/extra.txt"
    entries = v2_entries() + [TreeEntry("templates/other/x.md", b"x")]
    assert only(entries, "E_PATH_NOT_ALLOWED").file == "templates/other/x.md"


def test_tests_folders_of_the_v2_layout_are_dropped_from_the_tree():
    entries = v2_entries() + [
        TreeEntry("connectors/demo/tests/check-permissions/a.yaml", b"x: 1\n")
    ]
    assert "connectors/demo/tests/check-permissions/a.yaml" not in load_dir_entries(entries).files


def test_load_dir_skips_a_units_tests_directory(tmp_path):
    import shutil

    root = tmp_path / "plugin"
    shutil.copytree(V2, root)
    (root / "discovery/inventory/tests").mkdir()
    (root / "discovery/inventory/tests/a.yaml").write_text("x: 1\n")
    tree = load_dir(root)
    assert tree.diagnostics == []
    assert not [p for p in tree.files if "/tests/" in p]


def test_rwtask_test_reads_a_units_fixtures_from_its_own_folder(
    events, tmp_path, monkeypatch, capsys
):
    import shutil

    from runwhen_capability.cli import main

    root = tmp_path / "plugin"
    shutil.copytree(V2, root)
    monkeypatch.chdir(root)  # no --plugin-dir: `connector-demo` alone selects the V13 test
    assert main(["test", "connector-demo"]) == 1
    assert "connectors/demo/tests/<task>" in capsys.readouterr().out


# -- explore and role ---------------------------------------------------------------------


def test_explore_without_read_only_is_an_error(events):
    entries = edit(
        v2_entries(),
        SKILL_TASKS,
        "    readOnly: true\n    explore: true\n",
        "    readOnly: false\n    effects: [changes a widget]\n    destructive: false\n"
        "    explore: true\n",
    )
    d = only(entries, "E_TASK_EXPLORE_READONLY")
    assert d.file == SKILL_TASKS
    assert d.path == "/tasks/0/explore"


def test_explore_with_read_only_compiles_and_is_carried(events):
    doc = compile_entries(v2_entries())
    task = next(t for t in doc["tasks"] if t["name"] == "widget-status")
    assert task["explore"] is True
    assert "explore" not in next(t for t in doc["tasks"] if t["name"] == "check-permissions")


def test_role_in_skill_md_is_a_deprecation_warning_in_the_v2_layout(events):
    entries = edit(
        v2_entries(), "skills/demo-ops/SKILL.md", "runwhen:\n", "runwhen:\n  role: health\n"
    )
    found = [d for d in validate_entries(entries) if d.code == "W_ROLE_DEPRECATED"]
    assert [(d.severity, d.file, d.path) for d in found] == [
        ("warning", "skills/demo-ops/SKILL.md", "/runwhen/role")
    ]
    assert errors(entries) == []
    compile_entries(entries)  # a warning does not block


def test_role_in_skill_md_is_silent_in_the_old_layout():
    entries = edit(
        dir_entries(OLD), "skills/demo-ops/SKILL.md", "runwhen:\n", "runwhen:\n  role: health\n"
    )
    assert [d for d in validate_entries(entries) if d.code == "W_ROLE_DEPRECATED"] == []


# -- events through runwhen_capability.events ---------------------------------------------


def test_every_event_folder_goes_through_the_events_module(events):
    assert validate_entries(v2_entries()) == []
    assert events.loaded == [
        ("widget-changed", {"event.yaml", "tasks.yaml", "poll.py", "widget.v1.json"})
    ]
    assert [t["tasks"][0]["name"] for t in events.checked] == ["poll"]


def test_a_missing_events_module_is_e_events_unavailable(monkeypatch):
    monkeypatch.setitem(sys.modules, "runwhen_capability.events", None)
    d = only(v2_entries(), "E_EVENTS_UNAVAILABLE")
    assert d.file == EVENT_DIR


def test_no_event_folder_does_not_need_the_events_module(monkeypatch):
    monkeypatch.setitem(sys.modules, "runwhen_capability.events", None)
    assert validate_entries(without_events(v2_entries())) == []


def test_an_event_loader_failure_is_e_event(events):
    class EventDefinitionError(Exception):
        def __init__(self, path, message):
            super().__init__(f"{path}: {message}")
            self.path, self.message = path, message

    events.load_error = EventDefinitionError("event.yaml", "sources: needs a poll or a webhook")
    d = only(v2_entries(), "E_EVENT")
    assert d.file == EVENT_DIR + "event.yaml"
    assert d.message == "sources: needs a poll or a webhook"
    assert compile_error_codes(v2_entries()) == ["E_EVENT"]


def test_a_task_contract_problem_is_e_event(events):
    events.problems = ["poll must declare an output of kind rw.events.v1"]
    d = only(v2_entries(), "E_EVENT")
    assert d.file == EVENT_DIR + "tasks.yaml"
    assert "rw.events.v1" in d.message


def test_an_event_folder_without_event_yaml_is_e_event(events):
    d = only(drop(v2_entries(), EVENT_DIR + "event.yaml"), "E_EVENT")
    assert d.file == EVENT_DIR + "event.yaml"


# -- compile ------------------------------------------------------------------------------

_MOVED = {"connector-demo", "discovery-inventory", "event-widget-changed"}


def compiled_v2():
    return compile_entries(v2_entries())


def comparable(task: dict) -> dict:
    """A task without what the move changes: its ref, skill, dir, script path and hash."""
    drop_keys = {"ref", "skill", "dir", "script", "hash"}
    out = {k: v for k, v in task.items() if k not in drop_keys}
    for spec in out["outputs"].values():
        spec.pop("schemaRef", None)
    return out


def test_compile_output_matches_the_old_layout_except_dir_and_refs(events):
    new, old = compiled_v2(), compile_entries(dir_entries(OLD))
    assert new["plugin"] == old["plugin"]
    assert new["rules"] == old["rules"] and new["knowledge"] == old["knowledge"]
    assert new["agents"] == old["agents"]
    # the integration: same definition but its entry points name the folders' tasks
    new_int, old_int = new["integration"], old["integration"]
    assert new_int.pop("dir") == "connectors/demo"
    new_def = new_int["definition"]
    refs = {
        "connector-demo/check-permissions": "demo-base/check-permissions",
        "discovery-inventory/discover": "demo-base/discover",
    }
    for entry in new_def["entryPoints"].values():
        entry["task"] = refs[entry["task"]]
    for facet in new_def["facets"]:
        facet["populator"]["task"] = refs[facet["populator"]["task"]]
    assert new_int == old_int
    # the tasks (the event task has no old-layout twin: it is a trigger there)
    new_tasks = {t["name"]: t for t in new["tasks"] if t["skill"] != "event-widget-changed"}
    old_tasks = {t["name"]: t for t in old["tasks"]}
    assert set(new_tasks) == set(old_tasks) == {"check-permissions", "discover", "widget-status"}
    for name, task in new_tasks.items():
        assert comparable(task) == comparable(old_tasks[name]), name


def test_platform_tasks_are_not_skills_and_carry_dir_and_refs(events):
    doc = compiled_v2()
    assert [s["name"] for s in doc["skills"]] == ["demo-ops"]
    by_name = {t["name"]: t for t in doc["tasks"]}
    assert by_name["check-permissions"]["ref"] == "demo:connector-demo/check-permissions"
    assert by_name["check-permissions"]["dir"] == "connectors/demo"
    assert by_name["check-permissions"]["script"] == "connectors/demo/scripts/check.py"
    assert by_name["discover"]["ref"] == "demo:discovery-inventory/discover"
    assert by_name["discover"]["dir"] == "discovery/inventory"
    assert by_name["poll"]["ref"] == "demo:event-widget-changed/poll"
    assert by_name["poll"]["dir"] == "events/widget-changed"
    # a skill task keeps its old ref and has no dir: the default is skills/<skill>
    assert by_name["widget-status"]["ref"] == "demo:demo-ops/widget-status"
    assert "dir" not in by_name["widget-status"]
    assert doc["integration"]["dir"] == "connectors/demo"
    assert validate_contract("compiled-plugin", doc) == []


def test_the_task_hash_covers_the_units_own_lib(events):
    base = {t["name"]: t["hash"] for t in compiled_v2()["tasks"]}
    entries = put(
        v2_entries(), "connectors/demo/lib/client.py", "def probe():\n    return 'changed'\n"
    )
    changed = {t["name"]: t["hash"] for t in compile_entries(entries)["tasks"]}
    assert changed["check-permissions"] != base["check-permissions"]
    assert changed["discover"] == base["discover"]  # another folder's lib is not its code


def test_the_old_layout_compiles_with_no_dir():
    doc = compile_entries(dir_entries(OLD))
    assert all("dir" not in t for t in doc["tasks"])
    assert "dir" not in doc["integration"]


def test_compile_is_independent_of_entry_order(events):
    entries = v2_entries()
    assert compile_entries(list(reversed(entries))) == compile_entries(entries)


def test_the_compiled_agent_template_comes_from_templates_agents(events):
    doc = compiled_v2()
    assert set(doc["agents"]) == {"helper"}
    assert doc["agents"]["helper"]["params"]["params"][0]["name"] == "connection"


# -- run: the task's lib comes from its dir -----------------------------------------------


@pytest.mark.parametrize(
    ("task", "expected"),
    [
        ({"skill": "demo-ops"}, "skills/demo-ops"),
        ({"skill": "x", "dir": "skills/demo-ops"}, "skills/demo-ops"),
        ({"skill": "connector-demo", "dir": "connectors/demo"}, "connectors/demo"),
        ({"skill": "d", "dir": "discovery/inventory"}, "discovery/inventory"),
        ({"skill": "e", "dir": "events/widget-changed"}, "events/widget-changed"),
    ],
)
def test_task_dir_defaults_to_the_skill_folder(task, expected):
    assert task_dir(task) == expected


@pytest.mark.parametrize(
    "bad",
    [
        "../etc",
        "skills/../../etc",
        "connectors/..",
        "/connectors/demo",
        "connectors/demo/lib",
        "connectors/Demo",
        "connectors/",
        "other/demo",
        "connectors\\demo",
        "connectors/demo\n",
        "",
        5,
    ],
)
def test_task_dir_refuses_anything_that_could_leave_the_archive(bad):
    with pytest.raises(ValueError, match="task dir"):
        task_dir({"skill": "s", "dir": bad})


def run_task(name, tmp_path, *, tamper=None):
    tree = load_dir_entries(v2_entries())
    doc = compile_entries(v2_entries())
    task = next(t for t in doc["tasks"] if t["name"] == name)
    if tamper:
        task = {**task, **tamper}
    spec = RunSpec(
        task=task,
        files=tree.files,
        executable=tree.executable,
        target=None,
        inputs={},
        settings={},
        dry_run=False,
        timeout_s=30,
    )
    outcome = execute(spec, scope_dir=tmp_path / "scope")
    assert validate_contract("result-envelope", outcome.envelope) == []
    return outcome.envelope


def test_a_connector_task_imports_its_own_lib(tmp_path, events):
    env = run_task("check-permissions", tmp_path)
    assert env["errors"] == []
    assert env["outputs"]["probe"] == "ok"


def test_a_skill_task_still_imports_the_skills_lib(tmp_path, events):
    env = run_task("widget-status", tmp_path)
    assert env["errors"] == []
    assert env["outputs"]["state"] == "ok"


def test_the_lib_is_the_dir_not_the_skill_name(tmp_path, events):
    # the connector's script cannot import the skill's lib: `status` is only in skills/demo-ops/lib
    env = run_task("check-permissions", tmp_path, tamper={"dir": "skills/demo-ops"})
    assert env["status"] != "ok"


def test_a_dir_outside_the_archive_fails_the_run_before_any_code_runs(tmp_path, events):
    env = run_task("check-permissions", tmp_path, tamper={"dir": "../../elsewhere"})
    assert env["status"] == "failed"
    assert "task dir" in env["errors"][0]["message"]


# -- D160: the root is <connector>/connection ---------------------------------------------------


def test_applies_to_bare_connector_is_the_connection_type(events):
    entries = edit(v2_entries(), "skills/demo-ops/SKILL.md", "[demo/widget]", "[demo]")
    assert errors(entries) == []
    entries = edit(v2_entries(), "skills/demo-ops/SKILL.md", "[demo/widget]", "[demo/connection]")
    assert errors(entries) == []


def test_applies_to_unknown_bare_platform_is_an_error(events):
    entries = edit(v2_entries(), "skills/demo-ops/SKILL.md", "[demo/widget]", "[nope]")
    assert codes(entries) == ["E_UNKNOWN_PLATFORM"]


def test_a_declared_connection_type_is_not_doubled(events):
    entries = put(
        v2_entries(),
        "discovery/inventory/types.yaml",
        "types:\n  connection: { root: true, rootKey: connection, plural: connections }\n"
        "  widget: { parent: connection, plural: widgets }\n",
    )
    assert errors(entries) == []
    assert list(load_dir_entries(entries).integration["types"]) == ["connection", "widget"]


def test_an_extending_plugin_gets_no_synthesised_root(events):
    from runwhen_capability.plugin.layout import _synthesise_root

    integration = {"types": {"widget": {"parent": "base/thing", "plural": "widgets"}}}
    _synthesise_root(integration, "demo", {"extends": {"base": "^1"}})
    assert list(integration["types"]) == ["widget"]


# -- agent template subscriptions name the events/ folders' events ---------------------------


def _with_subscription(key: str, name: str):
    return put(
        v2_entries(),
        "templates/agents/helper/subscriptions.yaml",
        f"- {key}: '{{{{params.connection}}}}/{name}'\n  prompt: go\n",
    )


@pytest.mark.parametrize("key", ["trigger", "event"])
def test_a_template_subscribes_to_an_event_folders_event(events, key):
    assert errors(_with_subscription(key, "widget.changed")) == []


def test_a_template_subscribing_to_no_event_is_an_error(events):
    assert "E_AGENT_TEMPLATE_TRIGGER" in codes(_with_subscription("event", "nope.changed"))


def test_a_legacy_event_yaml_counts_by_its_name(events):
    entries = put(
        _with_subscription("trigger", "legacy.thing"),
        "events/widget-changed/event.yaml",
        "apiVersion: runwhen.com/event/v1\nconnector: demo\nlegacy: { name: legacy.thing }\n",
    )
    assert "E_AGENT_TEMPLATE_TRIGGER" not in codes(entries)


# -- auth scripts: connectors/<n>/auth, named by plugin-root path (D158) ---------------------


def _with_script(ref: str, *, file: str | None = "connectors/demo/auth/token.py"):
    entries = edit(
        v2_entries(),
        "connectors/demo/connector.yaml",
        "    native: passthrough\n",
        f"    script: {ref}\n",
    )
    return put(entries, file, "print(1)\n") if file else entries


def test_an_auth_script_compiles_to_its_plugin_root_path(events):
    entries = _with_script("auth/token.py")
    assert errors(entries) == []
    tree = load_dir_entries(entries)
    assert tree.integration["authMethods"]["token"]["script"] == "connectors/demo/auth/token.py"


def test_an_auth_script_must_exist_in_the_connectors_auth_folder(events):
    assert codes(_with_script("auth/token.py", file=None)) == ["E_AUTH_SCRIPT_MISSING"]
    # a file of the connector, but not in auth/
    entries = _with_script("scripts/token.py", file="connectors/demo/scripts/token.py")
    assert codes(entries) == ["E_AUTH_SCRIPT_MISSING"]
    assert codes(_with_script("../other/auth/x.py", file=None)) == ["E_AUTH_SCRIPT_MISSING"]
