"""Phase 5 adapter framework: specs, availability and result envelopes.

Every adapter is a thin async function ``(target, params) -> payload`` where
payload is one of the envelope dicts built by :func:`ok` / :func:`degraded` /
:func:`error`. The API layer adds attribution, audit and optional evidence
storage — adapters themselves never touch the database.
"""
from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$"
)
EMAIL_RE = re.compile(r"^[^@\s]{1,254}@[^@\s]{1,253}\.[^@\s]{2,}$")
URL_RE = re.compile(r"^https?://", re.IGNORECASE)

# Payload cap when persisting adapter output as evidence (defense in depth).
MAX_EVIDENCE_JSON = 64_000


def guess_target_type(target: str) -> str:
    """Classify a target string: ip | url | email | domain | username."""
    value = target.strip()
    try:
        ipaddress.ip_address(value)
        return "ip"
    except ValueError:
        pass
    if URL_RE.match(value):
        return "url"
    if "@" in value and " " not in value and value.count("@") == 1:
        return "email"
    if DOMAIN_RE.match(value.lower().rstrip(".")):
        return "domain"
    return "username"


AdapterRun = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class AdapterSpec:
    name: str
    title: str
    description: str
    category: str  # "passive" (queries providers) | "active" (touches the target)
    source_id: str  # attribution id stored on evidence
    provider: str
    terms: str
    entity_types: frozenset[str]
    env_required: tuple[str, ...] = ()  # must be non-empty
    env_truthy: tuple[str, ...] = ()  # must be a truthy switch (e.g. NEXUS_NMAP_ENABLED)
    run: AdapterRun = None  # type: ignore[assignment]


def missing_envs(spec: AdapterSpec) -> list[str]:
    missing: list[str] = []
    for name in spec.env_required:
        if not os.getenv(name, "").strip():
            missing.append(name)
    for name in spec.env_truthy:
        if os.getenv(name, "").strip().lower() not in {"1", "true", "yes", "on"}:
            missing.append(name)
    return missing


def availability(spec: AdapterSpec) -> dict[str, Any]:
    missing = missing_envs(spec)
    return {
        "name": spec.name,
        "title": spec.title,
        "description": spec.description,
        "category": spec.category,
        "entity_types": sorted(spec.entity_types),
        "source_id": spec.source_id,
        "provider": spec.provider,
        "terms": spec.terms,
        "env_required": list(spec.env_required) + list(spec.env_truthy),
        "status": "available" if not missing else "unavailable",
        "missing_env": missing,
    }


def _envelope(spec: AdapterSpec, target: str, target_type: str) -> dict[str, Any]:
    return {
        "adapter": spec.name,
        "title": spec.title,
        "category": spec.category,
        "target": target,
        "target_type": target_type,
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "attribution": {
            "source_id": spec.source_id,
            "provider": spec.provider,
            "terms": spec.terms,
        },
    }


def ok(spec: AdapterSpec, target: str, target_type: str, data: dict[str, Any],
       confidence: float) -> dict[str, Any]:
    return {
        **_envelope(spec, target, target_type),
        "status": "ok",
        "reason": None,
        "data": data,
        "confidence": round(float(confidence), 3),
    }


def degraded(spec: AdapterSpec, target: str, target_type: str,
             reason: str) -> dict[str, Any]:
    return {
        **_envelope(spec, target, target_type),
        "status": "degraded",
        "reason": reason,
        "data": {},
        "confidence": 0.0,
    }


def error(spec: AdapterSpec, target: str, target_type: str,
          reason: str) -> dict[str, Any]:
    return {
        **_envelope(spec, target, target_type),
        "status": "error",
        "reason": reason,
        "data": {},
        "confidence": 0.0,
    }
