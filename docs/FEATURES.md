# NEXUS-OSINT Feature Matrix

## Investigation core
- Explicit authorization gate before active collection
- Domain, public IP, URL and email validation/collection
- Public DNS and RDAP evidence
- URL HTTP metadata and security-header assessment
- HTTPS TLS certificate metadata
- Reverse DNS for public IPs
- SSRF-oriented protection against private/special-use destinations

## Evidence & integrity
- Persistent case storage (SQLite for development, PostgreSQL + Alembic for production)
- Targets, notes and evidence attached to cases
- UTC observation timestamps
- Confidence values
- SHA-256 provenance hashes for persisted evidence
- Deterministic evidence timeline
- Explainable confidence scoring

## Analysis
- Investigation graph projection with source/target relationships
- Evidence provenance on graph edges
- Case score endpoint
- Source/connector catalog

## Automation & playbooks (Phase 2)
- Multi-agent runs: Collector, Correlator, Analyst, Validator, Reporter
- Publisher/subscriber follow-up pipeline (bounded depth + follow-up budget, persisted queue)
- YAML playbooks: `brand_protection`, `phishing_investigation`, `exposed_ai_infra`
- Declarative correlation rules over named predicates (security headers, private-IP
  exposure, subdomain expansion, lookalike domains, collection errors)
- Run lifecycle API: start (explicit `authorized=true`), list, detail with events/queue, cancel
- Human-in-the-loop evidence verification: confirm/reject verdicts, append-only
  feedback history, bounded confidence adjustment (+0.15 / −0.30)
- Celery dispatch when `NEXUS_USE_CELERY=true`, bounded thread pool otherwise

## Correlation & resolution (Phase 3)
- 18 named correlation predicates composed into 18 shared YAML rules
  (web exposure, DNS/registration, brand abuse, evidence quality, scope safety)
- Playbooks reference rules by name (`rule_names`) with per-rule param overrides
- Entity resolution: IDNA/IPv6/URL canonicalization, alias-preserving clusters,
  never merges across types (`POST /api/v1/entities/resolve`)
- Cross-platform identity correlation: conservative link weights,
  handle-collision penalty, per-cluster link breakdowns
  (`POST /api/v1/identity/correlate`)
- Multi-factor confidence model (base × trust × corroboration × recency + HITL)
  with factor-by-factor explain API (`POST /api/v1/scoring/explain`)

## Visualization & reporting (Phase 4)
- 2D relationship graph (`/graph2d`, React Flow): deterministic layout,
  click-to-inspect nodes, edge labels, mini-map, bounded 300/600 rendering
- Case timeline (`/timeline`): newest-first evidence cards with source,
  confidence, data summary and full provenance hash; one-click downloads
- PDF export (`GET /api/v1/reports/{id}.pdf`, ReportLab) and DOCX export
  (`…​.docx`, python-docx) — same bundle and provenance as MD/HTML/JSON
- Usage dashboard (`/dashboard` + `GET /api/v1/usage/dashboard`): cases,
  evidence mix, feedback verdicts, jobs, agent runs, pipeline queue, audit
  windows and roles as charts — counts only, no case content

## Source adapters (Phase 5)
- Unified adapter catalog with live availability
  (`GET /api/v1/adapters/catalog`) — missing keys never break the run
- Paid intelligence: Shodan (host/DNS), Censys (host search), HIBP (breach
  metadata), DeHashed (breach search, credential values redacted)
- SOCMINT presence sweep over GitHub/GitLab/Hacker News **public APIs**
  with per-source rate-limit handling
- Typosquat detector: deterministic lookalike generation + optional bounded
  DNS resolution (defensive brand protection)
- EXIF extraction from authorized image URLs (SSRF-preflighted, 8 MB cap,
  geotags reported with a privacy note)
- Consented Nmap scanning: env-gated (`NEXUS_NMAP_ENABLED`), explicit
  `authorized=true`, public targets only, audited as `active_scan`
- Every run audited; successful runs persist provenance-hashed evidence

## Case collaboration (Phase 6)
- Case tasks with status workflow (open → in progress → done), priority,
  optional assignee (existing users only) and full audit trail
  (`/api/v1/tasks`)
- Note authorship — every note attributed to the acting user
- Case activity feed aggregating lifecycle, notes and task events
  (`GET /api/v1/cases/{id}/activity`)
- Portable bundle export/import v2.2 — tasks and note authors round-trip
  (legacy 2.0 bundles still import)
- Report bundle carries tasks: JSON, PDF and DOCX show the task table and
  authored collaboration notes

## AI-assisted analysis (Phase 7)
- `POST /ai/summarize` — case digest → headline / findings / risks / next steps
- `POST /ai/query` — natural-language question → whitelisted intent → bounded read-only answer
- Optional LLM (`LLM_ENABLED` + `LLM_BASE_URL`/`LLM_API_KEY`/`LLM_MODEL`) — default OFF; deterministic path always available
- Every response labelled `ai_assisted` + `mode` (+ `model`, `degraded_reason`) with a disclaimer
- Whitelist validation of all model output (prompt-injection containment); `ai.*` audit events
- Copilot panel: NL questions + one-click **Summarize** action

## Integrations, webhooks & plugins (Phase 8)
- OpenAPI: 47-tag described catalogue; `/docs`, `/redoc`, `/openapi.json`
- Webhooks: admin registrations, events `case.created` / `evidence.created` / `task.done`
- HMAC-SHA256 signed deliveries (`X-Nexus-Signature`), SSRF-preflighted, audited
- MISP event export / TheHive case+observables / Elasticsearch `_bulk` index
- Integrations env-gated (`MISP_URL`, `THEHIVE_URL`, `ELASTIC_URL` + keys) — degrade to 200 no-op
- `GET /integrations/status` configured-state view; all attempts audited
- Plugin SDK: `NEXUS_PLUGIN_DIR` loader with validation + failure isolation (`docs/PLUGIN_SDK.md`)

## Reporting & export
- Deterministic Markdown reports
- Deterministic HTML reports
- JSON case export
- PDF and DOCX exports with full provenance hashes (Phase 4)
- No mandatory LLM dependency for core reports

## API operations
- Health endpoint
- Case lifecycle endpoints
- Authorized scan endpoint
- Investigation graph endpoint
- Timeline endpoint
- Score endpoint
- Source catalog endpoint
- JSON export endpoint

## Safety boundaries
NEXUS-OSINT is designed for public-source OSINT and authorized security research. It intentionally does not provide credential theft, password attacks, private-account access, exploitation, stealth/evasion, or indiscriminate bulk profiling. External connectors should respect provider terms, rate limits, robots policies where applicable, and applicable law.

## Next expansion targets
- Pluggable connector SDK with per-source rate limits
- More public DNS/RDAP record types
- Case tags and audit events
- Authentication/RBAC for multi-user deployments
- Background jobs and resumable investigations
- Import/export schemas for interoperability
- Frontend investigation workspace and graph controls
- Stronger automated test and security scanning coverage
