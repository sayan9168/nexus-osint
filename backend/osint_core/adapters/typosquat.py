"""Typosquat adapter — deterministic lookalike-domain generation + DNS check.

Purely local mutation engine (brand-protection **defensive** use): it
derives candidate lookalikes of a domain and — optionally — resolves them
through the system resolver, exactly like the ``system-dns`` source. It
never connects to the candidates themselves; DNS lookups only. Candidates
are bounded (40) and resolution carries a hard time budget.
"""
from __future__ import annotations

import asyncio
import re
import socket
import time
from typing import Any

from .base import AdapterSpec, DOMAIN_RE, guess_target_type, ok

MAX_CANDIDATES = 40
RESOLVE_BUDGET_S = 12.0
RESOLVE_TIMEOUT_S = 0.8
TLD_ROTATION = ("net", "org", "info", "io", "co", "app", "dev", "xyz", "online")
VOWEL_SWAPS = {"a": "e", "e": "a", "o": "u", "u": "o", "i": "e"}
_HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")


def generate_candidates(domain: str, limit: int = MAX_CANDIDATES) -> list[str]:
    """Ordered, de-duplicated mutation set — deterministic for a given input."""
    domain = domain.strip().lower().rstrip(".")
    if not DOMAIN_RE.match(domain):
        raise ValueError("typosquat generation requires a domain target")
    name, _, tld = domain.rpartition(".")
    if not name:
        raise ValueError("typosquat generation requires a domain target")
    out: list[str] = []

    def add(candidate: str) -> None:
        if candidate != domain and candidate not in out and len(out) < limit:
            out.append(candidate)

    # 1. TLD rotation (classic lookalike registration pattern)
    for rotated in TLD_ROTATION:
        if rotated != tld:
            add(f"{name}.{rotated}")
    # 2. adjacent transposition inside the registrable label
    head, dot, rest = name.rpartition(".")
    label = rest or name
    prefix = f"{head}{dot}" if head else ""
    for i in range(len(label) - 1):
        if label[i] != label[i + 1]:
            swapped = label[:i] + label[i + 1] + label[i] + label[i + 1 + 1:]
            add(f"{prefix}{swapped}.{tld}")
    # 3. vowel swaps
    for i, ch in enumerate(label):
        if ch in VOWEL_SWAPS:
            add(f"{prefix}{label[:i]}{VOWEL_SWAPS[ch]}{label[i+1:]}.{tld}")
    # 4. missing character (deletion)
    for i in range(min(len(label), 8)):
        add(f"{prefix}{label[:i]}{label[i+1:]}.{tld}")
    # 5. doubled character
    for i in range(min(len(label), 6)):
        add(f"{prefix}{label[:i]}{label[i]}{label[i:]}.{tld}")
    # 6. hyphenation at label boundaries
    add(f"www.{domain}")
    add(f"{prefix}{label}-online.{tld}")
    add(f"{prefix}{label}-app.{tld}")
    return out[:limit]


async def _resolve_one(host: str) -> list[str]:
    """Resolve one candidate via the system resolver (public addrs only)."""
    try:
        infos = await asyncio.wait_for(
            asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM),
            timeout=RESOLVE_TIMEOUT_S,
        )
    except (socket.gaierror, asyncio.TimeoutError, OSError):
        return []
    return sorted({item[4][0] for item in infos})[:4]


def _is_public(ip: str) -> bool:
    import ipaddress

    try:
        addr = ipaddress.ip_address(ip)
        return not (addr.is_private or addr.is_loopback or addr.is_link_local
                    or addr.is_reserved or addr.is_multicast or addr.is_unspecified)
    except ValueError:
        return False


async def run(target: str, params: dict[str, Any]) -> dict[str, Any]:
    target_type = guess_target_type(target)
    if target_type != "domain":
        raise ValueError("typosquat generation requires a domain target")
    domain = target.strip().lower().rstrip(".")
    candidates = generate_candidates(domain)
    resolve = bool(params.get("resolve", True))
    checked: list[dict[str, Any]] = []
    resolved_count = 0
    if resolve:
        deadline = time.monotonic() + RESOLVE_BUDGET_S
        for candidate in candidates:
            if time.monotonic() > deadline:
                break
            addresses = [a for a in await _resolve_one(candidate) if _is_public(a)]
            resolves = bool(addresses)
            resolved_count += int(resolves)
            checked.append({"candidate": candidate, "resolves": resolves,
                            "addresses": addresses})
    else:
        checked = [{"candidate": c, "resolves": None} for c in candidates]
    data = {
        "domain": domain,
        "generated": len(candidates),
        "resolution_enabled": resolve,
        "resolved_count": resolved_count,
        "candidates": checked,
        "note": "Defensive brand-protection generation — DNS resolution only, no connections to candidates.",
    }
    return ok(SPEC, target, target_type, data, 0.7 if resolve else 0.5)


SPEC = AdapterSpec(
    name="typosquat",
    title="Typosquat Detector",
    description="Deterministic lookalike-domain generation (transposition, vowels, TLD rotation, hyphenation) with optional DNS resolution.",
    category="passive",
    source_id="typosquat-mutations",
    provider="NEXUS-OSINT local mutation engine",
    terms="",
    entity_types=frozenset({"domain"}),
    run=run,
)
