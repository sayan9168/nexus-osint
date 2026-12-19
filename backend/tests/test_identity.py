"""Cross-platform identity correlation tests (Phase 3.3)."""
from __future__ import annotations

from osint_core.identity import (
    IdentityObservation,
    correlate,
    observations_from_evidence,
)
from osint_core.models import Evidence


def _obs(platform, handle=None, email=None, url=None, name=None):
    return IdentityObservation(platform=platform, handle=handle, email=email,
                               profile_url=url, display_name=name)


# ── observation normalization ────────────────────────────────────────────────


def test_observation_normalizes_handle_email_and_url():
    obs = IdentityObservation(platform="GitHub", handle="@Alice",
                              email="Alice@Example.com",
                              profile_url="HTTPS://example.com/@alice")
    assert obs.platform == "github"
    assert obs.handle == "alice"
    assert obs.profile_url == "https://example.com/@alice"


def test_observations_from_evidence_extracts_identity_keys():
    evidence = [
        Evidence(source="http-head", target="https://github.com/alice", data={
            "platform": "GitHub", "username": "alice", "email": "alice@example.com",
            "profile_url": "https://github.com/alice", "display_name": "Alice",
        }),
        Evidence(source="system-dns", target="example.com", data={"addresses": ["1.2.3.4"]}),
        Evidence(source="validator", target="bad@x", data={"platform": "", "handle": "x"}),
    ]
    observations = observations_from_evidence(evidence)
    assert len(observations) == 1
    obs = observations[0]
    assert obs.platform == "github"
    assert obs.handle == "alice"
    assert obs.email == "alice@example.com"
    assert obs.evidence_id == evidence[0].id


# ── correlation ──────────────────────────────────────────────────────────────


def test_shared_email_links_platforms_with_high_confidence():
    result = correlate([
        _obs("github", handle="alice", email="alice@example.com"),
        _obs("twitter", handle="alice", email="alice@example.com"),
    ])
    assert result["counts"] == {"observations": 2, "clusters": 1, "linked": 1}
    cluster = result["clusters"][0]
    assert cluster["platforms"] == ["github", "twitter"]
    # 1 - (1-0.9)×(1-0.6) = 0.96, two platforms → no diversity bonus
    assert cluster["confidence"] == 0.96
    assert cluster["level"] == "high"
    kinds = {link["kind"] for link in cluster["links"]}
    assert kinds == {"email_match", "handle_match"}


def test_handle_only_link_is_moderate():
    result = correlate([
        _obs("github", handle="octocat"),
        _obs("gitlab", handle="octocat"),
    ])
    cluster = result["clusters"][0]
    assert cluster["confidence"] == 0.6  # 1 - (1-0.6)
    assert cluster["level"] == "medium"


def test_display_name_alone_does_not_link():
    result = correlate([
        _obs("github", name="John Smith"),
        _obs("twitter", name="john smith"),
    ])
    # display-name similarity is not a linking signal at the default threshold
    assert result["counts"]["clusters"] == 2
    assert all(c["confidence"] == 0.3 for c in result["clusters"])


def test_profile_url_link():
    result = correlate([
        _obs("github", handle="a1", url="https://example.com/about"),
        _obs("keybase", handle="a2", url="https://example.com/about"),
    ])
    cluster = result["clusters"][0]
    assert cluster["confidence"] == 0.85
    assert cluster["links"][0]["kind"] == "profile_url_match"


def test_handle_collision_penalty_applies():
    # same handle + same profile URL but conflicting emails → likely two people
    result = correlate([
        _obs("github", handle="max", email="max.a@example.com", url="https://x.example/p"),
        _obs("twitter", handle="max", email="max.b@example.org", url="https://x.example/p"),
    ])
    cluster = result["clusters"][0]
    # base = 1-(1-0.85)(1-0.6) = 0.94; penalty 0.30 → 0.64
    assert cluster["collision_penalty"] == 0.3
    assert cluster["confidence"] == 0.64
    assert "collision" in cluster["basis"]


def test_platform_diversity_bonus_and_clamp():
    result = correlate([
        _obs("github", email="same@example.com"),
        _obs("gitlab", email="same@example.com"),
        _obs("codeberg", email="same@example.com"),
    ])
    cluster = result["clusters"][0]
    # base 0.96 × (1 + 0.05×1) = 1.008 → clamped to 1.0
    assert cluster["confidence"] == 1.0
    assert cluster["level"] == "high"
    assert len(cluster["platforms"]) == 3


def test_min_link_weight_filters_weak_links():
    result = correlate([
        _obs("github", handle="octocat"),
        _obs("gitlab", handle="octocat"),
    ], min_link_weight=0.9)
    assert result["counts"]["clusters"] == 2  # handle_match (0.6) filtered out
    assert result["min_link_weight"] == 0.9


def test_three_platforms_one_cluster_sorted_by_confidence():
    result = correlate([
        _obs("github", handle="bob", email="bob@example.com"),
        _obs("twitter", handle="bob", email="bob@example.com"),
        _obs("pastebin", handle="bob_builder"),
    ])
    assert result["counts"]["clusters"] == 2
    assert result["clusters"][0]["confidence"] >= result["clusters"][1]["confidence"]
    assert result["clusters"][1]["observation_indexes"] == [2]


def test_correlate_empty_input():
    result = correlate([])
    assert result["counts"] == {"observations": 0, "clusters": 0, "linked": 0}
