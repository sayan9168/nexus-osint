"""Phase 8 tests — outbound webhooks (signed, SSRF-preflighted, audited)."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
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

    user = create_user("admwh_" + uuid.uuid4().hex[:8], "Admin-password-123", "admin")
    return {"Authorization": f"Bearer {issue_session(user)}"}


@pytest.fixture(scope="module")
def analyst_headers():
    from osint_core.auth import create_user, issue_session

    user = create_user("anawh_" + uuid.uuid4().hex[:8], "Analyst-password-123", "analyst")
    return {"Authorization": f"Bearer {issue_session(user)}"}


@pytest.fixture()
def hook():
    from osint_core.webhooks import list_webhooks, register

    created = register("https://hooks.example.com/nexus",
                       ["case.created", "task.done"], "tester")
    yield created
    # cleanup (best-effort; temp DBs are per-run anyway)
    from osint_core.webhooks import delete_webhook

    delete_webhook(created.id, "tester")


# ── registration ─────────────────────────────────────────────────────────────

def test_register_validates_inputs():
    from osint_core.webhooks import WebhookError, register

    with pytest.raises(WebhookError, match="http"):
        register("ftp://x.example/h", ["case.created"], "u")
    with pytest.raises(WebhookError, match="whitespace"):
        register("https://x.example/a b", ["case.created"], "u")
    with pytest.raises(WebhookError, match="at least one"):
        register("https://x.example/h", [], "u")
    with pytest.raises(WebhookError, match="unknown event"):
        register("https://x.example/h", ["case.pwned"], "u")


def test_register_list_delete_roundtrip():
    from osint_core.webhooks import delete_webhook, list_webhooks, register

    created = register("https://hooks.example.com/round", ["case.created"], "tester")
    assert created.secret and len(created.secret) == 32
    assert created.active is True
    listed = {w.id: w for w in list_webhooks()}
    assert created.id in listed
    assert listed[created.id].events == ("case.created",)
    assert delete_webhook(created.id, "tester") is True
    assert delete_webhook(created.id, "tester") is False
    assert all(w.id != created.id for w in list_webhooks())


# ── signing + payload ────────────────────────────────────────────────────────

def test_signature_verifiable():
    from osint_core.webhooks import sign

    body = b'{"event":"case.created"}'
    sig = sign("s3cret", body, timestamp=1_700_000_000)
    ts_part, mac_part = sig.split(",")
    assert ts_part == "t=1700000000"
    expected = hmac.new(b"s3cret", b"1700000000." + body, hashlib.sha256).hexdigest()
    assert mac_part[2:] == expected
    # different secret → different signature
    assert sign("other", body, timestamp=1_700_000_000) != sig


def test_payload_envelope_and_bound():
    from osint_core.webhooks import MAX_EVENT_JSON, build_payload

    body = build_payload("task.done", {"case_id": "c1", "task_id": "t1"})
    envelope = json.loads(body)
    assert envelope["event"] == "task.done"
    assert envelope["data"]["case_id"] == "c1"
    assert envelope["sent_at"].endswith("Z")
    assert len(body) <= MAX_EVENT_JSON
    # oversized data is truncated at the byte cap (still valid bytes)
    huge = build_payload("case.created", {"blob": "x" * 50_000})
    assert len(huge) <= MAX_EVENT_JSON


# ── dispatch ─────────────────────────────────────────────────────────────────

def test_dispatch_counts_and_audits(monkeypatch, hook):
    from osint_core import webhooks
    from osint_core.webhooks import delete_webhook, register

    second = register("https://hooks.example.com/second",
                      ["case.created"], "tester")
    seen: list[str] = []

    async def fake_deliver(h, event, data):
        seen.append(h.id)
        return h.id == hook.id  # fixture succeeds, second target fails

    monkeypatch.setattr(webhooks, "deliver", fake_deliver)
    try:
        result = asyncio.run(webhooks.dispatch("case.created", {"case_id": "c1"}))
    finally:
        delete_webhook(second.id, "tester")
    assert result["delivered"] == 1 and result["failed"] == 1
    assert set(seen) == {hook.id, second.id}
    from osint_core.audit import list_events

    events = [e for e in list_events(30) if e["action"] == "webhook.deliver"]
    assert events, "dispatch must be audited"
    assert events[0]["resource"] == "case.created"


def test_dispatch_skips_unknown_and_inactive(monkeypatch, hook):
    from osint_core import webhooks

    async def boom(*a, **k):
        raise AssertionError("must not deliver")

    monkeypatch.setattr(webhooks, "deliver", boom)
    assert asyncio.run(webhooks.dispatch("evil.event", {}))["skipped"]
    # hook listens to case.created only for this assertion? hook has case.created —
    # deactivate it to prove inactive hooks are excluded
    from osint_core.persistence import db

    db.execute("UPDATE webhooks SET active=0 WHERE id=?", (hook.id,))
    result = asyncio.run(webhooks.dispatch("case.created", {"case_id": "c1"}))
    assert result == {"event": "case.created", "delivered": 0, "failed": 0}


def test_deliver_blocks_private_targets(hook):
    """SSRF preflight rejects loopback without any network I/O."""
    from osint_core import webhooks
    from dataclasses import replace

    local = replace(hook, url="http://127.0.0.1:9/hook")
    assert asyncio.run(webhooks.deliver(local, "case.created", {"case_id": "c"})) is False


def test_schedule_without_loop_is_noop():
    from osint_core import webhooks

    webhooks.schedule("case.created", {"case_id": "c"})  # sync context — must not raise


# ── API ──────────────────────────────────────────────────────────────────────

def test_webhook_api_crud_and_rbac(client, admin_headers, analyst_headers):
    # RBAC: only admins (source:manage) touch webhook config
    assert client.get("/api/v1/webhooks", headers=analyst_headers).status_code == 403
    assert client.post("/api/v1/webhooks",
                       json={"url": "https://x.example/h", "events": ["case.created"]},
                       headers=analyst_headers).status_code == 403
    assert client.get("/api/v1/webhooks").status_code == 401

    created = client.post(
        "/api/v1/webhooks",
        json={"url": "https://hooks.example.com/api", "events": ["evidence.created"]},
        headers=admin_headers)
    assert created.status_code == 201
    body = created.json()
    assert body["active"] and body["events"] == ["evidence.created"]
    assert body["secret"]  # signing secret returned to admins

    listing = client.get("/api/v1/webhooks", headers=admin_headers)
    assert listing.status_code == 200
    assert listing.json()["events"] == ["case.created", "evidence.created", "task.done"]
    assert any(w["id"] == body["id"] for w in listing.json()["webhooks"])

    deleted = client.delete(f"/api/v1/webhooks/{body['id']}", headers=admin_headers)
    assert deleted.status_code == 200
    assert client.delete(f"/api/v1/webhooks/{body['id']}", headers=admin_headers).status_code == 404


def test_webhook_api_validation(client, admin_headers):
    bad_url = client.post("/api/v1/webhooks",
                          json={"url": "http://169.254.169.254/x",
                                "events": ["case.created"]},
                          headers=admin_headers)
    # registration accepts the URL shape; delivery-time preflight blocks link-local
    assert bad_url.status_code in (201, 400)
    bad_event = client.post("/api/v1/webhooks",
                            json={"url": "https://x.example/h", "events": ["nope"]},
                            headers=admin_headers)
    assert bad_event.status_code == 400
    assert "unknown event" in bad_event.json()["detail"]


def test_fire_points_schedule_events(client, admin_headers, monkeypatch):
    from osint_core import webhooks

    fired: list[tuple[str, dict]] = []

    def spy(event, data):
        fired.append((event, data))

    monkeypatch.setattr(webhooks, "schedule", spy)

    case = client.post("/api/v1/cases/",
                       json={"name": "wh-fire", "description": "",
                             "authorized": True},
                       headers=admin_headers).json()
    assert ("case.created", {"case_id": case["id"], "name": "wh-fire"}) in fired

    client.post("/api/v1/tasks/", json={"case_id": case["id"], "title": "t"},
                headers=admin_headers)
    task_id = client.get(f"/api/v1/tasks?case_id={case['id']}",
                         headers=admin_headers).json()["tasks"][0]["id"]
    fired.clear()
    client.patch(f"/api/v1/tasks/{task_id}", json={"status": "in_progress"},
                 headers=admin_headers)
    assert not [f for f in fired if f[0] == "task.done"], "only done-transition fires"
    client.patch(f"/api/v1/tasks/{task_id}", json={"status": "done"},
                 headers=admin_headers)
    done_events = [f for f in fired if f[0] == "task.done"]
    assert len(done_events) == 1
    assert done_events[0][1]["task_id"] == task_id
