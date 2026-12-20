<div align="center">

# NEXUS-OSINT

### Public-Source Intelligence, Investigation Graphs & Spatial Analysis

A security-focused, open-source intelligence platform for authorized investigations. NEXUS-OSINT combines case management, evidence provenance, public-source collection, relationship analysis, 3D visualization, spatial intelligence, and reproducible reporting in one investigation workspace.

[![License](https://img.shields.io/badge/License-Apache%202.0-blue)](./LICENSE)
[![Backend](https://img.shields.io/badge/Backend-FastAPI-009688)](https://fastapi.tiangolo.com/)
[![Frontend](https://img.shields.io/badge/Frontend-Next.js-111111)](https://nextjs.org/)
[![Language](https://img.shields.io/badge/Language-Python%203.11%2B-3776AB)](https://www.python.org/)
[![Security](https://img.shields.io/badge/Focus-Authorized%20OSINT-0B7285)](./SECURITY.md)

**Investigate. Correlate. Preserve. Explain.**

[Issues](https://github.com/sayan9168/nexus-osint/issues) · [Security Policy](./SECURITY.md) · [Documentation](./docs/)

</div>

---

## Overview

NEXUS-OSINT is an investigation platform built around a simple principle: **public intelligence should be collected with clear provenance, bounded execution, and an auditable chain of evidence**.

The platform is designed for security researchers, defenders, investigators, analysts, students, and organizations performing legitimate research. It provides a persistent workspace where public signals can be collected, normalized, correlated, visualized, scored, reviewed, and exported.

NEXUS is intentionally not a private-account access tool, credential harvesting framework, exploitation platform, or covert people-tracking system.

### Core workflow

```text
Target / Case
      │
      ▼
Public Sources ──► Collectors ──► Normalization
      │                               │
      │                               ▼
      │                         Deduplication
      │                               │
      ▼                               ▼
Evidence ◄──────────────► Entities & Relationships
      │                               │
      ▼                               ▼
Evidence Snapshots              Investigation Graph
      │                               │
      └──────────────┬────────────────┘
                     ▼
              Timeline + Scoring
                     │
                     ▼
             Spatial Intelligence
                     │
                     ▼
     Reports / MD / HTML / JSON / PDF / DOCX
```

---

## Highlights

### Investigation Workspace

- Persistent cases with status, tags, workflow state, and authorization metadata
- Targets, notes, evidence, audit events, and investigation history
- Case-aware workspace navigation
- Evidence provenance and deterministic fingerprints
- JSON case bundle export/import

### Intelligence & Correlation

- DNS and RDAP intelligence
- Entity and relationship modeling
- Idempotent relationship merging
- Public-source signal normalization
- Confidence scoring
- Signal fingerprinting and deduplication
- Correlated spatial context
- Investigation graph analysis
- Timeline reconstruction

### Spatial Intelligence

The Spatial Intelligence workspace combines public geographic, environmental, infrastructure, transport, aviation, maritime, space, and event data where the corresponding source is available and permitted.

Current source families include:

| Source | Intelligence |
|---|---|
| OpenSky | Public aircraft data |
| USGS | Earthquake and earth-science events |
| NASA EONET | Natural-event feeds |
| CelesTrak | Public satellite orbital catalog data |
| Launch Library 2 | Public launch/event data |
| Radio Browser | Public geolocated radio metadata |
| GDELT | Public open-web geographic event signals |
| OpenStreetMap / Overpass | Public geographic and infrastructure context |
| Nominatim | Reverse geocoding |
| Open-Meteo | Weather and environmental context |
| NOAA | Public weather and alert data |
| RIPE Atlas | Public Internet measurement/probe metadata |
| RIPEstat | Public Internet and network intelligence |
| NASA FIRMS | Fire data when configured/available |
| AISStream | Maritime data when configured/available |
| Public feed adapters | Authorized/configured traffic and camera metadata |

Availability, rate limits, API keys, attribution requirements, and provider terms vary by source. NEXUS does not claim that every source is continuously available.

### Source Adapters (Phase 5)

A unified adapter catalog (`/adapters`) with eight adapters behind one
consent- and audit-aware API:

| Adapter | Category | Gate | Notes |
|---|---|---|---|
| Shodan | passive | `SHODAN_API_KEY` | Host info (IP) + DNS/domain data |
| Censys | passive | `CENSYS_API_ID` + `CENSYS_SECRET` | Host search (Basic auth) |
| Have I Been Pwned | passive | `HIBP_API_KEY` | Breach **metadata** only — never the leaked data |
| DeHashed | passive | `DEHASHED_EMAIL` + `DEHASHED_API_KEY` | Breach search; passwords/hashes always redacted |
| SOCMINT | passive | none | GitHub/GitLab/HN **public APIs**, rate limits honoured |
| Typosquat | passive | none | Deterministic lookalikes + bounded DNS resolution |
| EXIF | active | `authorized=true` | SSRF-preflighted image fetch, 8 MB cap, geotag privacy note |
| Nmap | active | `NEXUS_NMAP_ENABLED` + `authorized=true` | Connect scan, top ports ≤1000, public targets only, audited |

Paid adapters **degrade gracefully** when their keys are missing (HTTP 200
with `status: "degraded"` naming the env var) — the platform never fails
closed on an absent key. Every run is audited (`adapter.run` /
`active_scan`), every outbound request passes the SSRF preflight, and
successful runs persist provenance-hashed evidence into the case.

### AI-Assisted Analysis (Phase 7)

Two read-only endpoints help analysts work a case faster — **no LLM
required**:

```bash
# Case summary (headline / findings / risks / next steps)
curl -X POST http://localhost:8000/api/v1/ai/summarize \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"case_id": "<uuid>", "focus": "DNS exposure"}'

# Natural-language question over case data
curl -X POST http://localhost:8000/api/v1/ai/query \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"question": "how much evidence do we have", "case_id": "<uuid>"}'
```

| Env var | Default | Purpose |
|---------|---------|---------|
| `LLM_ENABLED` | `false` | Opt in to LLM-assisted interpretation/summaries |
| `LLM_BASE_URL` | `http://localhost:11434/v1` | OpenAI-compatible endpoint (Ollama, vLLM, …) |
| `LLM_API_KEY` | *(empty)* | Optional bearer token for the endpoint |
| `LLM_MODEL` | `qwen2.5:72b` | Model name sent to the endpoint |

Behaviour:

* **Default (no LLM)**: deterministic keyword interpreter + rule-based
  summary — same endpoints, `mode: "deterministic"`.
* **With `LLM_ENABLED=true`**: the LLM may map questions to a *whitelisted*
  intent and draft summaries; both are validated, labelled
  `ai_assisted: true`, and any LLM failure falls back to the deterministic
  path with `degraded_reason` (never a hard error).
* Every answer carries `ai_assisted`, `mode`, `model` and a disclaimer, and
  both calls are audited — see `docs/SECURITY_BOUNDARIES.md` for the
  prompt-injection and trust model.

## Integrations, Webhooks & Plugins (Phase 8)

**Webhooks** (admin-only) — signed, SSRF-preflighted notifications:

```bash
curl -X POST http://localhost:8000/api/v1/webhooks \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"url": "https://hooks.example.com/nexus", "events": ["case.created", "task.done"]}'
```
Deliveries carry `X-Nexus-Signature: t=<unix>,s=<hmac-sha256>` over
`t.body` (per-hook secret) plus `X-Nexus-Event`. Events: `case.created`,
`evidence.created`, `task.done`. Config is `source:manage` (admin).

**External exports** — MISP / TheHive / Elasticsearch:

| Env var | Purpose |
|---------|---------|
| `MISP_URL`, `MISP_API_KEY` | MISP event export (`POST /api/v1/integrations/misp/export`) |
| `THEHIVE_URL`, `THEHIVE_API_KEY` | TheHive case + observables export |
| `ELASTIC_URL`, `ELASTIC_API_KEY` | Elasticsearch `_bulk` evidence index |

Unconfigured → `200 {"status": "degraded"}` with **no data sent**;
configured → SSRF-preflighted POST, every attempt audited
(`integration.export`). `GET /api/v1/integrations/status` shows state.

**Plugin SDK** — drop adapter plugins into `NEXUS_PLUGIN_DIR`
(`PLUGIN_API_VERSION = 1` + `ADAPTERS = [...]`); they register into the
source-registry with the same SSRF/audit/attribution layers as built-ins.
See `docs/PLUGIN_SDK.md`.

**OpenAPI** — full tag catalogue at `/openapi.json`, interactive docs at
`/docs`, ReDoc at `/redoc`.

## Case Collaboration (Phase 6)

- **Case tasks** — status workflow (open → in progress → done), priority,
  optional assignee (existing users only), one-click status cycling in the
  Tasks tab; every change is audit-trailed on the case.
- **Note authorship** — every collaboration note is attributed to the
  acting user (from the verified session, never client text).
- **Activity feed** — `GET /api/v1/cases/{id}/activity` returns the
  case-scoped audit trail: lifecycle, notes and task events in one query.
- **Portable bundle v2.2** — export/import round-trips tasks and note
  authors; legacy 2.0 bundles still import; the JSON/PDF/DOCX report
  bundle carries the same task table and authored notes.

### 3D Investigation Interface

- Interactive Three.js globe
- Orbit and cockpit-style viewing modes
- Signal focus/tracking
- Layer visibility controls
- Sensor-style visual presets
- Tactical HUD and detection overlays
- Scene director
- Browser-based investigation whiteboard
- Shareable view state
- Case evidence visualization
- Spatial source registry

The spatial module models **events, infrastructure, geographic context, and public signals**. It does not provide facial recognition or covert named-person tracking.

### 2D Graph, Timeline & Dashboards

- **2D relationship graph** (`/graph2d`) — React Flow view of the platform
  graph with a deterministic layout, click-to-inspect nodes, edge-type
  labels, mini-map, and bounded rendering (300 nodes / 600 edges max).
- **Case timeline** (`/timeline`) — newest-first evidence timeline with
  source badges, confidence, data summaries and full provenance hashes,
  plus one-click report downloads in every format.
- **Usage dashboard** (`/dashboard`) — aggregate platform metrics (cases,
  evidence mix, feedback verdicts, jobs, agent runs, audit windows, roles)
  as stat cards and bar charts. Counts only — no case content.

### Evidence & Auditability

NEXUS treats evidence as a first-class object.

Each investigation can preserve:

- Source
- Target
- Observed data
- Timestamp
- Confidence
- Evidence payload
- Provenance hash
- Evidence snapshots
- Actor/audit information
- Relationship context

This makes an investigation easier to reproduce, review, and explain instead of presenting an opaque collection of search results.

### Authentication & Authorization

The platform includes:

- Persistent user accounts
- JWT authentication
- Role-based access control
- Viewer / Analyst / Admin roles
- Permission-aware API routes
- Case authorization checks
- Audit logging
- Security-focused request controls

### Resilience & Operations

- Persistent background jobs
- Bounded worker concurrency
- Retry and cancellation state
- Optional Redis/Celery execution
- Structured logging
- CORS allowlisting
- Request-size controls
- Distributed sliding-window rate limiting (Redis when Celery/Redis is enabled, in-memory fallback for dev)
- Security headers and CSP
- Public-address/SSRF preflight controls for network collectors
- Health and platform metrics endpoints

---

## Architecture

```text
┌──────────────────────────────────────────────────────────────────┐
│                         NEXUS-OSINT                              │
├──────────────────────────────────────────────────────────────────┤
│                                                                  │
│  ┌──────────────────────┐        ┌───────────────────────────┐  │
│  │ Next.js Investigation│ REST   │ FastAPI Investigation API │  │
│  │ Workspace + 3D Globe │◄──────►│ Auth / RBAC / Cases       │  │
│  └──────────────────────┘        └─────────────┬─────────────┘  │
│                                               │                 │
│                     ┌─────────────────────────┼────────────┐    │
│                     ▼                         ▼            ▼    │
│             ┌──────────────┐        ┌──────────────┐ ┌────────┐│
│             │ OSINT Core   │        │ Spatial Core │ │ Jobs   ││
│             │ DNS / RDAP   │        │ Public Feeds │ │ Celery ││
│             │ Cases / Graph│        │ Context/Fusion│ │ Redis  ││
│             └──────┬───────┘        └──────┬───────┘ └────────┘│
│                    │                       │                    │
│                    └──────────┬────────────┘                    │
│                               ▼                                 │
│                    ┌────────────────────┐                       │
│                    │ Persistence Layer  │                       │
│                    │ Cases / Evidence   │                       │
│                    │ Entities / Audit   │                       │
│                    │ Jobs / Snapshots   │                       │
│                    └────────────────────┘                       │
│                                                                  │
└──────────────────────────────────────────────────────────────────┘
```

The repository also contains extension foundations for plugins, workflows, analytics, reporting, organizations, saved searches, and durable investigation pipelines.

---

## Technology

| Area | Technology |
|---|---|
| API | FastAPI / Python 3.11+ |
| Validation | Pydantic |
| HTTP | HTTPX |
| Database | SQLite (dev default) / PostgreSQL (production) via one portable persistence layer, Alembic migrations |
| Jobs | ThreadPoolExecutor with optional Celery + Redis |
| Authentication | JWT + password hashing |
| Frontend | Next.js + TypeScript |
| 3D | Three.js |
| 2D Graph | React Flow (`@xyflow/react`) |
| Report exports | ReportLab (PDF), python-docx (DOCX) |
| Logging | Structured logging |
| Deployment | Docker / Docker Compose |
| CI | GitHub Actions |

The architecture is intentionally modular so optional infrastructure can be introduced without making the core investigation workflow dependent on a paid external service.

---

## Project Structure

```text
nexus-osint/
├── backend/
│   ├── main.py
│   ├── api/
│   │   ├── app.py
│   │   ├── routes/
│   │   │   ├── auth.py
│   │   │   ├── cases.py
│   │   │   ├── intelligence.py
│   │   │   ├── reports.py
│   │   │   ├── spatial.py
│   │   │   ├── spatial_fusion.py
│   │   │   ├── v3.py
│   │   │   └── ...
│   │   └── security.py
│   ├── osint_core/
│   │   ├── auth.py
│   │   ├── audit.py
│   │   ├── cases.py
│   │   ├── collectors.py
│   │   ├── dedup.py
│   │   ├── graph.py
│   │   ├── intelligence.py
│   │   ├── jobs.py
│   │   ├── persistence.py
│   │   ├── plugins.py
│   │   ├── public_sources.py
│   │   ├── scoring.py
│   │   ├── source_fusion.py
│   │   ├── spatial.py
│   │   └── timeline.py
│   └── tests/
│
├── frontend/
│   └── src/
│       ├── app/
│       │   ├── page.tsx
│       │   ├── spatial/
│       │   └── ...
│       └── lib/
│
├── docs/
├── .github/
│   └── workflows/
├── docker-compose.production.yml
├── .env.example
├── CHANGELOG.md
├── LICENSE
└── README.md
```

---

## Quick Start

### Requirements

- Python 3.11+
- Node.js 18+
- npm
- Git
- Docker and Docker Compose are recommended for production-style deployment

### Clone

```bash
git clone https://github.com/sayan9168/nexus-osint.git
cd nexus-osint
```

### One command (local, no Docker)

```bash
bash scripts/dev-up.sh     # or: make dev-up
```

The script creates `backend/.venv`, installs backend and frontend dependencies,
starts FastAPI on `:8000` and Next.js on `:3000`, and prints the bootstrap login:

| | |
|---|---|
| Web app | http://localhost:3000 |
| API / OpenAPI docs | http://localhost:8000 · `/docs` |
| Login | `admin` / `nexus-admin-2026` (override with `NEXUS_BOOTSTRAP_ADMIN` / `NEXUS_BOOTSTRAP_PASSWORD`) |

The browser talks to the API through a same-origin proxy (`/api/v1` → `http://127.0.0.1:8000`, configured by `rewrites()` in `frontend/next.config.js` and `NEXUS_BACKEND_URL`), so the app also works behind a tunnel or remote preview. Memgraph and Redis are optional locally: without Memgraph the API logs `app.memgraph_unavailable` at startup and only the Cypher graph endpoints are unavailable — cases, evidence, intelligence, spatial, OMNI and reporting all use the SQLite store.

### Backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

### Frontend

In another terminal:

```bash
cd frontend
npm install
npm run dev
```

The frontend normally runs on the Next.js development port shown by the terminal. Configure the backend URL through `NEXT_PUBLIC_API_URL` when required.

### Environment

Start from the supplied template:

```bash
cp .env.example .env
```

Important settings include `APP_ENV` (development/production), JWT configuration, CORS origins,
database backend (`NEXUS_DB_BACKEND` / `DATABASE_URL`), rate-limit budget
(`NEXUS_RATE_LIMIT_PER_MINUTE`), image tag (`IMAGE_TAG`), optional Redis/Celery settings, and
optional public-source credentials.

Never commit secrets to Git.

---

## Docker

For a production-style local environment:

```bash
docker compose -f docker-compose.production.yml up --build
```

Production compose defaults (all overridable via `.env`):

- **PostgreSQL 16** is the database (`NEXUS_DB_BACKEND=postgresql`, `DATABASE_URL` injected
  automatically). Apply the versioned schema before first start:

  ```bash
  docker compose -f docker-compose.production.yml exec backend alembic upgrade head
  ```

  SQLite remains the zero-dependency default for local development.
- `APP_ENV=production` — the backend **refuses to start** with a default or short
  `NEXUS_JWT_SECRET` (generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"`).
- Container images are pinned via `IMAGE_TAG` (never `:latest`) — set it to a release
  tag or commit SHA.
- Redis-backed distributed rate limiting and Celery job dispatch are enabled by default
  (`NEXUS_USE_CELERY=true`).

For a Celery worker when Redis/Celery execution is enabled:

```bash
celery -A osint_core.jobs worker --loglevel=INFO --concurrency=2
```

Review the deployment documentation and environment template before exposing the service to an untrusted network.

---

## Investigation Workflow

A recommended workflow is:

1. Create a case.
2. Mark the case as authorized for the intended investigation.
3. Add one or more public targets.
4. Run bounded collectors.
5. Review returned evidence and provenance.
6. Inspect entities and relationships.
7. Open the Investigation Graph.
8. Open Spatial Intelligence for geographic signals and context.
9. Review timeline and confidence scoring.
10. Preserve important evidence snapshots.
11. Export a report or case bundle.
12. Review the audit trail before sharing results.

See `docs/INVESTIGATION_WORKFLOW.md` and `docs/SECURITY_BOUNDARIES.md` for operational guidance.

---

## API Surface

The API is organized into versioned functional areas.

### Authentication

```text
/api/v1/auth/register
/api/v1/auth/login
/api/v1/auth/me
```

### Cases & Evidence

```text
/api/v1/cases/...
/api/v1/reports/...
/api/v1/cases/{case_id}/bundle.json
/api/v1/cases/import
```

### Intelligence

```text
/api/v1/intelligence/dns-rdap
/api/v1/intelligence/entities/{case_id}
/api/v1/intelligence/relationships
```

### Platform

```text
/api/v1/platform/health
/api/v1/platform/sources
/api/v1/platform/cases/{case_id}/timeline
/api/v1/platform/cases/{case_id}/score
/api/v1/platform/cases/{case_id}/export.json
/api/v1/platform/jobs
/api/v1/platform/metrics
/api/v1/platform/audit
/api/v1/platform/audit/verify
/api/v1/platform/audit/export?format=json|csv
/api/audit/export?format=json|csv          (alias)
```

### V3

```text
/api/v1/v3/search
/api/v1/v3/search/saved
/api/v1/v3/analytics/{case_id}
/api/v1/v3/entities/correlate/{case_id}
/api/v1/v3/graph/{case_id}/analysis
/api/v1/v3/evidence/{evidence_id}/snapshot
/api/v1/v3/pipelines/{case_id}
/api/v1/v3/orgs
/api/v1/v3/replay/{case_id}
```

### Spatial Intelligence

```text
/api/v1/v3/spatial/layers
/api/v1/v3/spatial/sources
/api/v1/v3/spatial/context
/api/v1/v3/spatial/cases/{case_id}/points
/api/v1/v3/spatial/fusion
/api/v1/v3/spatial/fusion/context
```

Exact schemas and authentication requirements should be treated as authoritative in the running OpenAPI documentation.

---

## Public Source Model

NEXUS uses a source-registry approach rather than hard-coding a single intelligence provider.

Each source can carry metadata such as:

- Source identifier
- Display name
- Category
- Access model
- Availability
- Rate-limit expectations
- Optional configuration requirements
- Attribution requirements
- Collection status

The long-term architecture is designed around:

```text
Source Adapter
     ↓
Normalized Signal
     ↓
Validation
     ↓
Fingerprint / Dedup
     ↓
Confidence
     ↓
Evidence
     ↓
Entity / Relationship
     ↓
Timeline / Graph / Spatial View
```

This allows additional public datasets and APIs to be integrated without redesigning the investigation model.

---

## Spatial Intelligence Design

Spatial signals are intentionally separated into layers so analysts can inspect source provenance and avoid treating every point as ground truth.

Examples include:

- Aircraft
- Earthquakes
- Satellites
- Launches
- Radio stations
- Natural events
- Open-web geographic events
- Case evidence
- Maritime signals when configured
- Traffic data when configured
- Public camera metadata when configured
- Fire data when configured
- Internet measurement probes

### Satellite positioning

The spatial architecture supports public orbital catalog integration. Live geographic propagation should be treated as derived data: the source orbital elements are preserved, propagation parameters are explicit, and derived positions are not represented as authoritative observations.

---

## Security Model

NEXUS is designed for **authorized, public-source intelligence work**.

### Included safeguards

- JWT authentication with **startup enforcement**: `APP_ENV=production` refuses a default,
  missing, or short (`< 32` chars) `NEXUS_JWT_SECRET`
- RBAC permissions
- Case authorization checks
- Audit logging (tamper-evident hash chain) with JSON/CSV export
- Evidence provenance
- Hash-based evidence snapshots
- Bounded network timeouts
- Result-size limits
- Request-size controls
- Distributed sliding-window rate limiting (Redis in production, in-memory for dev)
- CORS allowlisting
- Security headers/CSP
- SSRF/public-address preflight for applicable collectors
- Explicit public-source boundaries

### Explicitly out of scope

NEXUS does not provide features intended to:

- Steal passwords, API keys, tokens, or sessions
- Bypass authentication or access controls
- Access private accounts or private datasets without authorization
- Exploit vulnerable systems
- Evade detection or conceal malicious activity
- Perform covert surveillance
- Perform facial recognition or named-person spatial tracking
- Conduct indiscriminate mass profiling

If a source requires authorization, an API key, an account, or contractual access, it is treated as an optional/configured source rather than falsely presented as unrestricted public access.

See `SECURITY.md` and `docs/SECURITY_BOUNDARIES.md`.

---

## Data Provenance

A central design goal is reproducibility.

For important observations, NEXUS can retain source and timing metadata together with normalized evidence. Evidence snapshots provide versioned representations so an analyst can distinguish:

```text
What the source returned
        ↓
What NEXUS normalized
        ↓
What relationship was inferred
        ↓
What the analyst concluded
```

This distinction is important because **correlation is not proof**. Confidence scores are analytical aids, not guarantees of truth.

---

## Reporting

Supported report formats include:

- Markdown
- HTML
- JSON
- PDF (print-ready, full provenance hashes)
- DOCX (editable analyst document)
- Case bundle JSON for portable investigations

All formats are rendered from the same evidence bundle, so facts,
timestamps and SHA-256 provenance hashes are identical across exports.

Reports are intended to preserve enough context for another analyst to understand the evidence, sources, timestamps, relationships, and limitations behind a conclusion.

---

## Plugin & Extension Model

NEXUS includes a plugin foundation with metadata for:

- Plugin identity and version
- Entity types
- Description
- Required permissions
- Source declarations
- Scope
- Timeout
- Rate limit
- Compatibility
- Health checks
- Author metadata

Future extensions can build source adapters, transforms, enrichment modules, and visualization providers without coupling them to the core case model.

Production deployments should add appropriate sandboxing and signature verification before accepting untrusted third-party plugins.

---

## Development

Run backend tests from the backend directory:

```bash
cd backend
pip install -r requirements-dev.txt   # pytest + pytest-cov
pytest -q
```

Every `pytest` run enforces the coverage gate (`--cov-fail-under=70`, currently ~78%);
coverage is reported to the terminal, `backend/coverage.xml`, and Codecov on CI.

Compile-check Python modules when making low-level changes:

```bash
python -m compileall -q .
```

Frontend:

```bash
cd frontend
npm ci
npm run lint
npm run typecheck
npm run build
```

Everything the pipeline runs is available locally:

```bash
make ci      # backend tests, lint, typecheck, build, compose validation
make audit   # pip-audit + npm audit
```

### CI / CD

| Workflow | Trigger | What it does |
| --- | --- | --- |
| `NEXUS-OSINT CI` | push, PR, manual | Byte-compile + `pytest` with a ≥70% coverage gate + `pip-audit` + Codecov upload (backend), ESLint + `tsc` + `next build` + `npm audit` (frontend), agent compile check, compose validation and cached image builds, funnelled into a single `CI gate` check |
| `NEXUS-OSINT CD` | tag `v*.*.*` | Publishes backend/frontend images to GHCR with SBOM + provenance, Trivy scan, GitHub release |
| `CodeQL` | push, PR, weekly | Static analysis for Python and TypeScript |
| `Security` | PR, weekly | Dependency review, scheduled `pip-audit` / `npm audit`, advisory agent audit |

Dependabot keeps Actions, pip, npm and Docker base images current on a weekly
schedule. Full details, including the known agent-stack advisory backlog and the
release procedure, are in [`docs/CI.md`](docs/CI.md).

A green pipeline is not a substitute for reviewing deployment configuration, provider limits, and security controls.

---

## Operational Principles

NEXUS follows these principles:

1. **Public by default, private by explicit authorization.**
2. **Every important observation should have provenance.**
3. **Derived intelligence must be distinguishable from source observations.**
4. **Correlation must not be presented as certainty.**
5. **Network collection must be bounded and SSRF-aware.**
6. **Provider terms, attribution, and rate limits matter.**
7. **Case authorization is part of the workflow, not an afterthought.**
8. **Sensitive capabilities should be excluded rather than hidden behind vague labels.**

---

## Roadmap

### Intelligence Platform

- [x] Persistent investigation cases
- [x] Evidence provenance and snapshots
- [x] Investigation graph
- [x] Timeline and scoring
- [x] Authentication and RBAC
- [x] Durable background jobs
- [x] Case import/export
- [x] Public source registry
- [x] Public signal fusion

### Automation Engine

- [x] Multi-agent orchestration (Collector, Correlator, Analyst, Validator, Reporter)
- [x] Publisher/subscriber follow-up pipeline (bounded depth + budget)
- [x] Pre-categorized YAML playbooks (brand protection, phishing, exposed AI infra)
- [x] Human-in-the-loop evidence verification (confirm/reject → bounded confidence)
- [x] 15+ YAML correlation rules over named predicates (18 shipped)
- [x] Entity resolution (deterministic canonicalization + alias-preserving clusters)
- [x] Cross-platform identity correlation (bounded, explainable confidence)
- [x] Multi-factor confidence scoring with factor-by-factor explain API
- [ ] LLM-assisted playbook authoring

### Visualization & Reporting

- [x] 2D relationship graph (React Flow, bounded rendering)
- [x] Case timeline view with provenance per event
- [x] PDF and DOCX report exports (same bundle as MD/HTML/JSON)
- [x] Usage dashboard (aggregate metrics, counts only)
- [ ] Collaborative case notes and tasks
- [ ] Scheduled report delivery

### Source Adapters

- [x] Shodan / Censys / HIBP / DeHashed adapters (env-gated, graceful degradation)
- [x] SOCMINT public-API presence sweep (rate-limit aware)
- [x] Typosquat detection (deterministic generation + DNS resolution)
- [x] EXIF extraction (SSRF-preflighted, consent-gated)
- [x] Consented Nmap scanning (env + consent + public-target gates)

### Case Collaboration

- [x] Case tasks (status workflow, priorities, assignees, audit trail)
- [x] Note authorship (session-attributed)
- [x] Case activity feed (audit trail scoped to the case)
- [x] Bundle export/import v2.2 (tasks + note authors round-trip)
- [ ] Real-time collaborative editing
- [ ] Scheduled report delivery

### Spatial Platform

- [x] 3D globe
- [x] Aircraft and earthquake layers
- [x] Public natural-event layers
- [x] Satellite catalog integration
- [x] Launch and radio layers
- [x] Geographic context lookup
- [x] Spatial signal fusion
- [x] Source registry
- [ ] Satellite orbital propagation and live derived positions
- [ ] Signal-density heatmaps
- [ ] Advanced temporal playback
- [ ] Source health dashboard
- [ ] Automated spatial clustering

### Platform

- [x] Role-based access control
- [x] Audit chain
- [x] Structured logging
- [x] Rate limiting
- [x] Security headers
- [x] Docker deployment foundation
- [x] Distributed rate limiting
- [ ] Prometheus/OpenTelemetry observability
- [ ] Hardened plugin sandbox
- [ ] Signed plugin marketplace

Roadmap items are engineering targets, not claims of current availability.

---

## Contributing

Contributions are welcome when they improve reliability, documentation, source coverage, security, usability, or investigation quality.

Before submitting a change:

1. Keep public-source integrations bounded and documented.
2. Preserve provenance and attribution metadata.
3. Add or update tests for behavioral changes.
4. Do not introduce credential theft, access-control bypass, exploitation, covert tracking, or private-data collection.
5. Document new environment variables and provider requirements.
6. Update the changelog for meaningful platform changes.

Please open an issue before large architectural changes so the design can be discussed clearly.

---

## License

NEXUS-OSINT is distributed under the **Apache License, Version 2.0**. See [`LICENSE`](./LICENSE) for the complete terms.

```
Copyright (c) 2026 Sayan (sayan9168)

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at http://www.apache.org/licenses/LICENSE-2.0
```

---

## Status

NEXUS-OSINT is an actively evolving research and engineering project. Some integrations depend on third-party availability, provider policies, credentials, rate limits, or deployment configuration.

Do not interpret a source appearing in the registry as a guarantee that the source is available, accurate, unrestricted, or suitable for every investigation.

---

<div align="center">

### NEXUS-OSINT

**Public intelligence, connected evidence, explainable investigations.**

</div>
