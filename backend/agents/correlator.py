"""Correlation predicates evaluated by the Correlator agent (Phase 2.1).

Rules in playbooks reference predicates **by name** — there is no dynamic code
execution. Each predicate receives the run context and returns zero or more
findings as plain dicts.
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field
from typing import Any

from osint_core.models import Evidence

from .playbooks import Playbook


@dataclass
class FindingContext:
    playbook: Playbook
    evidence: list[Evidence] = field(default_factory=list)
    entities: list[tuple[str, str]] = field(default_factory=list)  # (type, value)
    params: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # rules see the playbook's params unless the caller overrides them
        if not self.params:
            self.params = dict(self.playbook.params)


def _finding(rule: str, severity: str, confidence: float, detail: str,
             entities: list[str] | None = None, evidence_ids: list[str] | None = None) -> dict[str, Any]:
    return {
        "rule": rule,
        "severity": severity,
        "confidence": max(0.0, min(1.0, confidence)),
        "detail": detail,
        "entities": entities or [],
        "evidence_ids": evidence_ids or [],
    }


def _levenshtein(a: str, b: str, cap: int = 64) -> int:
    a, b = a[:cap], b[:cap]
    if a == b:
        return 0
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def predicate_missing_security_headers(ctx: FindingContext) -> list[dict]:
    findings = []
    for item in ctx.evidence:
        if item.source != "http-head" or "error" in item.data:
            continue
        headers = item.data.get("security_headers") or {}
        missing = [k for k, present in headers.items() if not present and k in {
            "strict_transport_security", "content_security_policy",
        }]
        if missing:
            findings.append(_finding(
                "missing_security_headers", "medium", 0.7,
                f"{item.target} missing security headers: {', '.join(missing)}",
                entities=[item.target], evidence_ids=[item.id],
            ))
    return findings


def predicate_private_ip_exposure(ctx: FindingContext) -> list[dict]:
    findings = []
    for entity_type, value in ctx.entities:
        if entity_type != "ip":
            continue
        try:
            addr = ipaddress.ip_address(value)
        except ValueError:
            continue
        if not addr.is_global:
            findings.append(_finding(
                "private_ip_exposure", "high", 0.9,
                f"non-public address observed: {value}",
                entities=[value],
            ))
    for item in ctx.evidence:
        data = item.data if isinstance(item.data, dict) else {}
        if data.get("public_routable") is False or data.get("blocked") is True:
            findings.append(_finding(
                "private_ip_exposure", "high", 0.85,
                f"scope guard flagged {item.target}: {data.get('reason') or 'non-public target'}",
                entities=[item.target], evidence_ids=[item.id],
            ))
    return findings


def predicate_subdomain_expansion(ctx: FindingContext) -> list[dict]:
    findings = []
    threshold = int(ctx.params.get("subdomain_threshold", "10"))
    for item in ctx.evidence:
        if item.source != "crt.sh":
            continue
        count = int(item.data.get("count") or 0)
        if count >= threshold:
            findings.append(_finding(
                "subdomain_expansion", "info", 0.75,
                f"{item.target} exposes {count} certificate names (>= {threshold})",
                entities=[item.target], evidence_ids=[item.id],
            ))
    return findings


def predicate_lookalike_domain(ctx: FindingContext) -> list[dict]:
    brand = (ctx.params.get("brand") or "").lower().strip().rstrip(".")
    if not brand:
        return []
    root = brand.split(".")[0]
    findings = []
    for entity_type, value in ctx.entities:
        if entity_type != "domain" or value == brand:
            continue
        candidate = value.split(".")[0]
        if candidate == root:
            continue  # same registered name under another suffix is handled below
        distance = _levenshtein(candidate, root)
        if 0 < distance <= 2 and abs(len(candidate) - len(root)) <= 2:
            findings.append(_finding(
                "lookalike_domain", "high", 0.8,
                f"'{value}' is an edit-distance-{distance} lookalike of brand '{brand}'",
                entities=[value],
            ))
        elif candidate != root and value.split(".")[-1] != brand.split(".")[-1] and _levenshtein(value, brand) <= 3:
            findings.append(_finding(
                "lookalike_domain", "medium", 0.6,
                f"'{value}' resembles brand domain '{brand}'",
                entities=[value],
            ))
    return findings


def predicate_collection_errors(ctx: FindingContext) -> list[dict]:
    failed = [item for item in ctx.evidence
              if isinstance(item.data, dict) and ("error" in item.data or item.confidence < 0.5)]
    if not failed:
        return []
    sources = sorted({item.source for item in failed})
    return [_finding(
        "collection_errors", "info", 0.5,
        f"{len(failed)} observation(s) degraded or failed ({', '.join(sources[:6])})",
        evidence_ids=[item.id for item in failed[:20]],
    )]


PREDICATES = {
    "missing_security_headers": predicate_missing_security_headers,
    "private_ip_exposure": predicate_private_ip_exposure,
    "subdomain_expansion": predicate_subdomain_expansion,
    "lookalike_domain": predicate_lookalike_domain,
    "collection_errors": predicate_collection_errors,
}


def predicate_names() -> set[str]:
    return set(PREDICATES)


def evaluate_rules(ctx: FindingContext) -> list[dict]:
    """Run every correlation rule of the playbook against the context."""
    findings: list[dict] = []
    for rule in ctx.playbook.correlation_rules:
        predicate = PREDICATES.get(rule.predicate)
        if predicate is None:
            continue  # validated at load time; belt-and-braces here
        for found in predicate(ctx):
            found["predicate"] = found["rule"]
            found["rule"] = rule.name
            found["severity"] = rule.severity
            found["confidence"] = round(rule.confidence * found["confidence"], 4)
            findings.append(found)
    return findings
