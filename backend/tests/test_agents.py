"""Automation Engine unit tests (Phase 2.1–2.4).

Playbook validation, entity extraction, correlation predicates, confidence
adjustment, the agent chain and the bounded pub/sub follow-up pipeline.
No outbound network: adapters are monkeypatched.
"""
from __future__ import annotations

import asyncio
import uuid

import pytest

from agents.correlator import FindingContext, PREDICATES, evaluate_rules
from agents.extraction import extract_entities, normalize_entity
from agents.playbooks import load_playbooks, parse_playbook
from osint_core.models import Evidence
from osint_core.scoring import adjust_confidence

MINIMAL_PLAYBOOK = {
    "name": "unit_probe",
    "target_types": ["domain"],
    "steps": [{"adapter": "collect"}],
    "correlation_rules": [{"name": "errors", "predicate": "collection_errors"}],
}


def _run(coro):
    return asyncio.run(coro)


# ── playbooks ────────────────────────────────────────────────────────────────


def test_three_pre_categorized_playbooks_ship():
    playbooks = load_playbooks()
    assert {"brand_protection", "phishing_investigation", "exposed_ai_infra"} <= set(playbooks)
    for playbook in playbooks.values():
        assert playbook.target_types, playbook.name
        assert playbook.steps, playbook.name
        assert playbook.max_depth >= 0
        assert playbook.followups or playbook.max_depth == 0
        # every rule carries a named predicate and a severity
        for rule in playbook.correlation_rules:
            assert rule.predicate in PREDICATES
            assert rule.severity in {"info", "low", "medium", "high"}


def test_playbook_validation_rejects_unknown_adapter():
    bad = dict(MINIMAL_PLAYBOOK, steps=[{"adapter": "definitely_not_an_adapter"}])
    with pytest.raises(ValueError, match="unknown adapter"):
        parse_playbook(bad)


def test_playbook_validation_rejects_unknown_predicate():
    bad = dict(MINIMAL_PLAYBOOK, correlation_rules=[{"name": "r", "predicate": "eval_something"}])
    with pytest.raises(ValueError, match="unknown predicate"):
        parse_playbook(bad)


def test_playbook_validation_rejects_bad_severity_and_target_type():
    bad_rule = dict(MINIMAL_PLAYBOOK, correlation_rules=[{"name": "r", "predicate": "collection_errors", "severity": "catastrophic"}])
    with pytest.raises(ValueError):
        parse_playbook(bad_rule)
    bad_type = dict(MINIMAL_PLAYBOOK, target_types=["blockchain"])
    with pytest.raises(ValueError, match="unknown target_types"):
        parse_playbook(bad_type)


def test_playbook_depth_is_bounded():
    deep = dict(MINIMAL_PLAYBOOK, max_depth=99)
    with pytest.raises(ValueError):
        parse_playbook(deep)


# ── entity extraction ────────────────────────────────────────────────────────


def test_normalize_entity_accepts_and_rejects():
    assert normalize_entity("domain", "WWW.Example.COM.") == "www.example.com"
    assert normalize_entity("domain", "*.cdn.example.com") == "cdn.example.com"
    assert normalize_entity("domain", "not a domain") is None
    assert normalize_entity("ip", "10.0.0.1") == "10.0.0.1"
    assert normalize_entity("ip", "999.1.1.1") is None
    assert normalize_entity("email", "Foo+tag@Example.com") == "foo+tag@example.com"
    assert normalize_entity("email", "nope") is None
    assert normalize_entity("url", "https://example.com/a") == "https://example.com/a"
    assert normalize_entity("url", "javascript:alert(1)") is None
    assert normalize_entity("username", "some_user.1") == "some_user.1"
    assert normalize_entity("username", "bad name!") is None


def test_extract_entities_deduplicates_and_types_targets():
    evidence = [
        Evidence(source="crt.sh", target="example.com",
                 data={"names": [{"name": "a.example.com"}, {"name": "b.example.com"}, {"name": "a.example.com"}]}),
        Evidence(source="http-head", target="https://shop.example.com",
                 data={"hostname": "shop.example.com", "security_headers": {}}),
        Evidence(source="system-dns", target="example.com",
                 data={"addresses": ["93.184.216.34", "93.184.216.34"]}),
        Evidence(source="rdap.org", target="example.com", data={}),
    ]
    entities = extract_entities(evidence)
    assert entities.count(("domain", "a.example.com")) == 1
    assert ("domain", "b.example.com") in entities
    assert ("domain", "shop.example.com") in entities
    assert ("domain", "example.com") in entities
    assert ("ip", "93.184.216.34") in entities
    # the observation target itself is typed by source (canonical form adds "/")
    assert ("url", "https://shop.example.com/") in entities


# ── confidence adjustment (HITL) ─────────────────────────────────────────────


def test_adjust_confidence_is_bounded():
    assert adjust_confidence(0.9, "confirmed") == 1.0  # capped
    assert adjust_confidence(0.5, "confirmed") == 0.65
    assert adjust_confidence(0.5, "rejected") == 0.2
    assert adjust_confidence(0.1, "rejected") == 0.0  # floored
    with pytest.raises(ValueError):
        adjust_confidence(0.5, "shrug")


# ── correlation predicates ───────────────────────────────────────────────────


def _ctx(**kwargs) -> FindingContext:
    kwargs.setdefault("playbook", load_playbooks()["brand_protection"])
    return FindingContext(**kwargs)


def test_predicate_missing_security_headers():
    bad = Evidence(source="http-head", target="https://a.example.com", data={
        "security_headers": {"strict_transport_security": False, "content_security_policy": False, "x_frame_options": True}})
    good = Evidence(source="http-head", target="https://b.example.com", data={
        "security_headers": {"strict_transport_security": True, "content_security_policy": True, "x_frame_options": True}})
    findings = PREDICATES["missing_security_headers"](_ctx(evidence=[bad, good]))
    assert len(findings) == 1
    assert findings[0]["severity"] == "medium"  # predicate default; YAML rules may override
    assert "strict_transport_security" in findings[0]["detail"]


def test_predicate_private_ip_exposure():
    findings = PREDICATES["private_ip_exposure"](_ctx(entities=[("ip", "10.0.0.5"), ("ip", "8.8.8.8")]))
    assert len(findings) == 1
    assert findings[0]["entities"] == ["10.0.0.5"]
    scope = Evidence(source="scope", target="10.1.2.3", data={"public_routable": False, "reason": "private range"})
    findings = PREDICATES["private_ip_exposure"](_ctx(evidence=[scope]))
    assert findings and findings[0]["rule"] == "private_ip_exposure"


def test_predicate_subdomain_expansion_uses_threshold():
    big = Evidence(source="crt.sh", target="example.com", data={"count": 12})
    small = Evidence(source="crt.sh", target="example.com", data={"count": 3})
    assert PREDICATES["subdomain_expansion"](_ctx(evidence=[big]))
    assert not PREDICATES["subdomain_expansion"](_ctx(evidence=[small]))


def test_predicate_lookalike_domain():
    ctx = _ctx(entities=[("domain", "examp1e.com"), ("domain", "example.com"), ("domain", "zzzzqqqqqq.net")])
    findings = PREDICATES["lookalike_domain"](ctx)
    assert [f["entities"] for f in findings] == [["examp1e.com"]]
    assert findings[0]["severity"] == "high"


def test_predicate_collection_errors():
    broken = Evidence(source="rdap.org", target="example.com", data={"error": "timeout"})
    clean = Evidence(source="crt.sh", target="example.com", data={"count": 1})
    assert PREDICATES["collection_errors"](_ctx(evidence=[broken]))
    assert not PREDICATES["collection_errors"](_ctx(evidence=[clean]))


def test_evaluate_rules_applies_yaml_severity_and_confidence():
    lookalike = Evidence(source="crt.sh", target="examp1e.com", data={"count": 1})
    ctx = _ctx(entities=[("domain", "examp1e.com")], evidence=[lookalike])
    findings = evaluate_rules(ctx)
    rule_findings = [f for f in findings if f["rule"] == "brand_lookalikes"]
    assert rule_findings, findings
    finding = rule_findings[0]
    assert finding["predicate"] == "lookalike_domain"
    assert finding["severity"] == "high"  # severity comes from the YAML rule
    # confidence = rule strength (0.8) × predicate base (0.8) × trust factor
    assert 0.0 < finding["confidence"] <= 0.8


# ── agent chain ──────────────────────────────────────────────────────────────


def test_execute_agents_runs_full_chain(monkeypatch):
    from agents.agents import RunContext, execute_agents

    async def fake_adapter(name, target, entity_type):
        return [
            Evidence(source="rdap.org", target=target, data={"error": "simulated outage"}),
            Evidence(source="system-dns", target=target, data={"hostname": target, "addresses": ["93.184.216.34"]}),
        ]

    monkeypatch.setattr("agents.agents.run_adapter", fake_adapter)
    playbook = parse_playbook(dict(MINIMAL_PLAYBOOK))
    ctx = RunContext(run_id=str(uuid.uuid4()), playbook=playbook,
                     target="example.com", target_type="domain")
    report = _run(execute_agents(ctx))

    assert report["counts"]["evidence"] == 2
    assert report["counts"]["entities"] >= 1
    assert report["ai_assisted"] is True
    agents_seen = {event["agent"] for event in ctx.events}
    assert {"collector", "validator", "correlator", "analyst", "reporter"} <= agents_seen
    assert report["findings"], "collection_errors rule should fire on simulated outage"
    # analyst scored every finding with a source-trust basis
    assert all("confidence_basis" in f for f in report["findings"])


def test_execute_agents_followup_hook_sees_followup_evidence(monkeypatch):
    from agents.agents import RunContext, execute_agents

    async def fake_adapter(name, target, entity_type):
        if name == "collect":
            return [Evidence(source="system-dns", target=target, data={"hostname": target})]
        return [Evidence(source="crt.sh", target=target, data={"count": 1, "names": ["x.example.com"]})]

    monkeypatch.setattr("agents.agents.run_adapter", fake_adapter)

    async def fake_followup(ctx):
        ctx.evidence.append(Evidence(source="crt.sh", target="example.com",
                                     data={"count": 1, "names": ["added.by.pipeline.example.com"]}))
        ctx.emit("pipeline", "hook executed")

    playbook = parse_playbook(dict(MINIMAL_PLAYBOOK))
    ctx = RunContext(run_id=str(uuid.uuid4()), playbook=playbook,
                     target="example.com", target_type="domain")
    report = _run(execute_agents(ctx, followup=fake_followup))
    assert report["counts"]["evidence"] == 2  # root + follow-up
    assert ("domain", "added.by.pipeline.example.com") in ctx.entities
    assert any(e["agent"] == "pipeline" for e in ctx.events)



def _db_run_id() -> str:
    """Real agent_runs row (pipeline_queue has a strict FK to it)."""
    from agents.orchestrator import create_run

    return create_run("brand_protection", "example.com", "domain", created_by="tester")["id"]


# ── pub/sub pipeline ─────────────────────────────────────────────────────────


def _pipe_playbook(**overrides):
    base = {
        "name": "pipe_probe",
        "target_types": ["domain"],
        "max_depth": 1,
        "max_followups": 5,
        "steps": [{"adapter": "collect"}],
        "followups": {"domain": ["dns_rdap"], "ip": ["reverse_dns"]},
    }
    base.update(overrides)
    return parse_playbook(base)


def test_pipeline_follows_subscribers_within_depth(monkeypatch):
    from agents.agents import RunContext
    from agents.pipeline import FollowUpPipeline
    from osint_core.persistence import db

    calls = []

    async def fake_adapter(name, target, entity_type):
        calls.append((name, target, entity_type))
        if name == "dns_rdap":
            return [Evidence(source="dns-rdap", target=target,
                             data={"addresses": ["93.184.216.34"]})]
        return []

    monkeypatch.setattr("agents.pipeline.run_adapter", fake_adapter)
    playbook = _pipe_playbook(max_depth=1)
    ctx = RunContext(run_id=_db_run_id(), playbook=playbook,
                     target="example.com", target_type="domain")
    ctx.entities = [("domain", "example.com")]
    pipeline = FollowUpPipeline(ctx)
    _run(pipeline.drain())

    assert ("dns_rdap", "example.com", "domain") in calls
    # depth 1 only: the discovered IP would be expanded at depth 2, which is off
    assert not any(name == "reverse_dns" for name, _, _ in calls)
    assert ctx.followups_queued == 1
    assert ctx.followups_done == 1
    rows = db.execute("SELECT status,depth FROM pipeline_queue WHERE run_id=?", (ctx.run_id,))
    assert [dict(r) for r in rows] == [{"status": "done", "depth": 1}]


def test_pipeline_respects_followup_budget(monkeypatch):
    from agents.agents import RunContext
    from agents.pipeline import FollowUpPipeline

    async def fake_adapter(name, target, entity_type):
        return [Evidence(source="crt.sh", target=target, data={"count": 1, "names": [f"{target}.x"]})]

    monkeypatch.setattr("agents.pipeline.run_adapter", fake_adapter)
    playbook = _pipe_playbook(max_depth=3, max_followups=1,
                              followups={"domain": ["dns_rdap", "crt_subdomains"]})
    ctx = RunContext(run_id=_db_run_id(), playbook=playbook,
                     target="example.com", target_type="domain")
    ctx.entities = [("domain", "example.com")]
    _run(FollowUpPipeline(ctx).drain())
    assert ctx.followups_queued == 1  # budget cap hit immediately


def test_pipeline_deduplicates_revisited_entities(monkeypatch):
    from agents.agents import RunContext
    from agents.pipeline import FollowUpPipeline

    calls = []

    async def fake_adapter(name, target, entity_type):
        calls.append(target)
        return [Evidence(source="crt.sh", target=target, data={"count": 1})]  # no new entities

    monkeypatch.setattr("agents.pipeline.run_adapter", fake_adapter)
    playbook = _pipe_playbook(max_depth=3)
    ctx = RunContext(run_id=_db_run_id(), playbook=playbook,
                     target="example.com", target_type="domain")
    ctx.entities = [("domain", "example.com"), ("domain", "example.com")]
    _run(FollowUpPipeline(ctx).drain())
    assert calls.count("example.com") == 1  # seen-set prevents re-queueing


# ── cancellation is authoritative in the DB ──────────────────────────────────


def test_run_context_cancellation_follows_db_state():
    from agents.agents import RunContext
    from agents.orchestrator import cancel_run, create_run

    run = create_run("brand_protection", "example.com", "domain", created_by="tester")
    playbook = load_playbooks()["brand_protection"]
    ctx = RunContext(run_id=run["id"], playbook=playbook,
                     target=run["target"], target_type="domain")
    assert not ctx.cancelled
    cancel_run(run["id"])
    assert ctx.cancelled
