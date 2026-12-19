"""Have I Been Pwned adapter — wraps the existing breach-exposure module.

The platform already ships ``osint_core.breach_exposure.check_account``
(env-gated, bounded, breach *metadata only*). This adapter normalizes it
into the Phase 5 envelope so HIBP appears in the unified catalog.
"""
from __future__ import annotations

import os
from typing import Any

from .base import AdapterSpec, degraded, error, guess_target_type, ok

# Imported at module level so tests can stub the provider call.
from osint_core.breach_exposure import check_account


async def run(target: str, params: dict[str, Any]) -> dict[str, Any]:
    target_type = guess_target_type(target)
    if target_type != "email":
        raise ValueError("HIBP breach checks support email targets only")
    if not os.getenv("HIBP_API_KEY", "").strip():
        return degraded(SPEC, target, target_type, "HIBP_API_KEY not configured")
    result = await check_account(target)
    provider_status = result.get("status")
    if provider_status == "not_configured":
        return degraded(SPEC, target, target_type, "HIBP_API_KEY not configured")
    if provider_status in {"provider_auth_error", "rate_limited"}:
        reason = ("HIBP rejected the API key" if provider_status == "provider_auth_error"
                  else "HIBP rate limit reached")
        return degraded(SPEC, target, target_type, reason)
    if provider_status == "provider_error":
        return error(SPEC, target, target_type, "HIBP request failed")
    matches = result.get("matches") or []
    data = {
        "provider_status": provider_status,
        "breach_count": len(matches),
        "breaches": matches[:50],
        "note": "Breach metadata only — no leaked database is stored or downloaded.",
    }
    return ok(SPEC, target, target_type, data, 0.85)


SPEC = AdapterSpec(
    name="hibp",
    title="Have I Been Pwned",
    description="Breach metadata for an email address (names, dates, affected data classes — never the leaked data itself).",
    category="passive",
    source_id="hibp",
    provider="Have I Been Pwned (Troy Hunt)",
    terms="https://haveibeenpwned.com/API/v3#TermsOfService",
    entity_types=frozenset({"email"}),
    env_required=("HIBP_API_KEY",),
    run=run,
)
