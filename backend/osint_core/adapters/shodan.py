"""Shodan adapter — paid host/DNS intelligence (env-gated).

Docs: https://developer.shodan.io/api — provider terms and paid credits
apply; the adapter degrades gracefully when ``SHODAN_API_KEY`` is absent.
"""
from __future__ import annotations

import os
from typing import Any

from .base import AdapterSpec, degraded, ok
from .http import safe_get

_TIMEOUT = 12.0
_MAX = 512_000


async def run(target: str, params: dict[str, Any]) -> dict[str, Any]:
    from .base import guess_target_type

    target_type = guess_target_type(target)
    key = os.getenv("SHODAN_API_KEY", "").strip()
    if not key:
        return degraded(SPEC, target, target_type, "SHODAN_API_KEY not configured")
    if target_type == "ip":
        url = f"https://api.shodan.io/shodan/host/{target}?key={key}"
    elif target_type == "domain":
        url = f"https://api.shodan.io/dns/domain/{target}?key={key}"
    else:
        raise ValueError("shodan supports ip and domain targets only")
    response = await safe_get(url, timeout=_TIMEOUT, max_bytes=_MAX)
    if response.status_code == 401:
        return degraded(SPEC, target, target_type, "Shodan rejected the API key")
    if response.status_code == 429:
        return degraded(SPEC, target, target_type, "Shodan rate limit reached")
    if response.status_code == 404:
        return ok(SPEC, target, target_type,
                  {"found": False, "provider_status": 404}, 0.5)
    if response.status_code != 200:
        return degraded(SPEC, target, target_type,
                        f"Shodan returned HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError:
        return degraded(SPEC, target, target_type, "Shodan returned invalid JSON")
    if target_type == "ip":
        data = {
            "found": True,
            "ip": payload.get("ip_str"),
            "org": payload.get("org"),
            "asn": payload.get("asn"),
            "country_code": payload.get("country_code"),
            "city": payload.get("city"),
            "os": payload.get("os"),
            "last_update": payload.get("last_update"),
            "ports": (payload.get("ports") or [])[:32],
            "hostnames": (payload.get("hostnames") or [])[:16],
            "tags": (payload.get("tags") or [])[:16],
            "vulns": sorted(payload.get("vulns") or [])[:16],
        }
    else:
        values = payload.get("value") or []
        data = {
            "found": bool(values),
            "subdomains": [v.get("subdomain") for v in values if isinstance(v, dict)][:50],
            "tags": (payload.get("tags") or [])[:16],
            "provider_status": 200,
        }
    return ok(SPEC, target, target_type, data, 0.9)


SPEC = AdapterSpec(
    name="shodan",
    title="Shodan",
    description="Paid host and DNS intelligence for IPs and domains (ports, orgs, certificates).",
    category="passive",
    source_id="shodan",
    provider="Shodan (Intelx LLC)",
    terms="https://account.shodan.io/terms",
    entity_types=frozenset({"ip", "domain"}),
    env_required=("SHODAN_API_KEY",),
    run=run,
)
