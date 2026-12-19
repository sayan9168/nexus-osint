# Changelog

## [3.14.0] - 2026-12-19 — Phase 8: OpenAPI, Webhooks, Plugin SDK & Integrations
### Added
- **OpenAPI/Swagger polish** — 47-tag catalogue with per-tag descriptions,
  expanded API description (auth contract, evidence provenance, AI labelling,
  integration guarantees); `/docs`, `/redoc`, `/openapi.json` all served and
  covered by schema tests.
- **Outbound webhooks** — admin-managed (`source:manage`) registrations in
  the new `webhooks` table (migration `0004_webhooks`). Events:
  `case.created`, `evidence.created`, `task.done`. Deliveries are
  HMAC-SHA256 signed (`X-Nexus-Signature: t=<ts>,s=<hex>` over `t.body`),
  SSRF-preflighted via the shared `safe_post`, bounded (10 s, 4 KB
  responses), failure-isolated and audited (`webhook.register/delete/deliver`).
  Fire-and-forget scheduling never blocks API requests.
- **Plugin SDK** — `osint_core/plugin_loader.py` discovers operator-installed
  adapter plugins in `NEXUS_PLUGIN_DIR`: each `*.py` declares
  `PLUGIN_API_VERSION = 1` + `ADAPTERS = [...]`; declarations are validated
  (name charset, `plugin:` source_id prefix, known entity types, callable
  run) and registered as Phase-5 `AdapterSpec`s so plugins inherit
  availability/env-gating, SSRF preflight, attribution and audit.
  Failure-isolated: broken plugins are logged and skipped. Complements the
  existing in-process SDK v2 registry (`osint_core/plugins.py`).
- **MISP / TheHive / Elastic exports** — `POST /api/v1/integrations/{kind}/export`
  (MISP event, TheHive case+observables, Elasticsearch `_bulk` NDJSON).
  Env-gated (`MISP_URL`/`THEHIVE_URL`/`ELASTIC_URL` + keys): unconfigured →
  200 `degraded` with **no data sent**; configured → SSRF-preflighted POST
  with per-target auth headers; every attempt audited
  (`integration.export`). `GET /api/v1/integrations/status` shows
  configured state. Payload builders are pure functions with shape tests.

### Security
- Webhook/integration URLs are operator config only; `safe_post` now
  supports raw signed bodies (exact-byte signatures) while keeping
  per-hop preflight and 307/308-only body replay.
- Webhook payloads are minimal envelopes (ids/labels, ≤16 KB) — never
  bulk evidence; secrets are per-hook random hex returned only to admins.

## [3.13.0] - 2026-12-18 — Phase 7: AI-Assisted Analysis
## [3.13.0] - 2026-12-18 — Phase 7: AI-Assisted Analysis
### Added
- **AI-assisted case summarization** — `POST /api/v1/ai/summarize` builds a
  bounded digest of one case (counts, confidence distribution, source mix,
  top entities, open tasks) and returns `{headline, findings, risks,
  next_steps}` with explicit provenance labels: `ai_assisted`, `mode`
  (`deterministic` | `llm`), `model`, `degraded_reason`, disclaimer.
- **Natural-language case query** — `POST /api/v1/ai/query` maps a question
  to a whitelisted intent (`counts`, `entities`, `evidence`, `tasks`,
  `activity`, `targets`, `confidence`, `overview`) that a fixed read-only
  executor runs against case data. An optional LLM may only *propose* the
  `{intent, params}` mapping — it never executes queries, and unknown
  intents/params are rejected and answered deterministically.
- **No mandatory LLM dependency** — every capability works without one
  (deterministic keyword interpreter + rule-based summary). Enabling an
  LLM is opt-in via `LLM_ENABLED=true` + `LLM_BASE_URL` (+ optional
  `LLM_API_KEY`, `LLM_MODEL`); failures fall back to the deterministic
  path with `degraded_reason` instead of erroring.
- Copilot panel upgraded: asks `/ai/query`, new **Summarize** action, and
  answers are tagged `[AI-assisted · llm]` when an LLM was used.

### Security
- LLM transport: operator-configured endpoint only (never request input),
  http(s) scheme check, redirects **not** followed, 45 s timeout, response
  byte cap, no key/URL leakage in error messages.
- Prompt-injection containment: model output is validated against JSON
  schema/whitelists (`_validate_interpretation`) before anything runs;
  the executor is a fixed menu of read-only, bounded store queries.
- AI calls audited (`ai.summarize`, `ai.query`) with interpretation mode.

## [3.12.0] - 2026-12-18 — Phase 6: Case Collaboration, Tasks & Export

## 3.12.0 — Case Collaboration, Tasks & Export (Phase 6)

### Case tasks (6.1)
- New `case_tasks` table (migration **`0003_case_collaboration`** +
  idempotent schema-bootstrap guards): title, description, status
  (`open → in_progress → done` with `completed_at`), priority
  (low/medium/high), optional assignee, `created_by`, timestamps.
- API (`/api/v1/tasks`, RBAC `case:read` / `case:write`):
  `GET /?case_id=` (list + status counts), `POST /` (create, audited),
  `PATCH /{task_id}` (bounded field updates; done sets `completed_at`,
  reopening clears it), `DELETE /{task_id}`. **Assignees must be existing
  usernames** (400 otherwise) — the platform never invents collaborators.
  Every mutation is audited with the **case id as the resource**.

### Collaboration (6.2)
- **Note authorship**: `CaseNote.author` (new `notes.author` column,
  default `''` for legacy rows) — notes posted through the API carry the
  acting username, imported notes are attributed to the importer, and the
  legacy `add_note()` signature stays backward compatible.
- **Case activity feed**: `GET /api/v1/cases/{case_id}/activity`
  (`case:read`) — the case-scoped audit trail in one portable SQL query
  (`WHERE resource = case_id`): creates, notes, tasks, closures.

### Export / import (6.3)
- Bundle export `GET /api/v1/cases/{case_id}/bundle.json` → **schema
  2.2**: adds `tasks`; notes carry authors (inside `case`).
- Import `POST /api/v1/cases/import` accepts **2.0 / 2.1 / 2.2** and
  restores tasks (status/priority preserved; created_by falls back to the
  importer); notes are attributed to the importing user.
- The report bundle (`_bundle()`, used by `.json`/`.pdf`/`.docx`) bumps to
  **2.2** with `tasks`; PDF and DOCX gain a **Tasks table** and an
  authored **Collaboration notes** section (bounded, escaped).

### Frontend
- New **Tasks tab** on the case workspace: status counts, add form
  (title + optional assignee), one-click status cycling
  (open → in progress → done), priority chips, delete. Reports tab
  downloads now include tasks automatically via the JSON/PDF/DOCX bundle.

### Tests & migrations
- 11 new tests (`tests/test_case_collab.py`): task CRUD + status
  transitions, RBAC (401/403), validation (404/400/422), assignee
  rules, note authorship, activity aggregation, bundle export contents,
  import round-trip (2.2 + legacy 2.0), renderer task/note output,
  alembic 0003 compiles. **236 passed, 81.4 % coverage** (gate 70 %).
- Migration: `backend/alembic/versions/0003_case_collaboration.py`
  (additive, inspector-guarded column add, idempotent statements).

## 3.11.0 — Adapters & Integrations (Phase 5)

### Adapter framework (`backend/osint_core/adapters/`)
- **Eight new source adapters** behind one registry
  (`AdapterSpec`: category, entity types, required env, attribution with
  provider terms) and one API surface:
  - **Shodan** (`SHODAN_API_KEY`) — host info for IPs, DNS/domain data.
  - **Censys** (`CENSYS_API_ID` + `CENSYS_SECRET`) — host search (Basic auth).
  - **Have I Been Pwned** (`HIBP_API_KEY`) — wraps the existing
    breach-exposure module; breach metadata only, never the leaked data.
  - **DeHashed** (`DEHASHED_EMAIL` + `DEHASHED_API_KEY`) — licensed breach
    search for email/domain/username; **passwords and hashes are redacted
    at the adapter boundary and never stored**.
  - **SOCMINT (public APIs)** — handle sweep across GitHub, GitLab and
    Hacker News public JSON APIs; 403/429 honoured per source, no scraping,
    no private accounts, no biometrics.
  - **Typosquat detector** — deterministic lookalike-domain generation
    (TLD rotation, transposition, vowels, deletion, hyphenation; ≤40
    candidates) with optional bounded DNS resolution (12 s budget,
    resolution only — never connects to candidates).
  - **EXIF extractor** — SSRF-preflighted image fetch (8 MB cap, magic-byte
    sniffing) + local Pillow parse: camera, timestamps, embedded geotags
    with an explicit privacy note.
  - **Consented Nmap** — the platform's only active scan, triple-gated:
    `NEXUS_NMAP_ENABLED` (default off) + explicit `authorized=true` +
    public-target-only preflight; argument-list subprocess (never shell),
    `-sT --top-ports ≤1000 --host-timeout`, stdlib XML parsing.
- **SSRF preflight on every outbound request** (`adapters/http.py`):
  scheme/host checks, all-resolved-addresses-must-be-public, redirects
  re-preflighted per hop (max 3), streamed body caps, fixed provider hosts
  included.

### API & RBAC
- `GET /api/v1/adapters/catalog` (`case:read`) — availability, missing env
  vars, category, entity types, provider terms for all eight adapters.
- `POST /api/v1/adapters/{adapter}/run` (`scan:run`, analyst+) — validates
  target type per adapter (400), case existence (404), consent for active
  adapters (400 without `authorized=true`), degrades gracefully with an
  explicit `missing configuration: …` reason when keys are absent (HTTP
  200, no evidence stored), SSRF refusals → 400.
- Every run is audited: `adapter.run` (passive), `active_scan` (active),
  `adapter.blocked` (SSRF refusals). Successful runs with `case_id` persist
  normalized evidence through the regular store → provenance hashing and
  correlation apply unchanged.
- Registered in the platform source registry (`osint_core/sources.py`)
  with provider + terms attribution.

### Frontend
- **New page `/adapters`** — availability cards (ready / no-key with env
  names), run console with target input, consent checkbox for active
  adapters, advanced params JSON, and a result panel (status, confidence,
  attribution, evidence-stored badge, full JSON). Sidebar nav gains
  **⚙ Adapters**.

### Dependencies
- `pillow==13.0.0` (EXIF parsing; already transitively present, now pinned
  explicitly).

### Tests
- 33 new tests (`tests/test_adapters.py`): catalog/RBAC/validation,
  graceful degradation for all four paid adapters, faked-provider happy
  paths (no network), DeHashed credential redaction, HIBP wrapper,
  SOCMINT partial/rate-limited sweeps and handle validation, typosquat
  determinism + resolution flags, EXIF pure-parse + consent + SSRF block,
  Nmap consent/env/binary gates, private-target refusal **before** any
  subprocess, XML parser unit. Smoke suite now drives the run endpoint.
  **225 passed, 80.87 % coverage** (gate 70 %).

### Migrations
- **No schema change** — evidence and audit tables already exist; no new
  Alembic revision required.

## 3.10.0 — Visualization & Reporting (Phase 4)

### 2D graph view (4.1)
- **New page `/graph2d`** — relationship graph rendered with **React Flow**
  (`@xyflow/react`): deterministic circle layout (stable across renders),
  custom entity nodes (type + label), edge-type labels, click-to-inspect
  side panel, mini-map + fit-view controls, platform-dark styling.
- Data from the existing `GET /api/v1/graph/full` — no new backend surface.
- **Bounded by design**: capped at 300 nodes / 600 edges with a visible
  `x/total` counter, so the browser never chokes on large platforms.
- Sidebar nav row on the home page: **2D Graph · Timeline · Stats**.

### Case timeline (4.2)
- **New page `/timeline`** — case selector + newest-first vertical timeline
  of evidence: source badge, observation time, confidence, data summary and
  the **full provenance hash** on every card.
- Download strip with all five export formats (md / html / json / **pdf** /
  **docx**) using an authenticated fetch→blob download (a plain `<a href>`
  cannot carry the Bearer token).

### PDF & DOCX report exports (4.3)
- `backend/osint_core/report_exports.py` — `render_pdf()` (ReportLab A4:
  cover summary, case/evidence tables, full SHA-256 provenance, disclaimer;
  latin-1 safe for core fonts) and `render_docx()` (python-docx: headings,
  full Unicode, full hashes in monospace).
- Both renderers consume the **same bundle as the JSON report**
  (`_bundle()` + `generated_at`) — the five formats are guaranteed to carry
  identical facts and provenance; tables cap at 500 rows with an overflow
  note (full data stays available in the JSON export).
- `GET /api/v1/reports/{case_id}.pdf` and `GET /api/v1/reports/{case_id}.docx`
  (`report:read`), served as downloads
  (`Content-Disposition: attachment; filename="nexus-report-…"`).
- The home page Reports tab now offers **five** formats.

### Usage dashboard (4.4)
- `GET /api/v1/usage/dashboard` (`case:read`) — aggregate operational
  metrics only: cases by status, evidence by source/verdict + average
  confidence, entity/relationship counts, jobs/agent-runs/pipeline-queue by
  status, audit totals with 24h/7d windows, users by role, report formats.
  **No case content ever leaves the endpoint** (histograms of counts only);
  no schema change — read-only SQL over existing tables.
- **New page `/dashboard`** — stat cards + CSS bar charts for every
  histogram (source mix, feedback verdicts, job/agent states, roles…).

### Dependencies
- Backend: `reportlab==5.1.3`, `python-docx==1.2.0` (pinned).
- Frontend: `@xyflow/react@13.1.0` (React-18/19 compatible).

### Tests
- 9 new tests (PDF magic bytes + headers, DOCX zip structure + verbatim
  provenance hash, shared-bundle contract, 401/404 paths, usage-dashboard
  shape + aggregate-only contract): **192 passed, 81.72 % coverage**
  (gate 70 %).

## 3.9.0 — Correlation & Resolution (Phase 3)

### Correlation rules (3.1)
- **18 named predicates** in `agents/correlator.py` (was 5): the Phase 2 set plus
  `stale_observation`, `corroborated_entity`, `single_source_entity`,
  `conflicting_addresses`, `email_domain_mismatch`, `cross_domain_redirect`,
  `insecure_scheme`, `email_auth_gaps`, `new_registration`, `tls_expiry`,
  `weak_tls`, `lookalike_username`, `evidence_gap`.
- **Shared YAML rule library** `backend/agents/rules/*.yaml` — 18 rules across
  five theme files (web exposure, DNS/registration, brand abuse, evidence
  quality, scope safety). Playbooks pull rules by name via `rule_names`;
  inline rules still work for playbook-local exceptions; duplicate names and
  unknown rules/predicates fail at load time.
- Rules gained optional `params` that override playbook params **for that rule
  only** (e.g. `expected_sources`, `max_age_days`, `registration_max_age_days`).
- The three shipped playbooks now reference 18 distinct library rules
  (8/8/9 rules per playbook).

### Entity resolution (3.2)
- `osint_core/resolution.py`: deterministic canonicalization for
  domain (case, trailing dots, `*.` wildcards, IDNA/punycode), IP (IPv6
  compression), URL (scheme/host case, default ports, fragments, root-path
  normalization — path case preserved), email and username; plus
  `resolve_entities()` clustering that records aliases and never merges
  across types. `agents/extraction.normalize_entity` now delegates here so
  extractor, resolver and identity correlator share one canonical form.
- `POST /api/v1/entities/resolve` — resolve a case's extracted entities or an
  explicit list (`case:read`).

### Cross-platform identity correlation (3.3)
- `osint_core/identity.py`: `IdentityObservation` (platform, handle, email,
  profile URL, display name) with normalization; union-find clustering over
  conservative link weights (email 0.90, profile URL 0.85, handle 0.60 —
  display-name alone never links at the default threshold); **handle-collision
  penalty** (same handle + conflicting emails), platform-diversity bonus,
  bounded confidence with explicit link breakdowns.
- Observations come from the request or are derived from case-evidence data
  keys (`platform`/`handle`/`email`/`profile_url`/`display_name`) — the module
  never collects anything itself.
- `POST /api/v1/identity/correlate` (`case:read`), with graceful empty-case
  responses and a permanent guard-rails note (no collection, no covert
  tracking, no biometrics; scores are leads, not proof).

### Confidence scoring (3.4)
- `osint_core.scoring.confidence_breakdown()` — the documented multi-factor
  model: `score = clamp01(base × (0.5+0.5·trust) × corroboration × recency +
  hitl_delta)` with source-trust registry (`SOURCE_TRUST`), corroboration
  factors ×1.00–×1.45 for 1–4+ sources, recency decay to a ×0.70 floor by
  ~97 days, and bounded HITL delta. Levels: high/medium/low/minimal.
- The Analyst agent now scores findings through this model (replacing the ad
  -hoc trust multiplier) and attaches `confidence_level` +
  `confidence_breakdown` to every finding.
- `POST /api/v1/scoring/explain` (`case:read`): case mode (per-evidence
  breakdown + aggregate, HITL feedback shown as context), evidence-ids mode,
  and preview mode for hypothetical factors — every score is auditable factor
  by factor.

### API & RBAC
- Three new routers: `/api/v1/entities/resolve`, `/api/v1/identity/correlate`,
  `/api/v1/scoring/explain`; `permission_for` maps all three to `case:read`
  (read-only analytics — viewers included).
- **No schema changes** — nothing to migrate (no new Alembic revision needed).

### Tests
- 56 new tests (resolution, identity, rule library + every new predicate,
  scoring model, Phase 3 API incl. RBAC/401/400/404/422 paths):
  **183 passed, 81.27 % coverage** (gate 70 %).

## 3.8.0 — Automation Engine (Phase 2)

### Multi-agent orchestration (`backend/agents/`)
- **Five cooperating agents**: `Collector` (ordered adapter calls), `Validator`
  (entity scope/syntax checks), `Correlator` (declarative rules → findings),
  `Analyst` (confidence = rule strength × source trust) and `Reporter` (final
  run report). Validation and correlation execute concurrently
  (`asyncio.gather`); every agent emits `agent_events` for auditability.
- **Dispatch**: runs are created queued, then executed via Celery when
  `NEXUS_USE_CELERY=true` (`agents/tasks.py`) or a bounded local thread pool
  otherwise, with automatic degradation when the broker is unreachable.
- **Run lifecycle**: `agent_runs` rows transition queued → running →
  completed/failed/cancelled; cancellation is authoritative in the DB and is
  honoured at every phase boundary.

### Publisher/subscriber follow-up pipeline (Phase 2.2)
- Discovered entities are published against the playbook's `followups` map
  (domain → dns_rdap/crt_subdomains, ip → reverse_dns, url → http_probe) and
  drained breadth-first with **bounded depth** (`max_depth`, ≤4) and a
  **follow-up budget** (`max_followups`) so expansion never becomes a scrape
  storm.
- Every queued item is persisted to `pipeline_queue`
  (queued → running → done/failed) with bounded parallelism (semaphore).

### Pre-categorized playbooks (Phase 2.3)
- Three YAML playbooks ship in `backend/agents/playbooks/`:
  `brand_protection.yaml`, `phishing_investigation.yaml`,
  `exposed_ai_infra.yaml` — each declares target types, ordered adapter steps,
  follow-up subscriptions and correlation rules.
- Rules reference **named predicates** (`missing_security_headers`,
  `private_ip_exposure`, `subdomain_expansion`, `lookalike_domain`,
  `collection_errors`) — no dynamic code execution anywhere in the pipeline.
- Playbooks are validated at load time (unknown adapters, predicates, target
  types or severities fail fast).

### Human-in-the-loop evidence verification (Phase 2.4)
- `POST /api/v1/evidence/{id}/verify` (alias `POST /api/evidence/{id}/verify`):
  analysts confirm/reject evidence; verdict + note are stored append-only in
  `evidence_feedback` and adjust confidence with a bounded rule
  (confirm +0.15 capped at 1.0, reject −0.30 floored at 0.0) so no single vote
  can present an unvalidated correlation as proof.
- `GET /api/v1/evidence/{id}/feedback` returns the full verdict history; every
  verification writes an `evidence.verify` audit event. RBAC: `case:write` to
  verify, `case:read` to read history.

### API & schema
- New router group `/api/v1/agents` (playbooks catalog, run start with explicit
  `authorized=true` precondition, run listing/detail, cancel) guarded by
  `job:run` for writes and `case:read` for reads.
- Alembic `0002_agent_automation`: `agent_runs`, `agent_events`,
  `pipeline_queue`, `evidence_feedback` (upgrade + downgrade verified on
  SQLite; `PRAGMA foreign_keys=ON` enforced).
- Dependency: `PyYAML==6.0.5` (playbook parsing).

### Tests
- 34 new tests (playbook validation, extraction, predicates, confidence
  bounds, agent chain, pipeline bounds/dedup/cancel, API dispatch, RBAC,
  HITL verify flow incl. alias): **127 passed, 79.46 % coverage** (gate 70 %).

## 3.7.0 — Production Hardening (Phase 1)

### Security
- **JWT startup guard**: `APP_ENV=production` now refuses to start when `NEXUS_JWT_SECRET`
  is missing, empty, the placeholder `change-me-in-production`, or shorter than 32
  characters (`osint_core.auth.ensure_secure_jwt_secret`, enforced at import and in the
  ASGI lifespan).
- **Distributed rate limiting**: the in-memory `_RATE` dict was replaced by a sliding-window
  limiter with a Redis sorted-set implementation (shared across replicas when
  `NEXUS_USE_CELERY=true`) and a transparent in-memory fallback for development and for
  Redis outages. Budget configurable via `NEXUS_RATE_LIMIT_PER_MINUTE` (default 120/min).
- `dnspython` 2.9.1 → 2.9.2 (CVE-2026-128089) so `pip-audit` stays green.
- LICENSE relicensed from Sayanox v1.1 to the **Apache License, Version 2.0**.

### Database & migrations
- **PostgreSQL is the recommended production database** (SQLite remains the dev default):
  `osint_core/persistence.py` now supports both engines behind one API — `?`→`%s`
  placeholder translation, psycopg dict-rows with `sqlite3.Row`-compatible integer
  indexing, portable `ON CONFLICT` upserts replacing SQLite-only `INSERT OR IGNORE` /
  `INSERT OR REPLACE`, and an idempotent shared schema script.
- Added **Alembic** migrations (`backend/alembic/`, revision `0001_initial`) with an
  `env.py` that resolves `DATABASE_URL`/`NEXUS_DB_BACKEND`; verified upgrade↔downgrade
  round-trip. Dependencies: `alembic`, `psycopg[binary]`, `SQLAlchemy`.
- `docker-compose.production.yml`: new health-gated **PostgreSQL 16** service, backend/worker
  wired to `DATABASE_URL` with `APP_ENV=production` defaults.

### Operations
- **Qdrant healthcheck** (`/dev/tcp` probe) plus `depends_on: service_healthy` in
  production compose; backend also waits for healthy PostgreSQL.
- **No more `:latest`**: built images default to the pinned `IMAGE_TAG=2.0.0`
  (configurable, documented in `.env.example`).
- **Audit export**: `GET /api/v1/platform/audit/export?format=json|csv` and the canonical
  alias `GET /api/audit/export` stream the hash-chained audit log oldest-first; exports
  require `audit:read` and are themselves recorded as `audit.export` events.

### Testing & CI
- `pytest-cov` wired into `backend/pyproject.toml`: every run reports coverage and
  enforces `--cov-fail-under=70` (current: ~78%). `codecov.yml` mirrors the target and
  CI uploads `coverage.xml` via `codecov/codecov-action` (non-blocking).
- New `backend/requirements-dev.txt` (pytest + pytest-cov); CI and `make ci-backend`
  updated accordingly (compileall now skips `.venv`).
- ~60 new tests: full **API smoke suite driving all 116 endpoints** through the real ASGI
  app (auth/RBAC/rate-limit/WebSocket paths included, external services faked), JWT
  hardening (incl. import-guard subprocess checks), rate-limiter unit + middleware 429
  e2e, audit export units, dual-backend persistence units (injected fake psycopg
  connection), Memgraph/Qdrant client units with fakes, and Celery task units.

### Documentation
- New `docs/ARCHITECTURE.md`; `docs/SECURITY_BOUNDARIES.md` documents the production
  hardening controls; README updates for the license, PostgreSQL/Alembic workflow,
  rate limiting, audit export, coverage gate and pinned images.

## 3.6.0 — CI/CD Hardening & Dependency Upgrade

### Pipeline
- Replaced `backend-tests.yml` with a single `ci.yml` (jobs: `backend`, `frontend`, `agent`, `docker`) exposing one `CI gate` status check for branch protection.
- Upgraded every action: `checkout` v4→v7, `setup-python` v5→v7, `setup-node` v4→v7, `setup-buildx-action` v3→v4, and Docker builds now go through `docker/build-push-action` v7 with GitHub Actions layer caching.
- Added job timeouts, least-privilege permissions, `persist-credentials: false`, and cancellation of superseded runs.
- Added ESLint (`eslint.config.mjs`, flat config), `tsc --noEmit` and blocking `npm audit` (production + full tree at `high`) to the frontend job.
- Added Docker Compose manifest validation and an agent service job to CI.
- Added `cd.yml`: tagged releases publish GHCR images with SBOM, provenance attestations and a Trivy scan, then open a GitHub release with generated notes.
- Added `codeql.yml` (Python + TypeScript, `security-extended`) and `security.yml` (dependency review, weekly audits, advisory agent audit).
- Added `.github/dependabot.yml` with grouped weekly updates for Actions, pip, npm and Docker images.
- Added `docs/CI.md` and Makefile `ci` / `audit` targets so the pipeline can be reproduced locally.

### Security
- `dnspython` 2.6.1 → 2.9.1 (CVE-2026-114605) — this was the failing `pip-audit` step on `main`.
- `fastapi` 0.111.0 → 0.141.1 and `pydantic` 2.7.4 → 2.13.5 in the agent service, clearing the `starlette` advisories.

### Frontend
- Next.js 14.2.35 → 16.4.3 with React 18.3.1 → 19.3.1 (clears the critical Next.js advisory), ESLint 9, TypeScript 5.9, PostCSS 8.5.32, `react-force-graph-3d` 1.29.2, `3d-force-graph` 1.80.1, `zustand` 5.0.16, `lucide-react` 1.65.0, Tailwind 3.4.19.
- Migrated to Turbopack, which is the default bundler in Next.js 16; the old `webpack` externals hook became a `turbopack.resolveAlias` entry.
- **Fixed Tailwind never compiling** — the repository had no `postcss.config.js`, so `@tailwind` directives were served unprocessed and utility classes such as `bg-nexus-900` did not exist. Adding the PostCSS config emits the real ~36 KB utility stylesheet.
- Fixed a React 19 `useRef` typing error in `useWebSocket`.
- `package.json` version bumped to 3.6.0.

### Containers
- Frontend image is now a multi-stage production build (`node:22-alpine`, Next.js `output: "standalone"`, non-root user, healthcheck) instead of running the dev server.
- Backend and agent images build dependencies in a builder stage, run as uid 10001, and ship healthchecks; `libpq-dev` and other unused build packages were dropped.
- Added `.dockerignore` files, pinned `docker-compose.production.yml` images (no more `:latest`), added build args, healthchecks and named volumes, and dropped the obsolete Compose `version` key.
- Development compose keeps working by targeting the frontend `deps` stage.

## 3.3.1 — Passive Intelligence Expansion

- Added passive certificate-transparency lookups through crt.sh with bounded subdomain results.
- Added RIPE Atlas public-probe layer for Internet measurement context.
- Added RIPEstat network metadata lookup for explicitly supplied IP/ASN resources.
- Added Wikidata public-knowledge lookup for explicitly supplied search terms.
- Added authenticated `/v3/spatial/passive/certificates` endpoint.
- Added authenticated `/v3/spatial/passive/network` endpoint.
- Added authenticated `/v3/spatial/passive/knowledge` endpoint.
- Kept all passive lookups bounded, read-only and server-side.
- Maintained the public/authorized boundary: no credential collection, private-account access, named-person tracking, face recognition, exploitation or stealth collection.

## 3.3.0 — Open Public Source Expansion

- Added a bounded public-source adapter registry for the Spatial Intelligence module.
- Added NASA EONET natural-event signals as live public geospatial data.
- Added GDELT GEO public-news event signals with bounded 24-hour results.
- Added OpenStreetMap/Overpass on-demand local map context around a selected signal.
- Added Nominatim reverse geocoding for selected spatial signals.
- Added Open-Meteo weather context for selected coordinates without an API key.
- Added NOAA active weather-alert context for supported US coordinates.
- Added a public-source registry panel inside the Spatial workspace.
- Added selected-signal context retrieval so investigators can inspect nearby public map features, weather and public alerts.
- Added source-registry tests and explicit provider/rate-limit disclaimers.
- Preserved the existing public/authorized-use boundary: no named-person tracking, face recognition, private-account access or safety-critical navigation.

## 3.2.0 — Spatial Workspace Integration

- Integrated Spatial Intelligence directly into the authenticated NEXUS investigation dashboard.
- Added header and sidebar launch controls for the Spatial workspace.
- Added a case-aware Spatial Intelligence banner to the main investigation workspace.
- Opening Spatial Intelligence now carries the selected case ID into `/spatial?case=...`.
- Added a guarded navigation path that asks investigators to select a case before opening case-linked spatial analysis.
- Preserved the existing authenticated public-source spatial API and 3D globe workflow.

## 3.1.0 — Spatial Intelligence Jump

- Added an authenticated public-signal spatial API.
- Added live USGS earthquake ingestion with bounded caching.
- Added live OpenSky aircraft telemetry ingestion with bounded caching.
- Added case-evidence coordinate extraction for geospatial evidence overlays.
- Added a Three.js 3D globe workspace with orbit, zoom and signal focus interactions.
- Added layer controls, signal counts, tracked-signal details and shareable view URLs.
- Added standard/NVG/FLIR/noir visualization presets.
- Added explicit public-source/authorized-use boundaries and spatial safety disclaimers.
- Added backend spatial compilation and coordinate-extraction tests.

## 3.0.0 — Intelligence Platform Jump

- Added global authenticated intelligence search across cases, entities and evidence.
- Added saved-search persistence for repeatable investigations.
- Added cross-case entity correlation queries using stable fingerprints.
- Added graph analysis with bounded shortest-path discovery and connected clusters.
- Added evidence vault snapshots with version numbers and SHA-256 integrity hashes.
- Added pipeline-run planning for the standard target → DNS/RDAP → HTTP/TLS → entity → graph → score → timeline → report workflow.
- Added case analytics for evidence coverage and confidence metrics.
- Added deterministic investigation replay over audit and evidence history.
- Added organization and membership foundations for future team collaboration.
- Enforced server-side case authorization in the durable job engine; client-supplied authorization flags are no longer sufficient.
- Added V3 schema and compilation coverage.

## 2.0.0 — Investigation Platform

- Added local user registration/login and signed JWT sessions.
- Added endpoint-level role enforcement for viewer/analyst/admin permissions.
- Added persistent jobs with retry, cancellation, concurrency bounds and optional Redis/Celery execution.
- Added richer public DNS records: A, AAAA, MX, NS, TXT, CNAME and CAA.
- Added structured RDAP metadata extraction.
- Added stable case-scoped entity fingerprints and relationship merging.
- Added tamper-evident audit verification.
- Added functional responsive investigation workspace UI.
- Added versioned investigation import/export bundles.
- Added CI compile/test/frontend/Docker/dependency-audit stages.
- Added production security and deployment documentation.
