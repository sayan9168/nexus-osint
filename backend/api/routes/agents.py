"""Automation Engine API — playbooks, runs and cancellation (Phase 2.1/2.3)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from agents import orchestrator
from agents.playbooks import load_playbooks, playbook_catalog
from api.security import require_permission
from osint_core.audit import record
from osint_core.models import EntityType

router = APIRouter()


class RunRequest(BaseModel):
    playbook: str = Field(min_length=1, max_length=64)
    target: str = Field(min_length=1, max_length=2048)
    target_type: EntityType
    authorized: bool = False
    case_id: str | None = None


@router.get("/playbooks")
def list_playbooks(user=Depends(require_permission("case:read"))):
    """Pre-categorized workflow playbooks (target types, adapter steps, rules)."""
    return {"playbooks": playbook_catalog()}


@router.get("/playbooks/{name}")
def get_playbook(name: str, user=Depends(require_permission("case:read"))):
    playbook = load_playbooks().get(name)
    if not playbook:
        raise HTTPException(404, "Playbook not found")
    return playbook.model_dump()


@router.post("/run")
def start_run(payload: RunRequest, user=Depends(require_permission("job:run"))):
    """Start an authorized playbook run (Celery or local thread dispatch)."""
    if not payload.authorized:
        # Precondition, not a permission denial: the operator must explicitly
        # confirm authorization for automated collection on every request.
        raise HTTPException(400, "Explicit authorization is required: set authorized=true")
    try:
        run = orchestrator.create_run(
            payload.playbook, payload.target, payload.target_type.value,
            created_by=user["username"], case_id=payload.case_id,
        )
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0] if exc.args else exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    dispatch = orchestrator.dispatch_run(run["id"])
    record("agent.run", user["username"], run["id"], {
        "playbook": run["playbook"], "target": run["target"],
        "target_type": run["target_type"], "case_id": run.get("case_id"),
        "dispatch": dispatch,
    })
    return {**run, "dispatch": dispatch}


@router.get("/runs")
def list_agent_runs(limit: int = 100, user=Depends(require_permission("case:read"))):
    return {"runs": orchestrator.list_runs(limit)}


@router.get("/runs/{run_id}")
def get_agent_run(run_id: str, user=Depends(require_permission("case:read"))):
    run = orchestrator.get_run(run_id)
    if not run:
        raise HTTPException(404, "Run not found")
    return run


@router.post("/runs/{run_id}/cancel")
def cancel_agent_run(run_id: str, user=Depends(require_permission("job:run"))):
    run = orchestrator.cancel_run(run_id)
    if not run:
        raise HTTPException(404, "Run not found")
    return run
