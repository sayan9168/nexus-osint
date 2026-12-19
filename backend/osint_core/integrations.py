"""External integrations (Phase 8): MISP export, TheHive export, Elastic index.

All three follow the Phase-5 adapter discipline:

* **Env-gated** — each integration activates only when its base URL is
  configured (`MISP_URL` / `THEHIVE_URL` / `ELASTIC_URL`). Unconfigured →
  HTTP 200 ``{"status": "degraded", reason}`` and **no data leaves**.
* **SSRF-preflighted** — the target URL goes through
  `adapters.http.safe_post` (public addresses only, redirects
  re-preflighted, bounded response).
* **Audited** — every export attempt (configured or not, success or
  failure) writes an `integration.export` audit event with the outcome.
* **Read-only w.r.t. case data** — exports never mutate cases/evidence;
  they transform stored, provenance-bearing rows into the target schema.

Payload builders are pure functions so their shapes can be asserted
without any network access.
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from config import get_settings
from osint_core.adapters.http import SafeFetchError, safe_post
from osint_core.audit import record

KINDS = ("misp", "thehive", "elastic")
EXPORT_TIMEOUT_S = 20.0

# entity_type → (MISP attribute type, TheHive observable type)
_MISP_TYPES = {
    "domain": "domain", "ip": "ip-dst", "url": "url",
    "email": "email-src", "username": "text",
}
_HIVE_TYPES = {
    "domain": "domain", "ip": "ip", "url": "url",
    "email": "email", "username": "username",
}


def availability() -> dict[str, dict[str, Any]]:
    """Per-integration configured state (safe to expose to authenticated users)."""
    settings = get_settings()
    out: dict[str, dict[str, Any]] = {}
    for kind, url_var, key_var in (
        ("misp", "MISP_URL", "MISP_API_KEY"),
        ("thehive", "THEHIVE_URL", "THEHIVE_API_KEY"),
        ("elastic", "ELASTIC_URL", "ELASTIC_API_KEY"),
    ):
        url = getattr(settings, url_var, "")
        out[kind] = {
            "configured": bool(url),
            "url_set": bool(url),
            "key_set": bool(getattr(settings, key_var, "")),
            "reason": None if url else f"{url_var} not configured — export degrades to a no-op",
        }
    return out


def _case_bundle(case_id: str) -> dict[str, Any] | None:
    from osint_core.cases import store
    from osint_core.persistence import db

    case = store.get(case_id)
    if case is None:
        return None
    entities = db.execute(
        "SELECT entity_type,canonical FROM entities WHERE case_id=? "
        "ORDER BY last_seen DESC LIMIT 500", (case_id,))
    evidence = db.execute(
        "SELECT source,target,confidence,observed_at,provenance_hash FROM evidence "
        "WHERE case_id=? ORDER BY observed_at DESC LIMIT 500", (case_id,))
    return {
        "case": case,
        "entities": [dict(r) for r in entities],
        "evidence": [dict(r) for r in evidence],
    }


# ── payload builders (pure) ──────────────────────────────────────────────────

def build_misp_event(bundle: dict[str, Any]) -> dict[str, Any]:
    case = bundle["case"]
    attributes = []
    for entity in bundle["entities"]:
        misp_type = _MISP_TYPES.get(entity["entity_type"])
        if misp_type is None:
            continue
        attributes.append({
            "type": misp_type, "category": "Network activity",
            "value": entity["canonical"], "to_ids": False,
            "comment": f"NEXUS-OSINT case {case.id}",
        })
    for row in bundle["evidence"]:
        attributes.append({
            "type": "text", "category": "External analysis",
            "value": f"{row['source']} → {row['target']} "
                     f"(confidence {row['confidence']:.2f})",
            "to_ids": False, "comment": row["provenance_hash"][:32],
        })
    return {
        "Event": {
            "info": f"NEXUS-OSINT — {case.name} [{case.id}]",
            "date": time.strftime("%Y-%m-%d", time.gmtime()),
            "threat_level_id": "2",
            "distribution": "0",  # your organisation only
            "Tag": [{"name": "nexus-osint:export"},
                    {"name": f"nexus-osint:status:{case.status}"}],
            "Attribute": attributes[:600],
            "Galaxy": [],
            "Object": [],
        }
    }


def build_thehive_case(bundle: dict[str, Any]) -> dict[str, Any]:
    case = bundle["case"]
    observables = []
    for entity in bundle["entities"]:
        hive_type = _HIVE_TYPES.get(entity["entity_type"])
        if hive_type is None:
            continue
        observables.append({
            "type": hive_type, "value": entity["canonical"],
            "tags": ["nexus-osint", f"case:{case.id}"],
            "sighted": True, "ioc": True,
        })
    description = (case.description or "") + "\n\n" + "\n".join(
        f"- [{r['source']}] {r['target']} (confidence {r['confidence']:.2f})"
        for r in bundle["evidence"][:50])
    return {
        "title": f"NEXUS-OSINT — {case.name}",
        "description": description[:9_000],
        "tags": ["nexus-osint", f"case:{case.id}"],
        "severity": 2, "tlp": 2, "pap": 2,
        "status": "New",
        "observables": observables[:300],
    }


def build_es_documents(bundle: dict[str, Any], index: str = "nexus-osint-evidence") -> str:
    """Elasticsearch _bulk body (one NDJSON line per evidence row)."""
    lines = []
    for row in bundle["evidence"]:
        doc_id = hashlib.sha256(
            f"{row['provenance_hash']}:{row['observed_at']}".encode()).hexdigest()[:32]
        lines.append(json.dumps({"index": {"_index": index, "_id": doc_id}}))
        lines.append(json.dumps({
            "case_id": bundle["case"].id, "case_name": bundle["case"].name,
            "source": row["source"], "target": row["target"],
            "confidence": row["confidence"], "observed_at": row["observed_at"],
            "provenance_hash": row["provenance_hash"],
            "@timestamp": row["observed_at"],
        }, sort_keys=True))
    return "\n".join(lines) + ("\n" if lines else "")


# ── delivery ─────────────────────────────────────────────────────────────────

def _auth_headers(kind: str, settings: Any) -> dict[str, str]:
    if kind == "misp":
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if settings.MISP_API_KEY:
            headers["Authorization"] = settings.MISP_API_KEY
        return headers
    if kind == "thehive":
        headers = {"Content-Type": "application/json"}
        if settings.THEHIVE_API_KEY:
            headers["Authorization"] = f"Bearer {settings.THEHIVE_API_KEY}"
        return headers
    headers = {"Content-Type": "application/x-ndjson"}
    if settings.ELASTIC_API_KEY:
        headers["Authorization"] = f"ApiKey {settings.ELASTIC_API_KEY}"
    return headers


async def export(kind: str, case_id: str, actor: str) -> dict[str, Any]:
    """Export/index a case to ``kind``. Always audited; never raises."""
    if kind not in KINDS:
        raise LookupError(f"unknown integration '{kind}'")
    settings = get_settings()
    url = {"misp": settings.MISP_URL, "thehive": settings.THEHIVE_URL,
           "elastic": settings.ELASTIC_URL}[kind]
    if not url:
        result = {"kind": kind, "case_id": case_id, "status": "degraded",
                  "reason": f"{kind.upper()}_URL not configured — no data sent"}
        record("integration.export", actor, case_id,
               {"kind": kind, "status": "degraded"})
        return result

    bundle = _case_bundle(case_id)
    if bundle is None:
        raise LookupError("Case not found")

    if kind == "misp":
        target = url.rstrip("/") + "/events/add"
        payload: Any = build_misp_event(bundle)
        content = None
    elif kind == "thehive":
        target = url.rstrip("/") + "/case"
        payload = build_thehive_case(bundle)
        content = None
    else:
        target = url.rstrip("/") + "/_bulk"
        payload = None
        content = build_es_documents(bundle).encode()

    try:
        response = await safe_post(
            target, json=payload, content=content,
            headers=_auth_headers(kind, settings),
            timeout=EXPORT_TIMEOUT_S, max_bytes=8_192,
        )
    except SafeFetchError as exc:
        result = {"kind": kind, "case_id": case_id, "status": "error",
                  "reason": str(exc)}
        record("integration.export", actor, case_id,
               {"kind": kind, "status": "blocked", "reason": str(exc)})
        return result

    ok = 200 <= response.status_code < 300
    result = {"kind": kind, "case_id": case_id,
              "status": "ok" if ok else "error",
              "http_status": response.status_code}
    if not ok:
        result["reason"] = f"target returned HTTP {response.status_code}"
    record("integration.export", actor, case_id,
           {"kind": kind, "status": result["status"],
            "http_status": response.status_code})
    return result
