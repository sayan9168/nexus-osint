"""Cross-platform identity correlation (Phase 3.3).

Correlates *declared or collected* public observations (platform handle,
email, profile URL, display name) into identity clusters with an explicit,
bounded confidence score.

Guard rails (see docs/SECURITY_BOUNDARIES.md):

* purely analytical — the module never collects anything itself; it only
  correlates observations the operator supplied or that already exist as
  evidence;
* no covert tracking, no cross-user profiling, no biometrics — signals are
  public account attributes only;
* every cluster carries its link breakdown, so a correlation is always
  explainable rather than asserted.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, field_validator

from .models import Evidence
from .resolution import canonicalize
from .scoring import level_for_score

# Link strengths between two observations. Weights are deliberately
# conservative: a shared handle alone is common and proves little, while a
# shared recovery email or profile URL is much stronger.
LINK_WEIGHTS: dict[str, float] = {
    "email_match": 0.90,
    "profile_url_match": 0.85,
    "handle_match": 0.60,
}
HANDLE_COLLISION_PENALTY = 0.30   # same handle but conflicting emails
SINGLETON_CONFIDENCE = 0.30       # one observation, no corroboration
PLATFORM_BONUS = 0.05             # per platform beyond the second


class IdentityObservation(BaseModel):
    """One public observation of an identity on a platform."""

    platform: str = Field(min_length=1, max_length=64)
    handle: str | None = Field(default=None, max_length=128)
    email: str | None = Field(default=None, max_length=320)
    profile_url: str | None = Field(default=None, max_length=2048)
    display_name: str | None = Field(default=None, max_length=256)
    evidence_id: str | None = Field(default=None, max_length=64)

    @field_validator("platform")
    @classmethod
    def _platform(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not cleaned:
            raise ValueError("platform must not be empty")
        return cleaned

    @field_validator("handle")
    @classmethod
    def _handle(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lstrip("@").lower()
        return cleaned or None

    @field_validator("email")
    @classmethod
    def _email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        return cleaned or None

    @field_validator("profile_url")
    @classmethod
    def _url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return canonicalize("url", value.strip())

    @field_validator("display_name")
    @classmethod
    def _display(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.split())
        return cleaned or None


def observations_from_evidence(evidence: list[Evidence]) -> list[IdentityObservation]:
    """Derive identity observations from evidence payloads.

    Adapters (existing or Phase 5 SOCMINT connectors) contribute identity
    attributes through well-known data keys: ``platform``/``source_site``,
    ``handle``/``username``, ``email``, ``profile_url`` and ``display_name``.
    """
    observations: list[IdentityObservation] = []
    for item in evidence:
        data = item.data if isinstance(item.data, dict) else {}
        platform = data.get("platform", data.get("source_site"))
        if platform is not None and not str(platform).strip():
            continue  # explicitly empty platform = malformed record
        handle = data.get("handle") or data.get("username")
        email = data.get("email")
        profile_url = data.get("profile_url")
        display_name = data.get("display_name") or data.get("name")
        if not any((handle, email, profile_url)):
            continue
        try:
            observations.append(IdentityObservation(
                platform=str(platform or "unspecified"),
                handle=handle if isinstance(handle, str) else None,
                email=email if isinstance(email, str) else None,
                profile_url=profile_url if isinstance(profile_url, str) else None,
                display_name=display_name if isinstance(display_name, str) else None,
                evidence_id=item.id,
            ))
        except ValueError:
            continue  # malformed observation attributes are skipped, not fatal
    return observations


class _UnionFind:
    def __init__(self, size: int):
        self.parent = list(range(size))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _signals(a: IdentityObservation, b: IdentityObservation) -> list[tuple[str, float]]:
    links: list[tuple[str, float]] = []
    if a.email and b.email and a.email == b.email:
        links.append(("email_match", LINK_WEIGHTS["email_match"]))
    if a.profile_url and b.profile_url and a.profile_url == b.profile_url:
        links.append(("profile_url_match", LINK_WEIGHTS["profile_url_match"]))
    if a.handle and b.handle and a.handle == b.handle:
        links.append(("handle_match", LINK_WEIGHTS["handle_match"]))
    return links


def correlate(observations: list[IdentityObservation], min_link_weight: float = 0.5) -> dict:
    """Cluster observations into identities with bounded confidence scores."""
    n = len(observations)
    uf = _UnionFind(n)
    edges: list[dict[str, Any]] = []
    for i in range(n):
        for j in range(i + 1, n):
            links = _signals(observations[i], observations[j])
            kept = [(kind, w) for kind, w in links if w >= min_link_weight]
            if not kept:
                continue
            uf.union(i, j)
            for kind, weight in kept:
                edges.append({"kind": kind, "weight": weight, "between": [i, j]})

    groups: dict[int, list[int]] = {}
    for index in range(n):
        groups.setdefault(uf.find(index), []).append(index)

    clusters = []
    for members in groups.values():
        internal = [e for e in edges if e["between"][0] in members and e["between"][1] in members]
        obs = [observations[m] for m in members]
        platforms = sorted({o.platform for o in obs})
        if internal:
            survival = 1.0
            for edge in internal:
                survival *= 1.0 - edge["weight"]
            base = 1.0 - survival
            bonus = 1.0 + PLATFORM_BONUS * max(0, len(platforms) - 2)
        else:
            base = SINGLETON_CONFIDENCE
            bonus = 1.0
        # Handle collision counter-signal: the same handle on two platforms
        # with *different* emails is more likely two different people.
        collision = False
        for a in range(len(obs)):
            for b in range(a + 1, len(obs)):
                left, right = obs[a], obs[b]
                if (left.handle and right.handle and left.handle == right.handle
                        and left.email and right.email and left.email != right.email):
                    collision = True
        penalty = HANDLE_COLLISION_PENALTY if collision else 0.0
        confidence = max(0.0, min(1.0, base * bonus - penalty))
        clusters.append({
            "platforms": platforms,
            "handles": {o.platform: o.handle for o in obs if o.handle},
            "emails": sorted({o.email for o in obs if o.email}),
            "profile_urls": sorted({o.profile_url for o in obs if o.profile_url}),
            "display_names": sorted({o.display_name for o in obs if o.display_name}),
            "observation_indexes": sorted(members),
            "evidence_ids": [o.evidence_id for o in obs if o.evidence_id],
            "links": internal,
            "confidence": round(confidence, 4),
            "level": level_for_score(confidence),
            "collision_penalty": round(penalty, 2),
            "basis": (
                f"{len(internal)} intra-cluster link(s) over {len(platforms)} platform(s)"
                + ("; handle collision penalty applied" if collision else "")
                + ("; single uncorroborated observation" if not internal else "")
            ),
        })
    clusters.sort(key=lambda c: (-c["confidence"], c["platforms"]))

    return {
        "model": "identity-correlation-v1",
        "clusters": clusters,
        "counts": {
            "observations": n,
            "clusters": len(clusters),
            "linked": sum(1 for c in clusters if len(c["observation_indexes"]) > 1),
        },
        "min_link_weight": min_link_weight,
        "note": "Analytical correlation of supplied public observations only — "
                "no collection, no covert tracking, no biometrics. Scores are "
                "leads for analysts, not proof of identity.",
    }
