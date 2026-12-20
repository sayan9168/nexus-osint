"""YAML correlation-rule library + Phase 3 predicate tests (Phase 3.1).

Guards the "15+ YAML correlation rules" requirement and exercises every new
predicate with crafted evidence.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from agents.correlator import FindingContext, PREDICATES, evaluate_rules, predicate_names
from agents.playbooks import load_playbooks, load_rules, parse_playbook
from osint_core.models import Evidence

NOW = datetime.now(timezone.utc)


def _ctx(**kwargs) -> FindingContext:
    kwargs.setdefault("playbook", load_playbooks()["brand_protection"])
    return FindingContext(**kwargs)


def _bare_playbook():
    """A playbook with no params — for 'no root/brand derivable' cases."""
    return parse_playbook({"name": "bare_probe", "target_types": ["domain"],
                           "steps": [{"adapter": "collect"}]})


# ── library size & wiring ────────────────────────────────────────────────────


def test_rule_library_ships_15_plus_rules():
    rules = load_rules()
    assert len(rules) >= 15, f"expected >= 15 YAML rules, got {len(rules)}"
    names = list(rules)
    assert len(names) == len(set(names)), "rule names must be unique"
    for rule in rules.values():
        assert rule.predicate in PREDICATES, rule.name
        assert rule.severity in {"info", "low", "medium", "high"}
        assert 0.0 <= rule.confidence <= 1.0
        assert all(isinstance(v, str) for v in rule.params.values())


def test_predicate_registry_has_15_plus_predicates():
    assert len(predicate_names()) >= 15


def test_playbooks_reference_15_plus_distinct_rules():
    referenced: set[str] = set()
    for playbook in load_playbooks().values():
        assert playbook.rule_names, playbook.name
        assert len(playbook.correlation_rules) >= 5, playbook.name
        referenced.update(playbook.rule_names)
    assert len(referenced) >= 15, f"playbooks reference only {len(referenced)} rules"
    # every referenced rule actually resolves into the playbook
    library = load_rules()
    for playbook in load_playbooks().values():
        resolved = {r.name for r in playbook.correlation_rules}
        assert set(playbook.rule_names) <= resolved
        for name in playbook.rule_names:
            assert library[name].predicate in PREDICATES


def test_parse_playbook_rejects_unknown_rule_name():
    bad = {"name": "x", "target_types": ["domain"],
           "steps": [{"adapter": "collect"}], "rule_names": ["no_such_rule"]}
    try:
        parse_playbook(bad)
    except ValueError as exc:
        assert "unknown rule" in str(exc)
    else:
        raise AssertionError("expected ValueError for unknown rule name")


def test_parse_playbook_rejects_duplicate_rule_names():
    bad = {"name": "x", "target_types": ["domain"], "steps": [{"adapter": "collect"}],
           "rule_names": ["degraded_sources"],
           "correlation_rules": [{"name": "degraded_sources", "predicate": "collection_errors"}]}
    try:
        parse_playbook(bad)
    except ValueError as exc:
        assert "duplicate correlation rule" in str(exc)
    else:
        raise AssertionError("expected ValueError for duplicate rule")


def test_rule_params_override_playbook_params_per_rule():
    # coverage_gaps declares expected_sources via rule params
    playbook = parse_playbook({
        "name": "gap_probe", "target_types": ["domain"],
        "steps": [{"adapter": "collect"}],
        "rule_names": ["coverage_gaps"],
    })
    rule = playbook.correlation_rules[0]
    assert rule.params.get("expected_sources") == "crt.sh,dns-rdap"
    # evidence missing dns-rdap → fires; craft rule override that expects only crt.sh
    evidence = [Evidence(source="crt.sh", target="example.com", data={"count": 1})]
    ctx = _ctx(playbook=playbook, evidence=evidence, entities=[], target="example.com",
               target_type="domain")
    findings = evaluate_rules(ctx)
    assert findings and "dns-rdap" in findings[0]["detail"]

    overridden = dict(playbook.model_dump())
    overridden["rule_names"] = []
    overridden["correlation_rules"] = [{
        "name": "gap_probe_only_crt", "predicate": "evidence_gap",
        "params": {"expected_sources": "crt.sh"},
    }]
    playbook2 = parse_playbook(overridden)
    assert not evaluate_rules(_ctx(playbook=playbook2, evidence=evidence, target="example.com",
                                   target_type="domain"))


# ── Phase 3 predicates ───────────────────────────────────────────────────────


def test_predicate_stale_observation():
    old = Evidence(source="crt.sh", target="example.com", data={"count": 1},
                   observed_at=NOW - timedelta(days=45))
    fresh = Evidence(source="crt.sh", target="other.com", data={"count": 1})
    findings = PREDICATES["stale_observation"](_ctx(evidence=[old, fresh]))
    assert len(findings) == 1
    assert "45" in findings[0]["detail"] or "44" in findings[0]["detail"]


def test_predicate_corroborated_and_single_source_entity():
    a = Evidence(source="system-dns", target="example.com", data={"addresses": ["1.2.3.4"]})
    b = Evidence(source="crt.sh", target="example.com", data={"count": 1})
    solo = Evidence(source="rdap.org", target="solo.com", data={})

    corroborated = PREDICATES["corroborated_entity"](_ctx(evidence=[a, b, solo]))
    assert len(corroborated) == 1
    assert corroborated[0]["entities"] == ["example.com"]
    assert "2 sources" in corroborated[0]["detail"]

    # opt-in flag: off by default
    assert PREDICATES["single_source_entity"](_ctx(evidence=[a, b, solo])) == []
    flagged = _ctx(evidence=[a, b, solo], params={"warn_single_source": "true"})
    singles = PREDICATES["single_source_entity"](flagged)
    # solo.com and the ip 1.2.3.4 each rest on a single source
    assert len(singles) == 2
    assert any(f["entities"] == ["solo.com"] for f in singles)
    assert any(f["entities"] == ["1.2.3.4"] for f in singles)


def test_predicate_conflicting_addresses():
    a = Evidence(source="system-dns", target="example.com", data={"addresses": ["1.2.3.4"]})
    b = Evidence(source="system-dns", target="example.com", data={"addresses": ["5.6.7.8"]})
    same = Evidence(source="system-dns", target="ok.com", data={"addresses": ["9.9.9.9"]})
    findings = PREDICATES["conflicting_addresses"](_ctx(evidence=[a, b, same]))
    assert len(findings) == 1
    assert findings[0]["entities"] == ["example.com"]
    assert PREDICATES["conflicting_addresses"](_ctx(evidence=[a, same])) == []


def test_predicate_email_domain_mismatch():
    ctx = _ctx(entities=[("email", "victim@evil.com"), ("email", "ops@example.com")],
               target="example.com", target_type="domain")
    findings = PREDICATES["email_domain_mismatch"](ctx)
    assert len(findings) == 1
    assert findings[0]["entities"] == ["victim@evil.com"]
    # no root derivable (no brand param, no target) → silent
    assert PREDICATES["email_domain_mismatch"](
        FindingContext(playbook=_bare_playbook(), entities=[("email", "a@b.com")])) == []


def test_predicate_cross_domain_redirect_and_insecure_scheme():
    hop = Evidence(source="http-head", target="https://a.example.com/go",
                   data={"final_url": "https://login.evil.net/x", "https": True})
    same_host = Evidence(source="http-head", target="https://a.example.com/go",
                         data={"final_url": "https://a.example.com/next", "https": True})
    plain = Evidence(source="http-head", target="http://plain.example.com/",
                     data={"https": False})

    hops = PREDICATES["cross_domain_redirect"](_ctx(evidence=[hop, same_host]))
    assert len(hops) == 1
    assert hops[0]["entities"] == ["login.evil.net"]

    insecure = PREDICATES["insecure_scheme"](_ctx(evidence=[hop, plain]))
    assert len(insecure) == 1
    assert insecure[0]["entities"] == ["http://plain.example.com/"]


def test_predicate_email_auth_gaps():
    permissive = Evidence(source="dns-rdap", target="example.com", data={
        "records": {"TXT": ["v=spf1 +all", "v=DMARC1; p=none"]},
    })
    findings = PREDICATES["email_auth_gaps"](_ctx(evidence=[permissive]))
    assert len(findings) == 1  # SPF '+all' fires; DMARC present
    assert findings[0]["severity"] == "high"

    none = Evidence(source="dns-rdap", target="bare.com", data={"records": {"TXT": []}})
    findings = PREDICATES["email_auth_gaps"](_ctx(evidence=[none]))
    assert len(findings) == 2  # missing SPF + missing DMARC
    details = " | ".join(f["detail"] for f in findings)
    assert "no SPF" in details and "no DMARC" in details

    good = Evidence(source="dns-rdap", target="ok.com", data={
        "records": {"TXT": ["v=spf1 -all", "v=DMARC1; p=reject"]},
    })
    assert PREDICATES["email_auth_gaps"](_ctx(evidence=[good])) == []


def test_predicate_new_registration():
    recent = Evidence(source="dns-rdap", target="fresh.com", data={
        "rdap": {"events": [{"eventAction": "registration",
                             "eventDate": (NOW - timedelta(days=10)).isoformat()}]},
    })
    old = Evidence(source="dns-rdap", target="old.com", data={
        "rdap": {"events": [{"eventAction": "registration",
                             "eventDate": (NOW - timedelta(days=900)).isoformat()}]},
    })
    broken = Evidence(source="dns-rdap", target="weird.com", data={
        "rdap": {"events": [{"eventAction": "registration", "eventDate": "not-a-date"}]},
    })
    findings = PREDICATES["new_registration"](_ctx(evidence=[recent, old, broken]))
    assert len(findings) == 1
    assert findings[0]["entities"] == ["fresh.com"]


def test_predicate_tls_expiry_and_weak_tls():
    expired = (NOW - timedelta(days=3)).strftime("%b %d %H:%M:%S %Y GMT")
    soon = (NOW + timedelta(days=5)).strftime("%b %d %H:%M:%S %Y GMT")
    far = (NOW + timedelta(days=200)).strftime("%b %d %H:%M:%S %Y GMT")
    evidence = [
        Evidence(source="tls", target="dead.example.com", data={"not_after": expired, "version": "TLSv1.2"}),
        Evidence(source="tls", target="soon.example.com", data={"not_after": soon, "version": "TLSv1.3"}),
        Evidence(source="tls", target="ok.example.com", data={"not_after": far, "version": "TLSv1.3"}),
        Evidence(source="tls", target="legacy.example.com", data={"not_after": far, "version": "TLSv1"}),
        Evidence(source="tls", target="garbage.example.com", data={"not_after": "??", "version": "TLSv1.3"}),
    ]
    expiry = PREDICATES["tls_expiry"](_ctx(evidence=evidence))
    assert len(expiry) == 2
    assert any(f["severity"] == "high" for f in expiry)
    assert any(f["severity"] == "medium" for f in expiry)

    weak = PREDICATES["weak_tls"](_ctx(evidence=evidence))
    assert len(weak) == 1
    assert weak[0]["entities"] == ["legacy.example.com"]


def test_predicate_lookalike_username():
    ctx = _ctx(entities=[("username", "examp1e"), ("username", "alice"), ("username", "exa")],
               target="example.com", target_type="domain")
    findings = PREDICATES["lookalike_username"](ctx)
    assert len(findings) == 1
    assert findings[0]["entities"] == ["examp1e"]
    # without a brand/root there is nothing to compare against
    assert PREDICATES["lookalike_username"](
        FindingContext(playbook=_bare_playbook(), entities=[("username", "examp1e")])) == []


def test_predicate_evidence_gap():
    missing = PREDICATES["evidence_gap"](_ctx(
        evidence=[], params={"expected_sources": "crt.sh, dns-rdap"}))
    assert len(missing) == 1
    assert missing[0]["detail"] == "coverage gap: no observations from crt.sh, dns-rdap"

    covered = PREDICATES["evidence_gap"](_ctx(
        evidence=[Evidence(source="crt.sh", target="example.com", data={"count": 1})],
        params={"expected_sources": "crt.sh"}))
    assert covered == []
    assert PREDICATES["evidence_gap"](_ctx(evidence=[])) == []  # no expectation → silent
