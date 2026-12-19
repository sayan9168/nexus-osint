"""Phase 4 usage dashboard aggregation tests."""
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
def viewer_headers():
    from osint_core.auth import create_user, issue_session

    user = create_user("vwdash_" + uuid.uuid4().hex[:8], "Viewer-password-123", "viewer")
    return {"Authorization": f"Bearer {issue_session(user)}"}


def test_dashboard_requires_auth(client):
    resp = client.get("/api/v1/usage/dashboard")
    assert resp.status_code == 401


def test_dashboard_shape(client, viewer_headers):
    resp = client.get("/api/v1/usage/dashboard", headers=viewer_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["model"] == "usage-dashboard-v1"
    assert "generated_at" in body
    # cases
    assert body["cases"]["total"] >= 0
    assert isinstance(body["cases"]["by_status"], dict)
    # evidence: source histogram, verdict histogram, bounded average
    assert body["evidence"]["total"] >= 0
    assert isinstance(body["evidence"]["by_source"], dict)
    assert isinstance(body["evidence"]["by_verdict"], dict)
    assert 0.0 <= body["evidence"]["avg_confidence"] <= 1.0
    # structure counts
    for key in ("entities", "relationships", "users"):
        assert body[key]["total"] >= 0
    assert isinstance(body["jobs"]["by_status"], dict)
    assert isinstance(body["agent_runs"]["by_status"], dict)
    assert isinstance(body["pipeline_queue"]["by_status"], dict)
    # audit: absolute totals with rolling windows
    audit = body["audit_events"]
    assert audit["total"] >= 0
    assert 0 <= audit["last_24h"] <= audit["total"]
    assert 0 <= audit["last_7d"] <= audit["total"]
    # roles + export formats (Phase 4)
    assert isinstance(body["users"]["by_role"], dict)
    assert body["reports"]["formats"] == ["md", "html", "json", "pdf", "docx"]


def test_dashboard_is_aggregate_only(client, viewer_headers):
    """Aggregate-only contract: only count-shaped keys, no content payloads."""
    resp = client.get("/api/v1/usage/dashboard", headers=viewer_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) == {
        "model", "generated_at", "cases", "evidence", "entities", "relationships",
        "jobs", "agent_runs", "pipeline_queue", "audit_events", "users",
        "reports", "note",
    }
    # every histogram value is an int; no strings other than status/role/format labels
    for histogram in (
        body["cases"]["by_status"], body["evidence"]["by_source"],
        body["evidence"]["by_verdict"], body["jobs"]["by_status"],
        body["agent_runs"]["by_status"], body["pipeline_queue"]["by_status"],
        body["users"]["by_role"],
    ):
        assert all(isinstance(v, int) and v >= 0 for v in histogram.values())
