# NEXUS-OSINT Production V2

## Security model
- All `/api/v1/*` endpoints except authentication require a signed Bearer session.
- RBAC roles: `viewer`, `analyst`, `admin`.
- Active collection requires explicit authorization in the request and is limited to public/authorized sources.
- URL collection performs public-address preflight and bounded HEAD/TLS collection.
- CORS is configured with `NEXUS_CORS_ORIGINS`; do not use wildcard origins with credentials.
- Set a strong random `NEXUS_JWT_SECRET` in deployment secrets. With `APP_ENV=production`
  the backend **refuses to start** on a default, missing, or short (< 32 chars) secret.
- Authenticated traffic is rate-limited per client IP (`NEXUS_RATE_LIMIT_PER_MINUTE`,
  default 120/min); with `NEXUS_USE_CELERY=true` the window is distributed through Redis
  and shared by all replicas.

## Database
Production uses **PostgreSQL** (`NEXUS_DB_BACKEND=postgresql`, `DATABASE_URL`);
development defaults to SQLite. Apply the versioned schema with
`alembic upgrade head` (see `docs/ARCHITECTURE.md`).

## Workers
Set `NEXUS_USE_CELERY=true` and configure `CELERY_BROKER_URL` / `CELERY_RESULT_BACKEND` for Redis/Celery workers. The local bounded executor remains the development fallback. Jobs persist in the configured database and expose queued/running/completed/failed/cancelled states.

## Deployment checklist
1. Set `APP_ENV=production` and a strong random `NEXUS_JWT_SECRET` (startup-enforced).
2. Configure `NEXUS_DB_BACKEND=postgresql` + `DATABASE_URL` and run `alembic upgrade head`.
3. Set frontend `NEXT_PUBLIC_API_URL` to the API origin.
4. Set explicit CORS origins.
5. Run the CI workflow before release.
6. Run a Celery worker when distributed jobs are enabled (production compose does this).
7. Back up the database volume (PostgreSQL) or the SQLite file if SQLite is used.
8. Pin `IMAGE_TAG` to a release/commit — never deploy `:latest`.
9. Review provider terms and rate limits for every plugin/source.

## Scope boundary
NEXUS-OSINT is for public-source research and authorized defensive investigations. It intentionally does not implement credential theft, authentication bypass, private-account access, exploitation, stealth/evasion, or indiscriminate mass profiling.
