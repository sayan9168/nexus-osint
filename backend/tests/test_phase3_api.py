"""Phase 3 API tests — entity resolution, identity correlation, scoring explain."""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client():
    import main

    with TestClient(main.app, raise_server_exceptions=False) as c:
        yield c


@pytest.fixture(scope="module")
def admin_headers():
    from osint_core.auth import create_user, issue_session

    user = create_user("admp3_" + uuid.uuid4().hex[:8], "Admin-password-123", "admin")
    return {"Authorization": f"Bearer {issue_session(user)}"}


@pytest.fixture(scope="module")
def viewer_headers():
    from osint_core.auth import create_user, issue_session

    user = create_user("vwp3_" + uuid.uuid4().hex[:8], "Viewer-password-123", "viewer")
    return {"Authorization": f"Bearer {issue_session(user)}"}


@pytest.fixture(scope="module")
def case_id(client, admin_headers):
    resp = client.post("/api/v1/cases/",
                       json={"name": "phase3-case", "description": "p3", "authorized": True},
                       headers=admin_headers)
    assert resp.status_code == 200
    case_id = resp.json()["id"]
    # seed evidence: one identity-carrying record + one plain record
    from osint_core.cases import store
    from osint_core.models import Evidence

    store.add_evidence(case_id, Evidence(
        source="http-head", target="https://github.com/alice",
        data={"platform": "GitHub", "username": "alice", "email": "alice@example.com",
              "profile_url": "https://github.com/alice"}))
    store.add_evidence(case_id, Evidence(
        source="crt.sh", target="example.com", data={"count": 2, "names": ["a.example.com"]}))
    return case_id


# ── entity resolution ────────────────────────────────────────────────────────


def test_resolve_explicit_entities(client, viewer_headers):
    resp = client.post("/api/v1/entities/resolve", headers=viewer_headers, json={
        "entities": [
            {"type": "domain", "value": "Example.com"},
            {"type": "domain", "value": "example.com."},
            {"type": "ip", "value": "2001:DB8::1"},
            {"type": "ip", "value": "not-an-ip"},
        ],
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["counts"]["clusters"] == 2
    assert body["counts"]["invalid"] == 1
    domains = next(c for c in body["clusters"] if c["type"] == "domain")
    assert domains["canonical"] == "example.com"
    assert len(domains["aliases"]) == 2


def test_resolve_from_case(client, viewer_headers, case_id):
    resp = client.post("/api/v1/entities/resolve", headers=viewer_headers,
                       json={"case_id": case_id})
    assert resp.status_code == 200, resp.text
    values = {(c["type"], c["canonical"]) for c in resp.json()["clusters"]}
    assert ("domain", "example.com") in values
    assert ("url", "https://github.com/alice") in values
    assert ("domain", "a.example.com") in values  # from the crt.sh evidence


def test_resolve_argument_validation(client, viewer_headers, case_id):
    both = client.post("/api/v1/entities/resolve", headers=viewer_headers,
                       json={"case_id": case_id, "entities": [{"type": "domain", "value": "x.com"}]})
    assert both.status_code == 400
    neither = client.post("/api/v1/entities/resolve", headers=viewer_headers, json={})
    assert neither.status_code == 400
    missing_case = client.post("/api/v1/entities/resolve", headers=viewer_headers,
                               json={"case_id": str(uuid.uuid4())})
    assert missing_case.status_code == 404
    bad_type = client.post("/api/v1/entities/resolve", headers=viewer_headers,
                           json={"entities": [{"type": "blockchain", "value": "x"}]})
    assert bad_type.status_code == 422


# ── identity correlation ─────────────────────────────────────────────────────


def test_correlate_explicit_observations(client, viewer_headers):
    resp = client.post("/api/v1/identity/correlate", headers=viewer_headers, json={
        "observations": [
            {"platform": "GitHub", "handle": "alice", "email": "alice@example.com"},
            {"platform": "twitter", "handle": "alice", "email": "alice@example.com"},
            {"platform": "pastebin", "handle": "unrelated_person"},
        ],
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["counts"] == {"observations": 3, "clusters": 2, "linked": 1}
    assert body["clusters"][0]["confidence"] >= body["clusters"][1]["confidence"]
    assert body["note"]  # guard-rails note always present


def test_correlate_from_case_evidence(client, viewer_headers, case_id):
    resp = client.post("/api/v1/identity/correlate", headers=viewer_headers,
                       json={"case_id": case_id})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["counts"]["observations"] == 1  # only the github record carries identity keys
    assert body["clusters"][0]["handles"] == {"github": "alice"}


def test_correlate_argument_validation(client, viewer_headers, case_id):
    both = client.post("/api/v1/identity/correlate", headers=viewer_headers,
                       json={"case_id": case_id, "observations": [
                           {"platform": "x", "handle": "y"}]})
    assert both.status_code == 400
    neither = client.post("/api/v1/identity/correlate", headers=viewer_headers, json={})
    assert neither.status_code == 400
    missing = client.post("/api/v1/identity/correlate", headers=viewer_headers,
                          json={"case_id": str(uuid.uuid4())})
    assert missing.status_code == 404


def test_correlate_empty_case_returns_graceful_note(client, viewer_headers, admin_headers):
    resp = client.post("/api/v1/cases/",
                       json={"name": "empty-p3", "authorized": True}, headers=admin_headers)
    empty_id = resp.json()["id"]
    body = client.post("/api/v1/identity/correlate", headers=viewer_headers,
                       json={"case_id": empty_id}).json()
    assert body["clusters"] == []
    assert "No identity observations" in body["note"]


# ── scoring explain ──────────────────────────────────────────────────────────


def test_explain_preview_mode(client, viewer_headers):
    resp = client.post("/api/v1/scoring/explain", headers=viewer_headers, json={
        "source": "crt.sh", "base": 0.7, "source_trust": 0.9,
        "corroborating_sources": 3, "age_days": 10,
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["mode"] == "preview"
    assert body["model"] == "nexus-confidence-v1"
    assert 0.0 < body["score"] <= 1.0
    assert body["components"]["corroboration_factor"] == 1.30
    assert any("corroboration" in f for f in body["factors"])


def test_explain_preview_derives_trust_from_source(client, viewer_headers):
    body = client.post("/api/v1/scoring/explain", headers=viewer_headers,
                       json={"source": "rdap.org", "base": 1.0}).json()
    assert body["inputs"]["source_trust"] == 0.95


def test_explain_case_mode_with_aggregate(client, viewer_headers, case_id):
    resp = client.post("/api/v1/scoring/explain", headers=viewer_headers,
                       json={"case_id": case_id})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["mode"] == "case"
    assert len(body["results"]) == 2
    assert body["aggregate"]["evidence_count"] == 2
    for result in body["results"]:
        assert 0.0 <= result["score"] <= 1.0
        assert result["level"] in {"high", "medium", "low", "minimal"}
        assert "feedback" in result


def test_explain_evidence_ids_mode(client, viewer_headers, case_id):
    case = client.get(f"/api/v1/cases/{case_id}", headers=viewer_headers).json()
    evidence_id = case["evidence"][0]["id"]
    resp = client.post("/api/v1/scoring/explain", headers=viewer_headers,
                       json={"evidence_ids": [evidence_id]})
    assert resp.status_code == 200, resp.text
    assert resp.json()["results"][0]["evidence_id"] == evidence_id

    missing = client.post("/api/v1/scoring/explain", headers=viewer_headers,
                          json={"evidence_ids": [str(uuid.uuid4())]})
    assert missing.status_code == 404


def test_explain_argument_validation(client, viewer_headers, case_id):
    both = client.post("/api/v1/scoring/explain", headers=viewer_headers,
                       json={"case_id": case_id, "evidence_ids": ["x"]})
    assert both.status_code == 400
    neither = client.post("/api/v1/scoring/explain", headers=viewer_headers, json={})
    assert neither.status_code == 400


# ── authn/authz ──────────────────────────────────────────────────────────────


def test_phase3_endpoints_require_authentication(client):
    for path in ("/api/v1/entities/resolve", "/api/v1/identity/correlate",
                 "/api/v1/scoring/explain"):
        resp = client.post(path, json={})
        assert resp.status_code == 401, path


def test_phase3_endpoints_rbac(client, viewer_headers):
    # viewers hold case:read → allowed (read-only analytics)
    for path, body in (
        ("/api/v1/entities/resolve", {"entities": [{"type": "domain", "value": "a.com"}]}),
        ("/api/v1/identity/correlate", {"observations": [{"platform": "gh", "handle": "a"}]}),
        ("/api/v1/scoring/explain", {"base": 0.5}),
    ):
        assert client.post(path, json=body, headers=viewer_headers).status_code == 200, path
