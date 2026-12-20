"""Webhook management API (Phase 8) — admin-only outbound configuration.

`source:manage` (admin) for every method: registrations reveal delivery
URLs and signing secrets, and a webhook is an outbound network
capability. Deliveries themselves are SSRF-preflighted, HMAC-signed and
audited by `osint_core.webhooks`.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api.security import require_permission
from osint_core.webhooks import (
    ALLOWED_EVENTS, WebhookError, delete_webhook, list_webhooks, register,
)

router = APIRouter()


class WebhookCreate(BaseModel):
    url: str = Field(min_length=8, max_length=500)
    events: list[str] = Field(min_length=1, max_length=8)


@router.get("")
def get_webhooks(user=Depends(require_permission("source:manage"))):
    """GET /api/v1/webhooks — list registrations (admin-only; secrets shown)."""
    return {
        "events": list(ALLOWED_EVENTS),
        "webhooks": [h.public() for h in list_webhooks()],
    }


@router.post("", status_code=201)
def create_webhook(payload: WebhookCreate,
                   user=Depends(require_permission("source:manage"))):
    """POST /api/v1/webhooks — register a signed delivery endpoint."""
    try:
        hook = register(payload.url, payload.events, user["username"])
    except WebhookError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return hook.public()


@router.delete("/{hook_id}")
def remove_webhook(hook_id: str,
                   user=Depends(require_permission("source:manage"))):
    """DELETE /api/v1/webhooks/{id} — drop a registration (audited)."""
    if not delete_webhook(hook_id, user["username"]):
        raise HTTPException(status_code=404, detail="Webhook not found")
    return {"deleted": hook_id}
