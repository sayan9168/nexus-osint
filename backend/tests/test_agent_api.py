"""Automation Engine API tests (Phase 2.1–2.4).

Playbook catalog, run dispatch (thread + Celery-degradation), bounded pipeline
execution with stubbed adapters, cancellation, RBAC, and the human-in-the-loop
evidence verification endpoints (including the /api/evidence alias).
"""
from __future__ import annotations

import time
import uuid

import pytest
from fastapi.testclient import TestClient

FORBIDDEN = (401, 403, 429)


# ── fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def client():
    import main

    with TestClient(main.app, raise_server_exceptions=False) as c:
        yield c


@pytest.fixture(scope="module")
def admin_headers():
    from osint_core.auth import create_user, issue_session

    user = create_user("admx_" + uuid.uuid4().hex[:8], "Admin-password-123", "admin")
    return {"Authorization": f"Bearer {issue_session(user)}"}


@pytest.fixture(scope="module")
def analyst_headers():
    from osint_core.auth import create_user, issue_session

    user = create_user("anlx_" + uuid.uuid4().hex[:8], "Analyst-password-123", "analyst")
    return {"Authorization": f"Bearer {issue_session(user)}"}


@pytest.fixture(scope="module")
def viewer_headers():
    from osint_core.auth import create_user, issue_session

    user = create_user("vwx_" + uuid.uuid4().hex[:8], "Viewer-password-123", "viewer")
    return {"Authorization": f"Bearer {issue_session(user)}"}


@pytest.fixture(scope="module")
def case_id(client, admin_headers):
    resp = client.post(
        "/api/v1/cases/",
        json={"name": "agents-case", "description": "phase 2", "authorized": True},
        headers=admin_headers,
    )
    assert resp.status_code == 200
    return resp.json()["id"]


@pytest.fixture(scope="module")
def stub_adapters():
    """Deterministic adapter stubs — no outbound network from agent runs."""
    import agents.agents as agent_mod
    import agents.pipeline as pipe_mod
    from osint_core.models import Evidence

    original = (agent_mod.run_adapter, pipe_mod.run_adapter)

    async def fake(name, target, entity_type):
        if name == "collect" and entity_type == "domain":
            return [Evidence(source="system-dns", target=target,
                             data={"hostname": target, "addresses": ["93.184.216.34"]})]
        if name == "dns_rdap" and entity_type == "domain":
            return [Evidence(source="dns-rdap", target=target, data={"records": {}})]
        if name == "crt_subdomains" and entity_type == "domain":
            seed = target.split(".")[0]
            return [Evidence(source="crt.sh", target=target,
                             data={"count": 3, "names": [f"{seed}-cdn.example.net", target]})]
        if name == "reverse_dns" and entity_type == "ip":
            return [Evidence(source="reverse-dns", target=target, data={"error": "no PTR"})]
        return []

    agent_mod.run_adapter = fake
    pipe_mod.run_adapter = fake
    yield
    agent_mod.run_adapter, pipe_mod.run_adapter = original


def _wait_run(client, run_id, headers, want=("completed",), timeout=45.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        resp = client.get(f"/api/v1/agents/runs/{run_id}", headers=headers)
        assert resp.status_code == 200, resp.text
        last = resp.json()
        if last["status"] in want:
            return last
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} never reached {want}; last={last and last['status']}")


# ── playbooks (2.3) ─────────────────────────────────────────────────────────


def test_playbook_catalog(client, analyst_headers):
    resp = client.get("/api/v1/agents/playbooks", headers=analyst_headers)
    assert resp.status_code == 200
    names = {p["name"] for p in resp.json()["playbooks"]}
    assert {"brand_protection", "phishing_investigation", "exposed_ai_infra"} <= names
    brand = next(p for p in resp.json()["playbooks"] if p["name"] == "brand_protection")
    assert brand["target_types"] == ["domain"]
    assert brand["steps"] and brand["followups"] and brand["correlation_rules"]


def test_playbook_detail_and_unknown(client, analyst_headers):
    resp = client.get("/api/v1/agents/playbooks/phishing_investigation", headers=analyst_headers)
    assert resp.status_code == 200
    assert resp.json()["max_depth"] >= 1
    assert client.get("/api/v1/agents/playbooks/nope", headers=analyst_headers).status_code == 404


# ── run dispatch (2.1) ──────────────────────────────────────────────────────


def test_start_run_requires_explicit_authorization(client, analyst_headers, case_id):
    body = {"playbook": "brand_protection", "target": "example.com",
            "target_type": "domain", "case_id": case_id}
    resp = client.post("/api/v1/agents/run", json=body, headers=analyst_headers)
    assert resp.status_code == 400
    assert "authorization" in resp.json()["detail"].lower()


def test_start_run_validates_playbook_target_and_case(client, analyst_headers, case_id):
    base = {"target": "example.com", "target_type": "domain", "authorized": True, "case_id": case_id}
    resp = client.post("/api/v1/agents/run", json={**base, "playbook": "missing_playbook"}, headers=analyst_headers)
    assert resp.status_code == 404
    resp = client.post("/api/v1/agents/run", json={**base, "playbook": "brand_protection", "target_type": "ip"},
                       headers=analyst_headers)
    assert resp.status_code == 400  # brand_protection only accepts domains
    resp = client.post("/api/v1/agents/run",
                       json={**base, "playbook": "brand_protection", "case_id": str(uuid.uuid4())},
                       headers=analyst_headers)
    assert resp.status_code == 404  # unknown case


def test_agent_endpoints_rbac(client, viewer_headers, analyst_headers, case_id):
    body = {"playbook": "brand_protection", "target": "example.com",
            "target_type": "domain", "authorized": True, "case_id": case_id}
    # viewers may read runs/playbooks but never dispatch or cancel
    assert client.get("/api/v1/agents/playbooks", headers=viewer_headers).status_code == 200
    assert client.get("/api/v1/agents/runs", headers=viewer_headers).status_code == 200
    assert client.post("/api/v1/agents/run", json=body, headers=viewer_headers).status_code == 403
    assert client.post(f"/api/v1/agents/runs/{uuid.uuid4()}/cancel", headers=viewer_headers).status_code == 403


def test_full_run_flow_with_pipeline(client, analyst_headers, case_id, stub_adapters):
    body = {"playbook": "brand_protection", "target": "example.com",
            "target_type": "domain", "authorized": True, "case_id": case_id}
    resp = client.post("/api/v1/agents/run", json=body, headers=analyst_headers)
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["status"] == "queued"
    assert payload["dispatch"] in {"thread", "celery"}

    run = _wait_run(client, payload["id"], analyst_headers)
    assert run["status"] == "completed", run.get("error")

    # agent chain events cover all five agents
    agents_seen = {e["agent"] for e in run["events"]}
    assert {"collector", "validator", "correlator", "analyst", "reporter"} <= agents_seen

    # the pub/sub pipeline queued and completed follow-up queries
    assert run["queue"], "pipeline_queue rows expected"
    assert all(q["status"] == "done" for q in run["queue"]), run["queue"]
    assert run["result"]["queue"]["queued"] >= 1

    # report structure
    report = run["result"]["report"]
    assert report["counts"]["evidence"] >= 1
    assert report["ai_assisted"] is True
    assert report["findings"] or report["counts"]["entities"] >= 1

    # collected evidence landed in the bound case (provenance preserved)
    case = client.get(f"/api/v1/cases/{case_id}", headers=analyst_headers).json()
    assert case["evidence"], "run evidence must be stored on the case"
    assert all(ev.get("provenance_hash") for ev in case["evidence"])

    # audit trail: run start + completion
    from osint_core.persistence import db

    actions = {r["action"] for r in db.execute(
        "SELECT action FROM audit_events WHERE resource=?", (payload["id"],))}
    assert {"agent.run", "agent.run.complete"} <= actions

    # runs list exposes the run
    listing = client.get("/api/v1/agents/runs", headers=analyst_headers).json()["runs"]
    assert payload["id"] in {r["id"] for r in listing}


def test_dispatch_degrades_when_celery_unavailable(client, analyst_headers, case_id, stub_adapters,
                                                   monkeypatch):
    monkeypatch.setenv("NEXUS_USE_CELERY", "true")
    from agents.orchestrator import create_run, dispatch_run

    run = create_run("phishing_investigation", "https://example.com/login", "url",
                     created_by="tester", case_id=case_id)
    # broker refused → logged warning → local thread fallback (never a hang)
    assert dispatch_run(run["id"]) in {"thread", "celery"}
    final = _wait_run(client, run["id"], analyst_headers, want=("completed", "failed"))
    assert final["status"] == "completed", final.get("error")


def test_celery_task_executes_eagerly(stub_adapters, case_id):
    from agents.orchestrator import create_run
    from agents.tasks import run_agent_playbook

    run = create_run("exposed_ai_infra", "93.184.216.34", "ip", created_by="tester", case_id=case_id)
    result = run_agent_playbook.apply(args=[run["id"]]).get()
    assert result["status"] in {"completed", "cancelled"}
    from osint_core.persistence import db

    row = db.execute("SELECT status FROM agent_runs WHERE id=?", (run["id"],))[0]
    assert row["status"] == "completed"


def test_cancel_run_flow(client, analyst_headers, case_id, stub_adapters):
    import asyncio

    from agents.orchestrator import create_run, execute_run

    run = create_run("brand_protection", "example.org", "domain", created_by="tester", case_id=case_id)
    resp = client.post(f"/api/v1/agents/runs/{run['id']}/cancel", headers=analyst_headers)
    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"
    # executing a cancelled run must not resurrect it
    outcome = asyncio.run(execute_run(run["id"]))
    assert outcome["status"] == "cancelled"
    # unknown run → 404
    assert client.post(f"/api/v1/agents/runs/{uuid.uuid4()}/cancel", headers=analyst_headers).status_code == 404


# ── HITL evidence verification (2.4) ────────────────────────────────────────


@pytest.fixture(scope="module")
def evidence_id(client, analyst_headers, case_id):
    from osint_core.models import Evidence
    from osint_core.cases import store

    item = Evidence(source="crt.sh", target="verify-me.example.com",
                    data={"count": 2, "names": ["a.verify-me.example.com"]})
    store.add_evidence(case_id, item)
    return item.id


def test_verify_confirm_adjusts_confidence_and_stores_feedback(client, analyst_headers, evidence_id):
    before = client.get(f"/api/v1/evidence/{evidence_id}/feedback", headers=analyst_headers)
    assert before.status_code == 200 and before.json()["feedback"] == []

    resp = client.post(f"/api/v1/evidence/{evidence_id}/verify",
                       json={"verdict": "confirmed", "note": "matches passive DNS"},
                       headers=analyst_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["verdict"] == "confirmed"
    assert body["confidence"] == pytest.approx(min(1.0, body["previous_confidence"] + 0.15))

    history = client.get(f"/api/v1/evidence/{evidence_id}/feedback", headers=analyst_headers).json()
    assert len(history["feedback"]) == 1
    assert history["feedback"][0]["verdict"] == "confirmed"
    assert history["feedback"][0]["note"] == "matches passive DNS"


def test_verify_reject_lowers_confidence(client, analyst_headers, evidence_id):
    history = client.get(f"/api/v1/evidence/{evidence_id}/feedback", headers=analyst_headers).json()
    assert len(history["feedback"]) == 1  # the confirm from the previous test
    resp = client.post(f"/api/v1/evidence/{evidence_id}/verify",
                       json={"verdict": "rejected"}, headers=analyst_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["confidence"] == pytest.approx(max(0.0, body["previous_confidence"] - 0.30))
    # history now includes both verdicts
    history = client.get(f"/api/v1/evidence/{evidence_id}/feedback", headers=analyst_headers).json()
    assert [f["verdict"] for f in history["feedback"]] == ["confirmed", "rejected"]


def test_verify_rbac_and_alias(client, viewer_headers, analyst_headers, evidence_id, case_id):
    # viewer cannot confirm/reject (case:write) but may read history
    assert client.post(f"/api/v1/evidence/{evidence_id}/verify",
                       json={"verdict": "confirmed"}, headers=viewer_headers).status_code == 403
    assert client.get(f"/api/v1/evidence/{evidence_id}/feedback", headers=viewer_headers).status_code == 200

    # canonical alias outside /api/v1 mirrors the same handler
    resp = client.post(f"/api/evidence/{evidence_id}/verify",
                       json={"verdict": "confirmed"}, headers=analyst_headers)
    assert resp.status_code == 200
    assert resp.json()["confidence"] <= 1.0

    # verification is audit-logged
    from osint_core.persistence import db

    actions = {r["action"] for r in db.execute(
        "SELECT action FROM audit_events WHERE resource=?", (evidence_id,))}
    assert "evidence.verify" in actions


def test_verify_unknown_evidence_404(client, analyst_headers):
    missing = str(uuid.uuid4())
    resp = client.post(f"/api/v1/evidence/{missing}/verify",
                       json={"verdict": "confirmed"}, headers=analyst_headers)
    assert resp.status_code == 404
    assert client.get(f"/api/v1/evidence/{missing}/feedback", headers=analyst_headers).status_code == 404
    # alias too
    assert client.post(f"/api/evidence/{missing}/verify",
                       json={"verdict": "rejected"}, headers=analyst_headers).status_code == 404


def test_verify_rejects_unknown_verdict(client, analyst_headers, evidence_id):
    resp = client.post(f"/api/v1/evidence/{evidence_id}/verify",
                       json={"verdict": "shrug"}, headers=analyst_headers)
    assert resp.status_code == 422  # schema-level Literal enforcement
