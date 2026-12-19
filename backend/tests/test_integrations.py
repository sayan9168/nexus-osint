"""Phase 8 tests — MISP / TheHive / Elastic exports (env-gated, audited)."""
from __future__ import annotations

import types
import uuid

import pytest
from fastapi.testclient import TestClient
from urllib.parse import urlparse


@pytest.fixture(scope="module")
def client():
    import main

    with TestClient(main.app, raise_server_exceptions=False) as c:
        yield c


@pytest.fixture(scope="module")
def admin_headers():
    from osint_core.auth import create_user, issue_session

    user = create_user("admig_" + uuid.uuid4().hex[:8], "Admin-password-123", "admin")
    return {"Authorization": f"Bearer {issue_session(user)}"}


@pytest.fixture(scope="module")
def analyst_headers():
    from osint_core.auth import create_user, issue_session

    user = create_user("anaig_" + uuid.uuid4().hex[:8], "Analyst-password-123", "analyst")
    return {"Authorization": f"Bearer {issue_session(user)}"}


@pytest.fixture(scope="module")
def viewer_headers():
    from osint_core.auth import create_user, issue_session

    user = create_user("vwig_" + uuid.uuid4().hex[:8], "Viewer-password-123", "viewer")
    return {"Authorization": f"Bearer {issue_session(user)}"}


@pytest.fixture()
def case_id(client, admin_headers):
    resp = client.post("/api/v1/cases/",
                       json={"name": "integ-case", "description": "p8",
                             "authorized": True},
                       headers=admin_headers)
    cid = resp.json()["id"]
    from osint_core.cases import store
    from osint_core.models import Evidence

    store.add_evidence(cid, Evidence(source="crt.sh", target="example.com",
                                     data={}, confidence=0.9))
    from osint_core.intelligence import upsert_entity

    upsert_entity(cid, "domain", "example.com")
    upsert_entity(cid, "ip", "203.0.113.7")
    return cid


def _fake_settings(monkeypatch, **overrides):
    import osint_core.integrations as integ

    base = dict(MISP_URL="", MISP_API_KEY="", THEHIVE_URL="",
                THEHIVE_API_KEY="", ELASTIC_URL="", ELASTIC_API_KEY="")
    base.update(overrides)
    fake = types.SimpleNamespace(**base)
    monkeypatch.setattr(integ, "get_settings", lambda: fake)
    return fake


# ── availability / degradation ───────────────────────────────────────────────

def test_availability_unconfigured_by_default():
    from osint_core.integrations import availability

    state = availability()
    assert set(state) == {"misp", "thehive", "elastic"}
    for kind in state:
        assert state[kind]["configured"] is False
        assert "not configured" in state[kind]["reason"]


def test_status_endpoint(client, admin_headers, viewer_headers):
    resp = client.get("/api/v1/integrations/status", headers=admin_headers)
    assert resp.status_code == 200
    assert set(resp.json()["integrations"]) == {"misp", "thehive", "elastic"}
    # status is a case read — viewers may see it
    assert client.get("/api/v1/integrations/status",
                      headers=viewer_headers).status_code == 200


def test_unconfigured_export_degrades_without_sending(client, analyst_headers,
                                                      case_id, monkeypatch):
    import osint_core.integrations as integ

    def _blocked(*a, **k):
        raise AssertionError("no HTTP call may happen when unconfigured")

    monkeypatch.setattr(integ, "safe_post", _blocked)
    resp = client.post("/api/v1/integrations/misp/export",
                       json={"case_id": case_id}, headers=analyst_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "degraded"
    assert "MISP_URL not configured" in body["reason"]
    from osint_core.audit import list_events

    events = [e for e in list_events(30) if e["action"] == "integration.export"]
    assert events and events[0]["metadata"].find('"degraded"') >= 0


# ── payload builders (pure) ──────────────────────────────────────────────────

def test_misp_event_shape(client, admin_headers, case_id):
    from osint_core.integrations import _case_bundle, build_misp_event

    bundle = _case_bundle(case_id)
    event = build_misp_event(bundle)["Event"]
    assert "integ-case" in event["info"]
    assert event["distribution"] == "0"  # org-only distribution by default
    assert any(t["name"] == "nexus-osint:export" for t in event["Tag"])
    values = [a["value"] for a in event["Attribute"]]
    assert any(v == "example.com" for v in values)  # exact canonical, no substring
    assert all(a["to_ids"] is False for a in event["Attribute"])


def test_thehive_case_shape(client, admin_headers, case_id):
    from osint_core.integrations import _case_bundle, build_thehive_case

    bundle = _case_bundle(case_id)
    case = build_thehive_case(bundle)
    assert case["title"].startswith("NEXUS-OSINT")
    assert "case:" + case_id in case["tags"]
    obs_values = {o["value"] for o in case["observables"]}
    assert any(v == "example.com" for v in obs_values)  # exact canonical
    assert all(o["ioc"] is True for o in case["observables"])


def test_elastic_bulk_ndjson(client, admin_headers, case_id):
    import json as _json

    from osint_core.integrations import _case_bundle, build_es_documents

    bundle = _case_bundle(case_id)
    body = build_es_documents(bundle)
    lines = [ln for ln in body.splitlines() if ln]
    assert len(lines) % 2 == 0  # action/meta + doc pairs
    action = _json.loads(lines[0])["index"]
    assert action["_index"] == "nexus-osint-evidence"
    doc = _json.loads(lines[1])
    assert doc["case_id"] == case_id
    assert doc["source"] == "crt.sh"
    assert "@timestamp" in doc


# ── configured delivery ──────────────────────────────────────────────────────

@pytest.mark.parametrize("kind,url,path_key", [
    ("misp", "https://misp.example.local", "/events/add"),
    ("thehive", "https://thehive.example.local", "/case"),
    ("elastic", "https://elastic.example.local", "/_bulk"),
])
def test_configured_export_posts_to_expected_path(client, analyst_headers,
                                                  case_id, monkeypatch,
                                                  kind, url, path_key):
    import osint_core.integrations as integ

    _fake_settings(monkeypatch, **{
        {"misp": "MISP_URL", "thehive": "THEHIVE_URL",
         "elastic": "ELASTIC_URL"}[kind]: url,
        {"misp": "MISP_API_KEY", "thehive": "THEHIVE_API_KEY",
         "elastic": "ELASTIC_API_KEY"}[kind]: "k3y",
    })
    captured: dict = {}

    class FakeResp:
        status_code = 200

    async def fake_post(target, **kwargs):
        captured["target"] = target
        captured["kwargs"] = kwargs
        return FakeResp()

    monkeypatch.setattr(integ, "safe_post", fake_post)
    resp = client.post(f"/api/v1/integrations/{kind}/export",
                       json={"case_id": case_id}, headers=analyst_headers)
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    parsed = urlparse(captured["target"])
    assert parsed.scheme == "https"
    assert parsed.path == path_key
    # auth header style per target
    auth = captured["kwargs"]["headers"].get("Authorization", "")
    if kind == "misp":
        assert auth == "k3y"
    elif kind == "thehive":
        assert auth == "Bearer k3y"
    else:
        assert auth == "ApiKey k3y"


def test_export_blocked_target_is_audited_error(client, analyst_headers,
                                                case_id, monkeypatch):
    """SSRF-blocked target → status error, audited, no exception."""
    import osint_core.integrations as integ

    _fake_settings(monkeypatch, MISP_URL="http://127.0.0.1:9/misp")
    resp = client.post("/api/v1/integrations/misp/export",
                       json={"case_id": case_id}, headers=analyst_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "error"
    assert "blocked" in body["reason"] or "public" in body["reason"]
    from osint_core.audit import list_events

    events = [e for e in list_events(30) if e["action"] == "integration.export"]
    assert any('"blocked"' in e["metadata"] for e in events)


def test_export_non_2xx_surfaces_http_status(client, analyst_headers, case_id,
                                             monkeypatch):
    import osint_core.integrations as integ

    _fake_settings(monkeypatch, THEHIVE_URL="https://thehive.example.local")

    class FakeResp:
        status_code = 401

    async def fake_post(target, **kwargs):
        return FakeResp()

    monkeypatch.setattr(integ, "safe_post", fake_post)
    resp = client.post("/api/v1/integrations/thehive/export",
                       json={"case_id": case_id}, headers=analyst_headers)
    assert resp.status_code == 200
    assert resp.json()["status"] == "error"
    assert resp.json()["http_status"] == 401


# ── API validation + RBAC ────────────────────────────────────────────────────

def test_export_rbac_and_validation(client, admin_headers, analyst_headers,
                                    viewer_headers, case_id):
    # analyst may export (job:run); viewer may not
    assert client.post("/api/v1/integrations/misp/export",
                       json={"case_id": case_id},
                       headers=viewer_headers).status_code == 403
    assert client.post("/api/v1/integrations/misp/export",
                       json={"case_id": case_id}).status_code == 401
    # unknown kind / unknown case → 404
    assert client.post("/api/v1/integrations/nope/export",
                       json={"case_id": case_id},
                       headers=analyst_headers).status_code == 404
    assert client.post("/api/v1/integrations/misp/export",
                       json={"case_id": "missing"},
                       headers=analyst_headers).status_code == 404


def test_export_attempt_is_audited(client, analyst_headers, case_id, monkeypatch):
    import osint_core.integrations as integ

    _fake_settings(monkeypatch, MISP_URL="https://misp.example.local")

    class FakeResp:
        status_code = 200

    async def fake_post(target, **kwargs):
        return FakeResp()

    monkeypatch.setattr(integ, "safe_post", fake_post)
    from osint_core.audit import list_events

    def _case_exports():
        # wide window: audit ids are uuid-random, so never assume ordering
        return [e for e in list_events(500)
                if e["action"] == "integration.export"
                and e["resource"] == case_id]

    before = len(_case_exports())
    client.post("/api/v1/integrations/misp/export",
                json={"case_id": case_id}, headers=analyst_headers)
    after = _case_exports()
    assert len(after) == before + 1
    assert any('"ok"' in e["metadata"] for e in after)
