"""AI-assisted analysis API (Phase 7) — summarize + natural-language query.

Both endpoints are **read-only analytics** (`case:read`): they never mutate
case data, and every call is audited with its interpretation mode so the
deployment can show exactly which answers were AI-assisted. When no LLM is
configured (the default) the same endpoints answer deterministically —
nothing here ever fails closed on a missing model.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api.security import require_permission
from osint_core import assist
from osint_core.audit import record

router = APIRouter()


class SummarizeRequest(BaseModel):
    case_id: str = Field(min_length=1, max_length=64)
    focus: str | None = Field(default=None, max_length=200)


class QueryRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    case_id: str | None = Field(default=None, max_length=64)


@router.post("/summarize")
async def summarize_case(
    payload: SummarizeRequest,
    user=Depends(require_permission("case:read")),
):
    """POST /api/v1/ai/summarize — case summary (AI-assisted when LLM enabled)."""
    try:
        result = await assist.summarize(payload.case_id, payload.focus)
    except assist.CaseNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    record(
        "ai.summarize", user.get("username", ""), payload.case_id,
        {"ai_assisted": result.get("ai_assisted", False),
         "mode": result.get("mode"), "model": result.get("model")},
    )
    return result


@router.post("/query")
async def ask(
    payload: QueryRequest,
    user=Depends(require_permission("case:read")),
):
    """POST /api/v1/ai/query — NL question → whitelisted intent → answer."""
    if payload.case_id is not None:
        from osint_core.cases import store

        if store.get(payload.case_id) is None:
            raise HTTPException(status_code=404, detail="Case not found")
    result = await assist.ask_query(payload.question, payload.case_id)
    record(
        "ai.query", user.get("username", ""), payload.case_id or "platform",
        {"ai_assisted": result.get("ai_assisted", False), "mode": result.get("mode"),
         "intent": result["interpretation"]["intent"]},
    )
    return result
