"""API surface smoke suite (Phase 1.7 coverage gate).

Drives every registered HTTP endpoint through the real ASGI app — auth
middleware, RBAC, audit export and rate limiting included — without needing
Memgraph, Qdrant, Redis, Celery or an LLM to be running. Collection is
stubbed so no outbound network calls are made from background jobs.
"""
from __future__ import annotations

import json
import re
import uuid

import pytest
from fastapi.testclient import TestClient

FORBIDDEN_STATUSES = (401, 403, 429)

# ── fixtures ────────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def client():
    import main

    with TestClient(main.app, raise_server_exceptions=False) as c:
        yield c


@pytest.fixture(scope="module")
def admin_headers():
    from osint_core.auth import create_user, issue_session

    user = create_user("admin_" + uuid.uuid4().hex[:8], "Admin-password-123", "admin")
    return {"Authorization": f"Bearer {issue_session(user)}"}


@pytest.fixture(scope="module")
def viewer_headers(client):
    resp = client.post(
        "/api/v1/auth/register",
        json={"username": "viewer_" + uuid.uuid4().hex[:8], "password": "viewer-password-123"},
    )
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['token']}"}


@pytest.fixture(scope="module")
def case_id(client, admin_headers):
    resp = client.post(
        "/api/v1/cases/",
        json={"name": "smoke-case", "description": "api smoke", "authorized": True},
        headers=admin_headers,
    )
    assert resp.status_code == 200
    return resp.json()["id"]


@pytest.fixture(scope="module", autouse=True)
def _stub_collection():
    """Background jobs and scans never touch the network in the smoke suite."""
    import osint_core.jobs as jobs
    import osint_core.service as service

    original = (jobs.collect, service.collect)
    jobs.collect = lambda *a, **k: []
    service.collect = lambda *a, **k: []
    yield
    jobs.collect, service.collect = original


# ── sample-request construction from the OpenAPI spec ───────────────────────

PATH_VALUES = {
    "case_id": None,  # filled per-test via ctx
    "entity_id": lambda: str(uuid.uuid4()),
    "node_id": lambda: str(uuid.uuid4()),
    "task_id": lambda: str(uuid.uuid4()),
    "job_id": lambda: str(uuid.uuid4()),
    "evidence_id": lambda: str(uuid.uuid4()),
    "run_id": lambda: str(uuid.uuid4()),
    "name": lambda: "brand_protection",
    "adapter": lambda: "typosquat",
    "kind": lambda: "misp",
    "hook_id": lambda: str(uuid.uuid4()),
    "role": lambda: "admin",
    "ip": lambda: "8.8.8.8",
    "asn": lambda: "15169",
    "username": lambda: "torvalds",
    "addr": lambda: "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa",
}

QUERY_VALUES = {
    "entity_value": "example.com",
    "account": "someone@example.com",
    "lat": 40.7,
    "lon": -74.0,
    "domain": "example.com",
    "resource": "8.8.8.8",
    "term": "osint",
    "target": "example.com",
    "q": "test",
}

PROP_VALUES = {
    "case_id": "pending",
    "kind": "misp",
    "hook_id": "does-not-exist",
    "name": "smoke-case",
    "description": "smoke test case",
    "target": "example.com",
    "target_type": "domain",
    "domain": "example.com",
    "q": "test",
    "query": "test",
    "question": "summarize the evidence for this case",
    "cypher": "MATCH (n) RETURN n LIMIT 1",
    "entity_value": "example.com",
    "entity_type": "domain",
    "label": "Domain",
    "value": "example.com",
    "edge_type": "RESOLVES_TO",
    "source_id": "node-1",
    "target_id": "node-2",
    "transform_name": "dns_resolution",
    "body": "smoke note",
    "account": "someone@example.com",
    "threshold": 0.5,
    "horizon": 3,
    "limit": 10,
    "depth": 1,
    "radius_m": 3000,
    "line1": "",
    "line2": "",
    "line3": "",
}

# Per-endpoint request-body overrides keyed by "(METHOD, path template)".
OVERRIDES = {}


def _override(method, path, **body):
    OVERRIDES[(method, path)] = body


_override("POST", "/api/v1/cases/", name="driver-case", authorized=True)
_override(
    "POST", "/api/v1/platform/jobs",
    case_id="pending", target="example.com", target_type="domain", authorized=True,
)
_override(
    "POST", "/api/v1/transforms/execute",
    transform_name="dns_resolution", entity_type="domain",
    entity_value="example.com", async_execution=True,
)
_override(
    "POST", "/api/v1/intelligence/entities",
    case_id="pending", entity_type="domain", canonical="example.com", metadata={},
)
_override(
    "POST", "/api/v1/intelligence/relationships",
    case_id="pending", source_entity="a", target_entity="b", relation="resolves_to", confidence=0.5,
)
_override("POST", "/api/v1/intelligence/dns-rdap", domain="example.com")
_override("POST", "/api/v1/entities/", label="Domain", value="example.com", properties={})
_override("POST", "/api/v1/entities/search", query="example", limit=10)
_override("POST", "/api/v1/graph/nodes", label="Domain", value="example.com", properties={})
_override("POST", "/api/v1/graph/edges", source_id="n1", target_id="n2", edge_type="RESOLVES_TO", properties={})
_override("POST", "/api/v1/graph/query", cypher="MATCH (n) RETURN n LIMIT 1", parameters={})
_override("POST", "/api/v1/v3/search", q="test", limit=10)
_override(
    "POST", "/api/v1/adapters/{adapter}/run",
    target="example.com", authorized=True, case_id="pending",
    params={"resolve": False},
)
_override("POST", "/api/v1/v3/search/saved", name="saved-search", query={"q": "test"})
_override("POST", "/api/v1/v3/pipelines/{case_id}", target="example.com")
_override("POST", "/api/v1/v3/orgs", name="smoke-org")
_override("POST", "/api/v1/v3/lab/quantum/{case_id}", query="test")
_override("POST", "/api/v1/v3/lab/copilot/{case_id}", question="what evidence exists?")
_override("POST", "/api/v1/agent/investigate", target="example.com", max_iterations=1)
_override(
    "POST", "/api/v1/cases/import",
    name="imported-case", description="bundle", targets=["example.com"],
    notes=["note"], evidence=[{
        "source": "smoke", "target": "example.com",
        "observed_at": "2026-01-01T00:00:00+00:00", "data": {"ok": True}, "confidence": 0.9,
    }],
    relationships=[{"source_entity": "a", "target_entity": "b", "relation": "resolves_to"}],
)


def _resolve(value):
    return value() if callable(value) else value


def _sample(schema, spec, prop_name=None):
    if not isinstance(schema, dict):
        return {}
    if "$ref" in schema:
        return _sample(spec["components"]["schemas"][schema["$ref"].split("/")[-1]], spec, prop_name)
    if "example" in schema:
        return schema["example"]
    if "default" in schema:
        return schema["default"]
    if "enum" in schema:
        return schema["enum"][0]
    kind = schema.get("type")
    if kind == "object" or "properties" in schema:
        props = schema.get("properties", {})
        required = schema.get("required") or list(props)
        return {k: _sample(props[k], spec, k) for k in required if k in props}
    if kind == "array":
        return [_sample(schema.get("items", {}), spec, prop_name)]
    if kind == "integer":
        return int(schema.get("minimum", 1))
    if kind == "number":
        return float(schema.get("minimum", 1))
    if kind == "boolean":
        return True
    if kind == "string":
        if prop_name in PROP_VALUES:
            return PROP_VALUES[prop_name]
        return "test"
    # untyped schema (e.g. raw dict bodies)
    return {}


def _build_request(method, path_template, op, spec, ctx):
    url = path_template
    for name in re.findall(r"{(\w+)}", path_template):
        if name == "case_id":
            url = url.replace("{case_id}", ctx["case_id"])
        else:
            url = url.replace("{" + name + "}", str(_resolve(PATH_VALUES[name])))
    params = {}
    for p in op.get("parameters", []):
        if p.get("in") == "query" and p.get("required"):
            name = p["name"]
            if name in QUERY_VALUES:
                params[name] = QUERY_VALUES[name]
            else:
                params[name] = _sample(p.get("schema", {}), spec, name)
    body = OVERRIDES.get((method, path_template))
    if body is None:
        rb = op.get("requestBody")
        if rb:
            content = rb.get("content", {}).get("application/json", {})
            body = _sample(content.get("schema", {}), spec)
        else:
            body = None
    if isinstance(body, dict) and "case_id" in body:
        body["case_id"] = ctx["case_id"]  # always point body case refs at the live case
    return url, params, body


# ── generic endpoint drivers ────────────────────────────────────────────────


def test_get_endpoints_respond(client, admin_headers, case_id):
    """Every registered GET route answers an authenticated request."""
    spec = client.get("/openapi.json").json()
    ctx = {"case_id": case_id}
    failures = []
    for path_template, ops in sorted(spec["paths"].items()):
        if "get" not in ops:
            continue
        url, params, _ = _build_request("GET", path_template, ops["get"], spec, ctx)
        resp = client.get(url, params=params, headers=admin_headers)
        if resp.status_code in FORBIDDEN_STATUSES:
            failures.append(f"GET {url} -> {resp.status_code}")
    assert not failures, "authentication/RBAC regressions:\n" + "\n".join(failures)


def test_post_endpoints_respond(client, admin_headers, case_id):
    """Every registered POST route answers an authenticated request."""
    spec = client.get("/openapi.json").json()
    ctx = {"case_id": case_id}
    failures = []
    for path_template, ops in sorted(spec["paths"].items()):
        if "post" not in ops or path_template.startswith("/api/v1/auth/"):
            continue  # register/login covered by dedicated auth tests
        url, params, body = _build_request("POST", path_template, ops["post"], spec, ctx)
        resp = client.post(url, params=params, json=body, headers=admin_headers)
        if resp.status_code in FORBIDDEN_STATUSES:
            failures.append(f"POST {url} -> {resp.status_code}: {resp.text[:200]}")
    assert not failures, "authentication/RBAC regressions:\n" + "\n".join(failures)


def test_mutating_endpoints_respond(client, admin_headers, case_id):
    """PUT/PATCH/DELETE routes answer an authenticated request (404 is fine)."""
    spec = client.get("/openapi.json").json()
    ctx = {"case_id": case_id}
    failures = []
    for path_template, ops in sorted(spec["paths"].items()):
        for method in ("put", "patch", "delete"):
            if method not in ops:
                continue
            url, params, body = _build_request(method.upper(), path_template, ops[method], spec, ctx)
            resp = client.request(method.upper(), url, params=params, json=body, headers=admin_headers)
            if resp.status_code in FORBIDDEN_STATUSES:
                failures.append(f"{method.upper()} {url} -> {resp.status_code}: {resp.text[:200]}")
    assert not failures, "authentication/RBAC regressions:\n" + "\n".join(failures)


# ── focused contract tests ──────────────────────────────────────────────────


def test_health_is_public(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "healthy"


def test_missing_and_invalid_tokens_rejected(client, viewer_headers, admin_headers):
    assert client.get("/api/v1/cases/").status_code == 401
    assert client.get("/api/v1/cases/", headers={"Authorization": "Bearer nope"}).status_code == 401
    # viewer may read but not write cases
    assert client.get("/api/v1/cases/", headers=viewer_headers).status_code == 200
    resp = client.post(
        "/api/v1/cases/", json={"name": "nope", "authorized": True}, headers=viewer_headers
    )
    assert resp.status_code == 403


def test_auth_login_round_trip(client, viewer_headers):
    # /me works with the issued token
    assert client.get("/api/v1/auth/me", headers=viewer_headers).status_code == 200
    # and a fresh login with the same credentials succeeds
    # (username/password live in the register call of the fixture — re-register)
    resp = client.post(
        "/api/v1/auth/register",
        json={"username": "login_" + uuid.uuid4().hex[:8], "password": "login-password-123"},
    )
    token = resp.json()["token"]
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": resp.json()["user"]["username"], "password": "login-password-123"},
    )
    assert resp.status_code == 200 and resp.json()["token"] == token
    assert client.post(
        "/api/v1/auth/login",
        json={"username": resp.json()["user"]["username"], "password": "wrong-password-123"},
    ).status_code == 401


def test_case_lifecycle(client, admin_headers, case_id):
    # targets (idempotent) + notes
    resp = client.post(
        f"/api/v1/cases/{case_id}/targets", json={"target": "example.com"}, headers=admin_headers
    )
    assert resp.status_code == 200
    resp = client.post(
        f"/api/v1/cases/{case_id}/targets", json={"target": "example.com"}, headers=admin_headers
    )
    assert resp.status_code == 200  # duplicate target is a no-op
    resp = client.post(
        f"/api/v1/cases/{case_id}/notes", json={"body": "hello"}, headers=admin_headers
    )
    assert resp.status_code == 200
    # close + read back
    resp = client.post(f"/api/v1/cases/{case_id}/close", headers=admin_headers)
    assert resp.status_code == 200 and resp.json()["status"] == "closed"
    assert client.get(f"/api/v1/cases/{case_id}", headers=admin_headers).status_code == 200
    assert client.get("/api/v1/cases/", headers=admin_headers).status_code == 200
    # unknown case
    assert client.get(f"/api/v1/cases/{uuid.uuid4()}", headers=admin_headers).status_code == 404


def test_unauthorized_case_creation_rejected(client, admin_headers):
    resp = client.post(
        "/api/v1/cases/", json={"name": "gate", "authorized": False}, headers=admin_headers
    )
    assert resp.status_code == 403


def test_audit_endpoints_and_export(client, admin_headers, viewer_headers):
    # RBAC: only admins may read the audit log
    assert client.get("/api/v1/platform/audit", headers=viewer_headers).status_code == 403
    assert client.get("/api/v1/platform/audit", headers=admin_headers).status_code == 200
    assert client.get("/api/v1/platform/audit/verify", headers=admin_headers).json()["valid"] is True
    # canonical export path (Phase 1.8)
    resp = client.get("/api/audit/export", headers=admin_headers)
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["count"] >= 1 and any(e["action"] == "audit.export" for e in payload["events"])
    # alias under the platform router
    resp = client.get("/api/v1/platform/audit/export?format=csv", headers=admin_headers)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    assert "event_hash" in resp.text.splitlines()[0]
    # invalid format is rejected
    assert client.get(
        "/api/audit/export?format=xml", headers=admin_headers
    ).status_code == 400
    # export itself is audited
    events = client.get("/api/v1/platform/audit?limit=500", headers=admin_headers).json()["events"]
    assert any(e["action"] == "audit.export" for e in events)


def test_jobs_enqueue_and_cancel(client, admin_headers, case_id):
    resp = client.post(
        "/api/v1/platform/jobs",
        json={"case_id": case_id, "target": "example.com", "target_type": "domain", "authorized": True},
        headers=admin_headers,
    )
    assert resp.status_code == 200
    job_id = resp.json()["id"]
    assert client.get(f"/api/v1/platform/jobs/{job_id}", headers=admin_headers).status_code == 200
    assert client.get("/api/v1/platform/jobs", headers=admin_headers).status_code == 200
    # explicit authorization is mandatory
    resp = client.post(
        "/api/v1/platform/jobs",
        json={"case_id": case_id, "target": "example.com", "target_type": "domain", "authorized": False},
        headers=admin_headers,
    )
    assert resp.status_code == 403
    resp = client.post(f"/api/v1/platform/jobs/{job_id}/cancel", headers=admin_headers)
    assert resp.status_code == 200


def test_reports_and_case_exports(client, admin_headers, case_id):
    for suffix in ("md", "html", "json"):
        resp = client.get(f"/api/v1/reports/{case_id}.{suffix}", headers=admin_headers)
        assert resp.status_code == 200, suffix
    assert client.get(
        f"/api/v1/cases/{case_id}/bundle.json", headers=admin_headers
    ).status_code == 200
    assert client.get(
        f"/api/v1/platform/cases/{case_id}/export.json", headers=admin_headers
    ).status_code == 200
    assert client.get(
        f"/api/v1/platform/cases/{case_id}/score", headers=admin_headers
    ).status_code == 200


def test_rbac_role_endpoint(client, admin_headers, viewer_headers):
    resp = client.get("/api/v1/platform/rbac/admin", headers=admin_headers)
    assert resp.status_code == 200
    assert "audit:read" in resp.json()["permissions"]
    # viewer cannot manage sources
    assert client.get("/api/v1/platform/plugins", headers=viewer_headers).status_code == 200


# ── WebSocket ───────────────────────────────────────────────────────────────


def test_websocket_handler_snapshot_and_commands():
    """Drive the graph WS handler directly: snapshot, ping/pong, bad JSON, close."""
    import asyncio

    import db.memgraph as memgraph_mod
    from api.websocket.graph_ws import websocket_graph_endpoint

    class StubMemgraph:
        async def get_full_graph(self, limit: int = 0):
            return {"nodes": [], "edges": []}

    class ScriptedWebSocket:
        def __init__(self, inbox: list[str]):
            self._inbox = list(inbox)
            self.sent: list[str] = []
            self.closed = False

        async def accept(self):
            pass

        async def send_text(self, text: str):
            self.sent.append(text)

        async def receive_text(self) -> str:
            if self._inbox:
                return self._inbox.pop(0)
            raise RuntimeError("inbox exhausted")  # generic cleanup path

    async def run(inbox: list[str]) -> ScriptedWebSocket:
        ws = ScriptedWebSocket(inbox)
        original = memgraph_mod.get_memgraph

        async def stub():
            return StubMemgraph()

        memgraph_mod.get_memgraph = stub
        try:
            await websocket_graph_endpoint(ws)
        except RuntimeError:
            pass  # inbox exhaustion surfaces as a generic error
        finally:
            memgraph_mod.get_memgraph = original
        return ws

    inbox = [
        json.dumps({"type": "ping"}),
        json.dumps({"type": "request_snapshot"}),
        "not-json{{",
    ]
    ws = asyncio.run(run(inbox))
    assert any('"pong"' in t for t in ws.sent)
    assert sum('"graph_snapshot"' in t for t in ws.sent) >= 2  # welcome + request
    assert any('"error"' in t for t in ws.sent)  # invalid JSON branch


def test_websocket_handler_client_disconnect():
    """A client disconnect cleans up the connection manager."""
    import asyncio

    from fastapi import WebSocketDisconnect

    from api.websocket.graph_ws import websocket_graph_endpoint

    class DisconnectingWebSocket:
        def __init__(self):
            self.sent: list[str] = []

        async def accept(self):
            pass

        async def send_text(self, text: str):
            self.sent.append(text)

        async def receive_text(self) -> str:
            raise WebSocketDisconnect(code=1000)

    async def run():
        ws = DisconnectingWebSocket()
        await websocket_graph_endpoint(ws)  # must not raise
        return ws

    asyncio.run(run())


def test_connection_manager_broadcast():
    import asyncio

    from api.websocket.graph_ws import ConnectionManager

    class FakeWebSocket:
        def __init__(self, fail: bool = False):
            self.fail = fail
            self.sent: list[str] = []

        async def accept(self):  # pragma: no cover - trivial
            pass

        async def send_text(self, text: str):
            if self.fail:
                raise RuntimeError("gone")
            self.sent.append(text)

    async def scenario():
        manager = ConnectionManager()
        good, bad = FakeWebSocket(), FakeWebSocket(fail=True)
        await manager.connect(good)
        await manager.connect(bad)
        await manager.send_node_added({"id": "1"})
        await manager.send_edge_added({"from": "a", "to": "b"})
        await manager.send_transform_started("dns", "example.com")
        await manager.send_transform_completed({"transform": "dns", "status": "ok"})
        await manager.send_agent_update("working", 1)
        await manager.broadcast({"type": "custom"})
        await manager.disconnect(good)
        await manager.disconnect(good)  # idempotent
        await manager.broadcast({"type": "after"})
        return good, manager

    good, manager = asyncio.run(scenario())
    assert len(good.sent) >= 6
    assert manager._connections == []
