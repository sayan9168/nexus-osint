"""Outbound webhooks (Phase 8) — signed, SSRF-preflighted notifications.

Trust model (see docs/SECURITY_BOUNDARIES.md):

* Webhook URLs are **operator-registered** (admin-only API) — never taken
  from event payloads, and every delivery goes through the shared SSRF
  preflight (`adapters.http.safe_post`), so a registered URL cannot point
  at loopback/RFC1918/cloud-metadata addresses.
* Payloads are minimal event envelopes (ids + labels only — never bulk
  evidence rows), HMAC-SHA256 signed with a per-webhook secret
  (`X-Nexus-Signature: t=<unix>,s=<hex>` over ``t.body``) so receivers can
  verify authenticity and reject replays.
* Delivery is fire-and-forget: failures are isolated per webhook, bounded
  (single attempt per event, 10 s timeout), and audited — a dead receiver
  never blocks an API request or another receiver.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
import time
import uuid
from dataclasses import dataclass
from typing import Any

from osint_core.adapters.http import SafeFetchError, safe_post
from osint_core.audit import record
from osint_core.persistence import db, json_dumps

ALLOWED_EVENTS = ("case.created", "evidence.created", "task.done")
DELIVERY_TIMEOUT_S = 10.0
MAX_EVENT_JSON = 16_000


class WebhookError(ValueError):
    """Registration rejected (bad URL / unknown event / bad id)."""


@dataclass(frozen=True)
class Webhook:
    id: str
    url: str
    secret: str
    events: tuple[str, ...]
    active: bool
    created_by: str
    created_at: str

    def public(self) -> dict[str, Any]:
        """Admin-only listing view (secret included — URLs are never public)."""
        return {
            "id": self.id, "url": self.url, "secret": self.secret,
            "events": list(self.events), "active": self.active,
            "created_by": self.created_by, "created_at": self.created_at,
        }


def _row_to_webhook(row: Any) -> Webhook:
    try:
        events = tuple(json.loads(row["events_json"] or "[]"))
    except ValueError:
        events = ()
    return Webhook(
        id=row["id"], url=row["url"], secret=row["secret"],
        events=tuple(e for e in events if e in ALLOWED_EVENTS),
        active=bool(row["active"]), created_by=row["created_by"],
        created_at=row["created_at"],
    )


def register(url: str, events: list[str], created_by: str,
             secret: str | None = None) -> Webhook:
    """Create a webhook registration (validated, admin-initiated)."""
    from urllib.parse import urlparse

    clean = (url or "").strip()
    parsed = urlparse(clean)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise WebhookError("webhook url must be an http(s) URL with a hostname")
    if any(ch.isspace() for ch in clean):
        raise WebhookError("webhook url must not contain whitespace")
    cleaned_events = list(dict.fromkeys(events or []))
    if not cleaned_events:
        raise WebhookError("at least one event is required")
    unknown = [e for e in cleaned_events if e not in ALLOWED_EVENTS]
    if unknown:
        raise WebhookError(f"unknown event(s): {', '.join(unknown)}")
    hook = Webhook(
        id=uuid.uuid4().hex, url=clean,
        secret=secret or secrets.token_hex(16),
        events=tuple(cleaned_events), active=True,
        created_by=created_by, created_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    )
    db.execute(
        "INSERT INTO webhooks(id,url,secret,events_json,active,created_by,created_at)"
        " VALUES(?,?,?,?,1,?,?)",
        (hook.id, hook.url, hook.secret, json_dumps(list(hook.events)),
         hook.created_by, hook.created_at),
    )
    record("webhook.register", created_by, hook.id,
           {"url": hook.url, "events": list(hook.events)})
    return hook


def list_webhooks() -> list[Webhook]:
    rows = db.execute("SELECT * FROM webhooks ORDER BY created_at DESC, id")
    return [_row_to_webhook(r) for r in rows]


def get_webhook(hook_id: str) -> Webhook | None:
    rows = db.execute("SELECT * FROM webhooks WHERE id=?", (hook_id,))
    return _row_to_webhook(rows[0]) if rows else None


def delete_webhook(hook_id: str, actor: str) -> bool:
    rows = db.execute("SELECT * FROM webhooks WHERE id=?", (hook_id,))
    if not rows:
        return False
    db.execute("DELETE FROM webhooks WHERE id=?", (hook_id,))
    record("webhook.delete", actor, hook_id, {"url": rows[0]["url"]})
    return True


def sign(secret: str, body: bytes, timestamp: int | None = None) -> str:
    """HMAC-SHA256 over ``<timestamp>.<body>`` → ``t=<ts>,s=<hex>``."""
    ts = int(time.time()) if timestamp is None else timestamp
    mac = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256)
    return f"t={ts},s={mac.hexdigest()}"


def build_payload(event: str, data: dict[str, Any]) -> bytes:
    envelope = {
        "event": event,
        "sent_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "data": data,
    }
    body = json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode()
    return body[:MAX_EVENT_JSON]


async def deliver(hook: Webhook, event: str, data: dict[str, Any]) -> bool:
    """One bounded, signed POST. Returns True on 2xx. Never raises."""
    body = build_payload(event, data)
    headers = {
        "Content-Type": "application/json",
        "X-Nexus-Event": event,
        "X-Nexus-Signature": sign(hook.secret, body),
    }
    try:
        response = await safe_post(
            hook.url, content=body, headers=headers,
            timeout=DELIVERY_TIMEOUT_S, max_bytes=4_096,
        )
    except SafeFetchError:
        return False
    except Exception:  # noqa: BLE001 — delivery must never propagate
        return False
    return 200 <= response.status_code < 300


async def dispatch(event: str, data: dict[str, Any]) -> dict[str, Any]:
    """Deliver ``event`` to every active matching webhook. Audited."""
    if event not in ALLOWED_EVENTS:
        return {"event": event, "delivered": 0, "failed": 0, "skipped": "unknown event"}
    hooks = [h for h in list_webhooks() if h.active and event in h.events]
    if not hooks:
        return {"event": event, "delivered": 0, "failed": 0}
    results = await asyncio.gather(
        *(deliver(h, event, data) for h in hooks), return_exceptions=True)
    delivered = sum(1 for r in results if r is True)
    failed = len(results) - delivered
    record("webhook.deliver", "system", event,
           {"delivered": delivered, "failed": failed, "targets": len(hooks)})
    return {"event": event, "delivered": delivered, "failed": failed}


def schedule(event: str, data: dict[str, Any]) -> None:
    """Fire-and-forget dispatch from request handlers (never blocks them)."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return  # no loop (sync context) — notifications are best-effort
    loop.create_task(dispatch(event, data))
