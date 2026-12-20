"""NEXUS-OSINT application entry point."""
from contextlib import asynccontextmanager
import os
import structlog
from fastapi import FastAPI,Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from config import get_settings
from db.memgraph import get_memgraph
from api.app import create_router
from api.websocket.graph_ws import router as ws_router
from api.routes.auth import router as auth_router
from osint_core.auth import bootstrap_admin,decode_session,ensure_secure_jwt_secret
from osint_core.rbac import allowed
from osint_core.ratelimit import shared_limiter
logger=structlog.get_logger(__name__);settings=get_settings()
@asynccontextmanager
async def lifespan(app:FastAPI):
 logger.info("app.starting",version=settings.APP_VERSION)
 ensure_secure_jwt_secret()  # 1.1: refuse default JWT secret under APP_ENV=production
 bootstrap_admin()
 # Phase 8: operator-installed adapter plugins (failure-isolated loader)
 try:
  from osint_core.plugin_loader import load_plugins
  _plugin_results=load_plugins()
  if _plugin_results:logger.info("app.plugins_loaded",results=_plugin_results)
 except Exception as _plugin_exc:logger.warning("app.plugins_failed",error=str(_plugin_exc))
 memgraph=None
 try:
  memgraph=await get_memgraph();logger.info("app.memgraph_connected")
 except Exception as exc:
  logger.warning("app.memgraph_unavailable",error=str(exc))
 yield
 if memgraph is not None:
  await memgraph.disconnect()
 logger.info("app.shutdown_complete")
TAGS_METADATA=[
 {"name":"Authentication","description":"Login, registration and session tokens (JWT Bearer)."},
 {"name":"Cases","description":"Investigation cases: create, targets, notes, close, activity."},
 {"name":"Case Tasks","description":"Case task workflow (open → in_progress → done) with assignees."},
 {"name":"Case Import Export","description":"Versioned case bundles (schema 2.0–2.2) for export/import."},
 {"name":"Evidence","description":"Evidence verification (HITL confirm/reject)."},
 {"name":"Evidence Vault","description":"Evidence CRUD, provenance hashes and snapshots."},
 {"name":"Evidence Feedback","description":"Analyst verdicts on evidence items."},
 {"name":"Entities","description":"Entity records and graph nodes."},
 {"name":"Entity Resolution","description":"Duplicate/alias resolution across evidence."},
 {"name":"Entity Intelligence","description":"Enrichment intelligence per entity."},
 {"name":"Identity Correlation","description":"Link accounts/identifiers belonging to one identity."},
 {"name":"Confidence Scoring","description":"Evidence confidence scoring and explanations."},
 {"name":"Source Adapters","description":"Phase-5 source-registry adapters: catalog, availability, runs."},
 {"name":"AI-Assisted Analysis","description":"Case summarization + natural-language query (deterministic by default; LLM opt-in via LLM_ENABLED)."},
 {"name":"Webhooks","description":"Admin-managed outbound notifications: HMAC-signed, SSRF-preflighted deliveries."},
 {"name":"Integrations","description":"MISP / TheHive / Elastic exports — env-gated, audited, degrade to no-op when unconfigured."},
 {"name":"Automation Engine","description":"Multi-agent orchestration, playbooks, pub/sub follow-ups, HITL verify."},
 {"name":"Agents","description":"Agent runs and events."},
 {"name":"Agent","description":"Single-agent helpers."},
 {"name":"Workflow","description":"Workflow dispatch and run state."},
 {"name":"Pipelines","description":"Entity pipeline runs."},
 {"name":"Jobs","description":"Background job control."},
 {"name":"OSINT","description":"Direct OSINT collection endpoints (SSRF-preflighted)."},
 {"name":"Transforms","description":"Target transformation helpers."},
 {"name":"Reports","description":"PDF/DOCX/JSON report generation."},
 {"name":"Export","description":"Generic export endpoints."},
 {"name":"Analytics","description":"Correlation and analytics endpoints."},
 {"name":"Graph","description":"Graph queries and mutations."},
 {"name":"Advanced Graph","description":"Advanced graph traversals."},
 {"name":"Investigation Graph","description":"Investigation-specific graph views."},
 {"name":"Investigation","description":"Investigation workspace endpoints."},
 {"name":"Investigation Replay","description":"Replay of investigation timelines."},
 {"name":"Platform","description":"Platform-level status, audit and operations."},
 {"name":"Platform Extended","description":"Extended platform operations (audit export, etc.)."},
 {"name":"Intelligence","description":"Intelligence aggregation endpoints."},
 {"name":"Intelligence V3","description":"V3 intelligence endpoints."},
 {"name":"NEXUS V3","description":"Version-3 API surface."},
 {"name":"NEXUS Lab","description":"Experimental lab tools (prism, neural, copilot, quantum)."},
 {"name":"Next Generation Intelligence","description":"Next-generation analysis endpoints."},
 {"name":"OMNI Public Sources","description":"OMNI public-source queries."},
 {"name":"Breach Exposure","description":"Breach/leak exposure lookups (redacted)."},
 {"name":"Spatial Intelligence","description":"Geospatial intelligence."},
 {"name":"Spatial Fusion","description":"Multi-source spatial fusion."},
 {"name":"Usage Dashboard","description":"Aggregate usage metrics (no raw data)."},
 {"name":"Observability","description":"Health and operational observability."},
 {"name":"Audit","description":"Hash-chained audit trail (append-only)."},
 {"name":"Organizations","description":"Multi-organization tenancy."},
]
_DESCRIPTION=(
 "AI-Native OSINT & 3D Link Analysis Platform.\n\n"
 "**Auth**: all `/api/v1/*` routes (except `/auth/*`) require `Authorization: Bearer <token>`; "
 "role checks are enforced per route (viewer/analyst/admin — see `docs/SECURITY_BOUNDARIES.md`).\n"
 "**Evidence**: every item carries source, timestamp, confidence and a provenance hash; "
 "collection goes through SSRF-preflighted, attributed source adapters.\n"
 "**AI-assisted analysis**: deterministic by default; set `LLM_ENABLED=true` to let an "
 "operator-configured LLM map questions to whitelisted intents — responses are labelled "
 "`ai_assisted`/`mode`.\n"
 "**Integrations**: MISP/TheHive/Elastic exports and webhooks are outbound, audited and "
 "degrade gracefully when not configured.\n\n"
 "OpenAPI 3.1 schema at `/openapi.json`; interactive docs at `/docs`."
)
app=FastAPI(title=settings.APP_NAME,version=settings.APP_VERSION,description=_DESCRIPTION,
 openapi_tags=TAGS_METADATA,lifespan=lifespan,
 openapi_url="/openapi.json",docs_url="/docs",redoc_url="/redoc")
origins=[x.strip() for x in os.getenv("NEXUS_CORS_ORIGINS","http://localhost:3000").split(",") if x.strip()]
app.add_middleware(CORSMiddleware,allow_origins=origins,allow_credentials=True,allow_methods=["GET","POST","PUT","PATCH","DELETE","OPTIONS"],allow_headers=["Authorization","Content-Type"],max_age=600)
def permission_for(path,method):
 if path.endswith("/audit"):return "audit:read"
 if "/jobs" in path:return "job:run"
 if path.startswith("/api/v1/cases") or path.startswith("/api/v1/intelligence/entities") or path.startswith("/api/v1/cases") or path.startswith("/api/v1/platform/cases"):return "case:write" if method in {"POST","PUT","PATCH","DELETE"} else "case:read"
 if path.startswith("/api/v1/osint") or path.endswith("/dns-rdap"):return "scan:run" if method in {"POST","PUT","PATCH"} else "case:read"
 if path.startswith("/api/v1/reports"):return "report:read"
 if path.startswith("/api/v1/investigation-graph") or path.startswith("/api/v1/graph"):return "graph:read"
 # Automation Engine (Phase 2): writes dispatch/cancel runs; reads are case reads
 if path.startswith("/api/v1/agents"):return "job:run" if method=="POST" else "case:read"
 # Phase 3 analytics: resolution, identity correlation and scoring explain are read-only
 if path.startswith("/api/v1/scoring") or path.startswith("/api/v1/identity") or path.startswith("/api/v1/entities/resolve"):return "case:read"
 # Phase 4: usage dashboard is aggregate counts only (case readers may view)
 if path.startswith("/api/v1/usage"):return "case:read"
 # Phase 5: adapter runs are collection/scan actions; the catalog is read-only
 if path.startswith("/api/v1/adapters"):return "scan:run" if method in {"POST","PUT","PATCH","DELETE"} else "case:read"
 # Phase 6: task mutations are case writes; task listing is a case read
 if path.startswith("/api/v1/tasks"):return "case:write" if method in {"POST","PUT","PATCH","DELETE"} else "case:read"
 # Phase 7: AI-assisted analysis is read-only (summarize/query never mutate)
 if path.startswith("/api/v1/ai"):return "case:read"
 # Phase 8: webhook config is admin-only (URLs + signing secrets);
 # integration exports are outbound actions, status is a case read
 if path.startswith("/api/v1/webhooks"):return "source:manage"
 if path.startswith("/api/v1/integrations"):return "job:run" if method=="POST" else "case:read"
 return None
@app.middleware("http")
async def security_middleware(request:Request,call_next):
 length=request.headers.get("content-length")
 if length and length.isdigit() and int(length)>2_000_000:return JSONResponse({"detail":"request too large"},status_code=413)
 path=request.url.path
 if path.startswith("/api/v1/") and not path.startswith("/api/v1/auth/"):
  auth=request.headers.get("Authorization","")
  if not auth.startswith("Bearer "):return JSONResponse({"detail":"Bearer session required"},status_code=401)
  try:user=decode_session(auth[7:].strip())
  except ValueError as exc:return JSONResponse({"detail":str(exc)},status_code=401)
  permission=permission_for(path,request.method)
  if permission and not allowed(user.get("role",""),permission):return JSONResponse({"detail":"Insufficient role"},status_code=403)
  key=request.client.host if request.client else "unknown"
  if not shared_limiter().hit(key):return JSONResponse({"detail":"rate limit exceeded"},status_code=429)
 response=await call_next(request)
 response.headers["X-Content-Type-Options"]="nosniff";response.headers["X-Frame-Options"]="DENY";response.headers["Referrer-Policy"]="no-referrer";response.headers["Content-Security-Policy"]="default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
 return response
app.include_router(auth_router,prefix="/api/v1/auth",tags=["Authentication"]);app.include_router(create_router(),prefix="/api/v1");app.include_router(ws_router)
# 1.8: canonical audit export path (mirrors /api/v1/platform/audit/export)
from api.routes.platform_ext import audit_export as _audit_export
app.add_api_route("/api/audit/export",_audit_export,methods=["GET"],tags=["Audit"])
# Phase 2: canonical evidence verification path (mirrors /api/v1/evidence/{id}/verify)
from api.routes.evidence import verify_evidence as _verify_evidence
app.add_api_route("/api/evidence/{evidence_id}/verify",_verify_evidence,methods=["POST"],tags=["Evidence"])
@app.get("/health")
async def health_check():return {"status":"healthy","service":settings.APP_NAME,"version":settings.APP_VERSION}
