# NEXUS-OSINT Architecture

This document describes how the platform is structured today, with emphasis on the
production-hardening changes introduced in Phase 1.

## High-level view

```text
┌──────────────────────────────────────────────────────────────────┐
│                         NEXUS-OSINT                              │
├──────────────────────────────────────────────────────────────────┤
│  ┌──────────────────────┐        ┌───────────────────────────┐  │
│  │ Next.js Investigation│ REST   │ FastAPI Investigation API │  │
│  │ Workspace + 3D Globe │◄──────►│ Auth / RBAC / Cases       │  │
│  └──────────────────────┘        └─────────────┬─────────────┘  │
│                     ┌─────────────────────────┼────────────┐    │
│                     ▼                         ▼            ▼    │
│             ┌──────────────┐        ┌──────────────┐ ┌────────┐│
│             │ OSINT Core   │        │ Spatial Core │ │ Jobs   ││
│             │ DNS / RDAP   │        │ Public Feeds │ │ Celery ││
│             │ Cases / Graph│        │ Context/Fusion│ │ Redis  ││
│             └──────┬───────┘        └──────┬───────┘ └────────┘│
│                    └──────────┬────────────┘                    │
│                               ▼                                 │
│                    ┌────────────────────┐                       │
│                    │ Persistence Layer  │                       │
│                    │ SQLite │ Postgres  │                       │
│                    │ Alembic migrations │                       │
│                    └────────────────────┘                       │
└──────────────────────────────────────────────────────────────────┘
```

## Backend layout

| Path | Responsibility |
|---|---|
| `backend/main.py` | ASGI app: lifespan (startup guards), CORS, security/auth/rate-limit middleware, router mounting |
| `backend/config.py` | Centralized settings (`APP_ENV`, database backend, Redis/Celery, LLM, JWT) |
| `backend/api/` | HTTP layer: router assembly (`app.py`), RBAC helpers (`security.py`), route modules, WebSocket |
| `backend/osint_core/` | Domain layer: cases, evidence, audit chain, collectors, intelligence, scoring, jobs, rate limiting, persistence |
| `backend/db/` | Service wrappers: Memgraph client, Qdrant service, Pydantic graph schemas |
| `backend/transforms/` | Transform framework (base class, registry, DNS/WHOIS/VirusTotal transforms) |
| `backend/agents/` | Automation Engine: agent chain, pub/sub follow-up pipeline, YAML playbooks, correlation predicates, run orchestrator |
| `backend/workers/` | Celery application and async transform tasks |
| `backend/alembic/` | Versioned schema migrations (SQLite + PostgreSQL dialect) |
| `backend/sdk/` | (Phase 8) adapter/plugin SDK |

## Request pipeline

1. **CORS** allowlist (env `NEXUS_CORS_ORIGINS`).
2. **Size guard** — bodies over 2 MB are rejected with 413.
3. **Authentication** — every `/api/v1/*` path except `/api/v1/auth/*` requires a
   `Bearer` JWT; tokens are validated with the configured secret.
4. **RBAC** — a path/method → permission map (`case:read`, `scan:run`, `audit:read`, …)
   is checked against the role policy in `osint_core/rbac.py`.
5. **Rate limiting** — a sliding-window budget per client IP:
   - `NEXUS_USE_CELERY=true` → distributed Redis sorted-set window (shared by all
     replicas), transparently degrading to the in-memory window if Redis is down.
   - otherwise → in-process window (development default).
   The budget is `NEXUS_RATE_LIMIT_PER_MINUTE` (default 120/min).
6. **Security headers** — `nosniff`, `DENY` framing, `no-referrer`, CSP.

The audit-export alias `/api/audit/export` sits outside the `/api/v1` prefix but is
protected by the same `audit:read` dependency at the route level. The evidence-verify
alias `/api/evidence/{id}/verify` (Phase 2) follows the same pattern with `case:write`.

## Automation engine (Phase 2)

`backend/agents/` implements multi-agent playbook execution:

1. **Playbooks** (`agents/playbooks/*.yaml`, loaded and validated by
   `agents/playbooks.py`): target types, ordered adapter steps, follow-up
   subscriptions, depth/budget bounds and correlation rules that reference
   *named* predicates only — never executable code.
2. **Agent chain** (`agents/agents.py`): `Collector` → follow-up pipeline →
   (`Validator` ∥ `Correlator`) → `Analyst` → `Reporter`. Validation and
   correlation run concurrently; the Analyst scores each finding as
   `rule_strength × source_trust` and labels output AI-assisted.
3. **Pub/sub pipeline** (`agents/pipeline.py`): entities discovered by any
   adapter are published against the playbook's `followups` map and drained
   breadth-first — depth-limited, budget-limited, semaphore-parallel, with
   every item persisted to `pipeline_queue` (queued → running → done/failed).
4. **Orchestrator** (`agents/orchestrator.py`): run lifecycle in `agent_runs`
   (queued → running → completed/failed/cancelled), dispatched to Celery
   (`agents/tasks.py`) when `NEXUS_USE_CELERY=true` else to a bounded thread
   pool; collected evidence is written to the bound case with provenance
   intact and `agent.run*` events recorded in the audit chain.
5. **HITL verification** (`api/routes/evidence.py`): analysts confirm/reject
   evidence via `POST /api/v1/evidence/{id}/verify`; verdicts are append-only
   in `evidence_feedback` and nudge confidence with a bounded rule
   (+0.15 / −0.30, clamped to [0, 1]).

All adapters wrap the existing SSRF-preflighted public-source collectors, so
scope checks, attribution and rate-limit etiquette apply unchanged.

## Correlation & resolution (Phase 3)

1. **Rule library** (`agents/rules/*.yaml`, loaded by `agents/playbooks.py`):
   18 YAML rules across five theme files; playbooks reference them by name
   (`rule_names`) and may add inline rules. Rules reference the 18-predicate
   registry in `agents/correlator.py` and may override playbook params
   per rule. No dynamic code execution — unknown rules/predicates fail loading.
2. **Entity resolution** (`osint_core/resolution.py`): deterministic
   canonicalization (IDNA, IPv6 compression, URL server-side normalization,
   case folding) + `resolve_entities()` clustering that records aliases and
   never merges across entity types. The evidence extractor delegates to the
   same canonicalizer so all three consumers agree.
3. **Identity correlation** (`osint_core/identity.py`): union-find clustering
   of declared/collected public observations over conservative link weights
   (email 0.90, profile URL 0.85, handle 0.60), a handle-collision penalty,
   a platform-diversity bonus, and per-cluster link breakdowns. Analytical
   only — it performs no collection itself.
4. **Confidence model** (`osint_core/scoring.py`): the single documented
   formula used by the Analyst agent, identity clusters and
   `POST /api/v1/scoring/explain`:
   `score = clamp01(base × (0.5 + 0.5·trust) × corroboration × recency + hitl_delta)`.
   HITL evidence verification (Phase 2) remains the only path that persists a
   confidence change to the evidence table.

API surface: `POST /api/v1/entities/resolve`, `POST /api/v1/identity/correlate`,
`POST /api/v1/scoring/explain` — all mapped to `case:read` (read-only).

## Visualization & reporting (Phase 4)

1. **2D graph** (`frontend/src/app/graph2d`, React Flow): renders the existing
   `GET /api/v1/graph/full` payload with a deterministic circle layout and
   custom nodes. Rendering is bounded client-side (300 nodes / 600 edges, with
   the total shown) so large platforms cannot freeze the browser. Read-only —
   no new backend endpoint.
2. **Case timeline** (`frontend/src/app/timeline`): case selector + evidence
   sorted newest-first, each card carrying source, observation time,
   confidence and the full provenance hash. Report downloads use an
   authenticated fetch→blob because a plain `<a href>` cannot send the
   Authorization header.
3. **Report exports** (`osint_core/report_exports.py`): `render_pdf()`
   (ReportLab A4, latin-1-safe core fonts) and `render_docx()` (python-docx,
   full Unicode) both consume the **same bundle as the JSON report**
   (`_bundle()` + `generated_at`) — the five formats
   (`GET /api/v1/reports/{case_id}.{md,html,json,pdf,docx}`) are guaranteed to
   carry identical facts and provenance. Tables cap at 500 rows with an
   overflow note; the JSON export remains the complete machine-readable form.
4. **Usage dashboard** (`GET /api/v1/usage/dashboard`, `case:read`):
   read-only SQL aggregations over existing tables (no schema change) —
   counts and histograms only, never case content. Rendered by
   `frontend/src/app/dashboard`.

## Source adapters (Phase 5)

1. **Registry** (`osint_core/adapters/`): eight `AdapterSpec`s — Shodan,
   Censys, HIBP, DeHashed, SOCMINT, typosquat, EXIF, consented Nmap — each
   declaring category (`passive`/`active`), supported entity types,
   required env vars (non-empty or truthy switches), provider attribution
   and terms. `GET /api/v1/adapters/catalog` reports availability without
   making any network call.
2. **HTTP egress** (`adapters/http.py::safe_get`): every outbound request —
   fixed provider APIs included — passes the SSRF preflight (http/https
   only, all resolved addresses public, redirects re-preflighted per hop,
   streamed byte caps). Provider 401/429 responses map to structured
   `degraded` results; adapters never retry in a loop.
3. **Execution** (`POST /api/v1/adapters/{adapter}/run`, `scan:run`):
   target-type validation per adapter → case lookup → consent gate for
   active adapters → env check (graceful `degraded`, no evidence) →
   `spec.run()` with `ValueError→400`, `SafeFetchError→400`, everything
   else → bounded `error` envelope. Successful runs with `case_id` write
   evidence through `store.add_evidence` (provenance hash, downstream
   correlation) and every attempt is audited (`adapter.run` /
   `active_scan` / `adapter.blocked`).
4. **Active scanning** (Nmap): env switch `NEXUS_NMAP_ENABLED` (default
   off) + `authorized=true` + public-target preflight, then a
   no-shell subprocess (`-sT --top-ports ≤1000`, host-timeout, hard
   timeout) whose XML output is parsed with `xml.etree`. The refusal of
   non-public targets happens **before** any process is spawned.

## Case collaboration (Phase 6)

1. **Tasks** (`osint_core/tasks.py` + `api/routes/tasks.py`): the
   `case_tasks` table carries the status workflow (with `completed_at`
   maintained on done/reopen), priority and an optional assignee that must
   resolve to an existing username. Reads need `case:read`, mutations need
   `case:write`; every mutation is audited with the **case id** as the
   resource so the activity feed stays one indexed query.
2. **Note authorship**: `notes.author` (new column, `''` default for
   legacy rows) is set from the authenticated actor on API posts and from
   the importer on bundle imports; `Case.add_note` keeps a backward
   compatible default.
3. **Activity feed** (`GET /api/v1/cases/{id}/activity`): audit rows where
   `resource = case_id`, newest first, bounded at 100 — case lifecycle,
   notes and task changes in a single portable SELECT.
4. **Bundle v2.2**: `case_io` export adds `tasks` and note authors;
   import accepts 2.0–2.2 and restores tasks through the same store. The
   report bundle (JSON/PDF/DOCX) carries the same `tasks` key, so all
   report formats stay fact-identical. Migration:
   `alembic/versions/0003_case_collaboration.py` (additive, guarded).

## AI-assisted analysis (Phase 7)

`osint_core/assist.py` layers an optional LLM over deterministic analysis:

```
POST /ai/summarize {case_id, focus?}          case:read, audited
  └─ case_digest(case_id)  → bounded counts/sources/entities/tasks snapshot
  └─ deterministic_summary(digest)            ← always computed (baseline + fallback)
  └─ [LLM_ENABLED] llm_chat(SYSTEM_SUMMARY, digest)
       → JSON {headline, findings, risks, next_steps}, field-validated;
         on LLMError → deterministic result + degraded_reason

POST /ai/query {question, case_id?}           case:read, audited
  └─ [LLM_ENABLED] llm_chat(SYSTEM_INTERPRET, question) → {intent, params}
       _validate_interpretation: intent ∈ 8-value whitelist, params ∈ 4-key whitelist
  └─ interpret(question)                      ← deterministic keyword fallback
  └─ execute_query: fixed read-only menu (counts/entities/evidence/tasks/
       activity/targets/confidence/overview), bounded LIMITs, case-scoped
```

LLM transport (`llm_chat`): OpenAI-compatible `POST {LLM_BASE_URL}/chat/completions`
— operator config only (never request input), scheme-checked,
`follow_redirects=False`, 45 s timeout, 8 000-char response cap, bearer token
only when `LLM_API_KEY` is set. Every response includes `ai_assisted`,
`mode` (`deterministic`|`llm`), `model`, `degraded_reason` and a disclaimer;
the copilot panel tags answers `[AI-assisted · llm]` accordingly. Legacy
`POST /v3/lab/copilot/{case_id}` (deterministic) is untouched.

## Integrations, webhooks & plugins (Phase 8)

```
Webhooks (admin, source:manage)
  register → webhooks table (url, secret, events)      migration 0004_webhooks
  fire points: cases.create → case.created
               adapters.run (evidence stored) → evidence.created
               tasks.patch → done-transition → task.done
  schedule() → asyncio task → dispatch() → deliver() per hook
    └─ safe_post (SSRF preflight each hop, 10 s, 4 KB resp)
    └─ HMAC-SHA256 signature over t.body → X-Nexus-Signature
    └─ audit webhook.deliver {delivered, failed}   (failures isolated)

Integrations (analyst, job:run)
  POST /api/v1/integrations/{misp|thehive|elastic}/export
    ├─ env-gated: *_URL empty → 200 degraded, no egress, audited
    ├─ pure builders: build_misp_event / build_thehive_case /
    │                 build_es_documents (NDJSON _bulk)
    └─ safe_post with per-target auth (MISP key / Bearer / ApiKey)

Plugin loader (startup)
  NEXUS_PLUGIN_DIR/*.py → validate_spec → AdapterSpec into SPECS
    (failure-isolated; env-gated via env_required; same audit/SSRF path)
  complements osint_core/plugins.py (in-process SDK v2 registry)

OpenAPI: openapi_tags (47 tags, described) + expanded info.description;
/docs, /redoc, /openapi.json covered by tests/test_openapi.py
```

New modules: `osint_core/webhooks.py`, `osint_core/integrations.py`,
`osint_core/plugin_loader.py`, `api/routes/webhooks.py`,
`api/routes/integrations.py`, `adapters/http.safe_post` (raw-content
POST with per-hop preflight; 307/308-only body replay).

## Persistence: SQLite (dev) / PostgreSQL (production)

`osint_core/persistence.py` exposes a single `Database` API used by the whole domain
layer:

- **Backend selection** — `NEXUS_DB_BACKEND=sqlite|postgresql`, or inferred from a
  `DATABASE_URL` with a `postgres://` scheme. SQLite stays the zero-dependency default.
- **Portable SQL** — queries use `?` placeholders (translated to `%s` for psycopg) and
  standard `ON CONFLICT` upserts, so the same statements run on both engines.
- **Rows** — PostgreSQL rows are returned as dict-like records that also support
  integer indexing, matching `sqlite3.Row` semantics used across the codebase.
- **Schema bootstrap** — an idempotent `IF NOT EXISTS` script seeds either engine;
  production deployments should treat **Alembic** as the source of truth:

  ```bash
  cd backend
  alembic upgrade head        # DATABASE_URL / NEXUS_DB_BACKEND select the target
  alembic revision --autogenerate -m "describe change"
  ```

  The initial revision `0001_initial` mirrors the full schema and can adopt databases
  the application bootstrapped itself.

`docker-compose.production.yml` ships PostgreSQL 16 with a healthcheck, wires
`DATABASE_URL`/`NEXUS_DB_BACKEND` into the backend and worker, and gates startup on a
healthy database.

## Startup guards (production)

When `APP_ENV=production` (module import **and** lifespan):

- `osint_core.auth.ensure_secure_jwt_secret()` raises `RuntimeError` if
  `NEXUS_JWT_SECRET` is missing, empty, the historical default
  `change-me-in-production`, or shorter than 32 characters.

## Auditing & export

- Every sensitive action appends to a **hash-chained** audit log
  (`previous_hash` → `event_hash`), verifiable via `GET /api/v1/platform/audit/verify`.
- `GET /api/v1/platform/audit/export?format=json|csv` (alias: `/api/audit/export`)
  exports the chain oldest-first; the export itself is recorded as an `audit.export`
  event. CSV columns: `id, created_at, actor, action, resource, metadata,
  previous_hash, event_hash`.

## Testing & coverage

- `backend/pyproject.toml` configures pytest and enforces `--cov-fail-under=70`
  over application packages (`osint_core`, `api`, `db`, `config`, `main`,
  `transforms`, `workers`); tests and migrations are omitted.
- `backend/tests/test_api_smoke.py` drives **every registered HTTP endpoint**
  through the real ASGI app with collection stubbed (no Memgraph/Qdrant/Redis/LLM
  needed), plus focused suites for auth hardening, rate limiting, audit export, the
  dual-database persistence layer, and the `db/` service wrappers.
- CI uploads `backend/coverage.xml` to Codecov (`codecov.yml` mirrors the 70% target).

## Frontend

Next.js app under `frontend/` — investigation workspace, 3D globe, case views.
It talks to the API through `NEXT_PUBLIC_API_URL`; the Phase 1 changes do not alter
the frontend contract.

## Deployment topology (production compose)

| Service | Image (pinned) | Notes |
|---|---|---|
| backend | `nexus-osint-backend:${IMAGE_TAG}` | `APP_ENV=production`, Postgres, Redis rate limiting |
| worker | same image | Celery consumer for long-running jobs |
| frontend | `nexus-osint-frontend:${IMAGE_TAG}` | standalone Next.js runner |
| postgres | `postgres:16-alpine` | healthcheck `pg_isready`, named volume |
| redis | `redis:7.2-alpine` | broker/result backend + distributed rate limits |
| memgraph | `memgraph/memgraph:2.18.0` | graph store (optional at runtime) |
| qdrant | `qdrant/qdrant:v1.9.0` | healthcheck via `/dev/tcp` probe; backend waits for it |

No service uses `:latest`; `IMAGE_TAG` (default `2.0.0`) pins locally built images and
base images carry explicit version tags.
