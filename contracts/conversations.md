# Conversation contracts (RB8 / CN9)

A plugin or workspace may declare flat `conversations/<slug>/` folders beside
`events/`, `connectors/` and `skills/`. Each contains `conversation.yaml`,
`tasks.yaml`, `scripts/`, optional `lib/` and `schemas/`, and the required
`tests/roundtrip/*.yaml` recordings. The contract schema is
`schemas/conversation.schema.json` (`runwhen.com/conversation/v1`).

`connector`, `subject`, `key`, `open`, `post` and `effects` are required; `update`
and `replies: {event: <event name>}` are optional. Task bindings name tasks in the
folder's `runwhen.com/tasks/v1` document. A binding may describe its target inputs
with `inputs: {channel: string}`. Effects describe the unapproved posting path
an administrator enables. All compiled tasks in the folder have
`role: conversation`, including tasks not directly bound to an operation. The
`post` binding must name a write task (`readOnly: false`) with a nonempty task
`effects` list, including for post-only conversations.

Keys contain literal text and `{{field}}` placeholders, with optional spaces
inside the braces and dotted paths into nested objects. Expressions and filters
are refused. Fields must be nonempty strings or numbers; no case folding or
vendor-specific transformation occurs.

## Runner task ABI

The SDK injects the harness inputs into every bound open/post/update task. Authors
may omit `tasks.yaml` inputs entirely. The compiled `inputs` and `inputSchema`
contain the ABI, and both participate in the task hash. A task cannot bind both
open and post/update because those input envelopes differ; post and update may
share a task.

Open receives exactly:

```yaml
target: {channel: C1}
message: {text: Report ready, kind: final}
operationId: run/episode/output/0
```

All three fields are required. `conversation.open.inputs` declares fields **inside
`target`**, using compact schema notation, for example `inputs: {channel: string,
region: 'string?'}`. Fields are required unless their notation ends in `?`.
`target` is a strict object: unknown properties are refused. Without open inputs,
it accepts only `{}`. `inputs: {target: string}` therefore expects
`target: {target: value}`; it never declares an additional top-level task input.

Post and update receive exactly:

```yaml
subject: {type: thread, key: T1/C1/123.456}
state: {vendor_state: {root_ts: '123.456'}}
message: {text: Report ready, kind: final, messageId: optional-status-id}
operationId: run/episode/output/1
```

All four top-level fields are required. Subject contains required string `type`
and `key` fields and refuses other properties. State is an opaque object with
arbitrary properties. Message contains required nonblank string `text` and
`kind: progress|final`; optional string `messageId` is at most 255 characters.
Message refuses other properties. Operation identity is a nonempty string.
Every envelope refuses extra top-level fields.

Explicit `tasks.yaml` declarations may document matching reserved fields. The
SDK preserves their descriptions and examples while enforcing the ABI's types,
schemas and required constraints. Optional/defaulted reserved fields, conflicting
schemas and arbitrary extra task inputs are rejected with `E_CONVERSATION_ABI`.
Other knobs belong in settings or open's target object. Object declarations can
use the generated inline schemas or equivalent schemas from local schema files;
scalar operationId declarations need only `type: string`, with ABI nonemptiness
still enforced by compilation.

## Recorded round trips

Every conversation must include at least one direct `tests/roundtrip/*.yaml`:

```yaml
open:
  outputs: {team: T1, channel: C1, root_ts: '123.456'}
reply:
  payload: {team: T1, channel: C1, root_ts: '123.456'}
```

These are recorded task output fields and normalized reply payloads, not task
invocations. The SDK never executes a script or contacts a vendor for this check.
It validates recorded open output values against their resolved output schemas
and the recorded reply payload against the matching event payload schema, using
the SDK's offline, RE2-based JSON Schema validator. It then renders the
conversation's key template against both mappings and requires exactly equal
keys. Every fixture must pass; missing fields, invalid fixtures,
missing recordings and unequal keys prevent validation and compilation.
Post-only conversations also require recordings proving their key contract.

Unlike ordinary authoring tests, these small recordings remain in the loaded
plugin and archive so the same gate runs when an archive is loaded. Other tests
under a conversation folder remain excluded. Recordings must contain sanitized,
nonsecret values.

## Compiled document

The optional `conversations` map is keyed by folder slug. Each value contains
`conversation` (the authored mapping), `replyable` (a derived boolean), and
`postOnlyReason` when replies cannot be routed. `taskRefs` maps `open`, `post`
and optional `update` to fully qualified task refs. Task refs use
`<plugin>:conversation-<slug>/<task>` with `dir: conversations/<slug>`.

Replyability requires a matching event name with the same connector and subject,
a payload schema declaring every key field, and open task outputs declaring every
key field as a scalar string or number. Schema structure is checked before
recorded values are evaluated; malformed schemas and impossible recordings fail
validation. Missing or incompatible event contracts, or fields without scalar
type guarantees, downgrade to post-only; they
do not bypass the required round-trip gate. An absent `replies` declaration also
compiles as post-only. Workspace revisions use exactly the same validation.
