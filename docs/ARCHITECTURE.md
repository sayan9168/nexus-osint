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
protected by the same `audit:read` dependency at the route level.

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
