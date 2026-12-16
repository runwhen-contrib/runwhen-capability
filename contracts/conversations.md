# Conversations and notifications

A conversation is a two-way topic. A notification sends a message once. Both use
connector-owned credentials and task bindings; the agent's subscription decides
which topics to speak in and which notifications to send.

## Conversations

A `conversations/<name>/` folder contains `conversation.yaml`, `tasks.yaml`,
`scripts/`, optional `lib/` and `schemas/`, and required `tests/roundtrip/*.yaml`:

```yaml
apiVersion: runwhen.com/conversation/v2
connector: slack
subject: thread
title: Slack thread
target: {channel: {type: string, title: Channel ID}}
open: [{task: open}]
post: [{task: post}]
update: [{task: update}]
reply: [{task: post}]
```

`update` and `reply` are optional. The connector declares the subject's keys;
[Subjects and keys](subjects-and-keys.md) describes their schemas and recordings.
Conversation v1, `key` templates and `replies` mappings are rejected. Publish a new
major plugin version when migrating.

`target` maps field names to JSON Schemas. Every declared field is required unless
its schema has `optional: true`. The open task receives these values under
`target`. Post, update and reply receive `subject: {type, key}` and opaque `state`.
They also accept the optional `inReplyTo` message identifier. Reply and post may
bind the same task. Source conversations can post with `state: {}`; each post task
requires a successful recorded `tests/<task>/*.yaml` proving that empty-state path.

All operations receive `message`, `operationId` and `operationStartedAt`. A message
contains `text`, `kind: progress|final`, optional summary, message ID and review
metadata, and optional `links.continue` (an HTTPS link). The operation start is a
UTC RFC3339 timestamp. Tasks may document the reserved inputs but cannot weaken
the harness schema. Extra task knobs belong in settings.

Each operation is a nonempty list of local task bindings. Tasks require exactly
one credential type declared by the connector, including inherited task defaults.
The connection's authentication method selects the binding whose credential type
it produces. Duplicate tasks or credential types are refused. A method that can
perform any operation must support every operation declared by the conversation;
send-only webhooks belong in notifications. Post tasks are writes with nonempty
`effects`. Compiled tasks have `role: conversation` and an explicit folder `dir`.

## Notifications

A `notifications/<name>/` folder contains `notification.yaml`, `tasks.yaml` and
scripts, with optional lib, schemas and task test fixtures:

```yaml
apiVersion: runwhen.com/notification/v1
connector: slack
title: Slack incoming webhook
target: {}
send: [{task: send}]
format: {style: summary-then-link, maxChars: 3500}
```

A send task receives `target`, `message`, `operationId` and `operationStartedAt`.
It returns ledger objects. It receives no subject or conversation state. Each
binding requires one connector credential and is a write with nonempty effects.
Compiled tasks have `role: notification`; the compiled notification's `operations`
contains only `send`.

Built-in email does not require a plugin. Subscription `notifications` lists its
explicit email addresses or groups and may set `when: always|changed|failed`.
Subscription `conversations` lists `source`, `source: <type>`, or a connection and
conversation type with its target. `progress` controls interim speech and
`replyWindow` controls how long an opened topic is held. The in-app report is
always present; `outputs` and followers are not subscription configuration.

Use `{source: true, progress: false}` to silence progress on the inferred source
conversation, or `{source: comments, progress: false}` to select a named type.
