"""runwhen_capability.events and event.schema.json (D165): the schema, load_event_dir, the fixed
task contracts, from_legacy (Linear's real trigger block), the envelope's `match`, and the
`event:` alias in agent subscriptions."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from runwhen_capability.contracts import load_yaml, validate
from runwhen_capability.events import (
    E_EVENT,
    E_EVENT_SCHEMA_MISSING,
    E_EVENT_TASK_UNKNOWN,
    EventError,
    EventSpec,
    check_event_tasks,
    envelope,
    load_event_dir,
)

# The two examples of notes 15 section 11.
ASSIGNED = """
apiVersion: runwhen.com/event/v1
connector: servicenow
name: incident.assigned
title: Incident assigned to a group
subject: incident
payloadSchema: ./schemas/incident.v1.json
matchFields:
  assignment_group: {path: assignment_group.name, type: string}
  priority:         {path: priority, type: integer}
sources:
  poll: {task: poll-assigned, every: 1m}
followUps: true
"""

UPDATED = """
apiVersion: runwhen.com/event/v1
connector: servicenow
name: incident.updated
subject: incident
payloadSchema: ./schemas/incident.v1.json
sources:
  webhook:
    auth: {type: bearer, secret: generated}
    ref: sys_id
    task: get-incident
followUps: true
"""

# Linear's integration.yaml `triggers.issue.changed` (runwhen-plugins origin/main).
LINEAR_TRIGGER = """
title: Issue created, updated or closed
deliveries: [webhook, schedule]
schedule: 2m
poll: linear-base/poll-issues
refetch: linear-base/get-issue-event
subject: { type: issue }
payloadSchema: ./schemas/issue-event.v1.json
webhook:
  secret: provided
  scheme:
    type: hmac-sha256
    signatureHeader: Linear-Signature
    encoding: hex
    timestampField: webhookTimestamp
    toleranceSeconds: 60
  eventIdHeader: Linear-Delivery
  eventTypeHeader: Linear-Event
  recordRef: data.id
setup:
  steps:
    - id: register-webhook
      type: external-action
      title: Register the webhook in Linear and paste its signing secret
      actor: Linear workspace admin
      instructions: Open Settings, API, Webhooks, New webhook.
      confirm: I created the webhook
    - id: signing-secret
      type: secret
      keys: [{ name: signingSecret, title: Linear signing secret }]
      store: event-edge
"""

POLL_TASKS = """
apiVersion: runwhen.com/tasks/v1
tasks:
  - name: poll-assigned
    title: Poll
    description: Poll
    script: scripts/poll.py
    readOnly: true
    inputs: {cursor: {type: string, default: ""}}
    outputs:
      events: {kind: rw.events.v1}
      nextCursor: {schema: "string"}
"""

HOOK_TASKS = """
apiVersion: runwhen.com/tasks/v1
tasks:
  - name: get-incident
    title: Get
    description: Get
    script: scripts/get.py
    readOnly: true
    inputs: {ref: {type: string}}
    outputs:
      events: {kind: rw.events.v1}
"""


def doc(text: str) -> dict:
    return load_yaml(textwrap.dedent(text))


def schema_errors(d: dict) -> list[str]:
    return [f"{v.path}: {v.message}" for v in validate("event", d)]


def folder(tmp_path: Path, event: str, tasks: str | None, schemas=("incident.v1.json",)) -> Path:
    root = tmp_path / "ev"
    (root / "schemas").mkdir(parents=True)
    (root / "event.yaml").write_text(event)
    if tasks is not None:
        (root / "tasks.yaml").write_text(tasks)
    for name in schemas:
        (root / "schemas" / name).write_text("{}")
    return root


# -- schema --------------------------------------------------------------------


@pytest.mark.parametrize("text", [ASSIGNED, UPDATED])
def test_schema_accepts_the_notes_examples(text):
    assert schema_errors(doc(text)) == []


def test_schema_accepts_hmac_webhook_with_setup_and_poll_filter():
    d = doc(ASSIGNED)
    d["sources"]["poll"]["filter"] = ["assignment_group"]
    d["sources"]["webhook"] = {
        "auth": {"type": "hmac-sha256", "signatureHeader": "X-Sig", "encoding": "hex"},
        "task": "parse",
        "setup": {
            "steps": [
                {
                    "id": "go",
                    "type": "external-action",
                    "title": "t",
                    "actor": "a",
                    "instructions": "i",
                    "confirm": "c",
                }
            ]
        },
    }
    assert schema_errors(d) == []


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.pop("sources"),
        lambda d: d.update(sources={}),
        lambda d: d.update(extra=1),
        lambda d: d.update(apiVersion="runwhen.com/event/v2"),
        lambda d: d.pop("subject"),
        lambda d: d.pop("connector"),
        lambda d: d["matchFields"]["priority"].update(type="array"),
        lambda d: d["matchFields"]["priority"].pop("path"),
        lambda d: d["matchFields"].update(bad={"path": "a..b", "type": "string"}),
        lambda d: d["sources"]["poll"].pop("every"),
        lambda d: d["sources"]["poll"].update(every="soon"),
        lambda d: d["sources"]["poll"].update(every="1h30m"),
        lambda d: d["sources"]["poll"].update(filter=["not-a-field"]),
        lambda d: d.update(description=""),
        lambda d: d["sources"].update(push={}),
        lambda d: d.update(followUps="yes"),
        lambda d: d["sources"].update(webhook={"auth": {"type": "hmac-sha256"}, "task": "t"}),
        lambda d: d["sources"].update(webhook={"auth": {"type": "basic"}, "task": "t"}),
        lambda d: d["sources"].update(webhook={"auth": {"type": "bearer"}}),
        lambda d: d["sources"].update(
            webhook={"auth": {"type": "bearer", "prefix": "x"}, "task": "t"}
        ),
    ],
)
def test_schema_rejects(mutate):
    d = doc(ASSIGNED)
    mutate(d)
    assert schema_errors(d) != []


# -- load_event_dir ------------------------------------------------------------


def test_load_event_dir_reads_a_good_folder(tmp_path):
    spec = load_event_dir(folder(tmp_path, ASSIGNED, POLL_TASKS))
    assert isinstance(spec, EventSpec)
    assert spec.name == "incident.assigned"
    assert spec.sources.poll.task.root == "poll-assigned"
    assert spec.matchFields["priority"].type.value == "integer"
    assert spec.followUps is True


def test_load_event_dir_unknown_task(tmp_path):
    root = folder(tmp_path, ASSIGNED, HOOK_TASKS)
    with pytest.raises(EventError) as caught:
        load_event_dir(root)
    assert [p.code for p in caught.value.problems] == [E_EVENT_TASK_UNKNOWN]


def test_load_event_dir_missing_tasks_file(tmp_path):
    with pytest.raises(EventError) as caught:
        load_event_dir(folder(tmp_path, ASSIGNED, None))
    assert caught.value.problems[0].code == E_EVENT_TASK_UNKNOWN


def test_load_event_dir_missing_payload_schema(tmp_path):
    with pytest.raises(EventError) as caught:
        load_event_dir(folder(tmp_path, ASSIGNED, POLL_TASKS, schemas=()))
    assert [p.code for p in caught.value.problems] == [E_EVENT_SCHEMA_MISSING]


def test_load_event_dir_schema_violation(tmp_path):
    with pytest.raises(EventError) as caught:
        load_event_dir(folder(tmp_path, ASSIGNED + "bogus: 1\n", POLL_TASKS))
    assert caught.value.problems[0].code == E_EVENT


@pytest.mark.parametrize(
    ("old", "new", "where"),
    [
        ("every: 1m}", "every: 30s}", "/sources/poll/every"),
        ("every: 1m}", "every: 1m, filter: [state]}", "/sources/poll/filter"),
    ],
)
def test_load_event_dir_source_rules(tmp_path, old, new, where):
    # papi's rules (plugins/events.py): poll every >= 60s, filter a subset of matchFields.
    with pytest.raises(EventError) as caught:
        load_event_dir(folder(tmp_path, ASSIGNED.replace(old, new), POLL_TASKS))
    assert [(p.code, p.path) for p in caught.value.problems if p.code == E_EVENT] == [
        (E_EVENT, where)
    ]


def test_description_is_optional_and_accepted():
    d = doc(ASSIGNED)
    d["description"] = "Fires when an incident lands on a group."
    assert schema_errors(d) == []
    assert EventSpec.model_validate(d).description == d["description"]


# -- check_event_tasks ---------------------------------------------------------


def spec_of(text: str) -> EventSpec:
    return EventSpec.model_validate(doc(text))


def tasks_of(text: str) -> dict:
    return load_yaml(text)


def test_poll_contract_ok_and_undeclared_ok():
    assert check_event_tasks(spec_of(ASSIGNED), tasks_of(POLL_TASKS)) == []
    bare = {"tasks": [{"name": "poll-assigned"}]}
    assert check_event_tasks(spec_of(ASSIGNED), bare) == []


def test_poll_contract_mismatches():
    wrong_in = POLL_TASKS.replace("{cursor:", "{since:")
    assert "inputs" in check_event_tasks(spec_of(ASSIGNED), tasks_of(wrong_in))[0]
    no_cursor = POLL_TASKS.replace("      nextCursor", "      other")
    assert "outputs" in check_event_tasks(spec_of(ASSIGNED), tasks_of(no_cursor))[0]
    plain = POLL_TASKS.replace("{kind: rw.events.v1}", "{kind: rw.filter.v1}")
    assert "rw.events.v1" in check_event_tasks(spec_of(ASSIGNED), tasks_of(plain))[0]


def test_poll_filter_adds_the_filter_input():
    d = doc(ASSIGNED)
    d["sources"]["poll"]["filter"] = ["f"]
    spec = EventSpec.model_validate(d)
    assert check_event_tasks(spec, tasks_of(POLL_TASKS))  # cursor only: filter missing
    both = POLL_TASKS.replace("inputs: {cursor:", "inputs: {filter: {type: string}, cursor:")
    assert check_event_tasks(spec, tasks_of(both)) == []


def test_webhook_ref_and_body_contracts():
    spec = spec_of(UPDATED)
    assert check_event_tasks(spec, tasks_of(HOOK_TASKS)) == []
    assert check_event_tasks(spec, tasks_of(HOOK_TASKS.replace("{ref:", "{body:")))
    d = doc(UPDATED)
    d["sources"]["webhook"].pop("ref")
    no_ref = EventSpec.model_validate(d)
    assert check_event_tasks(no_ref, tasks_of(HOOK_TASKS))  # declares ref, needs body+headers
    parse = HOOK_TASKS.replace(
        "{ref: {type: string}}", "{body: {type: object}, headers: {type: object}}"
    )
    assert check_event_tasks(no_ref, tasks_of(parse)) == []


def test_unknown_task_is_reported():
    assert "not in tasks.yaml" in check_event_tasks(spec_of(UPDATED), {"tasks": []})[0]


# -- from_legacy ---------------------------------------------------------------


def test_from_legacy_linear_issue_changed():
    spec = EventSpec.from_legacy("issue.changed", doc(LINEAR_TRIGGER), "linear")
    assert (spec.connector.root, spec.name, spec.subject.root) == (
        "linear",
        "issue.changed",
        "issue",
    )
    assert spec.title == "Issue created, updated or closed"
    assert spec.payloadSchema.root == "./schemas/issue-event.v1.json"
    poll = spec.sources.poll
    assert (poll.task.root, poll.every) == ("linear-base/poll-issues", "2m")
    hook = spec.sources.webhook
    assert (hook.task.root, hook.ref.root) == ("linear-base/get-issue-event", "data.id")
    auth = hook.auth
    assert auth.type.value == "hmac-sha256"
    assert auth.secret.value == "provided"
    assert auth.signatureHeader.root == "Linear-Signature"
    assert auth.eventIdHeader.root == "Linear-Delivery"
    assert auth.toleranceSeconds == 60
    assert [s.id.root for s in hook.setup.steps] == ["register-webhook", "signing-secret"]
    assert not spec.followUps
    assert schema_errors(spec.to_doc()) == []


def test_from_legacy_triggers_gives_updates_targets_follow_ups():
    triggers = {
        "incident.assigned": {
            "title": "Assigned",
            "deliveries": ["schedule"],
            "schedule": "1m",
            "poll": "snow/poll-assigned",
            "subject": {"type": "incident"},
            "updates": "incident.updated",
        },
        "incident.updated": {
            "title": "Updated",
            "deliveries": ["webhook"],
            "refetch": "snow/get-incident-event",
            "subject": {"type": "incident"},
            "webhook": {"secret": "generated", "scheme": {"type": "bearer"}, "recordRef": "sys_id"},
        },
    }
    specs = EventSpec.from_legacy_triggers("servicenow", triggers)
    assert not specs["incident.assigned"].followUps
    assert specs["incident.updated"].followUps is True
    assert specs["incident.updated"].sources.webhook.auth.type.value == "bearer"


def test_from_legacy_parse_task_has_no_ref():
    block = doc(LINEAR_TRIGGER)
    block.update(deliveries=["webhook"], parse="linear-base/parse")
    spec = EventSpec.from_legacy("issue.changed", block, "linear")
    assert spec.sources.poll is None
    assert spec.sources.webhook.ref is None
    assert spec.sources.webhook.task.root == "linear-base/parse"


def test_from_legacy_refuses_a_fieldpaths_only_webhook():
    block = {
        "title": "t",
        "deliveries": ["webhook"],
        "subject": {"type": "x"},
        "fieldPaths": {"subjectKey": "id"},
        "webhook": {"secret": "generated", "scheme": {"type": "bearer"}},
    }
    with pytest.raises(EventError):
        EventSpec.from_legacy("x.y", block, "c")


# -- envelope ------------------------------------------------------------------


def test_envelope_fills_match_from_matchfields():
    spec = spec_of(ASSIGNED)
    payload = {"assignment_group": {"name": "DB-Ops"}, "priority": 2, "number": "INC1"}
    env = envelope(
        spec,
        subject_key="abc",
        kind="created",
        version="2026-12-01T10:02:11Z",
        payload=payload,
        external_id="INC1",
        title="DB latency",
    )
    assert env["subject"] == {
        "type": "incident",
        "key": "abc",
        "external_id": "INC1",
        "title": "DB latency",
    }
    assert env["match"] == {"assignment_group": "DB-Ops", "priority": 2}
    assert env["self"] is False
    assert env["payload"] == payload
    assert validate("rw.events.v1", [env]) == []


def test_envelope_missing_value_leaves_the_key_out():
    spec = spec_of(ASSIGNED)
    env = envelope(
        spec,
        subject_key="k",
        kind="updated",
        version="1",
        payload={"assignment_group": None},
        self_=True,
        state="New",
    )
    assert env["match"] == {}
    assert env["self"] is True
    assert env["subject"]["state"] == "New"


# -- agent subscriptions alias -------------------------------------------------


def subs(item: dict) -> list:
    return validate("agent-subscriptions", [item])


def test_subscriptions_accept_event_and_trigger_alias():
    assert subs({"event": "snow-org/incident.assigned", "match": {"priority": [1, 2]}}) == []
    assert subs({"trigger": "snow-org/incident.assigned"}) == []


def test_subscriptions_need_exactly_one_of_event_or_trigger():
    assert subs({"event": "snow-org/a.b", "trigger": "snow-org/a.b"}) != []
    assert subs({"match": {"x": 1}}) != []
    assert subs({"event": "snow-org/a.b", "chat": {}}) != []


def test_from_legacy_carries_description_and_checks_the_poll_floor():
    block = doc(LINEAR_TRIGGER)
    block["description"] = "Linear issue changes."
    assert EventSpec.from_legacy("issue.changed", block, "linear").description == (
        "Linear issue changes."
    )
    block["schedule"] = "30s"
    with pytest.raises(EventError) as caught:
        EventSpec.from_legacy("issue.changed", block, "linear")
    assert [p.path for p in caught.value.problems] == ["/sources/poll/every"]


# D169/D171: audited Slack ingress and identity claims, never authorization claims.
def test_schema_and_model_accept_audited_slack_profile():
    d = doc(UPDATED)
    d["sources"]["webhook"].update(
        auth={"type": "slack", "secret": "provided"}, ref="slack.message"
    )
    assert schema_errors(d) == []
    assert EventSpec.model_validate(d).sources.webhook.auth.type.value == "slack"


@pytest.mark.parametrize("profile", ["python", "slack-custom", "teams", "unknown"])
def test_schema_rejects_unknown_verification_profiles(profile):
    d = doc(UPDATED)
    d["sources"]["webhook"]["auth"] = {"type": profile, "secret": "provided"}
    assert schema_errors(d)


def actor_event(actor):
    event = envelope(spec_of(ASSIGNED), subject_key="k", kind="created", version="1", payload={})
    event["actor"] = actor
    return event


def test_schema_accepts_optional_opaque_actor_identity():
    actor = {"authority": "T0123", "id": "U0123"}
    assert validate("rw.events.v1", [actor_event(actor)]) == []


@pytest.mark.parametrize(
    "actor",
    [
        {},
        {"authority": "T1"},
        {"id": "U1"},
        {"authority": "", "id": "U1"},
        {"authority": "T1", "id": ""},
        {"authority": "T1", "id": 1},
        {"authority": "T1", "id": "U1", "role": "admin"},
        {"authority": "T1", "id": "U1", "email": "user@example.com"},
        {"authority": "T1", "id": "U1", "runwhenId": "123"},
        {"authority": "T" * 256, "id": "U1"},
        {"authority": "T1", "id": "U" * 256},
    ],
)
def test_schema_rejects_untrusted_authorization_claims_and_malformed_actor(actor):
    assert validate("rw.events.v1", [actor_event(actor)])
