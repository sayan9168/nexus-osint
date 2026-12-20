"""Confidence scoring explain API (Phase 3.4).

Exposes the multi-factor confidence model (``osint_core.scoring``) so every
score the platform produces can be audited factor by factor: base strength,
source trust, corroboration, recency and bounded analyst feedback.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api.security import require_permission
from osint_core.persistence import db
from osint_core.scoring import DEFAULT_TRUST, SOURCE_TRUST, confidence_breakdown

router = APIRouter()


class ExplainRequest(BaseModel):
    # case mode: explain every evidence record of a case
    case_id: str | None = None
    # id mode: explain specific evidence records (corroboration scoped to them)
    evidence_ids: list[str] | None = Field(default=None, max_length=500)
    # preview mode: explain a hypothetical set of factors
    source: str | None = Field(default=None, max_length=64)
    base: float | None = Field(default=None, ge=0.0, le=1.0)
    source_trust: float | None = Field(default=None, ge=0.0, le=1.0)
    corroborating_sources: int | None = Field(default=None, ge=1, le=100)
    age_days: float | None = Field(default=None, ge=0.0, le=36500)
    hitl_delta: float | None = Field(default=None, ge=-1.0, le=1.0)


def _parse_when(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _load_evidence(case_id: str | None, evidence_ids: list[str] | None) -> list[dict]:
    if case_id:
        rows = db.execute("SELECT * FROM evidence WHERE case_id=? ORDER BY observed_at,id", (case_id,))
        return [dict(r) for r in rows]
    rows = []
    missing = []
    for evidence_id in evidence_ids or []:
        found = db.execute("SELECT * FROM evidence WHERE id=?", (evidence_id,))
        if found:
            rows.append(dict(found[0]))
        else:
            missing.append(evidence_id)
    if missing:
        raise HTTPException(404, f"evidence not found: {', '.join(missing[:5])}")
    return rows


def _feedback_counts(evidence_id: str) -> dict[str, int]:
    rows = db.execute("SELECT verdict,COUNT(*) AS n FROM evidence_feedback"
                      " WHERE evidence_id=? GROUP BY verdict", (evidence_id,))
    return {r["verdict"]: int(r["n"]) for r in rows}


def _explain_row(row: dict, peers: list[dict]) -> dict:
    now = datetime.now(timezone.utc)
    observed = _parse_when(row.get("observed_at"))
    age_days = max(0.0, (now - observed).total_seconds() / 86400.0) if observed else 0.0
    same_target = [p for p in peers if p.get("target") == row.get("target")]
    sources = {p.get("source") for p in same_target}
    trust = SOURCE_TRUST.get(str(row.get("source", "")), DEFAULT_TRUST)
    breakdown = confidence_breakdown(
        base=float(row.get("confidence") or 0.0),
        source_trust=trust,
        corroborating_sources=max(1, len(sources)),
        age_days=age_days,
        hitl_delta=0.0,  # stored confidence already includes any HITL adjustment
    )
    return {
        "evidence_id": row.get("id"),
        "source": row.get("source"),
        "target": row.get("target"),
        "observed_at": row.get("observed_at"),
        **breakdown,
        "feedback": _feedback_counts(str(row.get("id"))),
    }


@router.post("/explain")
def explain_endpoint(payload: ExplainRequest, user=Depends(require_permission("case:read"))):
    """Explain confidence scores factor by factor.

    * ``case_id``      — breakdown for every evidence record in the case,
                         plus a case-level aggregate.
    * ``evidence_ids`` — breakdown for specific records.
    * factors given    — preview mode: score a hypothetical input directly.
    """
    if payload.case_id and payload.evidence_ids:
        raise HTTPException(400, "provide either case_id or evidence_ids, not both")

    if payload.case_id or payload.evidence_ids:
        rows = _load_evidence(payload.case_id, payload.evidence_ids)
        results = [_explain_row(row, rows) for row in rows]
        aggregate = None
        if results:
            average = sum(r["score"] for r in results) / len(results)
            from osint_core.scoring import level_for_score

            aggregate = {"score": round(average, 4), "level": level_for_score(average),
                         "evidence_count": len(results)}
        return {
            "mode": "case" if payload.case_id else "evidence_ids",
            "model": "nexus-confidence-v1",
            "results": results,
            "aggregate": aggregate,
            "note": "Stored confidence already includes analyst verdicts; the "
                    "breakdown re-applies trust/corroboration/recency for transparency.",
        }

    if payload.base is None and payload.source is None:
        raise HTTPException(400, "provide case_id, evidence_ids, or scoring factors (base/source)")
    trust = payload.source_trust
    if trust is None:
        trust = SOURCE_TRUST.get(str(payload.source or ""), DEFAULT_TRUST)
    breakdown = confidence_breakdown(
        base=payload.base if payload.base is not None else 1.0,
        source_trust=trust,
        corroborating_sources=payload.corroborating_sources or 1,
        age_days=payload.age_days or 0.0,
        hitl_delta=payload.hitl_delta or 0.0,
    )
    return {
        "mode": "preview",
        "model": "nexus-confidence-v1",
        "inputs": {
            "source": payload.source,
            "base": payload.base,
            "source_trust": trust,
            "corroborating_sources": payload.corroborating_sources or 1,
            "age_days": payload.age_days or 0.0,
            "hitl_delta": payload.hitl_delta or 0.0,
        },
        **breakdown,
    }
