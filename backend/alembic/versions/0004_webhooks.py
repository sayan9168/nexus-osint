"""outbound webhooks (Phase 8)

Revision ID: 0004_webhooks
Revises: 0003_case_collaboration
Create Date: 2026-12-19

Adds the webhook registration table used by the outbound notification
dispatcher. Delivery targets are operator-registered only; every dispatch
goes through the SSRF preflight and is HMAC-signed. Additive and
idempotent (CREATE IF NOT EXISTS), matching the application's schema
bootstrap.
"""
from __future__ import annotations

from alembic import op

revision = "0004_webhooks"
down_revision = "0003_case_collaboration"
branch_labels = None
depends_on = None

_STATEMENTS = [
    "CREATE TABLE IF NOT EXISTS webhooks(id TEXT PRIMARY KEY,url TEXT NOT NULL,secret TEXT NOT NULL,events_json TEXT NOT NULL DEFAULT '[]',active INTEGER NOT NULL DEFAULT 1,created_by TEXT NOT NULL,created_at TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS idx_webhooks_active ON webhooks(active)",
]

_DROPS = [
    "DROP TABLE IF EXISTS webhooks",
]


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in _DROPS:
        op.execute(statement)
