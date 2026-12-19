"""Phase 5 adapter registry — Shodan, Censys, HIBP, DeHashed, SOCMINT,
typosquat, EXIF and consented Nmap.

Each module exposes a :class:`~osint_core.adapters.base.AdapterSpec`; this
package assembles the registry consumed by ``api/routes/adapters.py`` and
the platform source registry. Legal posture: public/licensed data only,
SSRF preflight on every outbound request, provider rate limits honoured,
active adapters consent-gated and env-gated, credentials never persisted.
"""
from __future__ import annotations

from typing import Any

from .base import (
    AdapterSpec,
    availability,
    degraded,
    error,
    guess_target_type,
    missing_envs,
    ok,
)
from .http import SafeFetchError, safe_get
from . import censys, dehashed, exif, hibp, nmapscan, shodan, socmint, typosquat

SPECS: dict[str, AdapterSpec] = {
    spec.name: spec
    for spec in (
        shodan.SPEC,
        censys.SPEC,
        hibp.SPEC,
        dehashed.SPEC,
        socmint.SPEC,
        typosquat.SPEC,
        exif.SPEC,
        nmapscan.SPEC,
    )
}


def get_spec(name: str) -> AdapterSpec | None:
    return SPECS.get(name)


def adapter_names() -> list[str]:
    return sorted(SPECS)


def catalog_list() -> list[dict[str, Any]]:
    return [availability(SPECS[name]) for name in sorted(SPECS)]


__all__ = [
    "AdapterSpec",
    "SPECS",
    "SafeFetchError",
    "availability",
    "catalog_list",
    "degraded",
    "error",
    "get_spec",
    "adapter_names",
    "guess_target_type",
    "missing_envs",
    "ok",
    "safe_get",
]
