"""Entity extraction from collected evidence (feeds the pub/sub pipeline)."""
from __future__ import annotations

import ipaddress
import re
from typing import Any

from osint_core.models import Evidence

_DOMAIN_RE = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$", re.IGNORECASE
)
_EMAIL_RE = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$", re.IGNORECASE)


def normalize_entity(entity_type: str, value: str) -> str | None:
    """Normalize an entity candidate; return None when it is not valid."""
    value = (value or "").strip().rstrip(".").lower()
    if not value or len(value) > 253:
        return None
    if entity_type == "domain":
        value = value.removeprefix("*.")
        return value if _DOMAIN_RE.match(value) else None
    if entity_type == "ip":
        try:
            addr = ipaddress.ip_address(value)
        except ValueError:
            return None
        return value if addr.version in (4, 6) else None
    if entity_type == "email":
        return value if _EMAIL_RE.match(value) else None
    if entity_type == "url":
        return value if value.startswith(("http://", "https://")) else None
    if entity_type == "username":
        return value if re.fullmatch(r"[a-z0-9_.-]{1,64}", value) else None
    return None


def _push(found: dict[tuple[str, str], None], entity_type: str, raw: Any) -> None:
    if not isinstance(raw, str):
        return
    normalized = normalize_entity(entity_type, raw)
    if normalized:
        found[(entity_type, normalized)] = None


def extract_entities(evidence: list[Evidence]) -> list[tuple[str, str]]:
    """Pull (entity_type, value) pairs out of evidence payloads, deduplicated."""
    found: dict[tuple[str, str], None] = {}
    for item in evidence:
        data = item.data if isinstance(item.data, dict) else {}
        # typed hints written by collectors
        _push(found, "domain", data.get("domain"))
        _push(found, "ip", data.get("ip"))
        _push(found, "url", data.get("final_url"))
        hostname = data.get("hostname")
        if isinstance(hostname, str) and hostname:
            _push(found, "domain", hostname)
        addresses = data.get("addresses")
        if isinstance(addresses, list):
            for address in addresses:
                _push(found, "ip", address)
        names = data.get("names")
        if isinstance(names, list):
            for name in names:
                if isinstance(name, dict):
                    name = name.get("name")
                _push(found, "domain", name)
        # the observation target itself, typed by its evidence source
        if item.source in {"http-head", "url-preflight", "tls"}:
            _push(found, "url", item.target)
        elif "@" in item.target:
            _push(found, "email", item.target)
        elif item.source in {"system-dns", "rdap.org", "dns-rdap", "crt.sh"}:
            _push(found, "domain", item.target)
        elif item.source in {"reverse-dns", "scope"}:
            _push(found, "ip", item.target)
    return list(found)
