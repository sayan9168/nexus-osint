# NEXUS-OSINT Security Boundaries

NEXUS-OSINT is designed for authorized security research and public-source intelligence.

## Intentionally excluded capabilities

The project does **not** implement credential theft, password/token/session capture,
private-account access, exploitation of vulnerabilities, stealth/evasion controls,
nor indiscriminate mass profiling.

These exclusions are deliberate. The platform can still support serious authorized
work through scoped collection, evidence provenance, audit logging, RBAC policy
primitives, background jobs, graph analysis, and deterministic reporting.

## Production hardening controls

- **JWT secret enforcement** — with `APP_ENV=production`, application startup raises
  `RuntimeError` when `NEXUS_JWT_SECRET` is missing, empty, the placeholder default
  `change-me-in-production`, or shorter than 32 characters. The check runs both at
  import time and again in the ASGI lifespan.
- **Distributed rate limiting** — authenticated requests are budgeted per client IP
  (default 120/min, `NEXUS_RATE_LIMIT_PER_MINUTE`). When `NEXUS_USE_CELERY=true` the
  window is a Redis sorted set shared by every replica; Redis outages degrade to the
  in-memory window instead of failing closed or open. Development keeps the
  dependency-free in-memory implementation.
- **Database separation** — production compose runs PostgreSQL 16 (health-gated) with
  schema managed by Alembic migrations; SQLite remains a local-development default so
  production credentials are never required to run the test suite.
- **Pinned images** — compose files never reference `:latest`; locally built images
  are pinned through `IMAGE_TAG` and base images use explicit version tags.
- **Audit export** — the tamper-evident audit log can be exported as JSON or CSV
  (`GET /api/audit/export?format=json|csv`, alias under `/api/v1/platform/audit/export`).
  Exports require the `audit:read` permission and are themselves recorded as
  `audit.export` events.

## Automation Engine controls (Phase 2)

- **Explicit authorization on every run** — `POST /api/v1/agents/run` refuses with
  400 unless the request carries `authorized=true`; dispatch additionally requires
  the `job:run` role. Every run writes `agent.run`, `agent.run.complete` /
  `agent.run.failed` / `agent.run.cancelled` audit events with actor and target.
- **Bounded, registry-only expansion** — the pub/sub follow-up pipeline can only
  invoke adapters from the validated playbook/adapter registry (no arbitrary URLs
  or code), is depth-limited (`max_depth ≤ 4`) and budget-limited
  (`max_followups`), and executes each adapter through the existing SSRF
  preflight + public-scope checks. Every queue item is persisted with a status so
  expansion is observable, not stealthy.
- **Named correlation predicates only** — playbook rules reference a fixed
  predicate registry; there is no `eval`, no dynamic import, and unknown
  adapters/predicates/severities fail playbook loading.
- **Human-in-the-loop verification** — evidence confidence can only be changed
  through `POST /api/v1/evidence/{id}/verify` (`case:write`), with bounded
  adjustment (confirm +0.15, reject −0.30, clamped to [0, 1]) and append-only
  `evidence_feedback` rows, so automation can never silently promote an
  unvalidated correlation to proof. Every verdict is audit-logged as
  `evidence.verify`.

## Correlation & resolution controls (Phase 3)

- **Deterministic resolution only** — entity resolution is byte-exact
  canonicalization within a type; there is no fuzzy matching, no probabilistic
  merging, no cross-type merges, and aliases are always retained. It cannot be
  used to argue that two *different* people or hosts are the same thing.
- **Identity correlation is analytical, not collectory** — the correlator only
  processes observations an operator supplied or that already exist as case
  evidence. It performs no collection, no account access, no covert tracking
  and no cross-user profiling; biometrics/facial recognition remain out of
  scope. Link weights are conservative (a shared handle alone is worth 0.60,
  never enough to silently equate identities), conflicting emails on the same
  handle *lower* confidence, and every cluster exposes its link breakdown.
- **Scores are leads, not proof** — confidence outputs (findings, identity
  clusters, scoring explain) are bounded to [0, 1], fully explainable factor
  by factor, and labelled as unvalidated until an analyst verdict is recorded.
  Only the HITL `POST /api/v1/evidence/{id}/verify` path persists a confidence
  change, and it stays bounded (+0.15 / −0.30).
- **Named rules only** — the 18-rule YAML library references a fixed predicate
  registry; playbook authors cannot inject code, imports or eval expressions
  through rule files.

## Visualization & reporting controls (Phase 4)

- **Exports never widen access** — PDF/DOCX endpoints sit behind the same
  `report:read` permission and case lookup as the existing MD/HTML/JSON
  reports; a missing case returns 404 identically. Every download is an
  authenticated request (the frontend uses fetch→blob with the Bearer
  token), so report files cannot be fetched anonymously.
- **One bundle, five formats** — PDF and DOCX are rendered from the exact
  JSON report bundle (including the full SHA-256 provenance hash per
  evidence row), so a new format can never quietly drop or alter facts that
  another format shows. Rendering is bounded (500-row tables + overflow
  note) and contains no active content (no macros, no scripts, no external
  resource fetches).
- **Usage dashboard is aggregate-only** — `GET /api/v1/usage/dashboard`
  returns counts and histograms (status, source, role, verdict labels) and
  never case names, targets, note bodies or evidence payloads; it performs
  read-only SQL over existing tables and requires `case:read`. It exposes
  no per-user activity ledger beyond role totals.
- **2D graph stays bounded and read-only** — the React Flow view renders
  the existing `/api/v1/graph/full` payload with a hard client-side cap
  (300 nodes / 600 edges) and adds no collection, no new outbound calls and
  no server-side graph mutation.

## Source adapter controls (Phase 5)

- **Paid keys are opt-in and never required** — Shodan, Censys, HIBP and
  DeHashed degrade to `status: "degraded"` with the missing env var named
  when unconfigured; no key material ever appears in responses, logs or
  audit metadata (provider exceptions are reduced to their type name).
  The catalog endpoint performs no network calls.
- **SSRF preflight on every outbound request** — including fixed provider
  hosts and the EXIF image fetch: http/https only, every resolved address
  must be public, redirects re-preflighted per hop (max 3), streamed body
  caps (128 KB–8 MB). Internal, loopback, link-local, metadata-service and
  reserved ranges are unreachable through any adapter; refusals are
  audited (`adapter.blocked`) and returned as 400.
- **Consent gates for active checks** — EXIF fetches and Nmap scans require
  `authorized=true` per request (checkbox in the UI, 400 otherwise), and
  Nmap additionally requires the deployment switch `NEXUS_NMAP_ENABLED`
  (default **off**) plus a public-only target validated *before* the
  subprocess starts. Active runs are audited as `active_scan`. Nmap runs
  as an argument list (never a shell), connect-scan only, top-ports
  bounded to 1000, with host and wall-clock timeouts.
- **Licensed breach data is handled conservatively** — DeHashed credential
  values (`password`, `hashed_password`, `password_hash`) are redacted at
  the adapter boundary and never persisted as evidence; only breach/account
  metadata is stored. HIBP returns breach *metadata* only (the platform
  never downloads or stores leaked databases).
- **SOCMINT stays on public APIs** — GitHub/GitLab/Hacker News public JSON
  endpoints only, plain-handle targets (no arbitrary URL fetching),
  per-source 403/429 honoured and reported as degraded sources with no
  retry loop. No private-account access, no authenticated scraping, no
  robots.txt circumvention, no facial recognition or biometric processing
  anywhere in the adapter set; EXIF geotags are reported as image-file
  content with an explicit privacy note.
- **Defensive-by-design typosquatting** — the generator produces lookalike
  candidates for *detection* (brand protection), resolves them through DNS
  only, never connects to the candidates, and is bounded (40 candidates,
  12 s resolution budget).

## Case collaboration controls (Phase 6)

- **Role separation on collaboration** — task reads require `case:read`
  (viewer+), task creation/edits/deletes and note posting require
  `case:write` (analyst+); unauthenticated requests never reach handlers
  (401) and viewers get 403 on mutations. Task status/priority values are
  closed enums (422 on anything else).
- **No invented collaborators** — an assignee must match an existing
  username (400 otherwise); assignment/unassignment is an explicit,
  audited field change. Note authorship always comes from the verified
  session token, never from client-supplied text.
- **Full auditability** — `task.create` / `task.update` / `task.delete` /
  `case.note.add` are recorded with the case id as the audit resource and
  hash-chained like every other event; the activity endpoint exposes only
  `WHERE resource = case_id` (no cross-case leakage through the feed).
- **Export stays scoped** — bundle export requires `case:read` on an
  existing case (404 otherwise) and contains only that case's data;
  import requires `case:write`, validates schema versions (2.0–2.2) and
  re-creates tasks/notes through the same validated store paths — an
  imported bundle cannot smuggle arbitrary statuses, priorities or
  usernames: statuses/priorities are whitelisted and assignees are
  re-validated against the users table at import time (dropped to
  unassigned when unknown), exactly as on every subsequent edit.
- **Report parity** — PDF/DOCX render the bundle's tasks and notes with
  the same bounds as other tables (100 tasks / 50 notes + overflow note)
  and escape all interpolated text; no active content is emitted.

## AI-assisted analysis controls (Phase 7)

The AI layer (`osint_core/assist.py`, `/api/v1/ai/*`) is **optional
analytics, never a privileged actor**:

1. **No mandatory LLM.** `LLM_ENABLED=false` (default) serves every
   endpoint deterministically. Enabling an LLM is an operator decision on
   env config — the endpoint URL/key are never taken from request input
   (same trust level as a database DSN).
2. **The LLM cannot execute anything.** For NL queries its only allowed
   output is `{intent, params}` validated against whitelists
   (`ALLOWED_INTENTS` / `ALLOWED_PARAMS`); unknown intents or params are
   discarded and the deterministic keyword interpreter answers instead.
   The executor is a fixed menu of read-only, LIMIT-bounded store queries.
3. **Prompt-injection containment.** Prompts receive a bounded digest
   (counts/metadata + ≤5 recent evidence rows, ≤15 entity labels), never
   bulk raw data; model replies are parsed strictly (JSON object or
   fenced block), length-bounded field-by-field, and unparseable replies
   trigger the deterministic fallback. Findings are labelled
   `AI-assisted:` and every response carries `ai_assisted` / `mode` /
   `model` / disclaimer so analysts can always tell what was
   machine-generated.
4. **Transport hardening.** `http(s)` scheme check, redirects **never
   followed** (a provider cannot bounce the request to an internal host),
   45 s timeout with 5 s connect, response content capped at 8 000 chars,
   error messages free of URL/key material.
5. **Read-only + audited.** Both endpoints require `case:read`, mutate
   nothing, and write `ai.summarize` / `ai.query` audit events with the
   interpretation mode for accountability.
6. **Failure is graceful.** `LLMError` degrades to the deterministic
   answer with `degraded_reason` — availability of analysis never depends
   on a model being up.

## Outbound webhooks, integrations & plugins (Phase 8)

1. **Webhook registrations are admin-only** (`source:manage`): the list
   reveals delivery URLs and signing secrets. URLs must be http(s) with
   a hostname; **every delivery** goes through the shared SSRF preflight
   (`safe_post`) so a registered target cannot be loopback/RFC1918/
   link-local/cloud-metadata — same rule as collection adapters.
2. **Signed, minimal payloads.** Deliveries are HMAC-SHA256 signed per
   hook (`X-Nexus-Signature: t=<ts>,s=<hex>` over `t.body` — the exact
   bytes sent, so receivers can verify and reject replays). Envelopes
   carry ids/labels only (≤16 KB) — never bulk evidence rows.
3. **Bounded, isolated delivery.** One attempt per hook per event, 10 s
   timeout, 4 KB response cap, failures contained per hook and audited
   (`webhook.deliver`); scheduling is fire-and-forget so a dead receiver
   never blocks an API request.
4. **Integration egress is env-gated and audited.** MISP/TheHive/Elastic
   activate only from operator env config (`*_URL`); unconfigured calls
   degrade to `200 {"status": "degraded"}` with **zero egress**.
   Configured exports are SSRF-preflighted with per-target auth headers,
   and **every attempt** (degraded/blocked/ok/error) writes an
   `integration.export` audit event. Payload builders default to the
   least-egress posture (MISP distribution `0` = organisation only).
5. **Plugin code is operator-installed** (same trust level as
   site-packages): the loader never fetches code, validates every
   declaration (name charset, mandatory `plugin:` source_id so plugins
   cannot masquerade as built-ins, known entity types, callable run) and
   is failure-isolated. Plugin adapters inherit the standard SSRF,
   env-gating, attribution and audit layers because they register as
   ordinary `AdapterSpec`s — see `docs/PLUGIN_SDK.md`.

## Safe extension rules

Plugins should collect only public or explicitly authorized data, respect provider
terms and rate limits, avoid authentication bypass, and return attributable evidence.
Deployments should put real authentication and authorization in front of the API;
the included RBAC module is a policy primitive, not an identity provider.

Background jobs run in-process for development and through Celery + Redis when
`NEXUS_USE_CELERY=true` (the production compose file wires this up). Either way every
job still records evidence with source, timestamp, confidence and provenance hash,
and every collection action is written to the audit log.

All outbound collection must flow through the source-registry adapters so attribution,
rate limits, and SSRF preflight checks stay intact. Active/credentialed scanning is
out of scope unless an adapter is explicitly added, gated, consent-checked and
audited (Phase 5 of the roadmap).
