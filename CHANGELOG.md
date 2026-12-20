# Changelog

This project follows [Semantic Versioning](https://semver.org/). Releases are git tags `v<version>`
with the wheel and sdist attached to the GitHub Release.

## Unreleased

Agent triggers, event envelopes and agent templates (agent-package INTERFACE 1, 3, 5; D143, D144, D147, D149). Additive in the schemas; `rwtask validate` adds two trigger rules that a 0.7.0 trigger can fail: a webhook trigger needs `refetch`, `parse` or `fieldPaths`, and a poll task needs an output of kind `rw.events.v1` (a plain `events` schema output only warns). Every plugin in runwhen-plugins still validates with no errors.

### Changed

- **Task environment**: a task inherits `RW_SYNC_ALLOW_HTTP` from its host when the host sets it (every other `RW_*` variable is still stripped), so a host whose papi is plain http on loopback (RunWhen Desktop) lets sync clients, including the copies plugins vendor, post to it.
- **Conversation replies** must work from the subject key and connection with empty state. Replyable conversations require a successful recorded empty-state post scenario for every listed post task; conversation task scenario YAML files are retained in archives so validation repeats the gate.

- **BREAKING: conversation operations** require immutable `operationStartedAt` on open, post and update. The compiled ABI enforces an RFC 3339 UTC timestamp ending in `Z`, shared by every retry and used only as a history search bound.

- **BREAKING: agent approval exemptions** use `writes_without_approval` instead of `writes` and `writes_require_approval`; both retired fields are rejected. All other writes require approval. `models.helpers` is one optional model choice, and `avatar` is an optional string (up to 500 characters). Skills remain exclusion-only.

- **Agent chat access** now follows papi: `chat: {access: members|admins}` (default `members`) and optional `enabled`. Retired `users` / `groups` keys are rejected.

- **BREAKING: agent model tiers are the platform's** (`models.primary` / `models.helpers`): `chat | reasoning | fast | judge | summarize` replace `fast | standard | deep`. A value that is a single lowercase word (`^[a-z]+$`) must be one of those tiers, else `rwtask validate` reports the new `E_MODEL_TIER` (a model id such as `claude-sonnet-4-5` or `openai/gpt-4.1` still passes). Migrate templates: `standard` -> `chat`, `deep` -> `reasoning`; `fast` is unchanged.

### Added

- The `file` credential reference kind (RunWhen Desktop host logins, e.g. `host:kube-context/<name>`) is accepted again in connections, auth plans and leases. A `file` reference requires `ref` and rejects `fieldRefs`.

- Agent subscriptions accept an optional `concurrency` on event, schedule and manual entries: the most runs of that subscription working at once, a whole number from 1 to 20 (default 1). A delivery over the cap is recorded as a skipped run and dropped, not queued. Chat entries reject it.

- Conversation message envelopes accept optional harness `outcome` (`success`, `neutral`, `cancelled`, final messages only), `revision` (up to 255 characters), and `author` (`id`, optional `name`) fields. The compiled ABI validates these fields on every conversation operation.

- Task output names permit underscores after their initial lowercase letter, including conversation key fields such as `root_ts`, consistently across declarations, compiled tasks, leases, result envelopes and generated models. Other identifier rules are unchanged.

- **BREAKING: conversation operations** are always nonempty task lists. Each task requires exactly one connector credential type; duplicate tasks/types and partial auth-method availability are rejected. Compiled `operations` carry lists of task refs, credential types and target inputs, replacing default task refs and credential overrides. Auth-method `supports` accepts only discovery and events; `supports: []` permits conversation-only methods. Key outputs and every recorded round-trip proof are checked for every open task with a matching post credential type, including inherited task credentials; send-only opens skip those checks. Conversation messages accept optional bounded `summary` and `links.continue` fields.

- **Cross-plugin agent templates**: multiple typed connection slots retain their connector identity. Subscriptions may reference events defined by required plugins when the supplied dependency satisfies its version range; event connectors and match fields are checked per slot. Dependency views preserve compiled event definitions.

- **Connectionless agent templates and starters**: `params: []` is valid; connected templates may declare several typed connection parameters. Agent frontmatter accepts up to four strict `{title, hint}` starter cards with nonblank text bounded to 120 and 1000 characters, respectively.

- **Compiled `events` block** (D165; for papi): `compiled-plugin` gets an optional `events` object, one entry per `events/<folder>/` (both layouts): `{event, tasks, schemas}` = `event.yaml` and `tasks.yaml` parsed, and the folder's `schemas/*.json` parsed, keyed by folder-relative path (`schemas/issue-event.v1.json`). Omitted when there are no event folders, so such plugins compile byte-identically. Event tasks stay in `tasks[]`.
- **Events (D165)**: `event.schema.json` (`events/<n>/event.yaml`), `runwhen_capability.events` (`EventSpec`, `load_event_dir`, `check_event_tasks`, `EventSpec.from_legacy`, `envelope`), `rwtask validate` checks for `events/<n>/` (`E_EVENT`, `E_EVENT_TASK_UNKNOWN`, `E_EVENT_CONTRACT`, `E_EVENT_SCHEMA_MISSING`), and `event:` (alias `trigger:`) in agent subscriptions. Legacy `triggers` still validate.
- **The v2 plugin layout** (D158 D159; plugin-format-v2 S1): `connectors/<n>/` (connector.yaml, tasks.yaml, scripts/, lib/, auth/, schemas/), `discovery/<n>/` (discovery.yaml, tasks.yaml, types.yaml, attributes.yaml, relationships.yaml, ...), `events/<n>/` (event.yaml, tasks.yaml, ...) and `templates/agents/<n>/` load next to the old `connector/` + `agents/`; the old layout is unchanged. A plugin uses one layout (`E_LAYOUT_MIXED`), one connector and at most one discovery for now (`E_LAYOUT`). The loader folds the new folders into the old in-memory shape, so `compiled-plugin/v1` stays the same document: the tasks of a connector, discovery or event folder are in `tasks[]` (never in `skills[]`) with `skill` = `<kind>-<folder>` (`connector-linear`), `ref` = `<plugin>:<kind>-<folder>/<task>` and a new optional `dir` (the folder; omitted for a skill task, which means `skills/<skill>`). `connector.dir` (optional) is the connector folder that auth-script refs resolve against. `lease.task.dir` (optional) lets `execute` take a task's `lib/` from its folder. D160: every connector gets a synthesised root type `connection` (plural `connections`) that parentless types hang under, unless the plugin `extends` another or declares a `root: true` type (deprecated, `W_ROOT_DEPRECATED`); `appliesTo.types` accepts a bare `<connector>` as an alias for `<connector>/connection`. `rwtask test <kind>-<folder>` reads that folder's `tests/`.
- **`explore: true`** on a task (optional; carried in the compiled task): must be `readOnly: true` (`E_TASK_EXPLORE_READONLY`).
- `W_ROLE_DEPRECATED`: `runwhen.role` in a SKILL.md of a v2 plugin. `E_EVENT` / `E_EVENTS_UNAVAILABLE`: each `events/<n>/` is checked through `runwhen_capability.events` (`load_event_dir`, `check_event_tasks`), imported lazily.
- **Trigger fields** (`connector.schema.json`): `subject: {type}`, `updates`, `parse` (task ref), `fieldPaths` (`subjectKey` required; dotted paths or `{{inputs.<name>}}`) and `payloadSchema`. `rwtask validate`: `updates` names another trigger, `parse` / `fieldPaths` need a webhook delivery, a webhook trigger needs `refetch`, `parse` or `fieldPaths`, `{{inputs.x}}` names a declared auth input, `parse` is checked by `E_TRIGGER_TASK_UNKNOWN`, a poll or parse task needs an output of kind `rw.events.v1` (`E_TRIGGER`; a refetch, or a poll with a plain `events` schema output, is `W_TRIGGER_EVENTS_OUTPUT`), `E_TRIGGER_SCHEMA_MISSING`.
- **Output kinds** `rw.events.v1`, `rw.filter.v1`, `rw.objects.v1`, `rw.cases.v1` (D150; eval cases from an eval-source task) (schemas, generated models, examples).
- **`creates` / `actsOn`** on a task (object kinds `<connector>/<type>`); `creates` only on a write task (`E_TASK_CREATES_READONLY`), and `W_TASK_CREATES_OBJECTS` when there is no `objects` output of kind `rw.objects.v1`. Compiled tasks carry both.
- **Agent schemas** `agent-frontmatter`, `agent-subscriptions`, `workspace-trigger`, `agent-template-params`.
- **Agent templates in plugins**: `agents/<name>/{agent.md, subscriptions.yaml, params.yaml}`, validated with `{{params.*}}` substituted (`E_AGENT_TEMPLATE`, `E_AGENT_TEMPLATE_PARAM`, `E_AGENT_TEMPLATE_TRIGGER`, `E_AGENT_TEMPLATE_REF`) and compiled into an optional `agents` key of `compiled-plugin`.
- **Builtin `webhook` connector** (`contracts/builtin/webhook/connector.yaml`).

### Fixed

- **Empty discovery** (D160): an `rw.discovery.v1` sync may have no batches (`batches` lost `minItems: 1`), so a discovery that finds nothing (empty or all-forbidden account; the connection root is no longer an item) is a valid sync. `SyncClient.push` already handles it (open, commit).
- **Lease output kinds**: `lease.schema.json` limited a task output `kind` to `rw.discovery.summary.v1` and `rw.access.v1`, so papi's lease check rejected every run of a task with an `rw.events.v1` output. It now allows the same kinds as `compiled-plugin` (adds `rw.events.v1`, `rw.filter.v1`, `rw.objects.v1`, `rw.cases.v1`); a test keeps the two enums equal.

## 0.7.0 (2026-11-30)

Connection setup steps and trigger declarations as plugin data (setup-wizard INTERFACE 1.1-1.4; D67, D138).

### Added

- **`authMethods.<m>.setup.steps`** (`connector.schema.json`): 1 to 20 ordered steps of type `choose`, `input`, `secret`, `external-action` or `verify`, each with an optional `when` on an earlier `choose` or `secret` step. Optional, so a method without it is unchanged.
- **`triggers`** (new optional top-level key of the connector): event types with `deliveries` (`webhook`, `schedule`), `schedule`, `poll` / `refetch` task references, a `webhook` block (`secret`, `scheme`, `eventIdHeader`, `eventTypeHeader`, `recordRef`) and their own `setup.steps` (`external-action`, and `secret` with `store: event-edge`). `compiled-plugin` carries both keys through its reference to the connector schema.
- **`rwtask validate` rules** the schema cannot express (`plugin/validate.py`): `E_SETUP_STEP` (unique ids, `when` on an earlier step whose `equals` / `in` values are options of a fixed-list `choose`, one `verify`, `input` names, `store: event-edge` only under triggers), `E_SETUP_TEMPLATE` (`{{ path }}` limited to the fixed variable set, padded only with spaces, no `{{{`; `answers.<id>` names an earlier `choose` step only, a secret is shown through `secret.kind` / `secret.ref`), `E_TRIGGER_TASK_UNKNOWN` (`poll` / `refetch`), `E_TRIGGER` (schedule of at least 60s with a poll task, a webhook block exactly when deliveries has `webhook`, one event-edge secret step for `secret: provided` and none for `generated`, `timestampField` xor `timestampHeader`).
- Examples `synthetic-linear-setup`, `synthetic-gke-setup` and twelve `invalid/setup-*`, `invalid/trigger-*` fixtures; the generated pydantic models are regenerated.

## 0.6.0 (2026-11-26)

Parallel task runs in one executor pod, and a compiler that leaves the runtime to the platform.

### Added

- **`rwtask serve --concurrency N` / `RW_MAX_CONCURRENT`** (`serve.py`): N poll workers (threads), default 1, minimum 1. The executor token is read once before they start and shared; each worker long-polls and runs one task run at a time in its own scope dir. The stateful-scope LRU is lock-guarded and never evicts a scope a worker is running in. SIGTERM stops polling and waits for the task runs in flight.
- **Per-run tool caches** (`bundle.tool_cache_env`): the child's `XDG_CONFIG_HOME`, `XDG_CACHE_HOME`, `XDG_DATA_HOME`, `KUBECACHEDIR`, `HELM_CACHE_HOME`, `HELM_CONFIG_HOME`, `HELM_DATA_HOME`, `AZURE_CONFIG_DIR`, `CLOUDSDK_CONFIG`, `PIP_CACHE_DIR`, `AWS_CONFIG_FILE` and `AWS_SHARED_CREDENTIALS_FILE` point inside the run's private `$HOME`, over an image's own ENV. A run's materialized credential env (`KUBECONFIG`, an AWS file) wins. The eight cache names (not `AZURE_CONFIG_DIR`, `CLOUDSDK_CONFIG` or the two AWS file names, which credentials set) join the reserved env names. Not applied to `rwtask run`'s caller-owned HOME.
- **Per-run memory guard**: with more than one worker and a numeric cgroup v2 `memory.max`, each child gets `RLIMIT_DATA` = limit / concurrency; a smaller explicit per-run limit is kept. This is a per-process virtual-memory cap, not a per-run RSS limit; the runner's memory retirement is the pod-level backstop.
- **`memoryWorkingSetBytes`** in the `POST /v1/tasks/next` body: the cgroup v2 working set, kubelet-style (`memory.current` minus `inactive_file` from `memory.stat`, floor 0); omitted when unreadable. The runner compares its per-pod high-water against the pod's memory limit.
- **One run per scopeId at a time**: requests with the same `scopeId` are serialized per process (a per-scope lock taken before the scope dir is created, released after cleanup).
- **Self-healing workers**: a poll worker whose loop raises logs the exception, backs off (1s doubling to 30s) and keeps polling. A task picked up before SIGTERM still runs to completion.
- `serve` makes the workdir root 0711 at start-up (best effort; scopes stay 0700).

### Changed

- **A skill whose `tasks.yaml` has no `runtime:` compiles with no runtime** (it was `generic@1`): the compiled skill and tasks carry none and papi applies the workspace's default. `compiledTask.runtime` is optional in `compiled-plugin`; an explicit `runtime:` passes through unchanged. CONTRACTS.md F13, F14, V2-1.

## 0.5.0 (2026-11-25)

The V13 plugins SDK: everything on `v13/plugins` since 0.4.0 (plugins, skills, `rwtask run|test|compile|pull`, the lease/v1 executor and contracts-v1 to v7). It includes the S20 `X-RW-Dispatch` echo that the V13 cut-2 runner requires on result, artifact and code calls. An executor on 0.4.0 has its results refused by that runner. Entries below were listed under Unreleased.

### Added

- **contracts-v7** (CONTRACTS.md "Changes in contracts-v7"): V7-1 registry problem code
  `E_BAD_REQUEST` (`contracts/registry-api.openapi.yaml` copied from plugin-registry#13 @7211d78);
  V7-2 documents the runner's `dispatch` attempt token and the `X-RW-Dispatch` echo (S20).
- **The runner's attempt token (`X-RW-Dispatch`) is echoed on result, artifact and code requests
  (lane C, runner#112)** (`runwhen_capability/relay.py`, `serve.py`, `models.py`): the `POST
  /v1/tasks/next` answer may carry `dispatch`, a decimal uint64 string naming this attempt
  (`TaskHostRequest.dispatch`, via `models.parse_dispatch`). It is kept for the request's whole
  life and sent as `X-RW-Dispatch: <dispatch>` on `POST .../result`, `PUT .../artifacts/{name}`,
  `GET .../artifacts/in/{input}` and `GET .../code` (plain, and `?sha256=` for another plugin's or
  an auth script's archive); `relay.task_headers` builds the headers of every one of them, so a new
  route cannot forget it. An absent or invalid `dispatch` (an older runner; `abc`, `-1`, empty, over
  2**64-1) is None: no header is sent and the task is not failed. The value is only ever logged at
  debug.
- **contracts-v6: registry API addendum (lane D, M4)** (`contracts/registry-api.openapi.yaml`): `POST
  /v1/sources/{id}:publish` and `:draft`, problem codes `E_BUSY`, `E_INVALID_SNAPSHOT`,
  `E_BRANCH_MOVED`, `E_WRITE_DISABLED`, `Source.kind: snapshot`, and the snapshot/import semantics,
  copied from plugin-registry#6 @482f0d6. Additive; no JSON Schema changed. See CONTRACTS.md
  "Changes in contracts-v6".
- **`ctx.k8s_proxy_request` / `rw_k8s_proxy_request`, request headers and longer port names (S17,
  lane F's last three extensions)** (`runwhen_capability/k8s_proxy.py`):
  - `proxy_request(method, namespace, kind, name, port, path, *, body=None, headers=None,
    scheme="http", timeout=30, max_body=...)` for GET, HEAD, PUT, POST, DELETE and PATCH (anything
    else is `invalid_input`); `proxy_get` is its GET wrapper. A body is bytes or str (UTF-8), at most
    4 MiB, and only PUT, POST, PATCH and DELETE may carry one; without a `Content-Type` it goes out
    as `application/octet-stream`. A redirect is an answer for every method (urllib's handler is
    overridden for all of them; a `Location` urllib cannot parse is now dropped like any other
    instead of failing the call). `kubectl proxy`'s `--reject-methods` default is `^$`, so no flag
    changes; the default `--reject-paths` stays. Task API: `ctx.k8s_proxy_request(method, ...)`
    returns the same dict as `k8s_proxy_get`. bash: `rw_k8s_proxy_request <METHOD> <ns>
    <pods|services> <name> <port> <path> [--data STRING | --data-file FILE] [--header 'Name: value']...
    [--scheme https] [--timeout N]`, the same JSON line and error behaviour; it is in
    `RW_SH_HELPERS`, the diagnostics text and the static checks.
  - `headers=` on `ctx.k8s_proxy_get` / `ctx.k8s_proxy_request` and a repeatable `--header` on both
    bash helpers. Allowed, in any case: Accept (default `*/*`), Content-Type, Content-MD5, If-Match,
    If-None-Match, Range. Anything else (Authorization, Cookie, Host, Proxy-*, X-Forwarded-*,
    Impersonate-*, Connection, ...) is `invalid_input` naming the header, as is a CR, LF, NUL or
    other control character, or a non-ASCII one, in a name or value, or a name given twice. Our
    User-Agent stays.
  - Port names: a service's port name is a DNS-1123 label of up to 63 characters (the Artifactory
    chart's `http-artifactory`, 16, was refused as a pod-style name); a pod's is an IANA service
    name (at most 15 characters, a letter, no `--`; it was `[a-z0-9-]{1,15}`); 1-65535 as before.
  - Fixtures: `k8s_proxy_get` still records `type: k8s-proxy-get`, with `headers` in its request only
    when given, so existing scenarios stay valid. Any other call is `type: k8s-proxy-request` with
    `request: {method, namespace, kind, name, port, path, scheme, headers?, body? | bodyBase64?}`
    (header names lower-cased; `body` is UTF-8 text, `bodyBase64` for bytes that are not UTF-8 or
    text a scenario file would not keep, such as control characters). Replay matches exactly on
    method, headers, body and the rest, with the old rules for port and scheme; a recorded
    `k8s-proxy-get` is a GET with no body, so either type replays a GET. Mismatch messages name the
    method (`k8s-proxy-request PUT http ns/kind/name:port /path headers={...} body="..."`). The
    scenario schema, its loading checks (`rwtask test` refuses a header off the allowlist or a body
    on a GET in a fixture) and the shims' mismatch text follow.
  - `testing.stub_commands(tc, k8s_proxy=[...])` declares the calls of both `ctx.k8s_proxy_get` and
    `ctx.k8s_proxy_request` (items shaped like a recorded call; `method` defaults to GET), matched in
    order on method, headers and body as a replay matches them. `k8s_proxy_get=` is the same keyword
    under its first name and still works.
  - The helpers do not decide whether a task may write: a `readOnly: true` task that calls a write
    method is the plugin's declaration problem, for review and RBAC. Against a real API server
    (kind, kubectl 1.36) `kubectl replace|create|delete --raw .../proxy/...` all follow a 302 and
    re-send the bearer token (as a GET), and `delete --raw` follows a 307 as well; the helper contacts
    nobody. CONTRACTS.md "What a script sees" and the README follow.
- **contracts-v5 (tag pending), `materialize.nonSecret`** (lane F's postgres/aws/azure on a real runner):
  the executor redacted every materialized env value, substring-matching any value of 8 or more
  characters, so `PGDATABASE=postgres` turned every "postgres" in task output into `***REDACTED***`
  and `AWS_REGION` / `AZURE_SUBSCRIPTION_ID` were mangled out of ARNs and canonical keys.
  `connector.schema.json` `credentialTypes.*.materialize` gains an optional `nonSecret` (an array of
  env names, `minItems` 1, `uniqueItems`), allowed only with `env` as a list (not `fromTaskVars`, not
  `file`) and naming only names in that list: `rwtask validate` reports one that is not as
  `E_NON_SECRET_UNKNOWN`. `auth-plan.schema.json` `materialize` allows `env` with `nonSecret`
  (never `file` with it). `rwtask serve` leaves the listed names out of its redaction, for a native
  plan (`materialized[].env`, with the names read from the lease's `credentials[].authPlan`) and a
  script plan (`auth_script.run_script_plan` returns only the other values in `AuthResult.secrets`;
  `plugin.run.execute` takes `non_secret_env`). A `file` is always secret, and a non-secret value that
  is also a secret elsewhere in the lease stays redacted. Without the field nothing changes.
  CONTRACTS.md "Changes in contracts-v5" (V5-1), the credential type and Auth plan prose, the
  install line, examples (`connector/synthetic-postgres-non-secret.yaml`,
  `auth-plan/synthetic-postgres-non-secret.yaml` and invalid cases), generated models and the
  packaged copy follow. Affects B/C (papi copies `materialize` into plans, the runner passes the plan
  through) and F (postgres, aws and azure mark their non-secret names).
- `ctx.k8s_proxy_get` / `rw_k8s_proxy_get` (S17), refined:
  - It now runs `kubectl proxy --unix-socket=<0700 temp dir>/p.sock` (readiness: the "Starting to
    serve on <socket>" line kubectl 1.3x prints, else the socket file after 0.5 s; the directory is
    under the temporary directory or /tmp when that path is too long, and removed in `finally`)
    instead of a loopback TCP port, so nothing else on the machine can reach the proxy. The client
    is an `http.client.HTTPConnection` over AF_UNIX with the same never-follow redirect handler.
  - `location` of a kept redirect is the backend-relative path plus query: the API server rewrites
    a backend's path-absolute Location into `/api/v1/namespaces/<ns>/<kind>/<[https:]name:port>/proxy/...`
    and the helper strips that prefix, so the value can be passed back as `path` (`headers["location"]`
    keeps the raw value). A path into a different pod, service or port is a cross-target redirect:
    `location` None, `x-rw-redirect-dropped: <ns>/<kind>/<target>`.
  - API-server `Status` bodies (`kind: Status`, `apiVersion: v1`, error status) are mapped:
    401/403 `permission_denied`, 404 with `reason: NotFound` `not_found`, 503 / `ServiceUnavailable` /
    "no endpoints available" / "error trying to reach service" `unreachable`. Everything else, notably
    a backend's own plain-JSON 503 (Vault sealed), is returned as data.
  - `runwhen_capability.testing.stub_commands(tc, k8s_proxy_get=[{request, response | error}, ...])`
    stubs `ctx.k8s_proxy_get` for a skill's Python unit test, matched in order against the declared
    requests as a replay matches them (`tc.k8s_proxy_requests`, `tc.k8s_proxy_unconsumed()`).
- `rwtask test` records and replays `k8s-proxy-get` calls (`ctx.k8s_proxy_get`, `rw_k8s_proxy_get`) as
  calls of their own. A scenario's `calls` items are now either `{argv, rc?, stdout?, stderr?, stdin?}`
  or `{type: k8s-proxy-get, request: {namespace, kind, name, port, path, scheme?}, response: {status,
  headers?, body?, truncated?, location?} | error: {code, message, scope?, hint?}}` (`plugin/fixtures.py`
  schema, dump and load; `scheme` and the response fields default). With `RW_SHIM_MODE=record` the
  helper appends its line to `$RW_SHIM_LOG` after the real call, in order with the shimmed CLI
  calls (the `kubectl proxy` it starts is never a recorded call: the shim directory is skipped when it
  looks for kubectl), and a call that failed is recorded as an `error` and raised again on replay.
  With `RW_SHIM_MODE=replay` no proxy is started: the next recorded call must be a `k8s-proxy-get` with an
  equal request, else `E_FIXTURE_MISMATCH` (exit 97 from the bash helper, an entry in the mismatch
  file, as for a shim) and its response is returned. The shim session's consumed count and leftovers
  cover both kinds of call, and a shim meeting a recorded proxy call reports it as a mismatch.
- `ctx.k8s_proxy_get(namespace, kind, name, port, path, *, scheme="http", timeout=30)` and bash
  `rw_k8s_proxy_get <namespace> <pods|services> <name> <port> <path> [--scheme https] [--timeout N]`
  (`runwhen_capability/k8s_proxy.py`, security finding S17): a GET through the Kubernetes API
  server's pod/service proxy that never follows a redirect. `kubectl get --raw .../proxy/...`
  follows a backend's 301/302/307 and re-sends the runner's bearer token to an absolute
  `Location` on another host. The helper runs `kubectl proxy --port=0 --address=127.0.0.1` in its
  own process group for the call (stopped with SIGTERM, then SIGKILL after 2 s), reads through it
  with a no-redirect client that sends no credential, and returns `{status, headers, body,
  truncated, location}`: the backend's status and body (also for 4xx/5xx), `location` only for a
  relative target or one into the same proxy path, otherwise `null` with an
  `x-rw-redirect-dropped: <host>` header. Errors carry D64 codes (`dependency`, `unreachable`,
  `timeout`, `invalid_input`, `permission_denied` for the API server's own 401/403 `Status`).
  The bash helper runs `$RW_PYTHON -m runwhen_capability.k8s_proxy get ...` (the host now sets
  `RW_PYTHON` for bash tasks), prints one JSON line and, on failure, records the error in
  `$RW_ERRORS_FILE` and exits non-zero. It is in `RW_SH_HELPERS`, so `rwtask validate` knows it,
  and the unknown-helper check now reads helper names with digits (`rw_k8s_...`).
- `rwtask serve` runs script auth plans before the task script (lane C's CON-5, GKE auth): for each
  lease `credentials[]` entry whose `authPlan.method` is a `script`, `plugin/auth_script.py` reads
  the plan's archive (fetched through the relay by hash when not cached: `RelayClient.open_code(sha256)`
  asks `GET /v1/tasks/{id}/code?sha256=sha256:<hex>`, same size/hash checks; proposed to the runner),
  writes `materialized[].reference` to `$RW_AUTH_REF_DIR/<key>`, and runs `connector/<path>`
  (`.py` under `python3`, `.sh` under `bash -euo pipefail`; working directory = the plugin root) with
  `RW_AUTH_INPUT_<NAME>`, `RW_AUTH_OUT_FILE` (file types) or `RW_AUTH_OUT_ENV` (env types: `NAME=value`
  lines, names limited to the plan's `materialize.env`) and `RW_AUTH_OUT_ERROR` (one `{code, message}`
  line, code from the D64 set), under the child runner's discipline (host-only and RW_* variables
  stripped, private HOME, own process group, a timeout of min(60s, the request's remaining deadline)).
  The produced file (mode `materialize.file.mode`) or variables are exported to the task and redacted
  with the reference material; stdout/stderr are never task output. A missing reference for a
  k8s-secret, vault or file reference is `invalid_input`; a script failure is the script's own code
  or `internal`/`timeout`, scope `auth`, and the task script never runs. Everything is deleted when the
  task ends. `RW_AUTH_*` never reaches the task.
- contracts-v4 (tag pending): `auth-plan.schema.json#/$defs/materializedCredential` gains an optional
  `reference: {files: [{key, content, encoding?}]}`, the reference material a script auth plan's
  script reads from `$RW_AUTH_REF_DIR/<key>`; an entry with `reference` has no `files` or `env`.
  CONTRACTS.md "Auth plan" and "Changes in contracts-v4" (V4-1) say so; generated models and the
  packaged copy follow. `tests/contracts` fixtures may now be one `$defs` entry of their schema
  (`examples/auth-plan/materialized/`).
- A skill's `skills/<skill>/tests/**` (recorded fixtures) is dev-only and never packaged (lane F),
  exactly like the root `tests/`, `runwhen.lock` and `.runwhen/`. `load_entries` / `load_dir`
  (so `rwtask compile` and `rwtask validate`) and `rwtask pull`'s git path drop it silently: not in
  the archive, `files` or `compiled.skills[].files`, so the archive sha256 stays one identity across
  builders (the registry must apply the same rule). `skills/<skill>/tests` stays an allowed
  authoring path, and `rwtask test` still reads fixtures from the plugin directory. This also
  applies to a workspace skill directory loaded with `load_skill_dir`. New warning
  `W_SCRIPT_READS_TESTS` when a `.py`/`.sh` file under a skill's `scripts/` or `lib/` mentions a
  `tests/` path. archive.md sections 2 and 3a, CONTRACTS.md "Plugin format" and the contracts-v3
  changes (V3-1) say so.
- The platform-minted `runwhen/sync` credential reaches a task as the JSON file at
  `$RW_SYNC_CREDENTIAL` (lanes B, C): a lease's `materialized[]` entry
  `{credentialType: runwhen/sync, files: [{env: RW_SYNC_CREDENTIAL, ...}]}` is accepted. That one
  name is allowed only as a file of a `runwhen/sync` entry (`plugin.run.PLATFORM_MINTED_FILE_ENV`;
  `check_extra_env(..., allow=)`, `execute(..., allow_env=)`); as an `env{}` key, under another
  credential type, in caller `extra_env`, and every other RW_* name stay refused. Its token is
  redacted on its own as well as with the file. `rwtask run` and `rwtask test --record` pass the
  caller's own `$RW_SYNC_CREDENTIAL` (made absolute) to a task that declares `runwhen/sync`;
  a replay does not.
- `rwtask serve` fetches a V13 lease's plugin code archive from the runner relay when it is not in
  the local cache (DLV-9; it used to fail with a `dependency` error). `RelayClient.open_code()`
  streams `GET /v1/tasks/{requestId}/code`; the body must be exactly the lease's `code.archive.size`
  bytes (never more than 64 MiB, enforced while reading), carry a matching `X-RW-Sha256` when sent,
  and hash to the lease's sha256. Only verified bytes are cached, at `<cache>/<hex>.tar`, written to
  a unique temporary file and renamed into place, so concurrent fetches of one archive in a pod both
  succeed. A failed or mismatched fetch is a `dependency` envelope that names the archive (not the
  relay URL or token); with no relay (`rwtask run`) a missing archive stays a `dependency` error.
  A cached archive that fails its hash is dropped and fetched once more (with no relay it stays an
  `internal` error); a lease size over 64 MiB is refused before the relay is asked; a sha256 that is
  not `sha256:<64 lower-case hex>` is `invalid_input` and never reaches a cache path; `*.tmp` files
  of dead fetches older than an hour are removed. `.archives`, the cache directory, is refused as a
  `scopeId`. `load_code` and `runspec_from_lease` take an optional `relay`.
- A reference time for every V13 task run (lane F): the executor (`plugin/run.py` `execute`, so
  `rwtask run`, `rwtask test` and the lease executor) sets `RW_NOW` (RFC 3339 UTC, milliseconds,
  `Z`) and `RW_NOW_EPOCH` (integer seconds) once at the start of the run, or from the new
  `RunSpec.now`; `ctx.now()` returns it as an aware UTC datetime (the wall clock without
  `RW_NOW`). `rwtask test --record` writes it as the scenario's optional `now:` and replay runs
  the task at that time, so an argv that carries the time (`kubectl.kubernetes.io/restartedAt`,
  `reconcile.fluxcd.io/requestedAt`) replays exactly; a scenario without `now` replays with a
  fresh time, as before. `runwhen_capability.testing.make_context(..., now=)` sets it likewise.
  `RW_NOW`/`RW_NOW_EPOCH` are reserved and standard bash environment for the validator.
- `rwtask pull [--plugin-dir DIR] [--from git+URL|DIR | --registry URL] [--frozen] [name[@range] ...]`
  (AUT-1) resolves a plugin's `requires`/`extends` (not `platform`) to exact versions and fills the
  plugin cache (`<name>/<version>.compiled.json` + `.tar`, written atomically; a cached archive that
  hashes differently is an error). Git sources use tags `<name>/v<semver>` with the plugin at
  `plugins/<name>` (shallow, blob-filtered fetch; exec bits kept); a registry source verifies each
  archive's sha256. The result is pinned in `runwhen.lock` (range, version, archive sha256,
  source), which `--frozen` installs as is and fails on if missing or stale (CI), and `rwtask
  validate|compile` now load the pinned versions from the cache when no `--with` names them (a
  cached archive that differs from the lock exits 2). `pull` also writes self-contained editor
  schemas to `.runwhen/schemas/` with a README for yaml-language-server. `runwhen.lock` is not part
  of the plugin archive. Library: `plugin.pull`, `plugin.lock`, `plugin.editor`.
- `rwtask validate|compile <dir> --with SPEC` (repeatable) validates a plugin against the plugins it
  `requires`/`extends` (INT-2): SPEC is a plugin directory, a `*.compiled.json` or `name[@version]`
  from `$RUNWHEN_PLUGIN_CACHE` (default `~/.cache/runwhen/plugins`). The required connector's
  types, credential types and permission schema are then checked like the plugin's own (no more
  `W_TYPE_UNCHECKED` for it), plus `E_REQUIRES_RANGE` (npm-style ranges, new `plugin.semver`) and
  `W_DEPENDENCY_UNUSED`. Library: `plugin.load_dependency`, `validate_tree(..., dependencies=)`.
- Every result envelope of a lease carries `provenance` (VER-6): the task ref, plugin, version and
  task hash, the code's sha256, the runtime image and digest, `leaseId`, `taskRun`, and the first
  credential's `connection`. It is on ok, failed and timed-out envelopes and on every refusal after
  the lease validated (code hash mismatch, archive not in the cache, a dry run the task does not
  support, plugin code switched off); a lease that fails its own contract gets none. `rwtask run`
  stamps `{task, plugin, version, taskHash}` from the compiled task.
- `runwhen_capability.testing`, for unit-testing a skill's scripts without a runner: `make_context(...)`
  builds a real `Context` as the V13 executor does (and restores `os.environ` afterwards), with
  `.errors`, `.artifact(name)` and `.envelope(outputs)` (checked against `result-envelope`);
  `run_main(main, tc, **inputs)` calls a script's `main` as the entry point does and returns the
  envelope; `stub_commands(tc, {argv: (rc, stdout, stderr)})` answers `ctx.run` without spawning.
  Not exported from the package root.
- `rwtask port <bundle-dir> --plugin <name> --into <skills-dir>` drafts a V13 `SKILL.md` and
  `tasks.yaml`, plus a porting brief, from a classic rw-cli Robot bundle. It never copies classic
  script bodies. Needs the new `port` extra (`robotframework>=7`).

- A task's memory limit (CAP-7). A lease's `limits.resources.memory` (and a compiled task's
  `resources.memory`, for `rwtask run`) is a Kubernetes quantity applied to the task's child as
  `RLIMIT_DATA` on Linux (not `RLIMIT_AS`, which stops Go tools such as kubectl from starting); elsewhere it is not applied. A task that dies of it and reported no error of
  its own fails `internal` with the hint "the task exceeded its memory limit (<quantity>)". `cpu` stays
  advisory. `plugin.run.parse_quantity_bytes` reads the quantity.

### Security

- `rwtask serve` reads the executor token at start-up and unlinks the file (S1 / SEC-2): a task in
  the same pod can no longer `cat` it. The path comes from `--token-file`, else
  `RW_EXECUTOR_TOKEN_FILE`, else the legacy `EXECUTOR_TOKEN_FILE`, else
  `/var/run/executor/token`. If the unlink worked the token lives in memory only. If it is refused
  (a read-only Secret mount, as on today's runner) the file stays and is re-read before every relay
  call, so a Secret rotated in place is still picked up (the last token read is the fallback when a
  re-read fails). Which mode is active is logged once. The token file need not exist at start-up (an image
  smoke test, a pod that starts before its mount): `serve` warns once ("executor token not present
  yet at <path>; waiting for it"), loads its capability, skips polls (never unauthenticated) until
  the file holds a token, then applies the rule above once. `serve` also makes itself non-dumpable
  (`prctl(PR_SET_DUMPABLE, 0)`, Linux) in both modes so a task cannot read the token from
  `/proc/<pid>/mem` or `environ`. `RW_EXECUTOR_TOKEN_FILE` is host-only like `EXECUTOR_TOKEN_FILE`.
  `RelayClient` takes `token=`, `token_source=` (new `relay.TokenSource`) or a `token_file`, which it
  reads once at construction.

### Fixed

- `k8s_proxy_get` / `k8s_proxy_request` (and the bash helpers) drop the per-request API-server
  response headers `audit-id`, `date` and `x-kubernetes-pf-*` (flow-control UIDs) from `headers`:
  they identify the cluster's audit trail and differ on every call, so `rwtask test --record` stored
  them in `k8s-proxy-get` / `k8s-proxy-request` fixtures. They are dropped from the answer itself,
  so a live run, a recording and a replay show a task the same headers; an older scenario that
  still holds them replays without them, and so does a `stub_commands(k8s_proxy=...)` response.
- `ctx.settings` snake_cases only the top-level setting names. It used to rewrite keys at every depth,
  so an object-typed setting whose keys are user data (`patterns: {connRefused: ...}`) arrived with
  its keys changed. Nested values now keep their keys verbatim (still readable as attributes where
  the key is an identifier). Python task inputs were never affected: only the top-level input name
  is converted.
- A custom bundle's `lib/` is now usable from its tasks, as the skill spec promises. A Python task
  imports a module from it by name (`lib/` is appended to `sys.path`, after the standard library
  and site-packages, so it can never shadow them); a bash task sources a file from it as
  `source "$RW_LIB_DIR/<file>"`. `RW_LIB_DIR` is set for both languages, is reserved like every
  `RW_*` name (no input can override it), and `validate` no longer flags reading it as an
  undeclared input.

## 0.4.0

### Added

- `ctx.artifacts`, for outputs too big or too binary to travel in the result. Each artifact is its
  own streamed upload to the runner, so memory stays bounded however large it is; a task returns the
  `ArtifactRef`, which serialises as `{"$artifact": "<ref>"}`.
  - `open(name, content_type=None)`: a writer context manager; `.ref` is the `ArtifactRef` after the
    block. Leaving the block on an exception stores nothing.
  - `add_file(path_or_open_file, name, content_type=None)`: uploads a file; retries a busy runner
    (503) three times.
  - `from_process(argv, name, ...)` -> `ProcessArtifact(ref, returncode, stderr)`: streams a
    process's stdout as the artifact. `timeout=None` runs until the request's deadline (no limit
    under `rwtask run`).
  - `ArtifactRef`, `ArtifactWriter` and `ProcessArtifact` are exported from `runwhen_capability`.
- Artifact inputs: `ctx.artifacts.input(name)` (a stream) and `ctx.artifacts.input_path(name)` (a
  sha256-verified local copy). Copies live in `.rw-artifact-cache/` under the executor's workdir,
  are shared by later requests, and the cache is LRU-bounded by `RW_ARTIFACT_CACHE_MAX_BYTES`
  (default 1 GiB). The files are read-only and stay available for the rest of the task.
- Local mode (`rwtask run`, no relay): outputs are written to `<workdir>/.rw-artifacts/<name>` with
  `local_...` refs, and inputs are read from `<workdir>/.rw-artifacts/inputs/<name>`.
- Spill: an output the platform declares spillable, whose JSON is larger than 256 KiB, is stored as
  an `application/json` artifact and replaced by its ref. Where the platform has artifacts switched
  off or unsupported, the output stays inline as before.
- Custom bundles:
  - `artifact:` outputs in `capability.yaml`: `contentType`, and `maxSize` (a quantity such as
    `2Gi`, or a plain byte count). Each output has exactly one of `schema` or `artifact`; an
    artifact output's name is a single segment.
  - Bash: `rw_artifact <name> <path|->` and `$RW_ARTIFACTS_DIR`. Python bundle tasks can use
    `ctx.artifacts`.
  - The host uploads after the script exits, only for a task that otherwise succeeded, and only
    regular files inside the request's scope (`E_ARTIFACT_PATH` otherwise).
  - `validate` knows `rw_artifact` and `RW_ARTIFACTS_DIR`, and flags an undeclared artifact name.
- `maxResultBytes`, `outputs` and `inputArtifacts` on the task-host request (`TaskHostRequest`).
- Errors in `runwhen_capability.errors`: `ArtifactError` (with `.code`) and its subclasses
  `ArtifactTooLargeError`, `ArtifactUndeclaredError`, `ArtifactExistsError`, `ArtifactQuotaError`,
  `ArtifactLeaseLostError`, `ArtifactBusyError` and `ArtifactsUnavailableError`; and
  `ResultTooLargeError`. A failure to talk to the relay raises `ArtifactError` with code
  `E_ARTIFACT_TRANSPORT`. The SDK itself raises `ArtifactError` with `E_ARTIFACT_RESPONSE` (an
  unexpected relay answer), `E_ARTIFACT_PATH` (a bad artifact name), `E_ARTIFACT_CORRUPT` (a
  digest mismatch), `E_ARTIFACT_ABORTED` and `E_ARTIFACT_ENDED` (a writer that was aborted or whose
  upload ended early). A bundle upload that fails with a transport error or an unrecognised status
  reports `E_ARTIFACT_UPLOAD`.

### Changed

- **Behaviour change:** a result larger than the request's `maxResultBytes` is replaced by a small
  failed result (`E_RESULT_TOO_LARGE: ... write large data with ctx.artifacts`). There is no limit
  when the runner sends none.
- `ctx.storage.put()` still raises `NotImplementedError`; the message is now `use ctx.artifacts`.
- `urllib3>=2` is a required dependency.
- **Behaviour change:** bundle scopes reserve `artifacts/` (emptied before every task), and
  `rwtask run --local --workdir DIR` refuses a non-empty `DIR/artifacts/` it did not create.
- **Behaviour change:** bundle output size caps are measured on compact JSON, so slightly more now
  fits inline.
- **Behaviour change:** when the platform declares spill, a large bundle output is stored as an
  artifact instead of being truncated or failing with `E_OUTPUT_TOO_LARGE`.
- **Behaviour change:** `rwtask serve` refuses the scopeId `.rw-artifact-cache`, the directory its
  input-artifact cache uses.
- **Behaviour change:** the result is posted as compact JSON with a timeout that grows with its
  size, and a result that is not valid JSON (`NaN`, `Infinity`) is reported as a failed result
  instead of being dropped.

## 0.3.0

### Fixed

- **`type: secret` inputs reach the run.** The compiler now declares every `type: secret` input in `needs.credentials` as kind `secret`, so the platform resolves it (from an admin's binding) and the run gets the file. Before, only `type: credential` inputs were declared and a secret input always failed `E_INPUT_TYPE … no secret resolved`.
- `W_UNUSED_INPUT` now says to remove the unread input; the old wording read like a reason to keep it.
- An input name that is already upper case (`THRESHOLD`, `DRY_RUN`) keeps its spelling as its env
  var instead of splitting per letter (`T_H_R_E_S_H_O_L_D`); acronyms split once (`HTTPTimeout` →
  `HTTP_TIMEOUT`). camelCase and snake_case names map as before. Bundles published against the old
  spelling keep running: the host still sets the old per-letter name beside the new one, and
  `validate` still accepts reading it. **Behaviour change for authors:** two inputs that differ
  only in case (`foo` and `FOO`) now collide (`E_DUPLICATE_NAME`), and an upper-case name that now
  hits a reserved variable (`ENV`, `USER`, `PATH`, ...) warns and arrives under the old name only;
  rename it.
- `validate`: bash variables bound without a plain `name=` at the start of a line are local, not
  undeclared inputs. This covers `read`/`read -a` (including after an env prefix such as
  `while IFS='|' read -ra X`), `mapfile`/`readarray`, `declare`/`typeset` and flag forms of
  `local`/`export`/`readonly`, `printf -v`, `getopts`, `select`, `x+=`, and assignments after `;`,
  `&&`, `||`, `then`, `do` or `else`. Before this, `E_UNDECLARED_INPUT` flagged them falsely.
- `validate`: a `$name` inside a single-quoted string (a jq or awk variable, as in
  `jq -n --argjson t "$n" '{t: $t}'`) is not an env read. Quote context is tracked across lines
  and restarts inside each `$(...)`. Before this, `E_UNDECLARED_INPUT` flagged `$t`.
- `rw_input` in `rw.sh` derives an input's env var name with the same rule as the host
  (`THRESHOLD` → `THRESHOLD`, `HTTPTimeout` → `HTTP_TIMEOUT`, `maxWait` → `MAX_WAIT`); before
  this it still split per letter, so `rw_input THRESHOLD` read nothing on a new host. If that
  variable is unset it falls back to the legacy per-letter name, so it also works under an older
  host.
- `validate`: `W_UNUSED_INPUT` accepts a bash read of an input under its legacy env name (for
  example `$E_N_V` for an input named `ENV`, which the reserved-name warning tells authors to use).

### Added

- `validate`: two new warnings (severity `warning`; they never block a write, plan, apply or run):
  - `W_DATA_AS_CODE`: text built from a variable is run as a command. Bash: `eval` with a `$`
    expansion, `sh -c`/`bash -c` whose command string has an expansion, `xargs ... sh -c` with a
    replace string, and an awk program containing `system(` or a `| getline` pipe (plain `getline` is safe). Python: `shell=True` on
    `subprocess` calls and `os.system(`. One diagnostic per line, with a hint to pass data as data.
  - `W_UNUSED_INPUT`: a `secret` or `credential` input (task- or capability-level) the task never
    reads. A capability-level input warns once, and only when no task (nor setup/lib) reads it. A `k8s.kubeconfig` credential counts as used when the task calls `kubectl`.
- `validate`: `E_UNKNOWN_SDK_HELPER` (error) for a bash task that calls an `rw_*` command rw.sh
  doesn't define (only `rw_input`, `rw_append`, `rw_set` and `rw_skip` exist), for example
  `rw_set_severity`. Before this, bash printed "command not found" and the task carried on and
  passed. Comments, heredocs, quoted strings and `rw_*` functions the script (or `lib/`, or a
  bash setup file) defines are ignored. It is an authoring gate: the bundle host ignores it at run
  time, so already-published bundles run exactly as before.
- `TaskSpec.effects`: plain-language sentences saying what a task changes. Required when
  `readOnly` is false (`E_EFFECTS_REQUIRED`), optional on a read-only task, and carried into the
  compiled manifest beside `readOnly`.
- GitOps commands, speaking to the RunWhen platform API's `custom-capabilities:plan`/`:apply`/
  `:export` routes:
  - `rwtask plan <dir>` finds every `capability.yaml` bundle under `dir`, recursively, validates
    each locally first (`runwhen_capability.custom.validate`; a local error prints as
    `file:line code message` and exits 1 without calling the API), then posts the bundles to
    `:plan` and prints each capability's action and file diffs. Exit codes are Terraform-style: 0
    when nothing would change, 2 when something would, 1 on error -- for use in CI.
  - `rwtask apply <dir> -m <message> [--prune] [--adopt] [--yes]` plans first, prints the plan,
    then applies it. A capability that exists but is not git-managed is reported as `conflict` and
    refused unless `--adopt` is given. Without `--yes` on a TTY, it asks for confirmation; off a
    TTY, it proceeds (the pipeline that invoked it is the actual gate).
  - `rwtask export <dir> [--name NAME ...] [--force]` writes each capability's published files
    under `<dir>/<name>/`, refusing to overwrite a local file whose content has changed unless
    `--force` is given.
  - `--api-url`, `--token` and `--workspace` flags (env fallbacks `RW_API_URL`, `RW_API_TOKEN`,
    `RW_WORKSPACE`); the token travels as `Authorization: Bearer` and is never printed. The
    platform API's `{errors: [{code, file, line, path, message, hint}]}` shape is mapped to the
    same `file:line code message` format as a local validation error.
- `rwtask test <dir> [--task NAME]` runs, for each capability and task that has a
  `tests/<task>.json` (`{inputs, target?, expect?: {status}}`), that task locally through the same
  code path `run --local` uses, and reports pass/fail by comparing the resulting status to
  `expect.status` (default `"ok"`) -- a task's outputs are already checked against their schema as
  part of that run, so a status match means the outputs validated too. A task with no test file is
  reported as `no test`, which is not a failure. Exits 1 if any task fails.
- `manifest_json_schema()`: the capability.yaml JSON Schema document the platform serves as `/capabilities/schema.json`.

### Changed

- **Behaviour change:** a bundle run with an output line that is not a well-formed
  `rw_set`/`rw_append`/`rw_skip` event now **fails** with `E_OUTPUT_MALFORMED` ("N output line(s)
  were not a well-formed rw_set/rw_append/rw_skip event and were dropped; an output was lost").
  Before, the line was dropped with a note and the run still came back `ok`, so a task that hit
  `bc: command not found` and then wrote `rw_set x ""` passed as evidence. Well-formed lines
  still populate outputs. A run that calls `rw_skip` is still `skipped`, exactly as with a
  non-zero exit or a schema violation.
- **Behaviour change:** a bash task that runs a command the image doesn't have now **fails** with
  `E_COMMAND_NOT_FOUND` ("'bc' is not on this image; bash carried on without it (exit 127)").
  The host sets `BASH_ENV` to a file defining bash's `command_not_found_handle`, which reports
  the name on the private output channel, so it works whether or not the task sources `rw.sh` and
  needs no list of tools: the image itself answers. A later `rw_skip` does not hide it (a missing
  tool is a bug in the task, not "nothing to check"); well-formed outputs are kept. `command -v`
  and `type` only ask, so probing for an optional tool still works. `command_not_found_handle`
  needs bash 4 or later: the runtime image has it, but `rwtask run --local` and `rwtask test`
  under macOS's bundled bash 3.2 report the task as bash itself does (often `ok`).
- **Breaking:** a task that omits `readOnly` (it defaults to false, i.e. "changes things") must now
  either set `readOnly: true` or declare `effects`; otherwise validation fails with
  `E_EFFECTS_REQUIRED`. The check applies when authoring/validating and publishing; the runtime
  does not apply it when executing an already-published bundle. Bundles whose read-only tasks never
  set `readOnly: true` must add it before their next publish.

## 0.2.0

### Added

- `runwhen_capability.custom`: parses, validates and compiles a **custom capability bundle**
  (`capability.yaml`, `apiVersion: runwhen.com/custom-capability/v1`, plus `tasks/`, `lib/`,
  `schemas/`, `tests/`).
  - `validate(files) -> list[Diagnostic]`: every static check, with no execution -- manifest shape,
    path/size limits, task file existence, the compact schema notation, undeclared inputs/outputs,
    `readOnly` writes, and duplicate names. See the module docstring for the full error code list.
  - `compile_manifest(files) -> dict`: the packaged-capability manifest shape (`capability`,
    `appliesTo`, `needs.credentials`, `tasks[]` with every output's schema compiled to JSON Schema).
    Raises `CompileError` if `validate()` found an error.
  - `content_hash(files)` / `task_hash(files, task)`.
  - Bundles are untrusted input: `validate()` runs in linear time, never raises, refuses YAML
    aliases, unsafe paths and names, and schema files with non-local `$ref`s.
  - Regex keywords (`pattern`, `patternProperties`) are not supported in custom task schemas:
    `validate()` reports them as `E_SCHEMA_FEATURE` (on outputs, including `./x.json` schema
    files, and on inputs), and the host refuses to evaluate a schema that contains one. Validate
    formats in the task code instead.
- **Bundle mode**: a request whose envelope carries a `bundle` (its files inline, content-hash
  verified) is materialised, compiled, and run. `rwtask serve` runs one **only when started with
  `--allow-bundles` (or `RW_ALLOW_BUNDLES=1`)**; otherwise it refuses the request with a failed
  result, so a packaged-capability image never executes bundle code.
  `rwtask run --local <bundle-dir> --task <name> --inputs '<json>'` runs the same path locally, with
  no relay.
  - Python: `main(ctx, **inputs)`, with the new `ctx.skip(reason)` (equivalent to `raise
    SkipTask(reason)`). Bash: inputs as upper-cased env vars, plus `rw.sh` (`rw_input`, `rw_append`,
    `rw_set`, `rw_skip`) sourced via `$RW_SDK`, writing to a private file descriptor.
  - Each setup/task runs as its own child process, in its own process group, killed with its
    whole group when it exits or when the request's deadline passes. `deadlineMs` is one budget for
    the whole request: setup and every task share it.
  - Outputs are checked against their compiled schema (`E_OUTPUT_SCHEMA`, with the JSON path) and
    capped (`E_OUTPUT_TOO_LARGE`; a list output is truncated instead of failing the task).
  - Every credential/secret value the request carries is redacted from outputs (keys included),
    errors, skip reasons and the log tail, including common encodings (base64, JSON, URL) and
    single lines of multi-line values. Values under 8 characters are redacted only as whole words.
  - Isolation: bundle files and secret files are written 0600 without following symlinks; each
    task gets its own HOME and TMPDIR inside the request's scope, stdin from /dev/null, and none of
    the host's relay variables; Python tasks receive credentials through a file, never the
    environment. The private output channel accepts only well-formed events and is capped at
    8 MiB. `rwtask serve` removes bundle scopes a crashed run left behind.
  - `TaskResult`/`SetupResult` gain `errors` (the full runtime diagnostic list) and `logTail`
    (bundle mode only); `TaskResult.status`/`SetupResult.status` gain `"timeout"`.
- `Context.skip(reason="")`.

## 0.1.0

First release as its own repository. The SDK and the `rwtask` task host previously shipped inside
rw-checks-codecollection; behaviour carried over unchanged, and the import name is still
`runwhen_capability`.

### Added

- Task-level `skipped` status: a task raises `SkipTask(reason)` and is recorded as
  `TaskResult(status="skipped", reason=...)`. The remaining tasks still run. Setup cannot skip.
- `rwtask label [--schemas] <capability-dir>` prints the `com.runwhen.capability.manifest.v1` or
  `com.runwhen.capability.schemas.v1` label value, and refuses a manifest with a top-level `image:`
  key.
- `rwtask schemas [--check]` exports output schemas from pydantic models listed under
  `[tool.rwtask.schemas]` in the capability repo's `pyproject.toml`, or checks the committed files
  match them.
- `rwtask --version`.
- `.github/workflows/capability-image.yml`, a reusable workflow that builds, smoke-tests and pushes
  one capability image.

### Changed

- `TaskResult` carries a `reason` field (`null` unless the task was skipped).
