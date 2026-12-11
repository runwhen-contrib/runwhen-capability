"""The v2 plugin layout (connectors/ discovery/ events/ templates/agents/): the loader folds it
into the v1 shape, `compile` emits the same compiled-plugin document plus `dir` on the moved
tasks, validate has its own rules (one layout, explore, role warning, events seam), and run
resolves a task's lib from `dir`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from _plugin_fixtures import TreeEntry, data_of, dir_entries, drop, edit, put

from runwhen_capability.contracts import load_yaml
from runwhen_capability.contracts import validate as validate_contract
from runwhen_capability.plugin import PluginInvalid, compile_entries, load_dir, validate_entries
from runwhen_capability.plugin.layout import task_dir
from runwhen_capability.plugin.run import RunSpec, execute

FIXTURES = Path(__file__).resolve().parent / "fixtures"
V2 = FIXTURES / "v2-mini"
OLD = FIXTURES / "v2-mini-old"
EVENT_DIR = "events/widget-changed/"
SKILL_TASKS = "skills/demo-ops/tasks.yaml"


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


# -- loading and validating ---------------------------------------------------------------


def test_the_v2_fixture_loads_as_units_and_validates():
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


def test_connector_and_discovery_fold_into_the_connector():
    connector = load_dir(V2).connector
    assert connector["platform"] == "demo"
    assert connector["apiVersion"] == "runwhen.com/connector/v1"
    assert connector["entryPoints"] == {
        "permissionCheck": {"task": "connector-demo/check-permissions"},
        "discovery": {"task": "discovery-inventory/discover", "schedule": "*/15 * * * *"},
    }
    assert "check" not in connector
    assert set(connector["types"]) == {"connection", "widget"}
    assert connector["types"]["connection"]["plural"] == "connections"  # synthesised (D160)
    assert connector["types"]["widget"]["parent"] == "connection"  # no parent: under the root
    assert connector["facets"][0]["populator"]["task"] == "discovery-inventory/discover"
    assert [r["id"] for r in connector["rules"]] == ["demo.widget-owns-widget"]
    tree = load_dir(V2)
    assert tree.connector_sources["types"] == "discovery/inventory/types.yaml"
    assert tree.connector_sources["authMethods"] == "connectors/demo/connector.yaml"


def test_an_explicit_root_is_kept_not_doubled_and_warned():
    entries = put(
        v2_entries(),
        "discovery/inventory/types.yaml",
        "types:\n  site: { root: true, rootKey: host, plural: sites }\n"
        "  widget: { parent: site, plural: widgets }\n",
    )
    assert errors(entries) == []
    assert set(load_dir_entries(entries).connector["types"]) == {"site", "widget"}
    assert "W_ROOT_DEPRECATED" in [d.code for d in validate_entries(entries)]


def load_dir_entries(entries):
    from runwhen_capability.plugin import load_entries

    return load_entries(entries)


def test_a_connector_without_discovery_has_no_types():
    entries = [e for e in v2_entries() if not e.path.startswith("discovery/")]
    tree = load_dir_entries(entries)
    assert set(tree.connector["types"]) == {"connection"}  # the root even with no discovery
    assert "discovery" not in tree.connector["entryPoints"]
    assert codes(entries) == ["E_UNKNOWN_TYPE"]  # only the skill's appliesTo: it has no type now


def test_two_connectors_compile_independently():
    extra = [
        TreeEntry(
            e.path.replace("connectors/demo/", "connectors/other/"),
            e.data.replace(b"demo/token", b"other/token"),
            e.executable,
        )
        for e in v2_entries()
        if e.path.startswith("connectors/demo/")
    ]
    doc = compile_entries(v2_entries() + extra)
    assert set(doc["connectors"]) == {"demo", "other"}
    assert doc["connectors"]["other"]["definition"]["platform"] == "other"
    assert "discovery" not in doc["connectors"]["other"]["definition"]["entryPoints"]


def test_a_discovery_must_name_the_plugins_connector():
    entries = edit(
        v2_entries(), "discovery/inventory/discovery.yaml", "connector: demo", "connector: other"
    )
    d = only(entries, "E_LAYOUT")
    assert d.file == "discovery/inventory/discovery.yaml"


def test_a_connector_yaml_with_an_unknown_key_is_an_error():
    entries = edit(v2_entries(), "connectors/demo/connector.yaml", "check:", "chek: x\ncheck:")
    d = only(entries, "E_SCHEMA")
    assert d.file == "connectors/demo/connector.yaml"
    assert d.path == "/chek"


def test_the_check_task_must_be_in_the_connectors_own_tasks():
    entries = edit(
        v2_entries(),
        "connectors/demo/connector.yaml",
        "check: check-permissions",
        "check: discover",
    )
    d = only(entries, "E_ENTRY_POINT_UNKNOWN")
    assert d.file == "connectors/demo/connector.yaml"
    assert d.path == "/entryPoints/permissionCheck/task"


def test_the_discovery_task_must_be_in_the_discovery_folders_own_tasks():
    entries = edit(
        v2_entries(),
        "discovery/inventory/discovery.yaml",
        "task: discover",
        "task: check-permissions",
    )
    d = only(entries, "E_ENTRY_POINT_UNKNOWN")
    assert d.file == "discovery/inventory/discovery.yaml"


def test_runwhen_sync_is_still_only_for_the_discovery_task():
    entries = edit(
        v2_entries(),
        "connectors/demo/tasks.yaml",
        "    readOnly: true\n",
        "    readOnly: true\n    credentials: [demo/token, runwhen/sync]\n",
    )
    assert only(entries, "E_CREDENTIAL_TYPE_UNKNOWN").file == "connectors/demo/tasks.yaml"


def test_a_missing_script_names_the_unit_folder():
    entries = drop(v2_entries(), "connectors/demo/scripts/check.py")
    d = only(entries, "E_SCRIPT_MISSING")
    assert d.file == "connectors/demo/tasks.yaml"
    assert "connectors/demo/scripts/" in d.message


def test_a_facet_schema_resolves_against_the_discovery_folder():
    entries = drop(v2_entries(), "discovery/inventory/schemas/widgetSize.v1.json")
    d = only(entries, "E_FACET_SCHEMA_MISSING")
    assert "discovery/inventory/" in d.message


def test_the_permission_schema_resolves_against_the_connector_folder():
    entries = drop(v2_entries(), "connectors/demo/schemas/rule.json")
    d = only(entries, "E_PERMISSION_SCHEMA")
    assert "connectors/demo/" in d.message


def test_a_permission_rule_is_checked_against_the_connectors_schema():
    entries = edit(v2_entries(), "connectors/demo/tasks.yaml", "scopes: [read]", "scopez: [read]")
    found = [d for d in validate_entries(entries) if d.code == "E_PERMISSION_SCHEMA"]
    assert found
    assert {d.file for d in found} == {"connectors/demo/tasks.yaml"}


def test_a_skill_named_like_a_unit_is_an_error():
    entries = [
        TreeEntry(e.path.replace("skills/demo-ops/", "skills/connector-demo/"), e.data)
        for e in v2_entries()
    ]
    entries = edit(
        entries, "skills/connector-demo/SKILL.md", "name: demo-ops", "name: connector-demo"
    )
    assert only(entries, "E_UNIT_NAME_CLASH").file == "skills/connector-demo/SKILL.md"


def test_a_folder_name_that_is_not_a_slug_is_an_error():
    entries = [TreeEntry("discovery/Bad_Name/tasks.yaml", b"tasks: []\n")] + v2_entries()
    assert only(entries, "E_LAYOUT").file == "discovery/Bad_Name/"


# -- one layout per plugin ----------------------------------------------------------------


@pytest.mark.parametrize("folder", ["connectors", "discovery", "events"])
def test_connector_mixed_with_a_v2_folder_is_an_error(folder):
    entries = [e for e in v2_entries() if not e.path.startswith(f"{folder}/")] + dir_entries(OLD)
    # `entries` now has connector/ (from OLD) plus the other two v2 folders
    entries = [e for e in entries if not e.path.startswith(("skills/demo-base/", "agents/"))]
    mixed = [d for d in validate_entries(entries) if d.code == "E_LAYOUT_MIXED"]
    assert len(mixed) == 1
    assert mixed[0].file == "connector/"


def test_connector_with_a_v2_folder_is_not_folded():
    entries = v2_entries() + [TreeEntry("connector/connector.yaml", b"platform: demo\n")]
    tree = load_dir_entries(entries)
    assert tree.connector == {"platform": "demo"}  # the v1 file wins; the v2 folders are not folded
    assert "E_LAYOUT_MIXED" in codes(entries)


def test_agents_mixed_with_templates_agents_is_an_error():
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


def test_a_path_outside_both_layouts_is_still_not_allowed():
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


def test_rwtask_test_reads_a_units_fixtures_from_its_own_folder(tmp_path, monkeypatch, capsys):
    import shutil

    from runwhen_capability.cli import main

    root = tmp_path / "plugin"
    shutil.copytree(V2, root)
    monkeypatch.chdir(root)  # no --plugin-dir: `connector-demo` alone selects the V13 test
    assert main(["test", "connector-demo"]) == 1
    assert "connectors/demo/tests/<task>" in capsys.readouterr().out


# -- explore and role ---------------------------------------------------------------------


def test_explore_without_read_only_is_an_error():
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


def test_explore_with_read_only_compiles_and_is_carried():
    doc = compile_entries(v2_entries())
    task = next(t for t in doc["tasks"] if t["name"] == "widget-status")
    assert task["explore"] is True
    assert "explore" not in next(t for t in doc["tasks"] if t["name"] == "check-permissions")


def test_role_in_skill_md_is_a_deprecation_warning_in_the_v2_layout():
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


# -- events through runwhen_capability.events (D165) -------------------------------------


def test_the_fixture_event_is_a_real_event_yaml():
    assert [d for d in validate_entries(v2_entries()) if d.code.startswith("E_EVENT")] == []


def test_a_broken_event_yaml_is_e_event():
    entries = put(
        v2_entries(),
        EVENT_DIR + "event.yaml",
        data_of(v2_entries(), EVENT_DIR + "event.yaml") + "bogus: 1\n",
    )
    d = only(entries, "E_EVENT")
    assert d.file == EVENT_DIR + "event.yaml"
    assert compile_error_codes(entries) == ["E_EVENT"]


def test_a_task_contract_problem_is_e_event_contract():
    entries = edit(
        v2_entries(), EVENT_DIR + "tasks.yaml", '      nextCursor: { schema: "string" }\n', ""
    )
    d = only(entries, "E_EVENT_CONTRACT")
    assert d.file == EVENT_DIR + "event.yaml"
    assert "nextCursor" in d.message


def test_an_event_folder_without_event_yaml_is_e_event():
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


def test_compile_output_matches_the_old_layout_except_dir_and_refs():
    new, old = compiled_v2(), compile_entries(dir_entries(OLD))
    assert new["plugin"] == old["plugin"]
    assert new["rules"] == old["rules"] and new["knowledge"] == old["knowledge"]
    assert new["agents"] == old["agents"]
    # the connector: same definition but its entry points name the folders' tasks
    new_int, old_int = new["connectors"]["demo"], old["connectors"]["demo"]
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
    assert new_def.pop("discovery") == [
        {"name": "inventory", "task": "discovery-inventory/discover", "schedule": "*/15 * * * *"}
    ]
    assert new_int == old_int
    # the tasks (the event task has no old-layout twin: it is a trigger there)
    new_tasks = {t["name"]: t for t in new["tasks"] if t["skill"] != "event-widget-changed"}
    old_tasks = {t["name"]: t for t in old["tasks"]}
    assert set(new_tasks) == set(old_tasks) == {"check-permissions", "discover", "widget-status"}
    for name, task in new_tasks.items():
        assert comparable(task) == comparable(old_tasks[name]), name


def test_platform_tasks_are_not_skills_and_carry_dir_and_refs():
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
    assert doc["connectors"]["demo"]["dir"] == "connectors/demo"
    assert validate_contract("compiled-plugin", doc) == []


def test_the_task_hash_covers_the_units_own_lib():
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
    assert "dir" not in doc["connectors"]["demo"]


def test_compile_is_independent_of_entry_order():
    entries = v2_entries()
    assert compile_entries(list(reversed(entries))) == compile_entries(entries)


def test_the_compiled_agent_template_comes_from_templates_agents():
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


def test_a_connector_task_imports_its_own_lib(tmp_path):
    env = run_task("check-permissions", tmp_path)
    assert env["errors"] == []
    assert env["outputs"]["probe"] == "ok"


def test_a_skill_task_still_imports_the_skills_lib(tmp_path):
    env = run_task("widget-status", tmp_path)
    assert env["errors"] == []
    assert env["outputs"]["state"] == "ok"


def test_the_lib_is_the_dir_not_the_skill_name(tmp_path):
    # the connector's script cannot import the skill's lib: `status` is only in skills/demo-ops/lib
    env = run_task("check-permissions", tmp_path, tamper={"dir": "skills/demo-ops"})
    assert env["status"] != "ok"


def test_a_dir_outside_the_archive_fails_the_run_before_any_code_runs(tmp_path):
    env = run_task("check-permissions", tmp_path, tamper={"dir": "../../elsewhere"})
    assert env["status"] == "failed"
    assert "task dir" in env["errors"][0]["message"]


# -- D160: the root is <connector>/connection ---------------------------------------------------


def test_applies_to_bare_connector_is_the_connection_type():
    entries = edit(v2_entries(), "skills/demo-ops/SKILL.md", "[demo/widget]", "[demo]")
    assert errors(entries) == []
    entries = edit(v2_entries(), "skills/demo-ops/SKILL.md", "[demo/widget]", "[demo/connection]")
    assert errors(entries) == []


def test_applies_to_unknown_bare_platform_is_an_error():
    entries = edit(v2_entries(), "skills/demo-ops/SKILL.md", "[demo/widget]", "[nope]")
    assert codes(entries) == ["E_UNKNOWN_PLATFORM"]


def test_a_declared_connection_type_is_not_doubled():
    entries = put(
        v2_entries(),
        "discovery/inventory/types.yaml",
        "types:\n  connection: { root: true, rootKey: connection, plural: connections }\n"
        "  widget: { parent: connection, plural: widgets }\n",
    )
    assert errors(entries) == []
    assert list(load_dir_entries(entries).connector["types"]) == ["connection", "widget"]


def test_an_extending_plugin_gets_no_synthesised_root():
    from runwhen_capability.plugin.layout import _synthesise_root

    connector = {"types": {"widget": {"parent": "base/thing", "plural": "widgets"}}}
    _synthesise_root(connector, "demo", {"extends": {"base": "^1"}})
    assert list(connector["types"]) == ["widget"]


# -- agent template subscriptions name the events/ folders' events ---------------------------


def _with_subscription(key: str, name: str):
    return put(
        v2_entries(),
        "templates/agents/helper/subscriptions.yaml",
        f"- {key}: '{{{{params.connection}}}}/{name}'\n  prompt: go\n",
    )


@pytest.mark.parametrize("key", ["trigger", "event"])
def test_a_template_subscribes_to_an_event_folders_event(key):
    assert errors(_with_subscription(key, "widget.changed")) == []


def test_a_template_subscribing_to_no_event_is_an_error():
    assert "E_AGENT_TEMPLATE_TRIGGER" in codes(_with_subscription("event", "nope.changed"))


# -- auth scripts: connectors/<n>/auth, named by plugin-root path (D158) ---------------------


def _with_script(ref: str, *, file: str | None = "connectors/demo/auth/token.py"):
    entries = edit(
        v2_entries(),
        "connectors/demo/connector.yaml",
        "    native: passthrough\n",
        f"    script: {ref}\n",
    )
    return put(entries, file, "print(1)\n") if file else entries


def test_an_auth_script_compiles_to_its_plugin_root_path():
    entries = _with_script("auth/token.py")
    assert errors(entries) == []
    tree = load_dir_entries(entries)
    assert tree.connector["authMethods"]["token"]["script"] == "connectors/demo/auth/token.py"


def test_an_auth_script_must_exist_in_the_connectors_auth_folder():
    assert codes(_with_script("auth/token.py", file=None)) == ["E_AUTH_SCRIPT_MISSING"]
    # a file of the connector, but not in auth/
    entries = _with_script("scripts/token.py", file="connectors/demo/scripts/token.py")
    assert codes(entries) == ["E_AUTH_SCRIPT_MISSING"]
    assert codes(_with_script("../other/auth/x.py", file=None)) == ["E_AUTH_SCRIPT_MISSING"]


# -- the compiled events block (D165, for papi) ---------------------------------------------


def test_a_v2_event_folder_compiles_into_the_events_block():
    entries = v2_entries()
    doc = compile_entries(entries)
    block = doc["events"]["widget-changed"]
    assert set(block) == {"event", "tasks", "schemas"}
    assert block["event"] == load_yaml(data_of(entries, EVENT_DIR + "event.yaml"))
    assert block["tasks"] == load_yaml(data_of(entries, EVENT_DIR + "tasks.yaml"))
    assert block["schemas"] == {
        "schemas/widget.v1.json": json.loads(data_of(entries, EVENT_DIR + "schemas/widget.v1.json"))
    }
    # the event's tasks stay in tasks[] as before
    assert any(t.get("dir") == "events/widget-changed" for t in doc["tasks"])


def test_no_event_folder_means_no_events_key():
    assert "events" not in compile_entries(dir_entries(OLD))
    entries = [e for e in v2_entries() if not e.path.startswith("events/")]
    assert "events" not in compile_entries(entries)


# -- a workspace item: no plugin.yaml, one folder under skills|connectors|discovery|events (D155) --


def _workspace_tree(*heads: str, auth: bool = False):
    entries = [e for e in v2_entries() if e.path.split("/")[0] in heads]
    return _with_script_in("auth/token.py", entries) if auth else entries


def _with_script_in(ref: str, entries):
    entries = edit(
        entries,
        "connectors/demo/connector.yaml",
        "    native: passthrough\n",
        f"    script: {ref}\n",
    )
    return put(entries, "connectors/demo/auth/token.py", "print(1)\n")


def test_a_connector_only_workspace_tree_compiles_as_the_workspace_plugin():
    entries = _workspace_tree("connectors", auth=True)
    assert validate_entries(entries) == []
    doc = compile_entries(entries, workspace_revision=4)
    validate_contract("compiled-plugin", doc)
    assert doc["plugin"]["name"] == "workspace"
    assert doc["plugin"]["version"] == "0.0.0-rev.4"
    assert doc["connectors"]
    method = doc["connectors"]["demo"]["definition"]["authMethods"]["token"]
    assert method["script"] == "connectors/demo/auth/token.py"
    assert [t["ref"] for t in doc["tasks"]] == ["workspace:connector-demo/check-permissions"]


def test_a_connector_with_discovery_workspace_tree_compiles():
    doc = compile_entries(_workspace_tree("connectors", "discovery"), workspace_revision=1)
    assert doc["plugin"]["version"] == "0.0.0-rev.1"
    assert "discovery" in doc["connectors"]["demo"]["definition"]["entryPoints"]


def test_a_discovery_only_tree_can_bind_a_plugin_connector():
    # not E_PLUGIN_MISSING: the missing connector is the layout error
    assert "E_PLUGIN_MISSING" not in codes(_workspace_tree("discovery"))
    assert "E_LAYOUT" not in codes(_workspace_tree("discovery"))


def test_an_events_only_workspace_tree_compiles():
    entries = _workspace_tree("events")
    assert [d for d in validate_entries(entries) if d.severity == "error"] == []
    doc = compile_entries(entries, workspace_revision=2)
    assert doc["plugin"]["name"] == "workspace"
    assert doc["connectors"] == {}
    assert set(doc["events"]) == {"widget-changed"}


def test_a_workspace_tree_with_only_rules_is_still_missing_its_plugin_yaml():
    entries = [TreeEntry("rules/x.md", b"---\nname: x\ndescription: y\n---\nz\n")]
    assert codes(entries) == ["E_PLUGIN_MISSING"]
    entries = _workspace_tree("connectors") + entries
    assert "E_PLUGIN_MISSING" in codes(entries)
