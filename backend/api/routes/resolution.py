"""Entity resolution API (Phase 3.2) — deterministic canonical clustering."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api.security import require_permission
from osint_core.cases import store
from osint_core.resolution import resolve_entities
from agents.extraction import extract_entities

router = APIRouter()


class EntityInput(BaseModel):
    type: Literal["domain", "ip", "url", "email", "username"]
    value: str = Field(min_length=1, max_length=2048)


class ResolveRequest(BaseModel):
    case_id: str | None = None
    entities: list[EntityInput] | None = Field(default=None, max_length=2000)


@router.post("/resolve")
def resolve_endpoint(payload: ResolveRequest, user=Depends(require_permission("case:read"))):
    """Cluster entities by canonical form (aliases recorded, never discarded).

    Provide either ``case_id`` (resolve everything extracted from the case's
    evidence) or an explicit ``entities`` list — not both.
    """
    if payload.case_id and payload.entities:
        raise HTTPException(400, "provide either case_id or entities, not both")
    if payload.case_id:
        case = store.get(payload.case_id)
        if not case:
            raise HTTPException(404, "Case not found")
        items = [{"type": t, "value": v} for t, v in extract_entities(case.evidence)]
    elif payload.entities:
        items = [e.model_dump() for e in payload.entities]
    else:
        raise HTTPException(400, "case_id or entities is required")
    return resolve_entities(items)
