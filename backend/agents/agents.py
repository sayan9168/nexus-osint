"""Automation Engine agents (Phase 2.1).

Five cooperating agents execute a playbook run:

1. **Collector**   — runs the playbook's ordered adapter calls (root target).
2. **Validator**   — checks extracted entities for scope/syntax validity.
3. **Correlator**  — applies the playbook's correlation rules → findings.
4. **Analyst**     — scores findings with source-trust × rule confidence.
5. **Reporter**    — assembles the final run report.

Validator and Correlator run concurrently after collection; everything else is
ordered. Each agent records progress through ``ctx.emit`` so runs stay
auditable (agent_events table).
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from osint_core.models import Evidence
from osint_core.scoring import DEFAULT_TRUST, SOURCE_TRUST, confidence_breakdown

from .adapters import run_adapter
from .correlator import FindingContext, evaluate_rules
from .extraction import extract_entities, normalize_entity
from .playbooks import Playbook


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class RunContext:
    run_id: str
    playbook: Playbook
    target: str
    target_type: str
    case_id: str | None = None
    evidence: list[Evidence] = field(default_factory=list)
    entities: list[tuple[str, str]] = field(default_factory=list)
    findings: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)
    report: dict[str, Any] = field(default_factory=dict)
    followups_queued: int = 0
    followups_done: int = 0
    _cancelled: bool = False

    def emit(self, agent: str, message: str) -> None:
        self.events.append({"agent": agent, "message": message, "created_at": _now()})

    @property
    def cancelled(self) -> bool:
        """Cancellation is authoritative in the agent_runs table."""
        if self._cancelled:
            return True
        from osint_core.persistence import db

        rows = db.execute("SELECT status FROM agent_runs WHERE id=?", (self.run_id,))
        return bool(rows) and rows[0]["status"] == "cancelled"


class CollectorAgent:
    name = "collector"

    async def run(self, ctx: RunContext) -> None:
        ctx.emit(self.name, f"starting {len(ctx.playbook.steps)} ordered adapter step(s)")
        for index, step in enumerate(ctx.playbook.steps, 1):
            if ctx.cancelled:
                ctx.emit(self.name, "run cancelled; stopping collection")
                return
            if step.entity_type and step.entity_type != ctx.target_type:
                continue
            collected = await run_adapter(step.adapter, ctx.target, ctx.target_type)
            collected = collected[: step.max_items]
            ctx.evidence.extend(collected)
            ctx.emit(self.name, f"step {index}/{len(ctx.playbook.steps)} '{step.adapter}' → {len(collected)} observation(s)")
        ctx.entities = extract_entities(ctx.evidence)
        ctx.emit(self.name, f"extracted {len(ctx.entities)} distinct entit(y/ies)")


class ValidatorAgent:
    name = "validator"

    async def run(self, ctx: RunContext) -> None:
        valid: list[tuple[str, str]] = []
        rejected: list[str] = []
        for entity_type, value in ctx.entities:
            if normalize_entity(entity_type, value):
                valid.append((entity_type, value))
            else:
                rejected.append(f"{entity_type}:{value}")
        ctx.entities = valid
        ctx.emit(self.name, f"{len(valid)} entit(y/ies) validated, {len(rejected)} rejected")
        if rejected:
            ctx.emit(self.name, "rejected: " + ", ".join(rejected[:10]))


class CorrelatorAgent:
    name = "correlator"

    async def run(self, ctx: RunContext) -> None:
        finding_ctx = FindingContext(
            playbook=ctx.playbook, evidence=ctx.evidence, entities=ctx.entities,
            params=ctx.playbook.params, target=ctx.target, target_type=ctx.target_type,
        )
        ctx.findings = evaluate_rules(finding_ctx)
        ctx.emit(self.name, f"{len(ctx.findings)} finding(s) from {len(ctx.playbook.correlation_rules)} rule(s)")


class AnalystAgent:
    name = "analyst"

    async def run(self, ctx: RunContext) -> None:
        now = datetime.now(timezone.utc)
        for finding in ctx.findings:
            evidence_ids = set(finding.get("evidence_ids") or [])
            supporting = [item for item in ctx.evidence if item.id in evidence_ids]
            trusts = [SOURCE_TRUST.get(item.source, DEFAULT_TRUST) for item in supporting]
            source_trust = sum(trusts) / len(trusts) if trusts else DEFAULT_TRUST
            sources = {item.source for item in supporting}
            age_days = 0.0
            for item in supporting:
                observed = item.observed_at
                if observed.tzinfo is None:
                    observed = observed.replace(tzinfo=timezone.utc)
                age_days = max(age_days, (now - observed).total_seconds() / 86400.0)
            breakdown = confidence_breakdown(
                base=finding["confidence"],
                source_trust=source_trust,
                corroborating_sources=len(sources),
                age_days=age_days,
            )
            finding["source_trust"] = round(source_trust, 4)
            finding["confidence"] = breakdown["score"]
            finding["confidence_level"] = breakdown["level"]
            finding["confidence_breakdown"] = breakdown["components"]
            finding["confidence_basis"] = (
                "rule_strength × source_trust × corroboration × recency; "
                "unvalidated pending analyst feedback"
            )
        confirmed = sum(1 for f in ctx.findings if f["confidence"] >= 0.7)
        ctx.emit(self.name, f"scored {len(ctx.findings)} finding(s); {confirmed} at >= 0.70 confidence")


class ReporterAgent:
    name = "reporter"

    async def run(self, ctx: RunContext) -> None:
        by_source: dict[str, int] = {}
        for item in ctx.evidence:
            by_source[item.source] = by_source.get(item.source, 0) + 1
        by_severity: dict[str, int] = {}
        for finding in ctx.findings:
            by_severity[finding["severity"]] = by_severity.get(finding["severity"], 0) + 1
        report = {
            "playbook": ctx.playbook.name,
            "target": ctx.target,
            "target_type": ctx.target_type,
            "case_id": ctx.case_id,
            "generated_at": _now(),
            "counts": {
                "evidence": len(ctx.evidence),
                "entities": len(ctx.entities),
                "findings": len(ctx.findings),
                "followups_queued": ctx.followups_queued,
                "followups_completed": ctx.followups_done,
            },
            "sources": dict(sorted(by_source.items())),
            "severity_breakdown": by_severity,
            "entities": [{"type": t, "value": v} for t, v in ctx.entities],
            "findings": sorted(
                ctx.findings,
                key=lambda f: ({"high": 0, "medium": 1, "low": 2, "info": 3}.get(f["severity"], 4),
                               -f["confidence"]),
            ),
            "ai_assisted": True,
            "note": "AI-assisted correlation output — findings are leads, not confirmed proof.",
        }
        ctx.report = report
        ctx.emit(self.name, "report assembled")


async def execute_agents(ctx: RunContext, followup=None) -> dict[str, Any]:
    """Run the agent chain: collect → follow-up pipeline → (validate ∥ correlate)
    → analyze → report.

    ``followup`` is an optional async hook (the pub/sub pipeline) executed
    between collection and analysis so correlation sees follow-up evidence too.
    """
    await CollectorAgent().run(ctx)
    if ctx.cancelled:
        return {"status": "cancelled"}
    if followup is not None:
        await followup(ctx)
        if ctx.cancelled:
            return {"status": "cancelled"}
        # re-derive entities from root + follow-up evidence before analysis
        ctx.entities = extract_entities(ctx.evidence)
    # parallel execution: validation and correlation are independent
    await asyncio.gather(ValidatorAgent().run(ctx), CorrelatorAgent().run(ctx))
    await AnalystAgent().run(ctx)
    await ReporterAgent().run(ctx)
    return ctx.report
