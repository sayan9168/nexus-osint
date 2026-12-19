"""Named collection adapters for the Automation Engine (Phase 2.1/2.2).

Every adapter is a thin, async wrapper over the existing SSRF-preflighted
public-source collectors — playbooks and the pub/sub pipeline only ever call
adapters through this registry, so attribution, scope checks and bounded
timeouts stay intact.
"""
from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable

from osint_core.models import EntityType, Evidence

AdapterFn = Callable[[str, str], Awaitable[list[Evidence]]]

ADAPTER_MINUTE_BUDGET = 60  # per-run follow-up ceiling (defense in depth)


async def _collect(target: str, entity_type: str) -> list[Evidence]:
    from osint_core.collectors import collect

    etype = EntityType(entity_type)
    return await asyncio.to_thread(collect, target, etype)


async def _dns_rdap(target: str, entity_type: str) -> list[Evidence]:
    from osint_core.intelligence import domain_intelligence

    if entity_type != "domain":
        return []
    result = await asyncio.to_thread(domain_intelligence, target)
    confidence = 0.3 if "error" in str(result.get("errors", "")) else 0.9
    return [Evidence(source="dns-rdap", target=target, data=result, confidence=confidence)]


async def _crt_subdomains(target: str, entity_type: str) -> list[Evidence]:
    from osint_core.public_sources import crt_subdomains

    if entity_type != "domain":
        return []
    names = await crt_subdomains(target)
    if not names:
        return []
    return [Evidence(source="crt.sh", target=target, data={"count": len(names), "names": names[:100]})]


async def _reverse_dns(target: str, entity_type: str) -> list[Evidence]:
    if entity_type != "ip":
        return []
    return await _collect(target, "ip")


async def _http_probe(target: str, entity_type: str) -> list[Evidence]:
    if entity_type != "url":
        return []
    return await _collect(target, "url")


async def _email_check(target: str, entity_type: str) -> list[Evidence]:
    if entity_type != "email":
        return []
    return await _collect(target, "email")


def _entry(fn: AdapterFn, entity_types: set[str], description: str) -> dict[str, Any]:
    return {"fn": fn, "entity_types": entity_types, "description": description}


_ALL = {"domain", "ip", "url", "email", "username"}

ADAPTERS: dict[str, dict[str, Any]] = {
    "collect": _entry(_collect, _ALL, "Bounded public-source collection for the target type"),
    "dns_rdap": _entry(_dns_rdap, {"domain"}, "DNS records + RDAP registration metadata"),
    "crt_subdomains": _entry(_crt_subdomains, {"domain"}, "Passive certificate-transparency subdomains"),
    "reverse_dns": _entry(_reverse_dns, {"ip"}, "Reverse DNS / public-scope check for IPs"),
    "http_probe": _entry(_http_probe, {"url"}, "HEAD probe + TLS/security-header assessment"),
    "email_check": _entry(_email_check, {"email"}, "Email syntax/domain validation"),
}


def adapter_names() -> set[str]:
    return set(ADAPTERS)


def get_adapter(name: str) -> AdapterFn:
    entry = ADAPTERS.get(name)
    if entry is None:
        raise KeyError(f"unknown adapter '{name}' (available: {sorted(ADAPTERS)})")
    return entry["fn"]


async def run_adapter(name: str, target: str, entity_type: str) -> list[Evidence]:
    """Run one adapter; adapter failures become error evidence, never raises."""
    entry = ADAPTERS.get(name)
    if entry is None:
        raise KeyError(f"unknown adapter '{name}' (available: {sorted(ADAPTERS)})")
    if entity_type not in entry["entity_types"]:
        return []
    try:
        return await entry["fn"](target, entity_type)
    except Exception as exc:  # noqa: BLE001 - one bad source must not kill a run
        return [
            Evidence(
                source=name,
                target=target,
                data={"error": f"{type(exc).__name__}: {exc}"},
                confidence=0.1,
                notes="adapter failure captured by automation engine",
            )
        ]
