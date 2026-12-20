"""External integration exports (Phase 8): MISP / TheHive / Elastic.

Status is readable by any case reader; exports are outbound actions
(`job:run`) because case data leaves the platform — every attempt is
audited with its outcome, and unconfigured integrations degrade to a
200 no-op that sends nothing (Phase-5 discipline).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api.security import require_permission
from osint_core.integrations import KINDS, availability, export

router = APIRouter()


class ExportRequest(BaseModel):
    case_id: str = Field(min_length=1, max_length=64)


@router.get("/status")
def integration_status(user=Depends(require_permission("case:read"))):
    """GET /api/v1/integrations/status — configured state of all exports."""
    return {"integrations": availability()}


@router.post("/{kind}/export")
async def run_export(kind: str, payload: ExportRequest,
                     user=Depends(require_permission("job:run"))):
    """POST /api/v1/integrations/{kind}/export — MISP|thehive|elastic export."""
    if kind not in KINDS:
        raise HTTPException(status_code=404, detail=f"Unknown integration '{kind}'")
    from osint_core.cases import store

    if store.get(payload.case_id) is None:
        raise HTTPException(status_code=404, detail="Case not found")
    try:
        return await export(kind, payload.case_id, user["username"])
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
