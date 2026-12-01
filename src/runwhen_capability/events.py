"""Events (D165): `events/<name>/event.yaml`, the fixed task contracts of its sources, and the
D144 envelope helper that fills `match` from `matchFields`.

    spec = load_event_dir(Path("events/incident-assigned"))
    check_event_tasks(spec, tasks_doc)          # [] when the sources' tasks fit their contracts
    envelope(spec, subject_key="sys_id", kind="created", version="1", payload=row)

`EventSpec.from_legacy` maps an `integration.yaml` trigger block onto the same model, for
`rwtask upconvert` and for validating the legacy layout the same way. Standard library, pydantic
and the contracts only; the plugin loader and `rwtask` call in, nothing here imports them.

Task contracts (one task per source; undeclared inputs/outputs pass, a declared mismatch
is an error):

- poll: inputs `cursor` (plus `filter` when the poll declares filters), outputs `events`,
  `nextCursor`.
- webhook with `ref`: inputs `ref`, outputs `events`.
- webhook without `ref`: inputs `body`, `headers`, outputs `events`.

`events` is an `rw.events.v1` output (a plain `schema:` output named `events` is accepted, as for
legacy triggers).
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from .contracts import load_yaml, validate
from .contracts.models.event import Event

__all__ = [
    "E_EVENT",
    "E_EVENT_CONTRACT",
    "E_EVENT_SCHEMA_MISSING",
    "E_EVENT_TASK_UNKNOWN",
    "EventError",
    "EventProblem",
    "EventSpec",
    "check_event_tasks",
    "envelope",
    "load_event_dir",
    "load_event_files",
]

E_EVENT = "E_EVENT"
E_EVENT_TASK_UNKNOWN = "E_EVENT_TASK_UNKNOWN"
E_EVENT_CONTRACT = "E_EVENT_CONTRACT"
E_EVENT_SCHEMA_MISSING = "E_EVENT_SCHEMA_MISSING"

EVENT_FILE = "event.yaml"
TASKS_FILE = "tasks.yaml"
EVENTS_KIND = "rw.events.v1"
MIN_POLL_SECONDS = 60  # papi's poll scheduler ticks once a minute
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600}

# A legacy `trigger.webhook.scheme` field that moves into `sources.webhook.auth` unchanged.
_SCHEME_FIELDS = (
    "signatureHeader",
    "encoding",
    "prefix",
    "timestampField",
    "timestampHeader",
    "toleranceSeconds",
)


class EventProblem:
    """One finding: `code` is an E_EVENT* code, `path` a JSON pointer into event.yaml (or ""),
    `file` the folder-relative file it is about."""

    __slots__ = ("code", "file", "message", "path")

    def __init__(self, code: str, file: str, path: str, message: str) -> None:
        self.code, self.file, self.path, self.message = code, file, path, message

    def __repr__(self) -> str:
        return f"EventProblem({self.code}, {self.file}{self.path}: {self.message})"


class EventError(ValueError):
    """An event folder or a legacy trigger that cannot be turned into an `EventSpec`."""

    def __init__(self, problems: list[EventProblem]) -> None:
        self.problems = problems
        super().__init__(
            "; ".join(f"{p.code} {p.file}{p.path}: {p.message}" for p in problems)
            or "invalid event"
        )


def _get(doc: Any, dotted: str) -> Any:
    """`doc` at the dotted path, None when any step is missing."""
    for part in dotted.split("."):
        if not isinstance(doc, Mapping) or part not in doc:
            return None
        doc = doc[part]
    return doc


class EventSpec(Event):
    """`events/<name>/event.yaml` (contracts/schemas/event.schema.json) with the SDK's helpers."""

    @classmethod
    def from_legacy(
        cls,
        name: str,
        trigger_block: Mapping[str, Any],
        connector: str,
        *,
        follow_ups: bool = False,
    ) -> EventSpec:
        """An `integration.yaml` `triggers.<name>` block as an event.

        `deliveries: [schedule]` becomes `sources.poll` (`poll` task every `schedule`), and
        `deliveries: [webhook]` becomes `sources.webhook` (`webhook.scheme` and `secret` become
        `auth`; `recordRef` becomes `ref` with the `refetch` task, or a `parse` task takes the
        body). `subject.type`, `title`, `description`, `payloadSchema` and `setup` carry over.
        Task refs stay the legacy `<skill>/<task>`; `updates` and `fieldPaths` have no field of
        their own: the trigger an `updates` names is the one that gets `follow_ups` (see
        `from_legacy_triggers`).
        Raises `EventError` when the block has no source this model can express.
        """
        block = dict(trigger_block)
        deliveries = block.get("deliveries") or []
        sources: dict[str, Any] = {}
        problems: list[EventProblem] = []

        def bad(path: str, message: str) -> None:
            problems.append(EventProblem(E_EVENT, f"triggers/{name}", path, message))

        if "schedule" in deliveries:
            if isinstance(block.get("poll"), str) and block.get("schedule"):
                sources["poll"] = {"task": block["poll"], "every": block["schedule"]}
            else:
                bad("", "delivers by schedule, so it needs poll and schedule")
        if "webhook" in deliveries:
            webhook = block.get("webhook") or {}
            scheme = webhook.get("scheme") or {}
            auth: dict[str, Any] = {"type": scheme.get("type")}
            for key in _SCHEME_FIELDS:
                if key in scheme:
                    auth[key] = scheme[key]
            for src, dst in (
                ("secret", "secret"),
                ("eventIdHeader", "eventIdHeader"),
                ("eventTypeHeader", "eventTypeHeader"),
            ):
                if src in webhook:
                    auth[dst] = webhook[src]
            source: dict[str, Any] = {"auth": auth}
            if isinstance(block.get("parse"), str):
                source["task"] = block["parse"]
            elif isinstance(block.get("refetch"), str) and webhook.get("recordRef"):
                source["task"] = block["refetch"]
                source["ref"] = webhook["recordRef"]
            else:
                bad(
                    "/webhook",
                    "a webhook needs `parse`, or `refetch` with webhook.recordRef "
                    "(fieldPaths-only triggers have no event equivalent)",
                )
            if "setup" in block:
                source["setup"] = block["setup"]
            sources["webhook"] = source
        if not sources and not problems:
            bad("/deliveries", "no schedule or webhook delivery to make a source of")
        if problems:
            raise EventError(problems)

        doc: dict[str, Any] = {
            "apiVersion": "runwhen.com/event/v1",
            "connector": connector,
            "name": name,
            "subject": (block.get("subject") or {}).get("type"),
            "sources": sources,
        }
        for key in ("title", "description"):
            if key in block:
                doc[key] = block[key]
        if "payloadSchema" in block:
            doc["payloadSchema"] = block["payloadSchema"]
        if follow_ups:
            doc["followUps"] = True
        found = [
            EventProblem(E_EVENT, f"triggers/{name}", v.path, v.message)
            for v in validate("event", doc)
        ]
        if found:
            raise EventError(found)
        spec = cls.model_validate(doc)
        found = [
            EventProblem(E_EVENT, f"triggers/{name}", where, message)
            for where, message in _source_problems(spec)
        ]
        if found:
            raise EventError(found)
        return spec

    @classmethod
    def from_legacy_triggers(
        cls, connector: str, triggers: Mapping[str, Mapping[str, Any]]
    ) -> dict[str, EventSpec]:
        """Every `triggers.<name>` block of an integration as events. A trigger that another
        names in `updates` gets `followUps: true`."""
        updated = {b.get("updates") for b in triggers.values() if isinstance(b, Mapping)}
        return {
            name: cls.from_legacy(name, block, connector, follow_ups=name in updated)
            for name, block in triggers.items()
        }

    def to_doc(self) -> dict[str, Any]:
        """The event.yaml document (no defaults, no nulls)."""
        return self.model_dump(mode="json", exclude_none=True, exclude_unset=True)


def _source_problems(spec: Event) -> list[tuple[str, str]]:
    """(pointer, message) for the source rules the schema cannot express: a poll `every` of at
    least MIN_POLL_SECONDS, and a poll `filter` that is a subset of `matchFields` (as papi)."""
    poll = spec.sources.poll
    if poll is None:
        return []
    out: list[tuple[str, str]] = []
    seconds = int(poll.every[:-1]) * _UNIT_SECONDS[poll.every[-1]]
    if seconds < MIN_POLL_SECONDS:
        out.append(
            (
                "/sources/poll/every",
                f"poll every {poll.every!r} is under {MIN_POLL_SECONDS}s",
            )
        )
    declared = set(spec.matchFields or {})
    unknown = [f.root for f in poll.filter or [] if f.root not in declared]
    if unknown:
        out.append(
            (
                "/sources/poll/filter",
                f"poll filter {unknown} must be a subset of matchFields {sorted(declared)}",
            )
        )
    return out


def _tasks_by_name(tasks: Any) -> dict[str, Mapping]:
    """`tasks` is a parsed tasks.yaml (`{tasks: [...]}`), a list of tasks, or `{name: task}`."""
    if isinstance(tasks, Mapping) and "tasks" in tasks:
        tasks = tasks["tasks"]
    if isinstance(tasks, Mapping):
        return {str(k): v for k, v in tasks.items() if isinstance(v, Mapping)}
    return {
        t["name"]: t
        for t in tasks or []
        if isinstance(t, Mapping) and isinstance(t.get("name"), str)
    }


def _task_problems(spec: Event, tasks: Any) -> list[tuple[str, str, str]]:
    """(code, pointer, message) for each source whose task is missing or breaks its contract."""
    by_name = _tasks_by_name(tasks)
    out: list[tuple[str, str, str]] = []
    sources = spec.sources
    wanted: list[tuple[str, str, set[str], set[str]]] = []
    if sources.poll is not None:
        ins = {"cursor"} | ({"filter"} if sources.poll.filter else set())
        wanted.append(("poll", sources.poll.task.root, ins, {"events", "nextCursor"}))
    if sources.webhook is not None:
        hook = sources.webhook
        ins = {"ref"} if hook.ref else {"body", "headers"}
        wanted.append(("webhook", hook.task.root, ins, {"events"}))
    for source, ref, ins, outs in wanted:
        where = f"/sources/{source}/task"
        task = by_name.get(ref)
        if task is None:
            out.append((E_EVENT_TASK_UNKNOWN, where, f"{source} task {ref!r} is not in tasks.yaml"))
            continue
        declared_in = task.get("inputs")
        if isinstance(declared_in, Mapping) and set(declared_in) != ins:
            out.append(
                (
                    E_EVENT_CONTRACT,
                    where,
                    f"{source} task {ref!r} declares inputs {sorted(declared_in)}; "
                    f"the {source} contract is {sorted(ins)}",
                )
            )
        declared_out = task.get("outputs")
        if isinstance(declared_out, Mapping):
            if set(declared_out) != outs:
                out.append(
                    (
                        E_EVENT_CONTRACT,
                        where,
                        f"{source} task {ref!r} declares outputs {sorted(declared_out)}; "
                        f"the {source} contract is {sorted(outs)}",
                    )
                )
            events = declared_out.get("events")
            if isinstance(events, Mapping) and "kind" in events and events["kind"] != EVENTS_KIND:
                out.append(
                    (
                        E_EVENT_CONTRACT,
                        where,
                        f"{source} task {ref!r} output `events` is kind {events['kind']!r}, "
                        f"not {EVENTS_KIND}",
                    )
                )
    return out


def check_event_tasks(spec: Event, tasks: Any) -> list[str]:
    """Messages for each source task that is missing from `tasks` (a parsed tasks.yaml, a task
    list or `{name: task}`) or whose declared inputs/outputs differ from the source's fixed
    contract. `[]` is ok."""
    return [message for _code, _where, message in _task_problems(spec, tasks)]


def load_event_files(files: Mapping[str, bytes]) -> tuple[EventSpec | None, list[EventProblem]]:
    """The event folder given as `{relative path: bytes}` (event.yaml, tasks.yaml, schemas/...).
    Returns the spec (None when event.yaml is unusable) and every problem found."""
    problems: list[EventProblem] = []
    if EVENT_FILE not in files:
        return None, [EventProblem(E_EVENT, EVENT_FILE, "", "the folder has no event.yaml")]
    try:
        doc = load_yaml(files[EVENT_FILE].decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError, ValueError, RecursionError) as exc:
        return None, [EventProblem(E_EVENT, EVENT_FILE, "", f"not valid YAML 1.2: {exc}")]
    if not isinstance(doc, dict):
        return None, [EventProblem(E_EVENT, EVENT_FILE, "", "must be a YAML mapping")]
    violations = validate("event", doc)
    if violations:
        return None, [EventProblem(E_EVENT, EVENT_FILE, v.path, v.message) for v in violations]
    spec = EventSpec.model_validate(doc)
    for where, message in _source_problems(spec):
        problems.append(EventProblem(E_EVENT, EVENT_FILE, where, message))

    tasks_doc: Any = None
    if TASKS_FILE not in files:
        problems.append(
            EventProblem(E_EVENT_TASK_UNKNOWN, TASKS_FILE, "", "the folder has no tasks.yaml")
        )
    else:
        try:
            tasks_doc = load_yaml(files[TASKS_FILE].decode("utf-8"))
        except (UnicodeDecodeError, yaml.YAMLError, ValueError, RecursionError) as exc:
            problems.append(EventProblem(E_EVENT, TASKS_FILE, "", f"not valid YAML 1.2: {exc}"))
    if tasks_doc is not None:
        for code, where, message in _task_problems(spec, tasks_doc):
            problems.append(EventProblem(code, EVENT_FILE, where, message))

    ref = spec.payloadSchema.root if spec.payloadSchema is not None else None
    if ref is not None:
        target = _folder_path(ref)
        if target is None or target not in files:
            problems.append(
                EventProblem(
                    E_EVENT_SCHEMA_MISSING,
                    EVENT_FILE,
                    "/payloadSchema",
                    f"payload schema {ref!r} is not a file of the event folder",
                )
            )
    return spec, problems


def _folder_path(ref: str) -> str | None:
    """`./schemas/x.json` as the folder-relative `schemas/x.json`; None if it leaves the folder."""
    parts: list[str] = []
    for part in ref.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            return None
        parts.append(part)
    return "/".join(parts) or None


def load_event_dir(path: str | Path) -> EventSpec:
    """Read `events/<name>/` (event.yaml, tasks.yaml, schemas/...) into an `EventSpec`.

    Raises `EventError` when event.yaml breaks the schema, a source names a task that is not in
    the folder's tasks.yaml, a task breaks its source's contract, or the payloadSchema file is
    missing."""
    root = Path(path)
    files = {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }
    spec, problems = load_event_files(files)
    if problems or spec is None:
        raise EventError(problems)
    return spec


def envelope(
    spec: Event,
    *,
    subject_key: str,
    kind: str,
    version: str,
    payload: Mapping[str, Any],
    external_id: str | None = None,
    title: str | None = None,
    state: str | None = None,
    self_: bool = False,
) -> dict[str, Any]:
    """One D144 event envelope (an item of an `rw.events.v1` output). `subject.type` is the
    spec's; `match` holds each `matchFields` path read from `payload` (a dotted path; a missing
    or null value leaves the key out)."""
    subject: dict[str, Any] = {"type": spec.subject.root, "key": subject_key}
    for key, value in (("external_id", external_id), ("title", title), ("state", state)):
        if value is not None:
            subject[key] = value
    match: dict[str, Any] = {}
    for name, field in (spec.matchFields or {}).items():
        value = _get(payload, field.path.root)
        if value is not None:
            match[name] = value
    return {
        "subject": subject,
        "kind": kind,
        "self": self_,
        "version": version,
        "match": match,
        "payload": dict(payload),
    }
