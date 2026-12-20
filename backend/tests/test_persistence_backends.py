"""Phase 1.3 — dual-backend persistence (SQLite dev / PostgreSQL production)."""
from __future__ import annotations

import pytest

from osint_core.persistence import (
    SCHEMA_SCRIPT,
    Database,
    _Row,
    resolve_backend,
    translate_placeholders,
)

# ── backend resolution ──────────────────────────────────────────────────────


def test_resolve_backend_explicit_values(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert resolve_backend("sqlite") == "sqlite"
    assert resolve_backend("postgres") == "postgresql"
    assert resolve_backend("postgresql") == "postgresql"
    with pytest.raises(ValueError):
        resolve_backend("mysql")


def test_resolve_backend_infers_from_database_url(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@db/nexus")
    assert resolve_backend("") == "postgresql"
    monkeypatch.setenv("DATABASE_URL", "postgres://user:pass@db/nexus")
    assert resolve_backend(None) == "postgresql"
    monkeypatch.setenv("DATABASE_URL", "sqlite:///local.db")
    assert resolve_backend("") == "sqlite"
    with pytest.raises(ValueError, match="scheme"):
        monkeypatch.setenv("DATABASE_URL", "mysql://x")
        resolve_backend("")


def test_module_level_db_defaults_to_sqlite():
    from osint_core.persistence import db

    assert db.backend == "sqlite"


# ── placeholder translation ─────────────────────────────────────────────────


def test_translate_placeholders():
    assert translate_placeholders("SELECT * FROM t WHERE id=?") == "SELECT * FROM t WHERE id=%s"
    assert translate_placeholders("INSERT INTO t VALUES(?,?,?)") == "INSERT INTO t VALUES(%s,%s,%s)"
    assert translate_placeholders("SELECT 1") == "SELECT 1"


def test_row_supports_dict_and_int_indexing():
    row = _Row({"id": "x", "name": "y"})
    assert row["id"] == "x"
    assert row[0] == "x"
    assert row[1] == "y"
    assert dict(row) == {"id": "x", "name": "y"}
    assert "id" in row.keys()


# ── SQLite backend round-trip ───────────────────────────────────────────────


def test_sqlite_database_round_trip(tmp_path):
    database = Database(path=tmp_path / "test.db")
    assert database.backend == "sqlite"
    database.insert("INSERT INTO cases(id,name,description,status,created_at) VALUES(?,?,?,?,?)",
                    ("c1", "n", "d", "open", "2026-01-01T00:00:00+00:00"))
    rows = database.execute("SELECT * FROM cases WHERE id=?", ("c1",))
    assert rows[0]["name"] == "n"
    assert rows[0][0] == "c1"
    # schema script is idempotent
    database._init()
    assert database.execute("SELECT COUNT(*) AS n FROM cases")[0]["n"] == 1


# ── PostgreSQL backend with an injected connection factory ──────────────────


class _FakeCursor:
    def __init__(self, connection):
        self.connection = connection
        self.description = None
        self._rows = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.connection.executed.append((sql, tuple(params or ())))
        upper = sql.lstrip().upper()
        if upper.startswith("SELECT") and "INFORMATION_SCHEMA.COLUMNS" in upper:
            self.description = [type("Col", (), {"name": "column_name"})()]
            table = (params or ("",))[0]
            if table == "notes":
                # Phase 6: the notes table carries the author column
                self._rows = [{"column_name": c}
                              for c in ("id", "case_id", "body", "created_at", "author")]
            else:
                self._rows = [{"column_name": c} for c in ("tags_json", "workflow", "authorized")]
        elif upper.startswith("SELECT"):
            self.description = [type("Col", (), {"name": "id"})()]
            self._rows = [{"id": "row-1"}]
        else:
            self.description = None
            self._rows = []

    def fetchall(self):
        return list(self._rows)


class _FakeConnection:
    def __init__(self):
        self.executed: list[tuple[str, tuple]] = []
        self.commits = 0
        self.closes = 0

    def cursor(self):
        return _FakeCursor(self)

    def commit(self):
        self.commits += 1

    def close(self):
        self.closes += 1


def test_postgres_backend_initializes_schema_and_translates_sql():
    connection = _FakeConnection()
    database = Database(
        backend="postgresql",
        dsn="postgresql://user:pass@localhost/nexus",
        connect_factory=lambda dsn: connection,
    )
    assert database.backend == "postgresql"

    # schema bootstrap split into statements, all portable
    statements = [sql for sql, _ in connection.executed]
    assert any(s.startswith("CREATE TABLE IF NOT EXISTS cases") for s in statements)
    assert any("idx_evidence_provenance" in s for s in statements)
    # no SQLite-only syntax leaked into the PostgreSQL path
    assert not any("PRAGMA" in s for s in statements)
    assert not any("INSERT OR" in s for s in statements)

    # query path: placeholders translated, commit + close always happen
    rows = database.execute("SELECT * FROM cases WHERE id=?", ("c1",))
    assert rows[0]["id"] == "row-1"
    assert connection.executed[-1] == ("SELECT * FROM cases WHERE id=%s", ("c1",))

    database.insert("INSERT INTO targets(case_id,target) VALUES(?,?) ON CONFLICT DO NOTHING",
                    ("c1", "example.com"))
    assert connection.executed[-1][0].endswith("ON CONFLICT DO NOTHING")
    assert "%s" in connection.executed[-1][0]
    assert connection.commits >= 2
    assert connection.closes >= 3  # one per operation, including init


def test_postgres_backend_adds_missing_columns():
    connection = _FakeConnection()
    # First call reports the legacy columns missing (only id present), forcing ALTERs.
    database = Database(
        backend="postgresql",
        dsn="postgresql://x",
        connect_factory=lambda dsn: connection,
    )
    alters = [sql for sql, _ in connection.executed if sql.startswith("ALTER TABLE")]
    # Our fake reports all columns present → no ALTERs on this path
    assert alters == []

    class _LegacyCursor(_FakeCursor):
        def execute(self, sql, params=None):
            if "INFORMATION_SCHEMA.COLUMNS" in sql.upper():
                self.description = [type("Col", (), {"name": "column_name"})()]
                self._rows = [{"column_name": "id"}]
                self.connection.executed.append((sql, tuple(params or ())))
                return
            super().execute(sql, params)

    class _LegacyConnection(_FakeConnection):
        def cursor(self):
            return _LegacyCursor(self)

    legacy = _LegacyConnection()
    Database(backend="postgresql", dsn="postgresql://x",
             connect_factory=lambda dsn: legacy)
    alters = [sql for sql, _ in legacy.executed if sql.startswith("ALTER TABLE")]
    assert len(alters) == 4  # tags_json, workflow, authorized, notes.author
    assert all("ADD COLUMN" in a for a in alters)
    assert any("notes ADD COLUMN author" in a for a in alters)


def test_portable_upserts_used_by_case_store(tmp_path):
    """The case store must use ON CONFLICT syntax (works on SQLite + PG)."""
    from osint_core.cases import CaseStore
    from osint_core.persistence import db as global_db
    from osint_core.models import Evidence

    database = Database(path=tmp_path / "upsert.db")
    store = CaseStore()
    # The store uses the module-global db; verify SQL shape through the source.
    import inspect
    import osint_core.cases as cases_mod
    import osint_core.intelligence as intel_mod

    source = inspect.getsource(cases_mod)
    assert "INSERT OR IGNORE" not in source
    assert "ON CONFLICT DO NOTHING" in source
    source = inspect.getsource(intel_mod)
    assert "INSERT OR REPLACE" not in source
    assert "ON CONFLICT(id) DO UPDATE" in source
    # sanity: adding the same target twice is a no-op on the real store
    case = store.create("upsert-case", "", True)
    store.add_target(case.id, "example.com")
    store.add_target(case.id, "example.com")
    assert store.get(case.id).targets.count("example.com") == 1
    evidence = Evidence(source="t", target="example.com", data={"ok": True}, confidence=0.5)
    store.add_evidence(case.id, evidence)
    store.add_evidence(case.id, evidence)  # provenance dedupe (no duplicate row)
    case_again = store.get(case.id)
    assert len([e for e in case_again.evidence if e.provenance_hash == evidence.provenance_hash]) == 1
    assert database.backend == "sqlite"


def test_schema_script_has_no_sqlite_only_verbs():
    assert "INSERT OR" not in SCHEMA_SCRIPT
    assert "PRAGMA" not in SCHEMA_SCRIPT
    statements = [s.strip() for s in SCHEMA_SCRIPT.split(";") if s.strip()]
    assert len(statements) >= 20
