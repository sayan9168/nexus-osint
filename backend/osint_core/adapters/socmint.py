"""SOCMINT adapter — public-profile presence sweep over whitelisted APIs.

Strictly public JSON APIs (GitHub, GitLab, Hacker News) — no private
account access, no scraping of authenticated surfaces, no robots.txt
circumvention, no biometrics or face recognition. Rate-limit responses
(403/429) are honoured and reported as degraded sources, never retried.
The target is a plain handle; the adapter never fetches arbitrary URLs.
"""
from __future__ import annotations

import re
from typing import Any

from .base import AdapterSpec, degraded, guess_target_type, ok
from .http import safe_get

HANDLE_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,38}[A-Za-z0-9])?$")
_TIMEOUT = 8.0
_MAX = 128_000


async def _github(handle: str) -> dict[str, Any]:
    r = await safe_get(
        f"https://api.github.com/users/{handle}",
        headers={"Accept": "application/vnd.github+json"},
        timeout=_TIMEOUT, max_bytes=_MAX,
    )
    if r.status_code == 404:
        return {"status": "not_found"}
    if r.status_code in (403, 429):
        return {"status": "rate_limited"}
    if r.status_code != 200:
        return {"status": "error", "http": r.status_code}
    try:
        d = r.json()
    except ValueError:
        return {"status": "error", "http": 200}
    return {"status": "found", "profile": {
        "login": d.get("login"), "name": d.get("name"), "company": d.get("company"),
        "blog": d.get("blog"), "location": d.get("location"),
        "public_repos": d.get("public_repos"), "followers": d.get("followers"),
        "created_at": d.get("created_at"), "type": d.get("type"),
    }}


async def _gitlab(handle: str) -> dict[str, Any]:
    r = await safe_get(
        f"https://gitlab.com/api/v4/users?username={handle}",
        timeout=_TIMEOUT, max_bytes=_MAX,
    )
    if r.status_code in (403, 429):
        return {"status": "rate_limited"}
    if r.status_code != 200:
        return {"status": "error", "http": r.status_code}
    try:
        rows = r.json()
    except ValueError:
        return {"status": "error", "http": 200}
    if not isinstance(rows, list) or not rows:
        return {"status": "not_found"}
    d = rows[0]
    return {"status": "found", "profile": {
        "username": d.get("username"), "name": d.get("name"),
        "bio": d.get("bio"), "location": d.get("location"),
        "state": d.get("state"), "created_at": d.get("created_at"),
    }}


async def _hackernews(handle: str) -> dict[str, Any]:
    r = await safe_get(
        f"https://hn.algolia.com/api/v1/users/{handle}",
        timeout=_TIMEOUT, max_bytes=_MAX,
    )
    if r.status_code == 404:
        return {"status": "not_found"}
    if r.status_code in (403, 429):
        return {"status": "rate_limited"}
    if r.status_code != 200:
        return {"status": "error", "http": r.status_code}
    try:
        d = r.json()
    except ValueError:
        return {"status": "error", "http": 200}
    if not d or d.get("username") is None:
        return {"status": "not_found"}
    return {"status": "found", "profile": {
        "username": d.get("username"), "karma": d.get("karma"),
        "created_at": d.get("created_at"),
    }}


_PLATFORMS = (("github", _github), ("gitlab", _gitlab), ("hackernews", _hackernews))


async def run(target: str, params: dict[str, Any]) -> dict[str, Any]:
    target_type = guess_target_type(target)
    if target_type != "username":
        raise ValueError("socmint supports username/handle targets only")
    handle = target.strip()
    if not HANDLE_RE.match(handle):
        raise ValueError(
            "invalid handle — letters, digits, dot, underscore and hyphen only (max 40 chars)"
        )
    results: dict[str, Any] = {}
    for name, fetch in _PLATFORMS:
        try:
            results[name] = await fetch(handle)
        except Exception:  # noqa: BLE001 — provider failures degrade, never raise
            results[name] = {"status": "error"}
    statuses = [r.get("status") for r in results.values()]
    found = any(r.get("status") == "found" for r in results.values())
    ok_sources = sum(1 for s in statuses if s in {"found", "not_found"})
    degraded_sources = sorted(
        n for n, r in results.items() if r.get("status") in {"rate_limited", "error"}
    )
    data = {"handle": handle, "found": found, "platforms": results,
            "sources_ok": ok_sources, "degraded_sources": degraded_sources,
            "note": "Public API profile metadata only — no account access, no scraping."}
    if ok_sources == 0:
        return degraded(SPEC, target, target_type,
                        "all profile providers unavailable (rate limited or error)")
    return ok(SPEC, target, target_type, data, 0.65)


SPEC = AdapterSpec(
    name="socmint",
    title="SOCMINT (public APIs)",
    description="Public-profile presence sweep for a handle across GitHub, GitLab and Hacker News public APIs.",
    category="passive",
    source_id="socmint-public-apis",
    provider="GitHub / GitLab / Hacker News public APIs",
    terms="https://docs.github.com/site-policy/github-terms/github-terms-of-service",
    entity_types=frozenset({"username"}),
    run=run,
)
