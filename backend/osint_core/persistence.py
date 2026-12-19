"""Persistence layer: SQLite by default (dev), PostgreSQL for production.

Both engines share one portable SQL dialect:

* ``?`` placeholders are translated to ``%s`` for psycopg (PostgreSQL).
* Upserts use standard ``ON CONFLICT`` syntax (supported by SQLite >= 3.24
  and PostgreSQL alike) instead of the SQLite-only ``INSERT OR ...`` verbs.
* The schema script is idempotent (``IF NOT EXISTS``) so it can seed a fresh
  production database before Alembic takes over versioning.

The backend is selected with ``NEXUS_DB_BACKEND`` (``sqlite``|``postgresql``)
or inferred from ``DATABASE_URL``. A ``connect_factory`` hook exists so the
PostgreSQL code paths are unit-testable without a live server.
"""
from __future__ import annotations
import json, os, sqlite3
from pathlib import Path
from typing import Any

DEFAULT_DB = Path(os.getenv("NEXUS_DB_PATH", "data/nexus.db"))
DEFAULT_PG_DSN = "postgresql://nexus:nexus@localhost:5432/nexus"

# Portable, idempotent DDL shared by SQLite bootstrap and Alembic 0001.
SCHEMA_SCRIPT = """
CREATE TABLE IF NOT EXISTS cases(id TEXT PRIMARY KEY,name TEXT NOT NULL,description TEXT NOT NULL,status TEXT NOT NULL,created_at TEXT NOT NULL,tags_json TEXT NOT NULL DEFAULT '[]',workflow TEXT NOT NULL DEFAULT 'triage',authorized INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS targets(case_id TEXT NOT NULL,target TEXT NOT NULL,PRIMARY KEY(case_id,target),FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS notes(id TEXT PRIMARY KEY,case_id TEXT NOT NULL,body TEXT NOT NULL,created_at TEXT NOT NULL,author TEXT NOT NULL DEFAULT '',FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS evidence(id TEXT PRIMARY KEY,case_id TEXT NOT NULL,source TEXT NOT NULL,target TEXT NOT NULL,observed_at TEXT NOT NULL,data_json TEXT NOT NULL,confidence REAL NOT NULL,notes TEXT,provenance_hash TEXT NOT NULL,FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS idx_evidence_case ON evidence(case_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_evidence_provenance ON evidence(case_id,provenance_hash);
CREATE TABLE IF NOT EXISTS audit_events(id TEXT PRIMARY KEY,created_at TEXT NOT NULL,actor TEXT NOT NULL,action TEXT NOT NULL,resource TEXT NOT NULL,metadata TEXT NOT NULL,previous_hash TEXT NOT NULL,event_hash TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_events(created_at);
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,username TEXT UNIQUE NOT NULL,password_salt TEXT NOT NULL,password_hash TEXT NOT NULL,role TEXT NOT NULL,created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,case_id TEXT NOT NULL,target TEXT NOT NULL,target_type TEXT NOT NULL,status TEXT NOT NULL,created_at TEXT NOT NULL,started_at TEXT,finished_at TEXT,error TEXT,attempts INTEGER NOT NULL DEFAULT 0,FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE TABLE IF NOT EXISTS entities(id TEXT PRIMARY KEY,case_id TEXT NOT NULL,entity_type TEXT NOT NULL,canonical TEXT NOT NULL,fingerprint TEXT NOT NULL,first_seen TEXT NOT NULL,last_seen TEXT NOT NULL,metadata_json TEXT NOT NULL,UNIQUE(case_id,entity_type,fingerprint),FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS idx_entities_case ON entities(case_id);
CREATE TABLE IF NOT EXISTS relationships(id TEXT PRIMARY KEY,case_id TEXT NOT NULL,source_entity TEXT NOT NULL,target_entity TEXT NOT NULL,relation TEXT NOT NULL,confidence REAL NOT NULL,created_at TEXT NOT NULL,UNIQUE(case_id,source_entity,target_entity,relation),FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS evidence_snapshots(id TEXT PRIMARY KEY,evidence_id TEXT NOT NULL,case_id TEXT NOT NULL,version INTEGER NOT NULL,created_at TEXT NOT NULL,actor TEXT NOT NULL,payload_json TEXT NOT NULL,payload_hash TEXT NOT NULL,UNIQUE(evidence_id,version),FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE CASCADE,FOREIGN KEY(evidence_id) REFERENCES evidence(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS organizations(id TEXT PRIMARY KEY,name TEXT UNIQUE NOT NULL,created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS memberships(org_id TEXT NOT NULL,user_id TEXT NOT NULL,role TEXT NOT NULL,created_at TEXT NOT NULL,PRIMARY KEY(org_id,user_id),FOREIGN KEY(org_id) REFERENCES organizations(id) ON DELETE CASCADE,FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS saved_searches(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,name TEXT NOT NULL,query_json TEXT NOT NULL,created_at TEXT NOT NULL,FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS pipeline_runs(id TEXT PRIMARY KEY,case_id TEXT NOT NULL,target TEXT NOT NULL,status TEXT NOT NULL,created_at TEXT NOT NULL,started_at TEXT,finished_at TEXT,steps_json TEXT NOT NULL,result_json TEXT NOT NULL,FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS idx_pipeline_case ON pipeline_runs(case_id);
CREATE TABLE IF NOT EXISTS agent_runs(id TEXT PRIMARY KEY,playbook TEXT NOT NULL,target TEXT NOT NULL,target_type TEXT NOT NULL,status TEXT NOT NULL,created_by TEXT NOT NULL,created_at TEXT NOT NULL,started_at TEXT,finished_at TEXT,max_depth INTEGER NOT NULL DEFAULT 2,result_json TEXT NOT NULL DEFAULT '{}',error TEXT,case_id TEXT,FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS idx_agent_runs_status ON agent_runs(status);
CREATE TABLE IF NOT EXISTS agent_events(id TEXT PRIMARY KEY,run_id TEXT NOT NULL,agent TEXT NOT NULL,message TEXT NOT NULL,created_at TEXT NOT NULL,FOREIGN KEY(run_id) REFERENCES agent_runs(id) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS idx_agent_events_run ON agent_events(run_id);
CREATE TABLE IF NOT EXISTS pipeline_queue(id TEXT PRIMARY KEY,run_id TEXT NOT NULL,entity_type TEXT NOT NULL,target TEXT NOT NULL,adapter TEXT NOT NULL,depth INTEGER NOT NULL,status TEXT NOT NULL,created_at TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,error TEXT,FOREIGN KEY(run_id) REFERENCES agent_runs(id) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS idx_pipeline_queue_status ON pipeline_queue(status);
CREATE TABLE IF NOT EXISTS evidence_feedback(id TEXT PRIMARY KEY,evidence_id TEXT NOT NULL,case_id TEXT NOT NULL,verdict TEXT NOT NULL,note TEXT,actor TEXT NOT NULL,created_at TEXT NOT NULL,FOREIGN KEY(evidence_id) REFERENCES evidence(id) ON DELETE CASCADE,FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS case_tasks(id TEXT PRIMARY KEY,case_id TEXT NOT NULL,title TEXT NOT NULL,description TEXT NOT NULL DEFAULT '',status TEXT NOT NULL DEFAULT 'open',assignee TEXT,priority TEXT NOT NULL DEFAULT 'medium',created_by TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,completed_at TEXT,FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS idx_case_tasks_case ON case_tasks(case_id);
CREATE INDEX IF NOT EXISTS idx_case_tasks_status ON case_tasks(status);
CREATE TABLE IF NOT EXISTS webhooks(id TEXT PRIMARY KEY,url TEXT NOT NULL,secret TEXT NOT NULL,events_json TEXT NOT NULL DEFAULT '[]',active INTEGER NOT NULL DEFAULT 1,created_by TEXT NOT NULL,created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_webhooks_active ON webhooks(active);
CREATE INDEX IF NOT EXISTS idx_feedback_evidence ON evidence_feedback(evidence_id);
"""


def resolve_backend(explicit: str | None = None) -> str:
    """Return ``sqlite`` or ``postgresql`` from explicit value, env, or DATABASE_URL."""
    raw = (explicit if explicit is not None else os.getenv("NEXUS_DB_BACKEND", "")).strip().lower()
    if raw in {"postgres", "postgresql"}:
        return "postgresql"
    if raw in {"sqlite", ""}:
        url = os.getenv("DATABASE_URL", "").strip()
        if url.startswith(("postgres://", "postgresql://")):
            return "postgresql"
        if raw == "" and url and not url.startswith("sqlite"):
            raise ValueError(f"unsupported DATABASE_URL scheme: {url.split(':', 1)[0]}")
        return "sqlite"
    raise ValueError(f"unknown NEXUS_DB_BACKEND: {raw!r} (expected sqlite or postgresql)")


def translate_placeholders(sql: str) -> str:
    """Translate SQLite ``?`` placeholders to psycopg ``%s`` placeholders."""
    return sql.replace("?", "%s")


class _Row(dict):
    """dict row that also supports integer indexing like ``sqlite3.Row``."""

    def __getitem__(self, key):  # type: ignore[override]
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


def _pg_row_factory(cursor):
    def make_row(values):
        names = [d.name for d in cursor.description]
        return _Row(zip(names, values))
    return make_row


class Database:
    def __init__(self, path: str | Path = DEFAULT_DB, backend: str | None = None,
                 dsn: str | None = None, connect_factory=None):
        self.backend = resolve_backend(backend)
        self.dsn = dsn or os.getenv("DATABASE_URL", DEFAULT_PG_DSN)
        self._connect_factory = connect_factory
        if self.backend == "postgresql":
            self.path = Path(":memory:")  # not used, kept for interface parity
            self._init_postgres()
        else:
            self.path = Path(path)
            if self.path != Path(":memory:"):
                self.path.parent.mkdir(parents=True, exist_ok=True)
            self._init()

    # ── SQLite ────────────────────────────────────────────────────────────
    def _connect(self):
        c = sqlite3.connect(self.path, timeout=15)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA journal_mode=WAL")
        return c

    def _init(self):
        with self._connect() as db:
            db.executescript(SCHEMA_SCRIPT)
            cols = {r[1] for r in db.execute("PRAGMA table_info(cases)").fetchall()}
            if "tags_json" not in cols:
                db.execute("ALTER TABLE cases ADD COLUMN tags_json TEXT NOT NULL DEFAULT '[]'")
            if "workflow" not in cols:
                db.execute("ALTER TABLE cases ADD COLUMN workflow TEXT NOT NULL DEFAULT 'triage'")
            if "authorized" not in cols:
                db.execute("ALTER TABLE cases ADD COLUMN authorized INTEGER NOT NULL DEFAULT 0")
            note_cols = {r[1] for r in db.execute("PRAGMA table_info(notes)").fetchall()}
            if "author" not in note_cols:
                db.execute("ALTER TABLE notes ADD COLUMN author TEXT NOT NULL DEFAULT ''")

    # ── PostgreSQL ────────────────────────────────────────────────────────
    def _connect_postgres(self):
        if self._connect_factory is not None:
            return self._connect_factory(self.dsn)
        import psycopg
        return psycopg.connect(self.dsn, row_factory=_pg_row_factory, connect_timeout=5)

    def _pg_execute(self, sql: str, params: tuple[Any, ...] = ()) -> list:
        conn = self._connect_postgres()
        try:
            with conn.cursor() as cur:
                cur.execute(translate_placeholders(sql), tuple(params))
                rows = cur.fetchall() if cur.description is not None else []
            conn.commit()
            return list(rows)
        finally:
            conn.close()

    def _init_postgres(self):
        for statement in (s.strip() for s in SCHEMA_SCRIPT.split(";")):
            if statement:
                self._pg_execute(statement)
        cols = {r["column_name"] for r in self._pg_execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name=?", ("cases",))}
        if "tags_json" not in cols:
            self._pg_execute("ALTER TABLE cases ADD COLUMN tags_json TEXT NOT NULL DEFAULT '[]'")
        if "workflow" not in cols:
            self._pg_execute("ALTER TABLE cases ADD COLUMN workflow TEXT NOT NULL DEFAULT 'triage'")
        if "authorized" not in cols:
            self._pg_execute("ALTER TABLE cases ADD COLUMN authorized INTEGER NOT NULL DEFAULT 0")
        note_cols = {c["column_name"] for c in self._pg_execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name=?", ("notes",))}
        if "author" not in note_cols:
            self._pg_execute("ALTER TABLE notes ADD COLUMN author TEXT NOT NULL DEFAULT ''")

    # ── Shared API ────────────────────────────────────────────────────────
    def execute(self, sql: str, params: tuple[Any, ...] = ()):
        if self.backend == "postgresql":
            return self._pg_execute(sql, params)
        with self._connect() as db:
            return db.execute(sql, params).fetchall()

    def insert(self, sql: str, params: tuple[Any, ...] = ()):
        if self.backend == "postgresql":
            self._pg_execute(sql, params)
            return
        with self._connect() as db:
            db.execute(sql, params)


db = Database()


def json_dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
