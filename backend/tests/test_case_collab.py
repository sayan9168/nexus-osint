"""Phase 6 tests — case collaboration: tasks, note authorship, activity, export."""
from __future__ import annotations

import py_compile
import uuid
from pathlib import Path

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

    user = create_user("admp6_" + uuid.uuid4().hex[:8], "Admin-password-123", "admin")
    return {"Authorization": f"Bearer {issue_session(user)}"}


@pytest.fixture(scope="module")
def viewer_headers():
    from osint_core.auth import create_user, issue_session

    user = create_user("vwp6_" + uuid.uuid4().hex[:8], "Viewer-password-123", "viewer")
    return {"Authorization": f"Bearer {issue_session(user)}"}


@pytest.fixture()
def case_id(client, admin_headers):
    resp = client.post(
        "/api/v1/cases/",
        json={"name": "collab-case", "description": "p6", "authorized": True},
        headers=admin_headers,
    )
    assert resp.status_code == 200
    return resp.json()["id"]


# ── task CRUD ────────────────────────────────────────────────────────────────

def test_task_create_list_patch_delete(client, admin_headers, case_id):
    resp = client.post(
        "/api/v1/tasks/",
        json={"case_id": case_id, "title": "Verify DNS findings", "priority": "high"},
        headers=admin_headers,
    )
    assert resp.status_code == 200
    task = resp.json()
    assert task["status"] == "open"
    assert task["priority"] == "high"
    assert task["created_by"]  # actor attribution
    task_id = task["id"]

    listed = client.get(f"/api/v1/tasks/?case_id={case_id}", headers=admin_headers).json()
    assert listed["total"] == 1
    assert listed["counts"]["open"] == 1

    resp = client.patch(
        f"/api/v1/tasks/{task_id}",
        json={"status": "in_progress"},
        headers=admin_headers,
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "in_progress"

    resp = client.patch(
        f"/api/v1/tasks/{task_id}", json={"status": "done"}, headers=admin_headers
    )
    assert resp.json()["completed_at"] is not None

    resp = client.patch(
        f"/api/v1/tasks/{task_id}", json={"status": "open"}, headers=admin_headers
    )
    assert resp.json()["completed_at"] is None  # reopened clears completion

    resp = client.delete(f"/api/v1/tasks/{task_id}", headers=admin_headers)
    assert resp.status_code == 200 and resp.json()["deleted"] is True
    assert client.delete(f"/api/v1/tasks/{task_id}", headers=admin_headers).status_code == 404
    assert client.get(f"/api/v1/tasks/?case_id={case_id}", headers=admin_headers).json()["total"] == 0


def test_task_rbac(client, admin_headers, viewer_headers):
    resp = client.get("/api/v1/tasks/?case_id=whatever", headers=viewer_headers)
    assert resp.status_code == 404  # viewer may read, but case must exist
    resp = client.post(
        "/api/v1/tasks/",
        json={"case_id": "whatever", "title": "x"},
        headers=viewer_headers,
    )
    assert resp.status_code == 403  # viewers cannot create tasks
    resp = client.post("/api/v1/tasks/", json={"case_id": "whatever", "title": "x"})
    assert resp.status_code == 401


def test_task_validation(client, admin_headers, case_id):
    # unknown case
    resp = client.post(
        "/api/v1/tasks/",
        json={"case_id": "no-such-case", "title": "x"},
        headers=admin_headers,
    )
    assert resp.status_code == 404
    # unknown assignee
    resp = client.post(
        "/api/v1/tasks/",
        json={"case_id": case_id, "title": "x", "assignee": "ghost-user-xyz"},
        headers=admin_headers,
    )
    assert resp.status_code == 400 and "unknown assignee" in resp.json()["detail"]
    # invalid status literal
    resp = client.patch(
        "/api/v1/tasks/any", json={"status": "bogus"}, headers=admin_headers
    )
    assert resp.status_code in (404, 422)
    # empty title
    resp = client.post(
        "/api/v1/tasks/", json={"case_id": case_id, "title": ""}, headers=admin_headers
    )
    assert resp.status_code == 422


def test_task_assign_to_existing_user(client, admin_headers, case_id):
    resp = client.post(
        "/api/v1/tasks/",
        json={"case_id": case_id, "title": "assignable", "assignee": "admp6_unknown"},
        headers=admin_headers,
    )
    assert resp.status_code == 400  # not a real user
    # assign to the admin themself (real username from token)
    import osint_core.persistence as persistence

    username = persistence.db.execute(
        "SELECT username FROM users WHERE role='admin' ORDER BY created_at DESC LIMIT 1"
    )[0]["username"]
    resp = client.post(
        "/api/v1/tasks/",
        json={"case_id": case_id, "title": "assignable", "assignee": username},
        headers=admin_headers,
    )
    assert resp.status_code == 200
    assert resp.json()["assignee"] == username
    # explicit null unassigns
    resp = client.patch(
        f"/api/v1/tasks/{resp.json()['id']}", json={"assignee": None},
        headers=admin_headers,
    )
    assert resp.json()["assignee"] is None


# ── note authorship ──────────────────────────────────────────────────────────

def test_notes_carry_author(client, admin_headers, case_id):
    resp = client.post(
        f"/api/v1/cases/{case_id}/notes",
        json={"body": "triage note"},
        headers=admin_headers,
    )
    assert resp.status_code == 200
    note = resp.json()["notes"][-1]
    assert note["body"] == "triage note"
    assert note["author"]  # attributed to the acting user

    # legacy store API defaults to no author (backward compatible)
    from osint_core.cases import store

    store.add_note(case_id, "legacy note")
    case = store.get(case_id)
    assert case.notes[0].author in ("", note["author"])


# ── activity feed ────────────────────────────────────────────────────────────

def test_case_activity_aggregates_collaboration_events(client, admin_headers, case_id):
    client.post(f"/api/v1/cases/{case_id}/notes", json={"body": "n1"}, headers=admin_headers)
    client.post(
        "/api/v1/tasks/",
        json={"case_id": case_id, "title": "t1"},
        headers=admin_headers,
    )
    resp = client.get(f"/api/v1/cases/{case_id}/activity", headers=admin_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["case_id"] == case_id
    actions = [e["action"] for e in body["events"]]
    assert "case.create" in actions
    assert "case.note.add" in actions
    assert "task.create" in actions
    assert body["count"] >= 3
    # every event resource is the case id (single portable query)
    assert all(e["resource"] == case_id for e in body["events"])


def test_activity_unknown_case_404_and_viewer_ok(client, viewer_headers):
    resp = client.get("/api/v1/cases/no-such-case/activity", headers=viewer_headers)
    assert resp.status_code == 404


# ── export / import round trip ───────────────────────────────────────────────

def test_bundle_export_includes_tasks_and_note_authors(client, admin_headers, case_id):
    client.post(
        "/api/v1/tasks/",
        json={"case_id": case_id, "title": "exported-task", "priority": "low"},
        headers=admin_headers,
    )
    client.post(f"/api/v1/cases/{case_id}/notes", json={"body": "authored"}, headers=admin_headers)
    resp = client.get(f"/api/v1/cases/{case_id}/bundle.json", headers=admin_headers)
    assert resp.status_code == 200
    bundle = resp.json()
    assert bundle["schema_version"] == "2.2"
    assert any(t["title"] == "exported-task" for t in bundle["tasks"])
    assert all("author" in n for n in bundle["case"]["notes"])
    assert any(n["author"] for n in bundle["case"]["notes"])


def test_import_round_trip_restores_tasks(client, admin_headers):
    bundle = {
        "schema_version": "2.2",
        "name": "imported-collab",
        "description": "round trip",
        "targets": ["example.com"],
        "notes": ["hello"],
        "evidence": [],
        "relationships": [],
        "tasks": [
            {"title": "restored-1", "status": "in_progress", "priority": "high",
             "assignee": None, "created_by": "previous-analyst"},
            {"title": "restored-2", "status": "done", "priority": "low",
             "assignee": None, "created_by": "previous-analyst"},
        ],
    }
    resp = client.post("/api/v1/cases/import", json=bundle, headers=admin_headers)
    assert resp.status_code == 200
    imported_id = resp.json()["id"]
    tasks = client.get(
        f"/api/v1/tasks/?case_id={imported_id}", headers=admin_headers
    ).json()
    assert tasks["total"] == 2
    titles = {t["title"] for t in tasks["tasks"]}
    assert titles == {"restored-1", "restored-2"}
    assert tasks["counts"]["done"] == 1
    # legacy 2.0 bundles still import
    resp = client.post(
        "/api/v1/cases/import",
        json={"schema_version": "2.0", "name": "legacy-bundle", "targets": [], "notes": []},
        headers=admin_headers,
    )
    assert resp.status_code == 200
    resp = client.post(
        "/api/v1/cases/import",
        json={"schema_version": "9.9", "name": "future"},
        headers=admin_headers,
    )
    assert resp.status_code == 400


# ── report renderers include tasks ───────────────────────────────────────────

def test_report_renderers_include_tasks():
    from datetime import datetime, timezone

    from osint_core.report_exports import render_docx, render_pdf

    bundle = {
        "schema_version": "2.2",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "case": {"id": "c", "name": "n", "status": "open",
                 "created_at": "2026-01-01T00:00:00+00:00", "targets": [],
                 "notes": [{"body": "collab note", "author": "alice",
                            "created_at": "2026-01-02T00:00:00+00:00"}],
                 "evidence": []},
        "tasks": [{"title": "Task in report", "status": "open", "priority": "high",
                   "assignee": "bob", "created_by": "alice"}],
        "entities": [], "relationships": [], "evidence_count": 0,
    }
    assert render_pdf(bundle)[:5] == b"%PDF-"
    import io
    import zipfile

    document = zipfile.ZipFile(io.BytesIO(render_docx(bundle))).read(
        "word/document.xml").decode("utf-8")
    assert "Task in report" in document
    assert "collab note" in document and "alice" in document


def test_alembic_0003_compiles():
    root = Path(__file__).resolve().parents[1]
    py_compile.compile(
        str(root / "alembic" / "versions" / "0003_case_collaboration.py"),
        doraise=True,
    )
