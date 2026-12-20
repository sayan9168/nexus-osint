"""Correlation predicates evaluated by the Correlator agent (Phase 2.1/3.1).

Rules in playbooks reference predicates **by name** — there is no dynamic code
execution. Each predicate receives the run context and returns zero or more
findings as plain dicts. The library ships 18 named predicates; the YAML rule
library in ``agents/rules/`` composes them into severity/confidence-tuned
rules with optional per-rule params.
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from osint_core.models import Evidence

from .extraction import extract_entities
from .playbooks import Playbook


@dataclass
class FindingContext:
    playbook: Playbook
    evidence: list[Evidence] = field(default_factory=list)
    entities: list[tuple[str, str]] = field(default_factory=list)  # (type, value)
    params: dict[str, str] = field(default_factory=dict)
    target: str = ""          # run root target (for brand/root derivation)
    target_type: str = ""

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


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _root_domain(ctx: FindingContext) -> str:
    """Brand/root domain for brand-style predicates: params.brand, else the
    run's own domain/url target."""
    brand = (ctx.params.get("brand") or "").lower().strip().rstrip(".")
    if brand:
        return brand
    if ctx.target_type == "domain":
        return ctx.target.lower().rstrip(".")
    if ctx.target_type == "url":
        try:
            return (urlparse(ctx.target).hostname or "").lower()
        except ValueError:
            return ""
    return ""


def _entity_source_map(ctx: FindingContext) -> dict[tuple[str, str], set[str]]:
    """Map each extracted entity to the distinct sources that observed it."""
    mapping: dict[tuple[str, str], set[str]] = {}
    for item in ctx.evidence:
        for entity in extract_entities([item]):
            mapping.setdefault(entity, set()).add(item.source)
    return mapping


# ── Phase 2 predicates ───────────────────────────────────────────────────────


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


# ── Phase 3 predicates ───────────────────────────────────────────────────────


def predicate_stale_observation(ctx: FindingContext) -> list[dict]:
    """Observations older than ``max_age_days`` (rule param, default 30)."""
    max_age = float(ctx.params.get("max_age_days", "30"))
    now = _utcnow()
    findings = []
    for item in ctx.evidence:
        observed = item.observed_at
        if observed.tzinfo is None:
            observed = observed.replace(tzinfo=timezone.utc)
        age = (now - observed).total_seconds() / 86400.0
        if age > max_age:
            findings.append(_finding(
                "stale_observation", "info", 0.45,
                f"{item.source} observation of {item.target} is {age:.0f} days old (> {max_age:g})",
                entities=[item.target], evidence_ids=[item.id],
            ))
    return findings


def predicate_corroborated_entity(ctx: FindingContext) -> list[dict]:
    """Entities observed by at least ``min_sources`` independent sources."""
    min_sources = int(ctx.params.get("min_sources", "2"))
    findings = []
    for (entity_type, value), sources in sorted(_entity_source_map(ctx).items()):
        if len(sources) >= min_sources:
            findings.append(_finding(
                "corroborated_entity", "info", 0.7,
                f"{entity_type}:{value} corroborated by {len(sources)} sources "
                f"({', '.join(sorted(sources)[:5])})",
                entities=[value],
            ))
    return findings


def predicate_single_source_entity(ctx: FindingContext) -> list[dict]:
    """Uncorroborated entities — only emitted when a rule opts in via the
    ``warn_single_source`` param (single-source facts are common, so the
    default is silence)."""
    if str(ctx.params.get("warn_single_source", "")).lower() not in {"1", "true", "yes"}:
        return []
    findings = []
    for (entity_type, value), sources in sorted(_entity_source_map(ctx).items()):
        if len(sources) == 1:
            findings.append(_finding(
                "single_source_entity", "info", 0.4,
                f"{entity_type}:{value} rests on a single source ({next(iter(sources))})",
                entities=[value],
            ))
    return findings


def predicate_conflicting_addresses(ctx: FindingContext) -> list[dict]:
    """The same domain observed resolving to different address sets."""
    variants: dict[str, set[tuple[str, ...]]] = {}
    for item in ctx.evidence:
        if item.source != "system-dns":
            continue
        addresses = item.data.get("addresses") if isinstance(item.data, dict) else None
        if isinstance(addresses, list) and addresses:
            variants.setdefault(item.target, set()).add(tuple(sorted(str(a) for a in addresses)))
    findings = []
    for target, sets in sorted(variants.items()):
        if len(sets) > 1:
            findings.append(_finding(
                "conflicting_addresses", "medium", 0.7,
                f"{target} resolved to {len(sets)} distinct address sets across observations",
                entities=[target],
            ))
    return findings


def predicate_email_domain_mismatch(ctx: FindingContext) -> list[dict]:
    """Email entities whose domain differs from the investigated root domain."""
    root = _root_domain(ctx)
    if not root:
        return []
    findings = []
    for entity_type, value in ctx.entities:
        if entity_type != "email":
            continue
        domain = value.rsplit("@", 1)[-1]
        if domain != root and not domain.endswith("." + root):
            findings.append(_finding(
                "email_domain_mismatch", "high", 0.75,
                f"email domain '{domain}' differs from investigated domain '{root}'",
                entities=[value],
            ))
    return findings


def predicate_cross_domain_redirect(ctx: FindingContext) -> list[dict]:
    """HTTP observations that redirect to a different host."""
    findings = []
    for item in ctx.evidence:
        if item.source != "http-head":
            continue
        final = item.data.get("final_url") if isinstance(item.data, dict) else None
        if not isinstance(final, str) or not final:
            continue
        try:
            source_host = urlparse(item.target).hostname
            final_host = urlparse(final).hostname
        except ValueError:
            continue
        if source_host and final_host and source_host.lower() != final_host.lower():
            findings.append(_finding(
                "cross_domain_redirect", "medium", 0.7,
                f"redirect from {source_host} to {final_host}",
                entities=[final_host], evidence_ids=[item.id],
            ))
    return findings


def predicate_insecure_scheme(ctx: FindingContext) -> list[dict]:
    """Plaintext HTTP observations."""
    findings = []
    for item in ctx.evidence:
        if item.source != "http-head":
            continue
        data = item.data if isinstance(item.data, dict) else {}
        if item.target.lower().startswith("http://") or data.get("https") is False:
            findings.append(_finding(
                "insecure_scheme", "medium", 0.65,
                f"plaintext HTTP observation for {item.target}",
                entities=[item.target], evidence_ids=[item.id],
            ))
    return findings


def predicate_email_auth_gaps(ctx: FindingContext) -> list[dict]:
    """SPF/DMARC coverage gaps and permissive SPF records (DNS TXT)."""
    findings = []
    for item in ctx.evidence:
        if item.source not in {"dns-rdap", "dns"}:
            continue
        records = item.data.get("records") if isinstance(item.data, dict) else None
        if not isinstance(records, dict):
            continue
        txts = [t for t in records.get("TXT", []) if isinstance(t, str)]
        spf = next((t for t in txts if t.lstrip().lower().startswith("v=spf1")), None)
        dmarc = any(t.lstrip().lower().startswith("v=dmarc1") for t in txts)
        if spf is None:
            findings.append(_finding(
                "email_auth_gaps", "info", 0.6,
                f"no SPF record published for {item.target}",
                entities=[item.target], evidence_ids=[item.id],
            ))
        elif re.search(r"\+all\b", spf):
            findings.append(_finding(
                "email_auth_gaps", "high", 0.8,
                f"permissive SPF '+all' on {item.target}",
                entities=[item.target], evidence_ids=[item.id],
            ))
        if not dmarc:
            findings.append(_finding(
                "email_auth_gaps", "info", 0.55,
                f"no DMARC record published for {item.target}",
                entities=[item.target], evidence_ids=[item.id],
            ))
    return findings


def predicate_new_registration(ctx: FindingContext) -> list[dict]:
    """Domains registered within ``registration_max_age_days`` (default 60)."""
    max_age = float(ctx.params.get("registration_max_age_days", "60"))
    now = _utcnow()
    findings = []
    for item in ctx.evidence:
        if item.source not in {"dns-rdap", "rdap.org"}:
            continue
        rdap = item.data.get("rdap") if isinstance(item.data, dict) else None
        if not isinstance(rdap, dict):
            continue
        for event in rdap.get("events") or []:
            if not isinstance(event, dict) or event.get("eventAction") != "registration":
                continue
            try:
                registered = datetime.fromisoformat(str(event.get("eventDate", "")).replace("Z", "+00:00"))
            except ValueError:
                continue
            if registered.tzinfo is None:
                registered = registered.replace(tzinfo=timezone.utc)
            age = (now - registered).total_seconds() / 86400.0
            if 0 <= age <= max_age:
                findings.append(_finding(
                    "new_registration", "medium", 0.75,
                    f"{item.target} registered {age:.0f} days ago (<= {max_age:g})",
                    entities=[item.target], evidence_ids=[item.id],
                ))
            break
    return findings


def predicate_tls_expiry(ctx: FindingContext) -> list[dict]:
    """Expired certificates and certificates expiring within ``tls_soon_days``."""
    soon = float(ctx.params.get("tls_soon_days", "14"))
    now = _utcnow()
    findings = []
    for item in ctx.evidence:
        if item.source != "tls":
            continue
        not_after = item.data.get("not_after") if isinstance(item.data, dict) else None
        if not not_after:
            continue
        try:
            expires = datetime.strptime(str(not_after), "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        days = (expires - now).total_seconds() / 86400.0
        if days < 0:
            findings.append(_finding(
                "tls_expiry", "high", 0.85,
                f"certificate for {item.target} expired {-days:.0f} days ago",
                entities=[item.target], evidence_ids=[item.id],
            ))
        elif days <= soon:
            findings.append(_finding(
                "tls_expiry", "medium", 0.7,
                f"certificate for {item.target} expires in {days:.0f} days",
                entities=[item.target], evidence_ids=[item.id],
            ))
    return findings


def predicate_weak_tls(ctx: FindingContext) -> list[dict]:
    """TLS versions older than 1.2."""
    findings = []
    for item in ctx.evidence:
        if item.source != "tls":
            continue
        version = item.data.get("version") if isinstance(item.data, dict) else None
        if isinstance(version, str) and version and version not in {"TLSv1.2", "TLSv1.3"}:
            findings.append(_finding(
                "weak_tls", "high", 0.8,
                f"outdated TLS version {version} on {item.target}",
                entities=[item.target], evidence_ids=[item.id],
            ))
    return findings


def predicate_lookalike_username(ctx: FindingContext) -> list[dict]:
    """Username handles at edit distance ≤ 2 from the brand root name."""
    brand = _root_domain(ctx)
    if not brand:
        return []
    root = brand.split(".")[0]
    if len(root) < 4:
        return []
    findings = []
    for entity_type, value in ctx.entities:
        if entity_type != "username" or value == root or len(value) < 5:
            continue
        distance = _levenshtein(value, root)
        if 0 < distance <= 2 and abs(len(value) - len(root)) <= 2:
            findings.append(_finding(
                "lookalike_username", "medium", 0.65,
                f"username '{value}' is an edit-distance-{distance} lookalike of '{root}'",
                entities=[value],
            ))
    return findings


def predicate_evidence_gap(ctx: FindingContext) -> list[dict]:
    """Playbook-expected sources that produced no observations.

    The expected list comes from the *rule's* params (``expected_sources``,
    comma separated), demonstrating per-rule param overrides.
    """
    expected = [s.strip() for s in str(ctx.params.get("expected_sources", "")).split(",") if s.strip()]
    if not expected:
        return []
    present = {item.source for item in ctx.evidence}
    missing = [s for s in expected if s not in present]
    if missing:
        return [_finding(
            "evidence_gap", "info", 0.5,
            f"coverage gap: no observations from {', '.join(missing)}",
        )]
    return []


PREDICATES = {
    # Phase 2
    "missing_security_headers": predicate_missing_security_headers,
    "private_ip_exposure": predicate_private_ip_exposure,
    "subdomain_expansion": predicate_subdomain_expansion,
    "lookalike_domain": predicate_lookalike_domain,
    "collection_errors": predicate_collection_errors,
    # Phase 3
    "stale_observation": predicate_stale_observation,
    "corroborated_entity": predicate_corroborated_entity,
    "single_source_entity": predicate_single_source_entity,
    "conflicting_addresses": predicate_conflicting_addresses,
    "email_domain_mismatch": predicate_email_domain_mismatch,
    "cross_domain_redirect": predicate_cross_domain_redirect,
    "insecure_scheme": predicate_insecure_scheme,
    "email_auth_gaps": predicate_email_auth_gaps,
    "new_registration": predicate_new_registration,
    "tls_expiry": predicate_tls_expiry,
    "weak_tls": predicate_weak_tls,
    "lookalike_username": predicate_lookalike_username,
    "evidence_gap": predicate_evidence_gap,
}


def predicate_names() -> set[str]:
    return set(PREDICATES)


def evaluate_rules(ctx: FindingContext) -> list[dict]:
    """Run every correlation rule of the playbook against the context.

    Per-rule ``params`` override playbook params for that rule only.
    """
    findings: list[dict] = []
    for rule in ctx.playbook.correlation_rules:
        predicate = PREDICATES.get(rule.predicate)
        if predicate is None:
            continue  # validated at load time; belt-and-braces here
        params = dict(ctx.params)
        if rule.params:
            params.update(rule.params)
        rule_ctx = FindingContext(
            playbook=ctx.playbook, evidence=ctx.evidence, entities=ctx.entities,
            params=params, target=ctx.target, target_type=ctx.target_type,
        )
        for found in predicate(rule_ctx):
            found["predicate"] = found["rule"]
            found["rule"] = rule.name
            found["severity"] = rule.severity
            found["confidence"] = round(rule.confidence * found["confidence"], 4)
            findings.append(found)
    return findings
