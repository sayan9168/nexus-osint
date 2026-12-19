"""Cross-platform identity correlation API (Phase 3.3).

Analytical only: correlates public account observations the operator supplied
or that already exist as case evidence. No collection, no covert tracking, no
biometrics — see docs/SECURITY_BOUNDARIES.md.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api.security import require_permission
from osint_core.cases import store
from osint_core.identity import IdentityObservation, correlate, observations_from_evidence

router = APIRouter()


class CorrelateRequest(BaseModel):
    case_id: str | None = None
    observations: list[IdentityObservation] | None = Field(default=None, max_length=1000)
    min_link_weight: float = Field(default=0.5, ge=0.0, le=1.0)


@router.post("/correlate")
def correlate_endpoint(payload: CorrelateRequest, user=Depends(require_permission("case:read"))):
    """Cluster identity observations across platforms with bounded confidence.

    Provide either ``case_id`` (observations derived from case evidence data
    keys) or an explicit ``observations`` list — not both.
    """
    if payload.case_id and payload.observations:
        raise HTTPException(400, "provide either case_id or observations, not both")
    if payload.case_id:
        case = store.get(payload.case_id)
        if not case:
            raise HTTPException(404, "Case not found")
        observations = observations_from_evidence(case.evidence)
    elif payload.observations:
        observations = payload.observations
    else:
        raise HTTPException(400, "case_id or observations is required")
    if not observations:
        return {
            "model": "identity-correlation-v1",
            "clusters": [],
            "counts": {"observations": 0, "clusters": 0, "linked": 0},
            "min_link_weight": payload.min_link_weight,
            "note": "No identity observations found (no explicit list and no "
                    "evidence carrying platform/handle/email/profile_url keys).",
        }
    return correlate(observations, min_link_weight=payload.min_link_weight)
