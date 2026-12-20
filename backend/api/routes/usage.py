"""Platform usage dashboard aggregation (Phase 4.4).

Aggregate operational metrics only — counts, statuses and verdicts. No
content of cases, notes or evidence payloads leaves this endpoint, so it is
safe for any authenticated role that can read cases.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends

from api.security import require_permission
from osint_core.persistence import db

router = APIRouter()


def _total(table: str) -> int:
    rows = db.execute(f"SELECT COUNT(*) AS n FROM {table}")  # noqa: S608 - fixed table names
    return int(rows[0]["n"]) if rows else 0


def _group(column: str, table: str) -> dict:
    rows = db.execute(
        f"SELECT {column} AS k, COUNT(*) AS n FROM {table} GROUP BY {column}"  # noqa: S608
    )
    return {str(r["k"]): int(r["n"]) for r in rows}


def _recent(table: str, cutoff: str) -> int:
    rows = db.execute(
        f"SELECT COUNT(*) AS n FROM {table} WHERE created_at >= ?",  # noqa: S608
        (cutoff,),
    )
    return int(rows[0]["n"]) if rows else 0


@router.get("/dashboard")
def usage_dashboard(user=Depends(require_permission("case:read"))):
    """GET /api/v1/usage/dashboard — platform-wide operational metrics."""
    now = datetime.now(timezone.utc)
    avg_rows = db.execute("SELECT AVG(confidence) AS a FROM evidence")
    avg_confidence = float(avg_rows[0]["a"]) if avg_rows and avg_rows[0]["a"] is not None else 0.0

    return {
        "model": "usage-dashboard-v1",
        "generated_at": now.isoformat(),
        "cases": {"total": _total("cases"), "by_status": _group("status", "cases")},
        "evidence": {
            "total": _total("evidence"),
            "by_source": _group("source", "evidence"),
            "by_verdict": _group("verdict", "evidence_feedback"),
            "avg_confidence": round(avg_confidence, 4),
        },
        "entities": {"total": _total("entities")},
        "relationships": {"total": _total("relationships")},
        "jobs": {"total": _total("jobs"), "by_status": _group("status", "jobs")},
        "agent_runs": {"total": _total("agent_runs"), "by_status": _group("status", "agent_runs")},
        "pipeline_queue": {"by_status": _group("status", "pipeline_queue")},
        "audit_events": {
            "total": _total("audit_events"),
            "last_24h": _recent("audit_events", (now - timedelta(hours=24)).isoformat()),
            "last_7d": _recent("audit_events", (now - timedelta(days=7)).isoformat()),
        },
        "users": {"total": _total("users"), "by_role": _group("role", "users")},
        "reports": {"formats": ["md", "html", "json", "pdf", "docx"]},
        "note": "Aggregate counts only — no case content or evidence payloads.",
    }
