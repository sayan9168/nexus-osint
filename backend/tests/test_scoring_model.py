"""Multi-factor confidence model tests (Phase 3.4)."""
from __future__ import annotations

import pytest

from osint_core.scoring import (
    DEFAULT_TRUST,
    SOURCE_TRUST,
    adjust_confidence,
    confidence_breakdown,
    level_for_score,
)


def test_level_boundaries():
    assert level_for_score(0.0) == "minimal"
    assert level_for_score(0.24) == "minimal"
    assert level_for_score(0.25) == "low"
    assert level_for_score(0.49) == "low"
    assert level_for_score(0.5) == "medium"
    assert level_for_score(0.79) == "medium"
    assert level_for_score(0.8) == "high"
    assert level_for_score(1.5) == "high"   # clamped
    assert level_for_score(-1) == "minimal"  # clamped


def test_breakdown_is_deterministic_and_bounded():
    a = confidence_breakdown(0.6, 0.9, 3, 10)
    b = confidence_breakdown(0.6, 0.9, 3, 10)
    assert a == b
    assert 0.0 <= a["score"] <= 1.0
    assert a["level"] == level_for_score(a["score"])
    assert len(a["factors"]) >= 4
    assert a["components"]["corroboration_factor"] == 1.30  # 3 sources
    assert a["components"]["trust_factor"] == pytest.approx(0.95)


def test_breakdown_components():
    # perfect inputs → clamped to 1.0 despite corroboration > 1
    perfect = confidence_breakdown(1.0, 1.0, 4, 0)
    assert perfect["score"] == 1.0
    # no corroboration, zero trust, stale → heavily discounted
    weak = confidence_breakdown(1.0, 0.0, 1, 400)
    assert weak["score"] == pytest.approx(0.5 * 0.7, abs=1e-4)  # 0.5 × floor recency
    # corroboration raises the score
    single = confidence_breakdown(0.5, 0.8, 1, 0)
    multi = confidence_breakdown(0.5, 0.8, 4, 0)
    assert multi["score"] > single["score"]


def test_breakdown_recency_floor_and_decay():
    fresh = confidence_breakdown(1.0, 1.0, 1, 3)
    week = confidence_breakdown(1.0, 1.0, 1, 7)
    month = confidence_breakdown(1.0, 1.0, 1, 40)
    ancient = confidence_breakdown(1.0, 1.0, 1, 10_000)
    assert fresh["components"]["recency_factor"] == 1.0
    assert week["components"]["recency_factor"] == 1.0
    assert month["components"]["recency_factor"] < 1.0
    assert ancient["components"]["recency_factor"] == 0.7  # floor
    assert ancient["score"] <= month["score"] <= fresh["score"]


def test_breakdown_hitl_delta_is_bounded():
    up = confidence_breakdown(0.9, 1.0, 1, 0, hitl_delta=0.15)
    down = confidence_breakdown(0.5, 1.0, 1, 0, hitl_delta=-0.30)
    wild = confidence_breakdown(0.5, 1.0, 1, 0, hitl_delta=99.0)  # clamped input
    assert up["score"] == 1.0  # 0.9 + 0.15 clamped
    assert down["score"] == 0.2
    assert wild["score"] == 1.0
    assert "analyst feedback" in " ".join(up["factors"])


def test_breakdown_clamps_bad_inputs():
    result = confidence_breakdown(-5, 2.0, 0, -3)
    assert 0.0 <= result["score"] <= 1.0
    assert result["components"]["corroborating_sources"] >= 1
    assert result["components"]["age_days"] == 0.0


def test_source_trust_registry_and_hitl_unchanged():
    assert SOURCE_TRUST["rdap.org"] == 0.95
    assert DEFAULT_TRUST == 0.5
    # HITL bounds from Phase 2 stay intact
    assert adjust_confidence(0.9, "confirmed") == 1.0
    assert adjust_confidence(0.1, "rejected") == 0.0
    with pytest.raises(ValueError):
        adjust_confidence(0.5, "meh")
