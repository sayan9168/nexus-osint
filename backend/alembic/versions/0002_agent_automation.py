"""agent automation (Phase 2)

Revision ID: 0002_agent_automation
Revises: 0001_initial
Create Date: 2026-12-18

Adds the Automation Engine tables: agent runs/events, the publisher/subscriber
follow-up queue, and human-in-the-loop evidence feedback.
"""
from __future__ import annotations

from alembic import op

revision = "0002_agent_automation"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

_STATEMENTS = [
    "CREATE TABLE IF NOT EXISTS agent_runs(id TEXT PRIMARY KEY,playbook TEXT NOT NULL,target TEXT NOT NULL,target_type TEXT NOT NULL,status TEXT NOT NULL,created_by TEXT NOT NULL,created_at TEXT NOT NULL,started_at TEXT,finished_at TEXT,max_depth INTEGER NOT NULL DEFAULT 2,result_json TEXT NOT NULL DEFAULT '{}',error TEXT,case_id TEXT,FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE CASCADE)",
    "CREATE INDEX IF NOT EXISTS idx_agent_runs_status ON agent_runs(status)",
    "CREATE TABLE IF NOT EXISTS agent_events(id TEXT PRIMARY KEY,run_id TEXT NOT NULL,agent TEXT NOT NULL,message TEXT NOT NULL,created_at TEXT NOT NULL,FOREIGN KEY(run_id) REFERENCES agent_runs(id) ON DELETE CASCADE)",
    "CREATE INDEX IF NOT EXISTS idx_agent_events_run ON agent_events(run_id)",
    "CREATE TABLE IF NOT EXISTS pipeline_queue(id TEXT PRIMARY KEY,run_id TEXT NOT NULL,entity_type TEXT NOT NULL,target TEXT NOT NULL,adapter TEXT NOT NULL,depth INTEGER NOT NULL,status TEXT NOT NULL,created_at TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,error TEXT,FOREIGN KEY(run_id) REFERENCES agent_runs(id) ON DELETE CASCADE)",
    "CREATE INDEX IF NOT EXISTS idx_pipeline_queue_status ON pipeline_queue(status)",
    "CREATE TABLE IF NOT EXISTS evidence_feedback(id TEXT PRIMARY KEY,evidence_id TEXT NOT NULL,case_id TEXT NOT NULL,verdict TEXT NOT NULL,note TEXT,actor TEXT NOT NULL,created_at TEXT NOT NULL,FOREIGN KEY(evidence_id) REFERENCES evidence(id) ON DELETE CASCADE,FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE CASCADE)",
    "CREATE INDEX IF NOT EXISTS idx_feedback_evidence ON evidence_feedback(evidence_id)",
]

_DROPS = [
    "DROP TABLE IF EXISTS evidence_feedback",
    "DROP TABLE IF EXISTS pipeline_queue",
    "DROP TABLE IF EXISTS agent_events",
    "DROP TABLE IF EXISTS agent_runs",
]


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    suffix = " CASCADE" if op.get_bind().dialect.name != "sqlite" else ""
    for statement in _DROPS:
        op.execute(f"{statement}{suffix}")
