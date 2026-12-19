"""Deterministic, explainable confidence scoring for OSINT evidence."""
from __future__ import annotations

from collections.abc import Mapping

from .models import Evidence

# Average trust per public source; unknown sources get a conservative default.
# Shared by the Analyst agent, identity correlation and the scoring explain API.
SOURCE_TRUST: dict[str, float] = {
    "system-dns": 0.9,
    "rdap.org": 0.95,
    "dns-rdap": 0.9,
    "crt.sh": 0.9,
    "tls": 0.85,
    "http-head": 0.75,
    "url-preflight": 0.7,
    "reverse-dns": 0.8,
    "validator": 0.6,
    "scope": 0.9,
    "whois": 0.8,
}
DEFAULT_TRUST = 0.5


def clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def level_for_score(score: float) -> str:
    """Map a bounded confidence score to a level label."""
    value = clamp01(score)
    if value >= 0.8:
        return "high"
    if value >= 0.5:
        return "medium"
    if value >= 0.25:
        return "low"
    return "minimal"


def confidence_breakdown(
    base: float,
    source_trust: float = DEFAULT_TRUST,
    corroborating_sources: int = 1,
    age_days: float = 0.0,
    hitl_delta: float = 0.0,
) -> dict:
    """Multi-factor confidence model (Phase 3.4), fully bounded to [0, 1].

        score = clamp01( base × (0.5 + 0.5·trust)
                              × corroboration × recency + hitl_delta )

    * ``base``               — rule/evidence strength before modifiers.
    * ``source_trust``       — average trust of the contributing sources.
    * ``corroboration``      — independent sources observing the same thing
                               (×1.00 / ×1.15 / ×1.30 / ×1.45 for 1–4+).
    * ``age_days``           — recency factor: 1.0 within 7 days, decaying
                               linearly to a ×0.70 floor by ~97 days.
    * ``hitl_delta``         — bounded analyst feedback adjustment
                               (the same +0.15/−0.30 rules as evidence verify).
    """
    base_c = clamp01(base)
    trust = clamp01(source_trust)
    sources = max(1, int(corroborating_sources))
    corroboration = 1.0 + 0.15 * (min(sources, 4) - 1)
    age = max(0.0, float(age_days))
    recency = 1.0 if age <= 7.0 else max(0.7, 1.0 - (age - 7.0) * (0.30 / 90.0))
    trust_factor = 0.5 + 0.5 * trust
    delta = max(-1.0, min(1.0, float(hitl_delta)))
    score = clamp01(base_c * trust_factor * corroboration * recency + delta)

    factors = [
        f"base strength {base_c:.2f}",
        f"source trust {trust:.2f} → ×{trust_factor:.2f}",
        f"corroboration: {sources} independent source(s) → ×{corroboration:.2f}",
        f"recency: {age:.1f} day(s) old → ×{recency:.2f}",
    ]
    if delta:
        factors.append(f"analyst feedback {delta:+.2f}")
    return {
        "score": round(score, 4),
        "level": level_for_score(score),
        "factors": factors,
        "components": {
            "base": round(base_c, 4),
            "source_trust": round(trust, 4),
            "trust_factor": round(trust_factor, 4),
            "corroborating_sources": sources,
            "corroboration_factor": round(corroboration, 4),
            "age_days": round(age, 2),
            "recency_factor": round(recency, 4),
            "hitl_delta": round(delta, 4),
        },
    }


def score_evidence(evidence: list[Evidence]) -> dict:
    """Return a bounded score without assuming a particular evidence payload shape."""
    if not evidence:
        return {"score": 0.0, "level": "unknown", "reasons": ["No evidence collected."]}

    confidence = sum(max(0.0, min(1.0, float(e.confidence))) for e in evidence) / len(evidence)
    errors = 0
    for item in evidence:
        data = item.data if isinstance(item.data, Mapping) else {}
        if "error" in data or data.get("valid_url") is False or data.get("valid_email_syntax") is False:
            errors += 1

    score = max(0.0, min(100.0, confidence * 100.0 - errors * 10.0))
    level = "high" if score >= 80 else "medium" if score >= 50 else "low"
    return {
        "score": round(score, 2),
        "level": level,
        "reasons": [
            f"Average evidence confidence: {confidence:.2f}",
            f"Evidence records: {len(evidence)}",
            f"Error/invalid records: {errors}",
        ],
    }


# Analyst feedback nudges confidence but never flips it to "proof" on its own:
# a rejection hurts more than a confirmation helps, so a single unverified
# confirmation cannot turn low-trust evidence into a high-confidence fact.
CONFIRM_BONUS = 0.15
REJECT_PENALTY = 0.30


def adjust_confidence(current: float, verdict: str) -> float:
    """Apply an analyst verdict to a confidence value, bounded to [0, 1]."""
    value = max(0.0, min(1.0, float(current)))
    if verdict == "confirmed":
        return round(min(1.0, value + CONFIRM_BONUS), 4)
    if verdict == "rejected":
        return round(max(0.0, value - REJECT_PENALTY), 4)
    raise ValueError("verdict must be 'confirmed' or 'rejected'")
