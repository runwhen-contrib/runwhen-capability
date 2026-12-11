"""runwhen_capability.plugin.validate: trigger subjects, parse tasks and field paths, event/filter/
objects outputs, write tasks' `creates`, and agent templates (agent-package INTERFACE 1.1-1.3, 3, 5;
D143 D144 D147 D149); one test per semantic rule."""

from __future__ import annotations

import json

import pytest
import yaml
from _plugin_fixtures import (
    TreeEntry,
    data_of,
    drop,
    edit,
    kube_entries,
    put,
    with_event_tasks,
)

from runwhen_capability.contracts import load_yaml, split_frontmatter
from runwhen_capability.plugin import PluginInvalid, compile_entries, validate_entries

CONNECTOR = "connector/connector.yaml"
TASKS = "skills/k8s-base/tasks.yaml"


def diagnostics(entries):
    return validate_entries(entries)


def errors(entries):
    return [d for d in validate_entries(entries) if d.severity == "error"]


def warnings(entries):
    return [d for d in validate_entries(entries) if d.severity == "warning"]


def only(entries, code):
    hits = [d for d in validate_entries(entries) if d.code == code]
    assert len(hits) == 1, validate_entries(entries)
    return hits[0]


def dump(doc) -> str:
    return yaml.safe_dump(doc, sort_keys=False)


def with_triggers(triggers: dict, entries=None, *, inputs: dict | None = None):
    """kube-mini with the event tasks, `triggers`, and an auth method input per name in `inputs`."""
    entries = with_event_tasks(entries or kube_entries())
    if inputs:
        entries = edit(
            entries,
            CONNECTOR,
            "    native: passthrough\n",
            "    native: passthrough\n    inputs: " + json.dumps(inputs) + "\n",
        )
    return edit(entries, CONNECTOR, "permissions:", dump({"triggers": triggers}) + "permissions:")


def webhook(**over) -> dict:
    t = {
        "title": "T",
        "deliveries": ["webhook"],
        "webhook": {"secret": "generated", "scheme": {"type": "bearer"}},
    }
    t.update(over)
    return t


def scheduled(**over) -> dict:
    t = {"title": "T", "deliveries": ["schedule"], "schedule": "2m", "poll": "k8s-base/poll"}
    t.update(over)
    return t


# -- trigger declaration -------------------------------------------------------------


def test_a_trigger_with_subject_updates_parse_and_field_paths_validates():
    triggers = {
        "pod.changed": scheduled(
            deliveries=["schedule", "webhook"],
            webhook={"secret": "generated", "scheme": {"type": "bearer"}},
            subject={"type": "pod"},
            parse="k8s-base/parse",
        ),
        "pod.note": webhook(
            subject={"type": "pod"},
            updates="pod.changed",
            fieldPaths={
                "subjectKey": "{{inputs.keyPath}}",
                "externalId": "metadata.name",
                "match": {"namespace": "metadata.namespace"},
            },
        ),
    }
    entries = with_triggers(triggers, inputs={"keyPath": {"type": "string"}})
    assert errors(entries) == []
    assert warnings(entries) == []


def test_updates_names_another_trigger_of_this_connector():
    d = only(with_triggers({"t": scheduled(updates="nope")}), "E_TRIGGER")
    assert d.path == "/triggers/t/updates"
    assert "nope" in d.message


def test_updates_may_not_name_the_trigger_itself():
    d = only(with_triggers({"t": scheduled(updates="t")}), "E_TRIGGER")
    assert d.path == "/triggers/t/updates"
    assert "itself" in d.message


def test_parse_names_a_task_of_this_plugin():
    entries = with_triggers({"t": webhook(parse="k8s-base/nope")})
    d = only(entries, "E_TRIGGER_TASK_UNKNOWN")
    assert d.path == "/triggers/t/parse"


def test_parse_needs_a_webhook_delivery():
    d = only(with_triggers({"t": scheduled(parse="k8s-base/parse")}), "E_TRIGGER")
    assert d.path == "/triggers/t/parse"
    assert "webhook" in d.message


def test_field_paths_need_a_webhook_delivery():
    t = scheduled(fieldPaths={"subjectKey": "a.b"})
    d = only(with_triggers({"t": t}), "E_TRIGGER")
    assert d.path == "/triggers/t/fieldPaths"
    assert "webhook" in d.message


def test_field_paths_need_a_subject_key():
    entries = with_triggers({"t": webhook(fieldPaths={"title": "a.b"})})
    d = only(entries, "E_SCHEMA")
    assert d.path == "/triggers/t/fieldPaths"
    assert "subjectKey" in d.message


def test_a_field_path_template_names_a_declared_input():
    t = webhook(fieldPaths={"subjectKey": "{{inputs.keyPath}}"})
    d = only(with_triggers({"t": t}), "E_TRIGGER")
    assert d.path == "/triggers/t/fieldPaths/subjectKey"
    assert "keyPath" in d.message
    assert errors(with_triggers({"t": t}, inputs={"keyPath": {"type": "string"}})) == []


def test_a_match_field_path_template_names_a_declared_input():
    t = webhook(fieldPaths={"subjectKey": "a.b", "match": {"group": "{{inputs.nope}}"}})
    d = only(with_triggers({"t": t}), "E_TRIGGER")
    assert d.path == "/triggers/t/fieldPaths/match/group"


@pytest.mark.parametrize("over", [{"refetch": "k8s-base/refetch"}, {"parse": "k8s-base/parse"}])
def test_a_webhook_trigger_with_refetch_or_parse_validates(over):
    assert errors(with_triggers({"t": webhook(**over)})) == []


def test_a_webhook_trigger_needs_refetch_parse_or_field_paths():
    d = only(with_triggers({"t": webhook()}), "E_TRIGGER")
    assert d.path == "/triggers/t"
    assert "refetch" in d.message and "parse" in d.message and "fieldPaths" in d.message


def test_payload_schema_is_a_json_file_of_the_plugin():
    t = webhook(refetch="k8s-base/refetch", payloadSchema="./schemas/payload.json")
    d = only(with_triggers({"t": t}), "E_TRIGGER_SCHEMA_MISSING")
    assert d.path == "/triggers/t/payloadSchema"
    entries = put(with_triggers({"t": t}), "connector/schemas/payload.json", "{}")
    assert errors(entries) == []
    entries = put(entries, "connector/schemas/payload.json", "[1]")
    assert only(entries, "E_SCHEMA_FILE_INVALID").path == "/triggers/t/payloadSchema"


# -- trigger task outputs --------------------------------------------------------------


def with_task_outputs(entries, task: str, outputs: str):
    """Replace the `outputs:` block of k8s-base task `task` (from the event tasks)."""
    text = data_of(entries, TASKS)
    head, _, rest = text.partition(f"  - name: {task}\n")
    body, sep, tail = rest.partition("\n  - name:")
    start = body.index("    outputs:")
    body = body[:start] + outputs
    return put(entries, TASKS, head + f"  - name: {task}\n" + body + sep + tail)


def test_a_poll_task_without_an_events_output_is_an_error():
    entries = with_task_outputs(with_triggers({"t": scheduled()}), "poll", "    outputs: {}\n")
    entries = put(
        entries,
        TASKS,
        data_of(entries, TASKS).replace("outputs: {}", "outputs:\n      x: { schema: string }"),
    )
    d = only(entries, "E_TRIGGER")
    assert d.path == "/triggers/t/poll"
    assert "rw.events.v1" in d.message


def test_a_parse_task_without_an_events_output_is_an_error():
    entries = with_triggers({"t": webhook(parse="k8s-base/should-handle")})
    d = only(entries, "E_TRIGGER")
    assert d.path == "/triggers/t/parse"


def test_a_poll_with_a_plain_schema_events_output_is_a_warning():
    """Linear's poll declares `events: {schema: ./schemas/events.v1.json}`."""
    entries = with_task_outputs(
        with_triggers({"t": scheduled()}),
        "poll",
        "    outputs:\n      events: { schema: string }\n",
    )
    assert errors(entries) == []
    d = only(entries, "W_TRIGGER_EVENTS_OUTPUT")
    assert d.severity == "warning"
    assert d.path == "/triggers/t/poll"


def test_a_refetch_without_an_events_output_is_a_warning():
    """Linear's refetch returns the record itself (`issue`), not envelopes."""
    t = webhook(refetch="k8s-base/should-handle")
    entries = with_triggers({"t": t})
    assert errors(entries) == []
    assert only(entries, "W_TRIGGER_EVENTS_OUTPUT").path == "/triggers/t/refetch"


# -- output kinds ------------------------------------------------------------------------


def test_the_new_output_kinds_are_accepted():
    assert errors(with_event_tasks(kube_entries())) == []


def test_an_unknown_output_kind_is_a_schema_error():
    entries = edit(
        with_event_tasks(kube_entries()), TASKS, "kind: rw.filter.v1", "kind: rw.filter.v9"
    )
    assert only(entries, "E_SCHEMA").path.endswith("/outputs/decision")


# -- creates / actsOn ----------------------------------------------------------------------


def test_creates_is_only_for_a_write_task():
    entries = edit(
        with_event_tasks(kube_entries()),
        TASKS,
        "creates: [kubernetes/note]",
        "creates: [kubernetes/note]",
    )
    entries = put(
        entries,
        TASKS,
        data_of(entries, TASKS).replace(
            "    readOnly: true\n    inputs:\n      cursor",
            "    readOnly: true\n    creates: [kubernetes/note]\n    inputs:\n      cursor",
        ),
    )
    d = only(entries, "E_TASK_CREATES_READONLY")
    assert d.file == TASKS
    assert d.path.endswith("/creates")


def test_acts_on_is_allowed_on_a_read_task():
    entries = put(
        with_event_tasks(kube_entries()),
        TASKS,
        data_of(with_event_tasks(kube_entries()), TASKS).replace(
            "    readOnly: true\n    inputs:\n      cursor",
            "    readOnly: true\n    actsOn: [kubernetes/pod]\n    inputs:\n      cursor",
        ),
    )
    assert errors(entries) == []


def test_creates_wants_an_objects_output_of_kind_rw_objects():
    entries = with_event_tasks(kube_entries())
    assert warnings(entries) == []
    entries = put(
        entries,
        TASKS,
        data_of(entries, TASKS).replace(
            "objects: { kind: rw.objects.v1 }", "objects: { schema: string }"
        ),
    )
    d = only(entries, "W_TASK_CREATES_OBJECTS")
    assert d.severity == "warning"
    assert d.path.endswith("/creates")
    assert errors(entries) == []


# -- agent templates -----------------------------------------------------------------------

AGENT_TRIGGER = {
    "pod.changed": {
        "title": "Pod changed",
        "deliveries": ["schedule"],
        "schedule": "2m",
        "poll": "k8s-base/poll",
        "subject": {"type": "pod"},
    }
}
AGENT_MD = """\
---
title: Pod responder
description: Looks at changed pods.
models: { primary: chat }
connections: [{{params.connection}}]
writes_without_approval: ["kubernetes:k8s-base/add-note", "workspace:notify/page"]
---
Handle pods in {{params.namespace}}.
"""
SUBSCRIPTIONS = """\
- trigger: "{{params.connection}}/pod.changed"
  match: { namespace: "{{params.namespace}}" }
  filter: "kubernetes:k8s-base/should-handle"
  prompt: "Pod {{subject.title}} changed"
- schedule: 15m
  prompt: Sweep the pods.
"""
PARAMS = """\
params:
  - { name: connection, title: Cluster, type: connection }
  - { name: namespace, title: Namespace, type: string, values_from: k8s-base/poll, default: x }
approvals:
  - { task: k8s-base/add-note, policy: auto }
"""


def template_files(agent=AGENT_MD, subscriptions=SUBSCRIPTIONS, params=PARAMS):
    return {"agent.md": agent, "subscriptions.yaml": subscriptions, "params.yaml": params}


def with_agent(name="pods", files=None, entries=None):
    entries = entries or with_triggers(AGENT_TRIGGER)
    for fname, text in (files or template_files()).items():
        entries = put(entries, f"agents/{name}/{fname}", text)
    return entries


def test_a_plugin_agent_template_validates():
    entries = with_agent()
    assert errors(entries) == []
    assert warnings(entries) == []


def test_an_agent_template_name_is_a_slug():
    d = only(with_agent("Pod_Responder"), "E_AGENT_TEMPLATE")
    assert d.file == "agents/Pod_Responder/"
    assert "name" in d.message


def test_an_agent_template_has_its_three_files():
    entries = drop(with_agent(), "agents/pods/params.yaml")
    d = only(entries, "E_AGENT_TEMPLATE")
    assert d.file == "agents/pods/params.yaml"
    assert "missing" in d.message


def test_an_agent_dir_holds_only_the_three_files():
    entries = put(with_agent(), "agents/pods/extra.md", "x")
    d = only(entries, "E_PATH_NOT_ALLOWED")
    assert d.file == "agents/pods/extra.md"


def test_params_yaml_breaks_its_schema():
    params = PARAMS.replace("policy: auto", "policy: maybe")
    d = only(with_agent(files=template_files(params=params)), "E_SCHEMA")
    assert d.file == "agents/pods/params.yaml"
    assert d.path == "/approvals/0/policy"


def test_params_yaml_allows_multiple_connection_params():
    params = PARAMS.replace(
        "{ name: namespace, title: Namespace, type: string, "
        "values_from: k8s-base/poll, default: x }",
        "{ name: namespace, title: Namespace, type: connection }",
    )
    assert errors(with_agent(files=template_files(params=params))) == []


def test_connectionless_chat_template_compiles_with_starter_cards():
    agent = """---
title: Workspace triage
avatar: robot
models: { primary: chat, helpers: fast }
writes_without_approval: ["workspace:notify/page"]
starters:
  - { title: Investigate, hint: Check workspace evidence. }
---
Help workspace members investigate.
"""
    entries = with_agent(
        files=template_files(
            agent=agent,
            subscriptions="- chat: { access: members }\n  enabled: true\n",
            params="params: []\napprovals: []\n",
        )
    )
    assert errors(entries) == []
    compiled = compile_entries(entries)
    assert compiled["agents"]["pods"]["params"] == {"params": [], "approvals": []}
    front, _ = split_frontmatter(compiled["agents"]["pods"]["files"]["agent.md"])
    assert front["avatar"] == "robot"
    assert front["models"]["helpers"] == "fast"
    assert front["writes_without_approval"] == ["workspace:notify/page"]
    assert front["starters"] == [{"title": "Investigate", "hint": "Check workspace evidence."}]


def test_param_names_are_unique():
    params = PARAMS + "  - { name: namespace, title: Again, type: string }\n"
    params = params.replace("approvals:\n  - { task: k8s-base/add-note, policy: auto }\n", "") + (
        "approvals:\n  - { task: k8s-base/add-note, policy: auto }\n"
    )
    d = only(with_agent(files=template_files(params=params)), "E_AGENT_TEMPLATE_PARAM")
    assert d.file == "agents/pods/params.yaml"
    assert "duplicate" in d.message


def test_params_yaml_that_is_not_yaml_is_e_yaml():
    d = only(with_agent(files=template_files(params="params: [")), "E_YAML")
    assert d.file == "agents/pods/params.yaml"


def test_values_from_and_approvals_name_tasks_of_this_plugin():
    params = PARAMS.replace("values_from: k8s-base/poll", "values_from: k8s-base/nope")
    d = only(with_agent(files=template_files(params=params)), "E_AGENT_TEMPLATE_REF")
    assert d.file == "agents/pods/params.yaml"
    assert d.path == "/params/1/values_from"
    params = PARAMS.replace("task: k8s-base/add-note", "task: k8s-base/gone")
    d = only(with_agent(files=template_files(params=params)), "E_AGENT_TEMPLATE_REF")
    assert d.path == "/approvals/0/task"


def test_agent_frontmatter_is_validated_after_substituting_params():
    """`connections: [{{params.connection}}]` is not YAML until substituted."""
    agent = AGENT_MD.replace("models: { primary: chat }", "models: { primary: chat, x: 1 }")
    d = only(with_agent(files=template_files(agent=agent)), "E_SCHEMA")
    assert d.file == "agents/pods/agent.md"
    assert d.path == "/models"


def test_agent_frontmatter_unknown_key_is_refused():
    agent = AGENT_MD.replace("title: Pod responder", "title: Pod responder\ntools: [x]")
    d = only(with_agent(files=template_files(agent=agent)), "E_SCHEMA")
    assert d.file == "agents/pods/agent.md"
    assert "tools" in d.message


def test_agent_md_without_frontmatter_is_e_yaml():
    d = only(with_agent(files=template_files(agent="Just text.\n")), "E_YAML")
    assert d.file == "agents/pods/agent.md"


def test_subscriptions_are_validated_after_substituting_params():
    subs = SUBSCRIPTIONS.replace("- schedule: 15m", "- schedule: 15m\n  mode: workspace.chat")
    d = only(with_agent(files=template_files(subscriptions=subs)), "E_SCHEMA")
    assert d.file == "agents/pods/subscriptions.yaml"
    assert d.path == "/1"


def test_every_params_reference_names_a_declared_param():
    agent = AGENT_MD.replace("{{params.namespace}}", "{{params.nope}}")
    d = only(with_agent(files=template_files(agent=agent)), "E_AGENT_TEMPLATE_PARAM")
    assert d.file == "agents/pods/agent.md"
    assert "nope" in d.message
    subs = SUBSCRIPTIONS.replace('"{{params.namespace}}"', '"{{params.nope2}}"')
    d = only(with_agent(files=template_files(subscriptions=subs)), "E_AGENT_TEMPLATE_PARAM")
    assert d.file == "agents/pods/subscriptions.yaml"
    assert "nope2" in d.message


@pytest.mark.parametrize("ref", ["{{params.namespace.x}}", "{{ params.namespace | upper }}"])
def test_a_params_reference_that_is_not_a_plain_name_is_refused(ref):
    subs = SUBSCRIPTIONS.replace("Pod {{subject.title}}", "Pod " + ref)
    d = only(with_agent(files=template_files(subscriptions=subs)), "E_AGENT_TEMPLATE_PARAM")
    assert d.file == "agents/pods/subscriptions.yaml"
    assert "params.namespace" in d.message


def test_a_trigger_is_the_connection_param_and_a_trigger_type():
    subs = SUBSCRIPTIONS.replace("{{params.connection}}/pod.changed", "prod-cluster/pod.changed")
    d = only(with_agent(files=template_files(subscriptions=subs)), "E_AGENT_TEMPLATE_TRIGGER")
    assert d.file == "agents/pods/subscriptions.yaml"
    assert d.path == "/0/trigger"
    subs = SUBSCRIPTIONS.replace(
        "{{params.connection}}/pod.changed", "{{params.namespace}}/pod.changed"
    )
    d = only(with_agent(files=template_files(subscriptions=subs)), "E_AGENT_TEMPLATE_TRIGGER")
    assert "connection param" in d.message


def test_a_trigger_type_is_a_trigger_of_this_plugin():
    subs = SUBSCRIPTIONS.replace("pod.changed", "pod.gone")
    d = only(with_agent(files=template_files(subscriptions=subs)), "E_AGENT_TEMPLATE_TRIGGER")
    assert d.path == "/0/trigger"
    assert "pod.gone" in d.message


def test_writes_without_approval_names_tasks_of_this_plugin():
    agent = AGENT_MD.replace("kubernetes:k8s-base/add-note", "kubernetes:k8s-base/nope")
    d = only(with_agent(files=template_files(agent=agent)), "E_AGENT_TEMPLATE_REF")
    assert d.file == "agents/pods/agent.md"
    assert d.path == "/writes_without_approval/0"


@pytest.mark.parametrize("key", ["writes", "writes_require_approval"])
def test_current_plugin_write_keys_are_accepted_and_validate_refs(key):
    agent = AGENT_MD.replace("writes_without_approval:", f"{key}:")
    assert errors(with_agent(files=template_files(agent=agent))) == []
    missing = agent.replace("kubernetes:k8s-base/add-note", "kubernetes:k8s-base/nope")
    diagnostic = only(with_agent(files=template_files(agent=missing)), "E_AGENT_TEMPLATE_REF")
    assert diagnostic.path == f"/{key}/0"


def test_avatar_is_optional_string():
    agent = AGENT_MD.replace("title: Pod responder", "title: Pod responder\navatar: robot")
    assert errors(with_agent(files=template_files(agent=agent))) == []
    agent = agent.replace("avatar: robot", "avatar: [robot]")
    only(with_agent(files=template_files(agent=agent)), "E_SCHEMA")


def test_skills_only_support_exclusions():
    agent = AGENT_MD.replace("models:", "skills: {exclude: [k8s-base]}\nmodels:")
    assert errors(with_agent(files=template_files(agent=agent))) == []
    agent = agent.replace("exclude:", "include:")
    only(with_agent(files=template_files(agent=agent)), "E_SCHEMA")


def test_a_filter_names_a_task_of_this_plugin():
    subs = SUBSCRIPTIONS.replace("k8s-base/should-handle", "k8s-base/nope")
    d = only(with_agent(files=template_files(subscriptions=subs)), "E_AGENT_TEMPLATE_REF")
    assert d.file == "agents/pods/subscriptions.yaml"
    assert d.path == "/0/filter"


def test_refs_to_other_plugins_and_the_workspace_are_not_checked():
    agent = AGENT_MD.replace("workspace:notify/page", "other:thing/do")
    assert errors(with_agent(files=template_files(agent=agent))) == []


# -- compile ---------------------------------------------------------------------------------


def test_compile_carries_agent_templates():
    doc = compile_entries(with_agent())
    agents = doc["agents"]
    assert list(agents) == ["pods"]
    assert agents["pods"]["files"] == template_files()
    assert agents["pods"]["params"] == load_yaml(PARAMS)


def test_compile_without_templates_has_no_agents_key():
    assert "agents" not in compile_entries(with_event_tasks(kube_entries()))


def test_compile_refuses_an_invalid_template():
    entries = put(with_agent(), "agents/pods/params.yaml", "params: []\n")
    with pytest.raises(PluginInvalid):
        compile_entries(entries)


def test_compile_carries_creates_and_acts_on():
    doc = compile_entries(with_event_tasks(kube_entries()))
    task = next(t for t in doc["tasks"] if t["name"] == "add-note")
    assert task["creates"] == ["kubernetes/note"]
    assert task["actsOn"] == ["kubernetes/pod"]
    assert "creates" not in next(t for t in doc["tasks"] if t["name"] == "poll")


def test_template_entries_are_tree_entries():
    assert isinstance(with_agent()[0], TreeEntry)


def test_a_filter_may_be_a_task_with_inputs():
    subs = SUBSCRIPTIONS.replace(
        'filter: "kubernetes:k8s-base/should-handle"',
        'filter: { task: "kubernetes:k8s-base/should-handle", '
        'inputs: { ns: "{{params.namespace}}" } }',
    )
    assert errors(with_agent(files=template_files(subscriptions=subs))) == []


def test_a_filter_object_task_names_a_task_of_this_plugin():
    subs = SUBSCRIPTIONS.replace(
        'filter: "kubernetes:k8s-base/should-handle"',
        'filter: { task: "kubernetes:k8s-base/nope" }',
    )
    d = only(with_agent(files=template_files(subscriptions=subs)), "E_AGENT_TEMPLATE_REF")
    assert d.path == "/0/filter/task"


def test_filter_inputs_params_are_declared():
    subs = SUBSCRIPTIONS.replace(
        'filter: "kubernetes:k8s-base/should-handle"',
        'filter: { task: "kubernetes:k8s-base/should-handle", inputs: { ns: "{{params.nope}}" } }',
    )
    d = only(with_agent(files=template_files(subscriptions=subs)), "E_AGENT_TEMPLATE_PARAM")
    assert "nope" in d.message


def model_entries(models: str):
    agent = AGENT_MD.replace("models: { primary: chat }", f"models: {models}")
    return with_agent(files=template_files(agent=agent))


@pytest.mark.parametrize("tier", ["chat", "reasoning", "fast", "judge", "summarize"])
def test_each_platform_model_tier_validates(tier):
    assert not [d for d in errors(model_entries(f"{{ primary: {tier} }}"))]


@pytest.mark.parametrize("model", ["claude-sonnet-4-5", "openai/gpt-4.1", "gpt4", "us.anthropic:x"])
def test_a_model_id_validates(model):
    assert not [d for d in errors(model_entries(f"{{ primary: {model} }}"))]


@pytest.mark.parametrize("helper", ["fast", "claude-haiku-4-5"])
def test_helper_is_a_single_model_choice(helper):
    assert not errors(model_entries(f"{{ primary: chat, helpers: {helper} }}"))


def test_helper_list_is_rejected():
    only(model_entries("{ primary: chat, helpers: [fast, chat] }"), "E_SCHEMA")


@pytest.mark.parametrize("old,new", [("standard", "chat"), ("deep", "reasoning")])
def test_an_old_model_tier_is_an_error_with_a_hint(old, new):
    d = only(model_entries(f"{{ primary: {old} }}"), "E_MODEL_TIER")
    assert d.file == "agents/pods/agent.md"
    assert d.path == "/models/primary"
    assert f"use '{new}'" in d.message
    assert "chat | reasoning | fast | judge | summarize" in d.message


def test_an_unknown_model_tier_is_an_error():
    d = only(model_entries("{ primary: chat, helpers: turbo }"), "E_MODEL_TIER")
    assert d.path == "/models/helpers"
    assert "turbo" in d.message
    assert "use " not in d.message


def test_agent_template_compiles_explicit_event_update_coalescing():
    subscriptions = SUBSCRIPTIONS.replace("  match:", "  coalesceUpdates: true\n  match:")
    doc = compile_entries(with_agent(files=template_files(subscriptions=subscriptions)))
    assert (
        load_yaml(doc["agents"]["pods"]["files"]["subscriptions.yaml"])[0]["coalesceUpdates"]
        is True
    )


def dependency_agent(*, requires="^0.1", connector="kubernetes", event="incident.assigned"):
    plugin = {
        "apiVersion": "runwhen.com/plugin/v1",
        "name": "estate",
        "version": "0.1.0",
        "description": "Estate agent templates.",
        "license": "Apache-2.0",
    }
    if requires is not None:
        plugin["requires"] = {"kubernetes": requires}
    entries = [TreeEntry("plugin.yaml", dump(plugin).encode())]
    return with_agent(
        entries=entries,
        files=template_files(
            agent=(
                "---\ntitle: Estate on call\nconnections: [{{params.source}}]\n---\nInvestigate.\n"
            ),
            params=dump(
                {
                    "params": [
                        {
                            "name": "source",
                            "title": "Source",
                            "type": "connection",
                            "plugin": connector,
                        }
                    ]
                }
            ),
            subscriptions=dump(
                [{"event": "{{params.source}}/" + event, "match": {"assignment_group": "DB-Ops"}}]
            ),
        ),
    )


def event_dependency():
    from test_plugin_validate_events import with_event

    from runwhen_capability.plugin.deps import from_compiled

    return from_compiled(compile_entries(with_event()))


def test_agent_template_can_use_an_event_from_a_required_plugin():
    assert (
        validate_entries(dependency_agent(), dependencies={"kubernetes": event_dependency()}) == []
    )


def test_agent_template_cannot_use_an_event_from_an_unrequired_plugin():
    found = validate_entries(
        dependency_agent(requires=None), dependencies={"kubernetes": event_dependency()}
    )
    hits = [d for d in found if d.code == "E_AGENT_TEMPLATE_TRIGGER"]
    assert len(hits) == 1
    assert "estate" in hits[0].message


def test_agent_template_requires_the_dependency_event_definition_to_be_loaded():
    found = validate_entries(dependency_agent())
    hits = [d for d in found if d.code == "E_AGENT_TEMPLATE_TRIGGER"]
    assert len(hits) == 1
    assert "kubernetes" in hits[0].message


def test_agent_template_dependency_event_must_match_the_slot_connector():
    found = validate_entries(
        dependency_agent(connector="servicenow"), dependencies={"kubernetes": event_dependency()}
    )
    hits = [d for d in found if d.code == "E_AGENT_TEMPLATE_TRIGGER"]
    assert len(hits) == 1
    assert "servicenow" in hits[0].message and "kubernetes" in hits[0].message


def test_agent_template_dependency_event_must_satisfy_the_required_range():
    found = validate_entries(
        dependency_agent(requires="^0.2"), dependencies={"kubernetes": event_dependency()}
    )
    assert "E_REQUIRES_RANGE" in {d.code for d in found}
    assert "E_AGENT_TEMPLATE_TRIGGER" in {d.code for d in found}


def test_agent_template_dependency_event_match_fields_are_checked():
    entries = dependency_agent()
    entries = edit(entries, "agents/pods/subscriptions.yaml", "assignment_group:", "queue:")
    found = validate_entries(entries, dependencies={"kubernetes": event_dependency()})
    hits = [d for d in found if d.code == "E_AGENT_TEMPLATE_TRIGGER"]
    assert len(hits) == 1
    assert hits[0].path == "/0/match/queue"


def test_agent_template_unknown_dependency_event_names_the_searched_plugin():
    found = validate_entries(
        dependency_agent(event="incident.gone"), dependencies={"kubernetes": event_dependency()}
    )
    hits = [d for d in found if d.code == "E_AGENT_TEMPLATE_TRIGGER"]
    assert len(hits) == 1
    assert "kubernetes" in hits[0].message and "incident.gone" in hits[0].message


def test_two_connection_slots_keep_their_own_event_connector():
    entries = dependency_agent()
    entries = put(
        entries,
        "agents/pods/params.yaml",
        dump(
            {
                "params": [
                    {
                        "name": "source",
                        "title": "Kubernetes",
                        "type": "connection",
                        "plugin": "kubernetes",
                    },
                    {
                        "name": "other",
                        "title": "ServiceNow",
                        "type": "connection",
                        "plugin": "servicenow",
                    },
                ]
            }
        ),
    )
    entries = put(
        entries,
        "agents/pods/subscriptions.yaml",
        dump(
            [
                {"event": "{{params.source}}/incident.assigned"},
                {"event": "{{params.other}}/incident.assigned"},
            ]
        ),
    )
    found = validate_entries(entries, dependencies={"kubernetes": event_dependency()})
    hits = [d for d in found if d.code == "E_AGENT_TEMPLATE_TRIGGER"]
    assert len(hits) == 1
    assert hits[0].path == "/1/event"


def test_two_connection_slots_accept_events_from_their_own_required_connectors():
    from runwhen_capability.plugin.deps import from_compiled

    entries = dependency_agent()
    plugin = load_yaml(data_of(entries, "plugin.yaml"))
    plugin["requires"]["servicenow"] = "^0.1"
    entries = put(entries, "plugin.yaml", dump(plugin))
    entries = put(
        entries,
        "agents/pods/params.yaml",
        dump(
            {
                "params": [
                    {
                        "name": "source",
                        "title": "Kubernetes",
                        "type": "connection",
                        "plugin": "kubernetes",
                    },
                    {
                        "name": "other",
                        "title": "ServiceNow",
                        "type": "connection",
                        "plugin": "servicenow",
                    },
                ]
            }
        ),
    )
    entries = put(
        entries,
        "agents/pods/subscriptions.yaml",
        dump(
            [
                {"event": "{{params.source}}/incident.assigned"},
                {"event": "{{params.other}}/incident.assigned"},
            ]
        ),
    )
    dependency = event_dependency()
    # A second real compiled fixture defines the same event name for another connector.
    from test_plugin_validate_events import with_event

    second = compile_entries(
        [
            TreeEntry(
                entry.path, entry.data.replace(b"kubernetes", b"servicenow"), entry.executable
            )
            for entry in with_event()
        ]
    )
    assert (
        validate_entries(
            entries,
            dependencies={
                "kubernetes": dependency,
                "servicenow": from_compiled(second),
            },
        )
        == []
    )


def test_agent_template_uses_the_connector_exported_by_a_differently_named_required_plugin():
    from dataclasses import replace

    entries = edit(dependency_agent(), "plugin.yaml", "kubernetes: ^0.1", "monitoring-suite: ^0.1")
    dependency = replace(event_dependency(), name="monitoring-suite")
    assert validate_entries(entries, dependencies={"monitoring-suite": dependency}) == []


def test_an_own_plugin_event_requires_a_slot_of_its_connector():
    from test_plugin_validate_events import template

    entries = edit(
        template("event", "incident.assigned"),
        "agents/inc/params.yaml",
        "type: connection",
        "type: connection, plugin: servicenow",
    )
    found = [d for d in validate_entries(entries) if d.code == "E_AGENT_TEMPLATE_TRIGGER"]
    assert len(found) == 1
    assert "servicenow" in found[0].message and "kubernetes" in found[0].message


def test_long_connection_slot_names_keep_a_bounded_validation_placeholder():
    name = "s" * 64
    entries = dependency_agent()
    for filename in ("params.yaml", "agent.md", "subscriptions.yaml"):
        path = "agents/pods/" + filename
        entries = put(entries, path, data_of(entries, path).replace("source", name))
    assert validate_entries(entries, dependencies={"kubernetes": event_dependency()}) == []


@pytest.mark.parametrize("literal", ["connection-placeholder-source", "connection-placeholder-0-0"])
def test_a_literal_validation_placeholder_does_not_reference_a_connection_slot(literal):
    entries = edit(
        dependency_agent(), "agents/pods/subscriptions.yaml", "{{params.source}}", literal
    )
    found = validate_entries(entries, dependencies={"kubernetes": event_dependency()})
    assert [d.code for d in found if d.severity == "error"] == ["E_AGENT_TEMPLATE_TRIGGER"]


def test_a_dependency_mapping_cannot_alias_an_unrequired_plugin_owner():
    from dataclasses import replace

    dependency = replace(event_dependency(), name="unrequired")
    found = validate_entries(dependency_agent(), dependencies={"kubernetes": dependency})
    assert "E_AGENT_TEMPLATE_TRIGGER" in {d.code for d in found}


@pytest.mark.parametrize("escape", [r"\x30", r"\u0030", r"\U00000030"])
def test_an_escaped_literal_placeholder_does_not_reference_a_connection_slot(escape):
    entries = put(
        dependency_agent(),
        "agents/pods/subscriptions.yaml",
        '- event: "connection-placeholder-' + escape + '-0/incident.assigned"\n',
    )
    found = validate_entries(entries, dependencies={"kubernetes": event_dependency()})
    assert [d.code for d in found if d.severity == "error"] == ["E_AGENT_TEMPLATE_TRIGGER"]
