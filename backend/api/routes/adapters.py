"""Phase 5 adapter API — catalog + consent-gated execution.

RBAC: catalog is a read (``case:read``), runs are collection/scan actions
(``scan:run`` — analyst and admin only). Every run is audited
(``adapter.run`` / ``active_scan``); successful runs with a ``case_id``
persist normalized evidence through the regular case store, so provenance
hashing and downstream correlation apply unchanged.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api.security import require_permission
from osint_core import webhooks
from osint_core.adapters import (
    SafeFetchError,
    catalog_list,
    get_spec,
    guess_target_type,
    missing_envs,
)
from osint_core.adapters.base import degraded as degraded_envelope
from osint_core.audit import record
from osint_core.cases import store
from osint_core.models import Evidence

router = APIRouter()


class AdapterRunRequest(BaseModel):
    target: str = Field(min_length=1, max_length=512)
    case_id: str | None = None
    authorized: bool = False
    params: dict[str, Any] = Field(default_factory=dict)


@router.get("/catalog")
def adapter_catalog(user=Depends(require_permission("case:read"))):
    """GET /api/v1/adapters/catalog — availability of every Phase 5 adapter."""
    return {
        "adapters": catalog_list(),
        "note": "Paid adapters degrade gracefully until their API keys are configured.",
    }


@router.post("/{adapter}/run")
async def run_adapter(
    adapter: str,
    payload: AdapterRunRequest,
    user=Depends(require_permission("scan:run")),
):
    """POST /api/v1/adapters/{adapter}/run — execute one adapter against a target."""
    spec = get_spec(adapter)
    if spec is None:
        from osint_core.adapters import adapter_names

        raise HTTPException(
            status_code=404,
            detail=f"unknown adapter '{adapter}' (available: {', '.join(adapter_names())})",
        )
    target = payload.target.strip()
    target_type = guess_target_type(target)
    if target_type not in spec.entity_types:
        raise HTTPException(
            status_code=400,
            detail=f"'{adapter}' supports {', '.join(sorted(spec.entity_types))} targets (got {target_type})",
        )
    if payload.case_id is not None and store.get(payload.case_id) is None:
        raise HTTPException(status_code=404, detail="Case not found")
    if spec.category == "active" and not payload.authorized:
        raise HTTPException(
            status_code=400,
            detail=f"'{adapter}' is an active adapter — pass authorized=true to confirm scope and consent",
        )

    missing = missing_envs(spec)
    if missing:
        result = degraded_envelope(
            spec, target, target_type,
            f"missing configuration: {', '.join(missing)}",
        )
    else:
        try:
            result = await spec.run(target, payload.params or {})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except SafeFetchError as exc:
            record(
                "adapter.blocked", user.get("username", ""), f"{spec.name}:{target}",
                {"reason": str(exc), "case_id": payload.case_id},
            )
            raise HTTPException(
                status_code=400, detail=f"SSRF preflight blocked target: {exc}"
            ) from exc
        except Exception as exc:  # noqa: BLE001 — provider failures degrade, never 500
            from osint_core.adapters.base import error as error_envelope

            result = error_envelope(
                spec, target, target_type,
                f"{type(exc).__name__} (details withheld to avoid leaking credentials)",
            )

    # Audit every attempt: collection (adapter.run) or active scan (active_scan).
    record(
        "active_scan" if spec.category == "active" else "adapter.run",
        user.get("username", ""),
        f"{spec.name}:{target}",
        {"status": result.get("status"), "case_id": payload.case_id,
         "target_type": target_type},
    )

    result["evidence_stored"] = False
    if result.get("status") == "ok" and payload.case_id:
        case = store.get(payload.case_id)
        if case is not None:
            data = result.get("data") or {}
            serialized = str(data)
            if len(serialized) > 64_000:  # bounded persistence
                data = {"truncated": True, "preview": serialized[:8_000]}
                result["data"] = data
            store.add_evidence(
                payload.case_id,
                Evidence(
                    source=spec.source_id,
                    target=target,
                    data=data,
                    confidence=float(result.get("confidence") or 0.5),
                    notes=f"adapter:{spec.name}",
                ),
            )
            result["evidence_stored"] = True
            webhooks.schedule("evidence.created", {
                "case_id": payload.case_id, "source": spec.source_id,
                "target": target, "adapter": spec.name,
                "confidence": float(result.get("confidence") or 0.5),
            })
    return result
