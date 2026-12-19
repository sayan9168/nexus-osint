"""Workflow playbook models and YAML loader (Phase 2.3).

A playbook is a pre-categorized automation recipe: which target types it
accepts, an ordered list of adapter calls, follow-up (pub/sub) mappings that
drive the pipeline, named correlation rules, and a depth budget that keeps
automatic expansion bounded and rate-limit friendly.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator

PLAYBOOK_DIR = Path(__file__).resolve().parent / "playbooks"


class PlaybookStep(BaseModel):
    """One ordered adapter call executed against the root target."""

    adapter: str = Field(min_length=1)
    entity_type: str | None = None  # restrict the step to one entity type
    max_items: int = Field(default=25, ge=1, le=200)


class CorrelationRule(BaseModel):
    """A declarative correlation rule evaluated by the Correlator agent."""

    name: str = Field(min_length=1)
    description: str = ""
    predicate: str = Field(min_length=1)  # registered predicate name
    severity: str = Field(default="info")  # info | low | medium | high
    confidence: float = Field(default=0.6, ge=0.0, le=1.0)

    @field_validator("severity")
    @classmethod
    def _severity(cls, value: str) -> str:
        allowed = {"info", "low", "medium", "high"}
        if value not in allowed:
            raise ValueError(f"severity must be one of {sorted(allowed)}")
        return value


class Playbook(BaseModel):
    name: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_]+$")
    description: str = ""
    target_types: list[str] = Field(min_length=1)
    max_depth: int = Field(default=2, ge=0, le=4)
    max_followups: int = Field(default=40, ge=1, le=500)
    steps: list[PlaybookStep] = Field(min_length=1)
    followups: dict[str, list[str]] = Field(default_factory=dict)
    correlation_rules: list[CorrelationRule] = Field(default_factory=list)
    params: dict[str, str] = Field(default_factory=dict)

    @field_validator("target_types")
    @classmethod
    def _types(cls, value: list[str]) -> list[str]:
        allowed = {"domain", "ip", "url", "email", "username"}
        cleaned = [v.strip().lower() for v in value]
        unknown = [v for v in cleaned if v not in allowed]
        if unknown:
            raise ValueError(f"unknown target_types: {unknown}")
        return cleaned


def _validate_names(playbook: Playbook, adapters, predicates) -> None:
    """Cross-check adapter/predicate references against the registries."""
    for step in playbook.steps:
        if step.adapter not in adapters:
            raise ValueError(f"playbook '{playbook.name}' references unknown adapter '{step.adapter}'")
    for entity_type, names in playbook.followups.items():
        for name in names:
            if name not in adapters:
                raise ValueError(
                    f"playbook '{playbook.name}' followup '{entity_type}' references unknown adapter '{name}'"
                )
    for rule in playbook.correlation_rules:
        if rule.predicate not in predicates:
            raise ValueError(
                f"playbook '{playbook.name}' rule '{rule.name}' references unknown predicate '{rule.predicate}'"
            )


def parse_playbook(raw: str | dict, adapters=None, predicates=None) -> Playbook:
    """Parse and validate a single playbook document."""
    data = yaml.safe_load(raw) if isinstance(raw, str) else raw
    if not isinstance(data, dict):
        raise ValueError("playbook document must be a mapping")
    playbook = Playbook.model_validate(data)
    if adapters is None or predicates is None:
        from .adapters import adapter_names
        from .correlator import predicate_names

        adapters = adapter_names() if adapters is None else adapters
        predicates = predicate_names() if predicates is None else predicates
    _validate_names(playbook, adapters, predicates)
    return playbook


@lru_cache(maxsize=1)
def load_playbooks(directory: str | None = None) -> dict[str, Playbook]:
    """Load every ``*.yaml`` playbook shipped in the package (cached)."""
    base = Path(directory) if directory else PLAYBOOK_DIR
    playbooks: dict[str, Playbook] = {}
    for path in sorted(base.glob("*.yaml")):
        playbook = parse_playbook(path.read_text(encoding="utf-8"))
        if playbook.name != path.stem:
            raise ValueError(f"playbook file '{path.name}' must be named after its 'name' field")
        playbooks[playbook.name] = playbook
    if not playbooks:
        raise ValueError(f"no playbooks found in {base}")
    return playbooks


def playbook_catalog() -> list[dict]:
    """Serializable catalog for the API."""
    return [
        {
            "name": p.name,
            "description": p.description,
            "target_types": p.target_types,
            "max_depth": p.max_depth,
            "steps": [s.model_dump() for s in p.steps],
            "followups": p.followups,
            "correlation_rules": [r.model_dump() for r in p.correlation_rules],
        }
        for p in load_playbooks().values()
    ]
