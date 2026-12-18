# Subjects and keys

Declare a connector's subjects once, next to its authentication methods:

```yaml
subjects:
  thread:
    title: Slack thread
    key: [team, channel, root_ts]
    message: ts
```

A key is an ordered list of unique top-level payload field names. The platform
joins their string or number values with `/`; values cannot be empty, null,
booleans, arrays or objects, and the resulting key cannot exceed 512 characters.
There are no key templates or vendor-specific transformations.

Every event naming this connector and subject supplies a `payloadSchema` declaring
all key fields as scalar strings or numbers. When `message` is declared, its field
must also exist in the payload schema. That optional field identifies the inbound
message a conversation reply answers as `inReplyTo`.

Every conversation `open` task returns a `keyFields` data output whose JSON Schema
contains the same scalar fields. The loader checks the event and open schemas.
Each conversation also provides at least one offline recording in
`tests/roundtrip/*.yaml`:

```yaml
open:
  outputs:
    keyFields: {team: T1, channel: C1, root_ts: '123.456'}
reply:
  payload: {team: T1, channel: C1, root_ts: '123.456', ts: '123.789'}
```

The loader validates both sides against their declared schemas and compares the
joined key values. Recordings ship in the archive so the same check runs when the
plugin loads. They do not execute scripts or contact the vendor.
