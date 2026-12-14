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
`role: conversation`, including tasks not directly bound to an operation. Every
`post` list entry must name a write task (`readOnly: false`) with a nonempty task
`effects` list, including for post-only conversations.

Keys contain literal text and `{{field}}` placeholders, with optional spaces
inside the braces and dotted paths into nested objects. Expressions and filters
are refused. Fields must be nonempty strings or numbers; no case folding or
vendor-specific transformation occurs.

## Credential selection

`open`, `post` and optional `update` are nonempty lists. Each entry contains `task`
and optional target `inputs`. The task's own `credentials` is the only declaration
of which credential type it serves, resolving task defaults and existing string
and object credential forms. Every listed task requires exactly one credential
type declared by the conversation's connector. Listing a task twice or listing
two tasks with the same credential type for one operation is invalid.

```yaml
open:
  - task: open
    inputs: {channel: string}
  - task: open-webhook
post:
  - task: post
update:
  - task: update
```

The connection's auth method `produces` selects the one listed task requiring that
type before a task run is created; its inputs validate the target. There is no
default or fallback. For each auth method, matching every declared operation
provides the full conversation; matching only `open` when `post` is declared is
send only (no replies and no conversation row); matching nothing does not offer
the conversation. Every other partial match is invalid. At least one auth method
must be able to use the conversation.

Auth method `supports` controls discovery and events only. Conversation references
are rejected there. An explicit `supports: []` disables discovery and events, so a
webhook method can remain available solely for send-only conversation delivery.
A send-only open task may omit key outputs without downgrading full methods.
Key-output and recorded round-trip checks apply to every open task whose resolved
credential type also has a listed post task, including tasks inheriting
`defaults.credentials`, regardless of auth-method presence. Every recorded proof
is validated against each such open task's output schemas; list order never
selects a default proof target. Send-only open tasks skip these key/output-schema
checks. Missing scalar key guarantees uniformly downgrade replyability,
independently of operation availability.

Scalar key outputs may use underscores (for example `root_ts`); task declarations,
compiled outputs, leases and result envelopes preserve those names unchanged.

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
operationStartedAt: "2026-12-13T14:15:00.123456Z"
```

All four fields are required. `conversation.open.inputs` declares fields **inside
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
operationStartedAt: "2026-12-13T14:15:00.123456Z"
```

All five top-level fields are required. Subject contains required string `type`
and `key` fields and refuses other properties. State is an opaque object with
arbitrary properties. Message contains required nonblank string `text` and
`kind: progress|final`; optional string `messageId` is at most 255 characters.
Two other message fields are optional (RB8a):

- `summary`: a string of at most 4000 characters, using `deliver_report`'s bound.
  The delivery service forwards the original summary field; it never extracts
  one from markdown. It is absent on ordinary say messages and failures.
- `links`: a strict object permitting only `continue`, an HTTPS URI of at most
  2048 characters with a nonempty authority. The delivery service supplies the authorized session link
  ending in `?continue=1` on external final messages. Never log this URL.

`text` remains the full markdown body. Plugins must post successfully when either
optional field is absent, must never invent summaries or construct Continue links,
and must show a supplied Continue link on post-only deliveries.
Message refuses other properties. Operation identity is a nonempty string.
Every envelope refuses extra top-level fields.

`operationStartedAt` is required on every open, post and update (RB8b). It is an
RFC 3339 UTC timestamp ending in uppercase `Z`, compiled as a `datetime` input
with a `date-time` format and UTC spelling constraint. The delivery service uses
the receipt's immutable `created_at`; conversation tests use their test row's
`created_at`. Every retry of the same operation sends the same value. It is a
search bound only: keep it out of message text and payload digests. A bounded
vendor-history search starts five minutes before it, never from `ctx.now()`.
A match on any page settles a retry; only a complete search can establish that
nothing was posted. An incomplete search without a match fails closed and
reports that the message may already exist. Plugins with another reconciliation
method still accept the field and may ignore it.

Explicit `tasks.yaml` declarations may document matching reserved fields. The
SDK preserves their descriptions and examples while enforcing the ABI's types,
schemas and required constraints. Optional/defaulted reserved fields, conflicting
schemas and arbitrary extra task inputs are rejected with `E_CONVERSATION_ABI`.
Other knobs belong in settings or open's target object. Object declarations can
use the generated inline schemas or equivalent schemas from local schema files;
scalar operationId declarations need only `type: string`, with ABI nonemptiness
still enforced by compilation. Explicit `operationStartedAt` declarations use
`type: datetime`; compilation enforces the UTC pattern even if it is omitted
from the declaration.

## Harness review metadata

The harness may add three optional message fields on any operation. Agent-facing
message tools do not set these fields; plugins that do not use them ignore them.

- `outcome`: `success`, `neutral` or `cancelled`, allowed only with `kind: final`.
  A progress message carrying any outcome is refused by the compiled ABI.
- `revision`: a string of at most 255 characters identifying the subject version
  this message concerns. Omission names no revision.
- `author`: an object with required nonempty string `id` and optional string `name`.
  No other properties are accepted. The id distinguishes the speaking agent.

A GitHub conversation uses the revision for the Check Run's commit and the author
id to keep separate sticky comments for separate agents. Its absent outcome is
neutral; absent revision means sticky text only, with no Check Run. These vendor
semantics belong to the plugin, while the SDK enforces the envelope types.

## Event-started conversations

`post` and `update` must work with `state: {}`. Derive the destination and any
required current vendor fields from the subject key and the connection. State is
only a cache: reject a key outside the connection and cached identity fields that
disagree with the key. An incoming event can create the conversation without ever
calling `open`, so an earlier open result cannot be required to post its first reply.

Every replyable conversation must include a recorded successful task scenario at
`tests/<post-task>/*.yaml` for each bound post task, with explicit `inputs.state: {}`.
Use the ordinary recorded task format, complete subject/message/operation inputs,
and `expect.status: ok`. Compilation checks the scenario and required ABI inputs;
it does not execute scripts or vendor requests. Run `rwtask test` to replay the
recording and prove the implementation. Missing or malformed evidence fails with
`E_CONVERSATION_POST_FIXTURE`. Conversations without reply support are exempt.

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
plugin and archive so the same gate runs when an archive is loaded. Conversation task scenario YAML files at `tests/<task>/*.yaml` also remain packaged
so archive loading can repeat the empty-state post gate. Other conversation test
files remain excluded. Recordings must contain sanitized,
nonsecret values.

## Compiled document

The optional `conversations` map is keyed by folder slug. Each value contains
`conversation` (the authored mapping), `replyable` (a derived boolean), and
`postOnlyReason` when replies cannot be routed. `operations` maps `open`, `post`
and optional `update` to nonempty lists:

```yaml
operations:
  open:
    - taskRef: demo:conversation-thread/open
      credentialType: demo/token
      inputs: {channel: string}
    - taskRef: demo:conversation-thread/open-webhook
      credentialType: demo/webhook
      inputs: {}
  post:
    - taskRef: demo:conversation-thread/post
      credentialType: demo/token
      inputs: {}
```

Each item contains a fully qualified `taskRef`, the task's sole `credentialType`,
and target `inputs` (empty when omitted). Task refs use
`<plugin>:conversation-<slug>/<task>` with `dir: conversations/<slug>`.

Replyability requires a matching event name with the same connector and subject,
a payload schema declaring every key field, and open task outputs declaring every
key field as a scalar string or number. Schema structure is checked before
recorded values are evaluated; malformed schemas and impossible recordings fail
validation. Missing or incompatible event contracts, or fields without scalar
type guarantees, downgrade to post-only; they
do not bypass the required round-trip gate. An absent `replies` declaration also
compiles as post-only. Workspace revisions use exactly the same validation.
