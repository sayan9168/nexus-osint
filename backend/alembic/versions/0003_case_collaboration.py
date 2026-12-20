"""case collaboration (Phase 6)

Revision ID: 0003_case_collaboration
Revises: 0002_agent_automation
Create Date: 2026-12-19

Adds the case task table (assignee/status/priority workflow) and the note
authorship column used by shared case notes. Both changes are additive and
idempotent: the column add is guarded with an inspector check so running
this revision on a database already migrated by the application's schema
bootstrap does not fail.
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import inspect

revision = "0003_case_collaboration"
down_revision = "0002_agent_automation"
branch_labels = None
depends_on = None

_STATEMENTS = [
    "CREATE TABLE IF NOT EXISTS case_tasks(id TEXT PRIMARY KEY,case_id TEXT NOT NULL,title TEXT NOT NULL,description TEXT NOT NULL DEFAULT '',status TEXT NOT NULL DEFAULT 'open',assignee TEXT,priority TEXT NOT NULL DEFAULT 'medium',created_by TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,completed_at TEXT,FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE CASCADE)",
    "CREATE INDEX IF NOT EXISTS idx_case_tasks_case ON case_tasks(case_id)",
    "CREATE INDEX IF NOT EXISTS idx_case_tasks_status ON case_tasks(status)",
]

_DROPS = [
    "DROP TABLE IF EXISTS case_tasks",
]


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.execute(statement)
    bind = op.get_bind()
    note_columns = {c["name"] for c in inspect(bind).get_columns("notes")}
    if "author" not in note_columns:
        op.execute("ALTER TABLE notes ADD COLUMN author TEXT NOT NULL DEFAULT ''")


def downgrade() -> None:
    # notes.author stays (harmless extra column; dropping data columns on
    # downgrade would destroy collaborator attribution).
    for statement in _DROPS:
        op.execute(statement)
