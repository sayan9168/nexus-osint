"""Human-in-the-loop evidence verification (Phase 2.4).

Analysts mark evidence confirmed/rejected; feedback is stored append-only and
adjusts the evidence confidence through a bounded rule (confirmations help
slightly, rejections hurt more) so no single vote can present an unvalidated
correlation as proof.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api.security import require_permission
from osint_core.audit import record
from osint_core.persistence import db
from osint_core.scoring import adjust_confidence

router = APIRouter()


class VerifyRequest(BaseModel):
    verdict: Literal["confirmed", "rejected"]
    note: str | None = Field(default=None, max_length=1000)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@router.post("/{evidence_id}/verify")
def verify_evidence(evidence_id: str, payload: VerifyRequest,
                    user=Depends(require_permission("case:write"))):
    """POST /api/v1/evidence/{id}/verify — analyst confirms/rejects evidence."""
    rows = db.execute("SELECT * FROM evidence WHERE id=?", (evidence_id,))
    if not rows:
        raise HTTPException(404, "Evidence not found")
    evidence = dict(rows[0])
    previous = float(evidence["confidence"])
    confidence = adjust_confidence(previous, payload.verdict)
    feedback_id = str(uuid4())
    db.insert(
        "INSERT INTO evidence_feedback(id,evidence_id,case_id,verdict,note,actor,created_at)"
        " VALUES(?,?,?,?,?,?,?)",
        (feedback_id, evidence_id, evidence["case_id"], payload.verdict,
         payload.note, user["username"], _now()),
    )
    db.insert("UPDATE evidence SET confidence=? WHERE id=?", (confidence, evidence_id))
    record("evidence.verify", user["username"], evidence_id, {
        "verdict": payload.verdict, "case_id": evidence["case_id"],
        "previous_confidence": previous, "confidence": confidence,
        "note": payload.note or "",
    })
    return {
        "evidence_id": evidence_id,
        "feedback_id": feedback_id,
        "verdict": payload.verdict,
        "previous_confidence": previous,
        "confidence": confidence,
        "case_id": evidence["case_id"],
    }


@router.get("/{evidence_id}/feedback")
def feedback_history(evidence_id: str, user=Depends(require_permission("case:read"))):
    """Append-only analyst feedback history for one evidence record."""
    if not db.execute("SELECT id FROM evidence WHERE id=?", (evidence_id,)):
        raise HTTPException(404, "Evidence not found")
    rows = db.execute("SELECT id,verdict,note,actor,created_at FROM evidence_feedback"
                      " WHERE evidence_id=? ORDER BY created_at,id", (evidence_id,))
    return {"evidence_id": evidence_id, "feedback": [dict(r) for r in rows]}
