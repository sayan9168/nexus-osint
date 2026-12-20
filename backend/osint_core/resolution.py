"""Deterministic entity canonicalization and resolution (Phase 3.2).

Resolution is strictly *canonicalization-based*: two observations resolve to
the same entity when their canonical forms are byte-identical within a type.
There is no fuzzy matching, no probabilistic merging and no cross-user
profiling — aliases are recorded, never discarded.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Any
from urllib.parse import urlparse, urlunparse

_DOMAIN_RE = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$", re.IGNORECASE
)
_EMAIL_RE = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$", re.IGNORECASE)
_USERNAME_RE = re.compile(r"^[a-z0-9_.-]{1,64}$")

ENTITY_TYPES = ("domain", "ip", "url", "email", "username")


def canonicalize(entity_type: str, value: str) -> str | None:
    """Return the canonical form of an entity value, or None when invalid.

    * domain  — lowercase, trailing dots and ``*.`` wildcards stripped,
      internationalized names converted to punycode (IDNA).
    * ip      — canonical text form (IPv6 compressed and lowercased).
    * url     — scheme/host lowercased, default ports and fragments dropped,
      empty path normalized to ``/`` (path case is preserved — it is
      significant on most servers).
    * email   — whole address lowercased (the local part is compared
      case-insensitively for correlation purposes only).
    * username— leading ``@`` stripped, lowercased.
    """
    if not isinstance(value, str):
        return None
    entity_type = (entity_type or "").strip().lower()
    if entity_type not in ENTITY_TYPES:
        return None
    raw = value.strip()
    if not raw or len(raw) > 2048:
        return None

    if entity_type == "domain":
        domain = raw.rstrip(".").lower().removeprefix("*.")
        if not domain or len(domain) > 253:
            return None
        try:
            domain = domain.encode("idna").decode("ascii")
        except UnicodeError:
            return None
        return domain if _DOMAIN_RE.match(domain) else None

    if entity_type == "ip":
        try:
            return str(ipaddress.ip_address(raw))
        except ValueError:
            return None

    if entity_type == "email":
        address = raw.lower()
        return address if _EMAIL_RE.match(address) else None

    if entity_type == "username":
        handle = raw.lstrip("@").lower()
        return handle if _USERNAME_RE.match(handle) else None

    # url
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    scheme = parsed.scheme.lower()
    try:
        host = parsed.hostname.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is not None and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host}:{port}"
    else:
        netloc = host
    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    # fragments never identify a resource server-side; query strings are kept
    # verbatim because ordering/duplicates can change the response.
    return urlunparse((scheme, netloc, path, "", parsed.query, ""))


def resolve_entities(items: list[dict[str, Any]]) -> dict:
    """Cluster entity observations by canonical form.

    ``items`` is a list of ``{"type": ..., "value": ..."}`` dicts (extra keys
    are ignored). Returns clusters with their alias sets plus an ``invalid``
    list for values that could not be canonicalized.
    """
    clusters: dict[tuple[str, str], dict[str, Any]] = {}
    invalid: list[dict[str, str]] = []
    total = 0
    for item in items:
        total += 1
        if not isinstance(item, dict):
            invalid.append({"type": "", "value": str(item)[:200], "reason": "not an object"})
            continue
        entity_type = str(item.get("type", "")).lower()
        value = item.get("value")
        canonical = canonicalize(entity_type, value if isinstance(value, str) else "")
        if canonical is None:
            invalid.append({"type": entity_type, "value": str(value)[:200], "reason": "unparseable"})
            continue
        key = (entity_type, canonical)
        cluster = clusters.setdefault(
            key, {"type": entity_type, "canonical": canonical, "aliases": set(), "observations": 0}
        )
        cluster["aliases"].add(str(value).strip())
        cluster["observations"] += 1

    resolved = []
    for (_, _), cluster in sorted(clusters.items()):
        resolved.append({
            "type": cluster["type"],
            "canonical": cluster["canonical"],
            "aliases": sorted(cluster["aliases"]),
            "observations": cluster["observations"],
        })
    valid = total - len(invalid)
    return {
        "model": "entity-resolution-v1",
        "clusters": resolved,
        "counts": {
            "input": total,
            "clusters": len(resolved),
            "invalid": len(invalid),
            "collapsed": max(0, valid - len(resolved)),
        },
        "invalid": invalid,
        "note": "Resolution is deterministic canonicalization only — aliases are "
                "recorded, never discarded, and distinct types are never merged.",
    }
