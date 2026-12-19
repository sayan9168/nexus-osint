"""Case task primitives (Phase 6) — collaborative work tracking.

Tasks are scoped to a case, carry an optional assignee (an existing
username, validated by the API layer), a status workflow
(``open → in_progress → done``) and a priority. Every mutation is audited
by the route layer with the **case id** as the audit resource, so the case
activity feed stays a single portable query.
"""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from pydantic import BaseModel, Field

from .persistence import db

VALID_STATUSES = ("open", "in_progress", "done")
VALID_PRIORITIES = ("low", "medium", "high")


class CaseTask(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    case_id: str
    title: str
    description: str = ""
    status: str = "open"
    assignee: str | None = None
    priority: str = "medium"
    created_by: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    completed_at: datetime | None = None


def _row_to_task(row) -> CaseTask:
    completed = row["completed_at"]
    return CaseTask(
        id=row["id"],
        case_id=row["case_id"],
        title=row["title"],
        description=row["description"],
        status=row["status"],
        assignee=row["assignee"] or None,
        priority=row["priority"],
        created_by=row["created_by"],
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
        completed_at=datetime.fromisoformat(completed) if completed else None,
    )


def list_tasks(case_id: str) -> list[CaseTask]:
    rows = db.execute(
        "SELECT * FROM case_tasks WHERE case_id=? ORDER BY "
        "CASE status WHEN 'open' THEN 0 WHEN 'in_progress' THEN 1 ELSE 2 END, "
        "created_at DESC",
        (case_id,),
    )
    return [_row_to_task(r) for r in rows]


def get_task(task_id: str) -> CaseTask | None:
    rows = db.execute("SELECT * FROM case_tasks WHERE id=?", (task_id,))
    return _row_to_task(rows[0]) if rows else None


def create_task(
    case_id: str,
    title: str,
    description: str = "",
    assignee: str | None = None,
    priority: str = "medium",
    created_by: str = "",
    status: str = "open",
) -> CaseTask | None:
    """Create a task; returns None when the case does not exist."""
    if not db.execute("SELECT id FROM cases WHERE id=?", (case_id,)):
        return None
    if status not in VALID_STATUSES:
        status = "open"
    now = datetime.now(timezone.utc).isoformat()
    completed = now if status == "done" else None
    task = CaseTask(
        case_id=case_id,
        title=title,
        description=description,
        status=status,
        assignee=assignee or None,
        priority=priority,
        created_by=created_by,
        created_at=datetime.fromisoformat(now),
        updated_at=datetime.fromisoformat(now),
        completed_at=datetime.fromisoformat(completed) if completed else None,
    )
    db.insert(
        "INSERT INTO case_tasks(id,case_id,title,description,status,assignee,"
        "priority,created_by,created_at,updated_at,completed_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (task.id, task.case_id, task.title, task.description, task.status,
         task.assignee, task.priority, task.created_by,
         task.created_at.isoformat(), task.updated_at.isoformat(),
         task.completed_at.isoformat() if task.completed_at else None),
    )
    return task


def update_task(task_id: str, changes: dict) -> CaseTask | None:
    """Apply a bounded set of field changes; returns None when unknown."""
    current = get_task(task_id)
    if current is None:
        return None
    now = datetime.now(timezone.utc)
    fields: dict = {}
    for key in ("title", "description", "priority"):
        if key in changes and changes[key] is not None:
            fields[key] = changes[key]
    if "assignee" in changes:  # explicit null/"" unassigns
        fields["assignee"] = changes["assignee"] or None
    if "status" in changes and changes["status"] is not None:
        fields["status"] = changes["status"]
        if changes["status"] == "done":
            fields["completed_at"] = now.isoformat()
        elif current.status == "done":
            fields["completed_at"] = None  # reopened
    if not fields:
        return current
    fields["updated_at"] = now.isoformat()
    assignments = ", ".join(f"{k}=?" for k in fields)
    db.insert(
        f"UPDATE case_tasks SET {assignments} WHERE id=?",  # noqa: S608 — fixed key set
        (*fields.values(), task_id),
    )
    return get_task(task_id)


def delete_task(task_id: str) -> bool:
    rows = db.execute("SELECT id FROM case_tasks WHERE id=?", (task_id,))
    if not rows:
        return False
    db.insert("DELETE FROM case_tasks WHERE id=?", (task_id,))
    return True
