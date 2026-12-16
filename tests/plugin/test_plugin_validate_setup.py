"""runwhen_capability.plugin.validate: connection setup steps and trigger declarations
(INTERFACE 1.1-1.4); one test per semantic rule."""

from __future__ import annotations

import yaml
from _plugin_fixtures import EXAMPLES, edit, kube_entries, put, with_event_tasks

from runwhen_capability.contracts import load_yaml
from runwhen_capability.plugin import validate_entries

CONNECTOR = "connector/connector.yaml"
POLL_TASK, REFETCH_TASK = "k8s-base/poll", "k8s-base/refetch"


def errors(entries):
    return [d for d in validate_entries(entries) if d.severity == "error"]


def only(entries, code):
    hits = [d for d in validate_entries(entries) if d.code == code]
    assert len(hits) == 1, validate_entries(entries)
    return hits[0]


def dump(doc) -> str:
    return yaml.safe_dump(doc, sort_keys=False)


def indent(text: str, by: int) -> str:
    return "".join(" " * by + line + "\n" for line in text.splitlines())


def with_method(name: str, method: dict):
    """kube-mini plus an auth method `name`; a script it names is added as a file."""
    entries = kube_entries()
    if "script" in method:
        entries = put(entries, f"connector/{method['script']}", "x")
    return edit(
        entries, CONNECTOR, "permissions:", indent(dump({name: method}), 2) + "permissions:"
    )


def with_triggers(triggers: dict, entries=None):
    return edit(
        with_event_tasks(entries or kube_entries()),
        CONNECTOR,
        "permissions:",
        dump({"triggers": triggers}) + "permissions:",
    )


def method(steps: list, inputs: dict | None = None) -> dict:
    m = {"produces": "kubernetes/kubeconfig", "accepts": ["k8s-secret"], "native": "passthrough"}
    if inputs is not None:
        m["inputs"] = inputs
    m["setup"] = {"steps": steps}
    return m


def setup_of(steps: list, inputs: dict | None = None):
    return with_method("m", method(steps, inputs))


def trigger(**over) -> dict:
    t = {
        "title": "T",
        "deliveries": ["webhook"],
        "refetch": REFETCH_TASK,  # a webhook delivery needs refetch, parse or fieldPaths
        "webhook": {
            "secret": "generated",
            "scheme": {"type": "hmac-sha256", "signatureHeader": "X-Sig"},
        },
    }
    t.update(over)
    return t


def action(id="a", **over) -> dict:
    s = {"id": id, "type": "external-action", "title": "T", "actor": "A", "instructions": "do it"}
    s.update(confirm="done", **over)
    return s


def secret(id="s", **over) -> dict:
    return {"id": id, "type": "secret", "keys": [{"name": "k", "title": "K"}], **over}


# -- valid examples ----------------------------------------------------------------


def test_the_linear_api_key_method_and_issue_changed_trigger_validate():
    """DESIGN 2.7; poll and refetch name tasks of this plugin, so they are kube-mini's."""
    doc = load_yaml((EXAMPLES / "connector" / "synthetic-linear-setup.yaml").read_text())
    api_key = doc["authMethods"]["api-key"]
    api_key["produces"] = "kubernetes/kubeconfig"
    triggers = doc["triggers"]
    triggers["issue.changed"]["poll"] = POLL_TASK
    triggers["issue.changed"]["refetch"] = REFETCH_TASK
    entries = with_triggers(triggers, with_method("api-key", api_key))
    assert errors(entries) == []


def test_the_gke_method_with_a_when_on_the_secret_step_validates():
    doc = load_yaml((EXAMPLES / "connector" / "synthetic-gke-setup.yaml").read_text())
    assert errors(with_method("gke", doc["authMethods"]["gke"])) == []


# -- one invalid example per rule --------------------------------------------------


def test_step_ids_are_unique_within_a_method():
    d = only(setup_of([{"id": "a", "type": "verify"}, secret("a")]), "E_SETUP_STEP")
    assert d.path == "/authMethods/m/setup/steps/1/id"
    assert "duplicate" in d.message


def test_when_names_an_earlier_step():
    steps = [action("a", when={"step": "s", "equals": "x"}), secret("s")]
    d = only(setup_of(steps), "E_SETUP_STEP")
    assert d.path == "/authMethods/m/setup/steps/0/when/step"
    assert "earlier" in d.message


def test_when_names_a_choose_or_secret_step():
    steps = [action("a"), action("b", when={"step": "a", "equals": "x"})]
    d = only(setup_of(steps), "E_SETUP_STEP")
    assert d.path == "/authMethods/m/setup/steps/1/when/step"
    assert "choose or secret" in d.message


def test_verify_appears_at_most_once():
    d = only(
        setup_of([{"id": "a", "type": "verify"}, {"id": "b", "type": "verify"}]), "E_SETUP_STEP"
    )
    assert d.path == "/authMethods/m/setup/steps/1"
    assert "verify" in d.message


def test_input_step_names_a_declared_input():
    steps = [{"id": "a", "type": "input", "inputs": ["nope"]}]
    d = only(setup_of(steps, {"x": {"type": "string"}}), "E_SETUP_STEP")
    assert d.path == "/authMethods/m/setup/steps/0/inputs/0"
    assert "not an input" in d.message


def test_input_step_does_not_ask_for_a_derived_input():
    steps = [{"id": "a", "type": "input", "inputs": ["x"]}]
    d = only(setup_of(steps, {"x": {"type": "string", "derived": True}}), "E_SETUP_STEP")
    assert d.path == "/authMethods/m/setup/steps/0/inputs/0"
    assert "derived" in d.message


def test_template_variable_outside_the_fixed_set():
    d = only(setup_of([action(instructions="use {{runner.nope}}")]), "E_SETUP_TEMPLATE")
    assert d.path == "/authMethods/m/setup/steps/0/instructions"
    assert "runner.nope" in d.message


def test_template_with_a_filter_is_refused():
    d = only(setup_of([action(instructions="{{ connection.name | upper }}")]), "E_SETUP_TEMPLATE")
    assert "connection.name | upper" in d.message


def test_template_inputs_must_be_declared():
    steps = [action(instructions="{{inputs.project}}")]
    d = only(setup_of(steps, {"x": {"type": "string"}}), "E_SETUP_TEMPLATE")
    assert "inputs.project" in d.message


def test_template_answers_must_be_an_earlier_step():
    steps = [action("a", instructions="{{answers.s}}"), secret("s")]
    d = only(setup_of(steps), "E_SETUP_TEMPLATE")
    assert d.path == "/authMethods/m/setup/steps/0/instructions"
    assert "answers.s" in d.message


def test_template_in_a_command_is_checked_and_known_variables_pass():
    ok = action(
        "a",
        commands=[
            {
                "title": "c",
                "template": "x {{ runner.cloudIdentity.principal }} {{platform.egressIps}}",
            }
        ],
    )
    assert errors(setup_of([ok])) == []
    bad = action("a", commands=[{"title": "c", "template": "{{trigger.webhook.url}}"}])
    d = only(setup_of([bad]), "E_SETUP_TEMPLATE")
    assert d.path == "/authMethods/m/setup/steps/0/commands/0/template"
    for name in ("event.webhook.url", "event.webhook.scheme"):  # D165 names: event setups only, too
        bad = action("a", commands=[{"title": "c", "template": "{{" + name + "}}"}])
        assert only(setup_of([bad]), "E_SETUP_TEMPLATE").path.endswith("/commands/0/template")


def test_event_edge_secret_is_only_for_triggers():
    d = only(setup_of([secret(store="event-edge")]), "E_SETUP_STEP")
    assert d.path == "/authMethods/m/setup/steps/0/store"
    assert "triggers" in d.message


def test_poll_and_refetch_name_a_task_in_this_plugin():
    entries = with_triggers(
        {
            "t": trigger(
                deliveries=["schedule"], schedule="2m", poll="k8s-base/nope", refetch="nope/x"
            )
        }
    )
    paths = sorted(d.path for d in validate_entries(entries) if d.code == "E_TRIGGER_TASK_UNKNOWN")
    assert paths == ["/triggers/t/poll", "/triggers/t/refetch"]


def test_a_provided_secret_needs_exactly_one_event_edge_secret_step():
    t = trigger()
    t["webhook"]["secret"] = "provided"
    d = only(with_triggers({"t": t}), "E_TRIGGER")
    assert d.path == "/triggers/t/webhook/secret"
    t["setup"] = {"steps": [secret("s1", store="event-edge"), secret("s2", store="event-edge")]}
    d = only(with_triggers({"t": t}), "E_TRIGGER")
    assert d.path == "/triggers/t/webhook/secret"
    t["setup"] = {"steps": [secret("s1", store="event-edge")]}
    assert errors(with_triggers({"t": t})) == []


def test_a_trigger_secret_step_is_event_edge_with_one_key():
    t = trigger()
    t["setup"] = {"steps": [secret("s1")]}
    d = only(with_triggers({"t": t}), "E_SETUP_STEP")
    assert d.path == "/triggers/t/setup/steps/0/store"
    keys = [{"name": "a", "title": "A"}, {"name": "b", "title": "B"}]
    t["setup"] = {"steps": [secret("s1", store="event-edge", keys=keys)]}
    d = only(with_triggers({"t": t}), "E_SETUP_STEP")
    assert d.path == "/triggers/t/setup/steps/0/keys"


def test_a_schedule_delivery_needs_a_schedule_and_a_poll_task():
    t = trigger(deliveries=["schedule"])
    del t["webhook"]
    paths = sorted(
        d.path for d in validate_entries(with_triggers({"t": t})) if d.code == "E_TRIGGER"
    )
    assert paths == ["/triggers/t/poll", "/triggers/t/schedule"]


def test_the_schedule_is_at_least_a_minute():
    t = trigger(deliveries=["schedule"], schedule="30s", poll=POLL_TASK)
    del t["webhook"]
    d = only(with_triggers({"t": t}), "E_TRIGGER")
    assert d.path == "/triggers/t/schedule"
    t["schedule"] = "60s"
    assert errors(with_triggers({"t": t})) == []


def test_a_webhook_delivery_needs_a_webhook_block():
    t = trigger()
    del t["webhook"]
    d = only(with_triggers({"t": t}), "E_TRIGGER")
    assert d.path == "/triggers/t/webhook"


def test_a_timestamp_is_a_field_or_a_header_not_both():
    t = trigger()
    t["webhook"]["scheme"].update(timestampField="ts", timestampHeader="X-Ts")
    d = only(with_triggers({"t": t}), "E_TRIGGER")
    assert d.path == "/triggers/t/webhook/scheme/timestampHeader"


def test_a_lone_closing_brace_pair_is_text_but_an_unclosed_template_is_not():
    patch = """kubectl patch sa x -p '{"metadata":{"annotations":{"a":"{{ runner.name }}"}}}'"""
    assert errors(setup_of([action(commands=[{"title": "c", "template": patch}])])) == []
    d = only(setup_of([action(instructions="{{ a {{ connection.name }} }}")]), "E_SETUP_TEMPLATE")
    assert "unclosed" in d.message


def test_template_answers_may_name_a_step_id_that_starts_with_a_digit():
    choose = {
        "id": "2fa",
        "type": "choose",
        "title": "T",
        "options": [{"value": "v", "title": "V"}],
    }
    assert errors(setup_of([choose, action(instructions="{{ answers.2fa }}")])) == []


def test_an_empty_template_is_refused():
    d = only(setup_of([action(instructions="{{}}")]), "E_SETUP_TEMPLATE")
    assert "{{}}" in d.message


def choose(id="c", **over) -> dict:
    opts = [{"value": "a", "title": "A"}, {"value": "b", "title": "B"}]
    return {"id": id, "type": "choose", "title": "T", "options": opts, **over}


def test_template_answers_name_only_an_earlier_choose_step():
    d = only(setup_of([secret("s"), action(instructions="{{ answers.s }}")]), "E_SETUP_TEMPLATE")
    assert "choose step" in d.message and "secret.ref" in d.message
    d = only(setup_of([action("x"), action(instructions="{{ answers.x }}")]), "E_SETUP_TEMPLATE")
    assert "answers.x" in d.message
    assert errors(setup_of([choose(), action(instructions="{{ answers.c }}")])) == []


def test_only_spaces_pad_a_template_variable():
    for text in ("{{\tconnection.name}}", "{{\n connection.name }}", "{{ connection.name\n}}"):
        d = only(setup_of([action(instructions=text)]), "E_SETUP_TEMPLATE")
        assert "only spaces" in d.message
    assert errors(setup_of([action(instructions="{{   connection.name }}")])) == []


def test_triple_open_braces_are_refused():
    d = only(setup_of([action(instructions="{{{connection.name}}}")]), "E_SETUP_TEMPLATE")
    assert d.path == "/authMethods/m/setup/steps/0/instructions"
    assert "{{{" in d.message


def test_when_values_are_options_of_a_fixed_list_choose_step():
    d = only(setup_of([choose(), action(when={"step": "c", "equals": "z"})]), "E_SETUP_STEP")
    assert d.path == "/authMethods/m/setup/steps/1/when/equals"
    assert "'z'" in d.message
    d = only(setup_of([choose(), action(when={"step": "c", "in": ["a", "z"]})]), "E_SETUP_STEP")
    assert d.path == "/authMethods/m/setup/steps/1/when/in/1"
    assert errors(setup_of([choose(), action(when={"step": "c", "in": ["a", "b"]})])) == []


def test_when_on_an_options_from_choose_step_is_not_checked():
    dynamic = {"id": "c", "type": "choose", "title": "T", "optionsFrom": "runner.credentials"}
    assert errors(setup_of([dynamic, action(when={"step": "c", "equals": "anything"})])) == []


def test_a_webhook_block_needs_a_webhook_delivery():
    t = trigger(deliveries=["schedule"], schedule="2m", poll=POLL_TASK)
    d = only(with_triggers({"t": t}), "E_TRIGGER")
    assert d.path == "/triggers/t/webhook"
    assert "deliveries" in d.message


def test_a_generated_secret_takes_no_event_edge_secret_step():
    t = trigger(setup={"steps": [secret("s1", store="event-edge")]})
    d = only(with_triggers({"t": t}), "E_TRIGGER")
    assert d.path == "/triggers/t/webhook/secret"
    assert "generated" in d.message


def test_secret_keys_allow_environment_names_and_optional_fields():
    steps = [
        {
            "id": "credentials",
            "type": "secret",
            "keys": [
                {"name": "AWS_ACCESS_KEY_ID", "title": "Access key ID"},
                {"name": "AWS_SECRET_ACCESS_KEY", "title": "Secret access key"},
                {"name": "AWS_SESSION_TOKEN", "title": "Session token", "optional": True},
            ],
        }
    ]
    assert errors(setup_of(steps)) == []
