"""DeHashed adapter — licensed breach-search API (env-gated).

Docs: https://www.dehashed.com/docs — ``GET /search`` authenticated with
``DeHashed-Email`` + ``DeHashed-Key`` headers. Credential material
(passwords, password hashes) is **redacted at the adapter boundary** and
never persisted as evidence; only breach/account metadata is returned.
"""
from __future__ import annotations

import os
from typing import Any
from urllib.parse import quote

from .base import AdapterSpec, degraded, guess_target_type, ok
from .http import safe_get

_TIMEOUT = 20.0
_MAX = 1_000_000
MAX_ENTRIES = 50
# Never persisted: these keys are dropped from every entry.
REDACTED_KEYS = ("password", "hashed_password", "password_hash")


def _query_for(target: str, target_type: str) -> str:
    if target_type == "email":
        return f"email:{target}"
    if target_type == "domain":
        return f"domain:{target}"
    if target_type == "username":
        return f"username:{target}"
    raise ValueError("dehashed supports email, domain and username targets only")


async def run(target: str, params: dict[str, Any]) -> dict[str, Any]:
    target_type = guess_target_type(target)
    email = os.getenv("DEHASHED_EMAIL", "").strip()
    key = os.getenv("DEHASHED_API_KEY", "").strip()
    if not email or not key:
        missing = "DEHASHED_EMAIL" if not email else "DEHASHED_API_KEY"
        return degraded(SPEC, target, target_type, f"{missing} not configured")
    query = _query_for(target, target_type)
    try:
        size = max(10, min(int(params.get("size", 50)), 100))
    except (TypeError, ValueError):
        raise ValueError("params.size must be an integer between 10 and 100") from None
    response = await safe_get(
        f"https://api.dehashed.com/search?query={quote(query)}&size={size}",
        headers={
            "DeHashed-Email": email,
            "DeHashed-Key": key,
            "Accept": "application/json",
        },
        timeout=_TIMEOUT,
        max_bytes=_MAX,
    )
    if response.status_code in (401, 403):
        return degraded(SPEC, target, target_type,
                        "DeHashed rejected the API credentials")
    if response.status_code == 429:
        return degraded(SPEC, target, target_type, "DeHashed rate limit reached")
    if response.status_code != 200:
        return degraded(SPEC, target, target_type,
                        f"DeHashed returned HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError:
        return degraded(SPEC, target, target_type, "DeHashed returned invalid JSON")
    entries = payload.get("entries") or []
    bounded = []
    for entry in entries[:MAX_ENTRIES]:
        clean = {k: v for k, v in entry.items() if k not in REDACTED_KEYS}
        clean["had_password_field"] = any(k in entry for k in REDACTED_KEYS)
        bounded.append(clean)
    data = {
        "total": payload.get("total"),
        "entries": bounded,
        "entries_returned": len(bounded),
        "redacted_fields": list(REDACTED_KEYS),
        "note": "Credential values (passwords/hashes) are redacted and never stored.",
    }
    return ok(SPEC, target, target_type, data, 0.9)


SPEC = AdapterSpec(
    name="dehashed",
    title="DeHashed",
    description="Licensed breach-search API for emails, domains and usernames — credential values always redacted.",
    category="passive",
    source_id="dehashed",
    provider="DeHashed LLC",
    terms="https://www.dehashed.com/terms",
    entity_types=frozenset({"email", "domain", "username"}),
    env_required=("DEHASHED_EMAIL", "DEHASHED_API_KEY"),
    run=run,
)
