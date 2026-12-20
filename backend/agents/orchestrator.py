"""Multi-agent run orchestration (Phase 2.1).

Runs are created through the API, dispatched either to Celery
(``NEXUS_USE_CELERY=true``) or to a local thread pool, and executed as an
async agent chain: collect → follow-up pipeline → validate ∥ correlate →
analyze → report. Every transition is persisted in ``agent_runs`` and every
agent emits ``agent_events``; collection completions are audit-logged.
"""
from __future__ import annotations

import asyncio
import os
import structlog
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import uuid4

from osint_core.audit import record
from osint_core.cases import store
from osint_core.collectors import normalize_target
from osint_core.models import EntityType
from osint_core.persistence import db, json_dumps

from .agents import RunContext, execute_agents
from .extraction import extract_entities
from .pipeline import run_followups
from .playbooks import load_playbooks

logger = structlog.get_logger(__name__)

MAX_WORKERS = max(1, min(int(os.getenv("NEXUS_AGENT_WORKERS", "4")), 16))
_executor = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="nexus-agent")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row(run_id: str) -> dict | None:
    rows = db.execute("SELECT * FROM agent_runs WHERE id=?", (run_id,))
    return dict(rows[0]) if rows else None


def create_run(playbook_name: str, target: str, target_type: str,
               created_by: str, case_id: str | None = None) -> dict:
    """Validate and persist a queued run. Raises ValueError/KeyError for callers."""
    playbooks = load_playbooks()
    playbook = playbooks.get(playbook_name)
    if playbook is None:
        raise KeyError(f"unknown playbook '{playbook_name}'")
    if target_type not in playbook.target_types:
        raise ValueError(
            f"playbook '{playbook.name}' does not accept target_type '{target_type}' "
            f"(accepts: {playbook.target_types})"
        )
    if case_id is not None and not store.get(case_id):
        raise KeyError("case not found")
    normalized = normalize_target(target, EntityType(target_type))
    run_id = str(uuid4())
    db.insert(
        "INSERT INTO agent_runs(id,playbook,target,target_type,status,created_by,created_at,max_depth,result_json,case_id)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (run_id, playbook.name, normalized, target_type, "queued", created_by, _now(),
         playbook.max_depth, "{}", case_id),
    )
    return _row(run_id)  # type: ignore[return-value]


def dispatch_run(run_id: str) -> str:
    """Start a queued run: Celery when enabled, local thread pool otherwise."""
    if os.getenv("NEXUS_USE_CELERY", "false").lower() == "true":
        try:
            from .tasks import run_agent_playbook

            run_agent_playbook.apply_async(args=[run_id], task_id=run_id)
            return "celery"
        except Exception as exc:  # noqa: BLE001 - broker down → degrade to local
            logger.warning("agents.celery_unavailable", error=str(exc))
    _executor.submit(_run_in_thread, run_id)
    return "thread"


def _run_in_thread(run_id: str) -> None:
    try:
        asyncio.run(execute_run(run_id))
    except Exception as exc:  # noqa: BLE001 - last-resort guard
        logger.error("agents.thread_crashed", run_id=run_id, error=str(exc))
        db.insert(
            "UPDATE agent_runs SET status='failed',error=?,finished_at=? WHERE id=? AND status!='cancelled'",
            (f"{type(exc).__name__}: {exc}"[:500], _now(), run_id),
        )


def cancel_run(run_id: str) -> dict | None:
    row = _row(run_id)
    if not row:
        return None
    if row["status"] in {"queued", "running"}:
        db.insert("UPDATE agent_runs SET status='cancelled',finished_at=? WHERE id=?", (_now(), run_id))
        record("agent.cancel", row["created_by"], run_id, {"playbook": row["playbook"]})
        return _row(run_id)
    return row


def _persist_events(ctx: RunContext) -> None:
    for event in ctx.events:
        db.insert(
            "INSERT INTO agent_events(id,run_id,agent,message,created_at) VALUES(?,?,?,?,?)",
            (str(uuid4()), ctx.run_id, event["agent"], event["message"][:2000], event["created_at"]),
        )


def _store_case_evidence(ctx: RunContext) -> int:
    if not ctx.case_id:
        return 0
    stored = 0
    for item in ctx.evidence:
        store.add_evidence(ctx.case_id, item)  # provenance-deduped (ON CONFLICT DO NOTHING)
        stored += 1
    return stored


async def execute_run(run_id: str) -> dict:
    """Execute one run through the full agent chain (idempotent per run)."""
    row = _row(run_id)
    if row is None:
        raise KeyError(f"run '{run_id}' not found")
    if row["status"] not in {"queued"}:
        return {"status": row["status"], "id": run_id}  # already running/done/cancelled
    db.insert("UPDATE agent_runs SET status='running',started_at=? WHERE id=?", (_now(), run_id))
    row = _row(run_id) or row

    playbook = load_playbooks()[row["playbook"]]
    ctx = RunContext(
        run_id=run_id,
        playbook=playbook,
        target=row["target"],
        target_type=row["target_type"],
        case_id=row.get("case_id"),
    )
    ctx.emit("orchestrator", f"run started with playbook '{playbook.name}'")
    try:
        report = await execute_agents(ctx, followup=run_followups)
        if ctx.cancelled:
            _persist_events(ctx)
            db.insert(
                "UPDATE agent_runs SET status='cancelled',result_json=?,finished_at=? WHERE id=?",
                (json_dumps({"report": ctx.report, "events": len(ctx.events)}), _now(), run_id),
            )
            record("agent.run.cancelled", row["created_by"], run_id, {"playbook": playbook.name})
            return {"status": "cancelled", "id": run_id}

        # persist collected evidence to the bound case (provenance-deduped)
        stored = _store_case_evidence(ctx)
        if stored:
            ctx.emit("orchestrator", f"stored {stored} evidence record(s) to case {ctx.case_id}")

        _persist_events(ctx)
        result = {
            "report": report,
            "events": len(ctx.events),
            "evidence_stored": stored,
            "queue": {"queued": ctx.followups_queued, "completed": ctx.followups_done},
        }
        db.insert(
            "UPDATE agent_runs SET status='completed',result_json=?,finished_at=?,error=NULL WHERE id=?",
            (json_dumps(result), _now(), run_id),
        )
        record("agent.run.complete", row["created_by"], run_id, {
            "playbook": playbook.name,
            "target": row["target"],
            "evidence": len(ctx.evidence),
            "findings": len(ctx.findings),
        })
        logger.info("agents.run_completed", run_id=run_id, findings=len(ctx.findings))
        return {"status": "completed", "id": run_id, **result}
    except Exception as exc:  # noqa: BLE001 - surface as a failed run
        _persist_events(ctx)
        db.insert(
            "UPDATE agent_runs SET status='failed',error=?,finished_at=? WHERE id=?",
            (f"{type(exc).__name__}: {exc}"[:500], _now(), run_id),
        )
        record("agent.run.failed", row["created_by"], run_id, {"error": str(exc)[:200]})
        logger.error("agents.run_failed", run_id=run_id, error=str(exc))
        return {"status": "failed", "id": run_id, "error": str(exc)}


def get_run(run_id: str) -> dict | None:
    row = _row(run_id)
    if not row:
        return None
    row["events"] = [dict(r) for r in db.execute(
        "SELECT agent,message,created_at FROM agent_events WHERE run_id=? ORDER BY created_at,id",
        (run_id,),
    )]
    row["queue"] = [dict(r) for r in db.execute(
        "SELECT entity_type,target,adapter,depth,status,attempts,error FROM pipeline_queue"
        " WHERE run_id=? ORDER BY created_at,id",
        (run_id,),
    )]
    if row.get("result_json"):
        import json

        try:
            row["result"] = json.loads(row["result_json"])
        except ValueError:
            row["result"] = None
    return row


def list_runs(limit: int = 100) -> list[dict]:
    limit = max(1, min(limit, 500))
    return [dict(r) for r in db.execute(
        "SELECT id,playbook,target,target_type,status,created_by,created_at,finished_at,error"
        " FROM agent_runs ORDER BY created_at DESC,id DESC LIMIT ?",
        (limit,),
    )]
