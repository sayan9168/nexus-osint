"""Censys adapter — paid host search (env-gated).

Docs: https://search.censys.io/api — Basic auth with API ID + secret;
both must be configured or the adapter degrades.
"""
from __future__ import annotations

import base64
import os
from typing import Any
from urllib.parse import quote

from .base import AdapterSpec, degraded, guess_target_type, ok
from .http import safe_get

_TIMEOUT = 15.0
_MAX = 512_000


async def run(target: str, params: dict[str, Any]) -> dict[str, Any]:
    target_type = guess_target_type(target)
    api_id = os.getenv("CENSYS_API_ID", "").strip()
    secret = os.getenv("CENSYS_SECRET", "").strip()
    if not api_id or not secret:
        missing = "CENSYS_API_ID" if not api_id else "CENSYS_SECRET"
        return degraded(SPEC, target, target_type, f"{missing} not configured")
    if target_type not in {"ip", "domain"}:
        raise ValueError("censys supports ip and domain targets only")
    query = f"ip:{target}" if target_type == "ip" else target
    token = base64.b64encode(f"{api_id}:{secret}".encode()).decode()
    response = await safe_get(
        f"https://search.censys.io/api/v2/hosts/search?q={quote(query)}&per_page=10",
        headers={"Authorization": f"Basic {token}", "Accept": "application/json"},
        timeout=_TIMEOUT,
        max_bytes=_MAX,
    )
    if response.status_code in (401, 403):
        return degraded(SPEC, target, target_type, "Censys rejected the API credentials")
    if response.status_code == 429:
        return degraded(SPEC, target, target_type, "Censys rate limit reached")
    if response.status_code != 200:
        return degraded(SPEC, target, target_type,
                        f"Censys returned HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError:
        return degraded(SPEC, target, target_type, "Censys returned invalid JSON")
    result = payload.get("result") or {}
    hits = result.get("hits") or []
    summarized = []
    for hit in hits[:10]:
        services = hit.get("services") or []
        summarized.append({
            "ip": hit.get("ip"),
            "asn": (hit.get("autonomous_system") or {}).get("asn"),
            "country": (hit.get("location") or {}).get("country_code"),
            "ports": [s.get("port") for s in services[:16]],
            "last_updated": hit.get("last_updated_at"),
        })
    data = {
        "found": bool(hits),
        "total_hits": result.get("total"),
        "hits": summarized,
    }
    return ok(SPEC, target, target_type, data, 0.9)


SPEC = AdapterSpec(
    name="censys",
    title="Censys Search",
    description="Paid host search: services, certificates and ASN context for IPs and domains.",
    category="passive",
    source_id="censys",
    provider="Censys Inc.",
    terms="https://support.censys.com/hc/en-us/articles/205115438",
    entity_types=frozenset({"ip", "domain"}),
    env_required=("CENSYS_API_ID", "CENSYS_SECRET"),
    run=run,
)
