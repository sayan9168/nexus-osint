"""Case task API (Phase 6) — collaborative work tracking with RBAC + audit.

RBAC: reads require ``case:read`` (viewer+), mutations require
``case:write`` (analyst+). Every mutation is audited with the owning
case id as the resource, so ``GET /api/v1/cases/{id}/activity`` shows the
full collaboration trail. Assignees must be existing usernames — the
platform never invents collaborators.
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from api.security import require_permission
from osint_core import webhooks
from osint_core.audit import record
from osint_core.cases import store
from osint_core.persistence import db
from osint_core.tasks import (
    VALID_PRIORITIES,
    VALID_STATUSES,
    CaseTask,
    create_task,
    delete_task,
    get_task,
    list_tasks,
    update_task,
)

router = APIRouter()


class TaskCreate(BaseModel):
    case_id: str
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    assignee: str | None = Field(default=None, max_length=64)
    priority: Literal["low", "medium", "high"] = "medium"


class TaskPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    status: Literal["open", "in_progress", "done"] | None = None
    assignee: str | None = None  # explicit null/"" unassigns
    priority: Literal["low", "medium", "high"] | None = None


def _validate_assignee(assignee: str | None) -> str | None:
    """Assignees must be existing usernames (or explicitly unassigned)."""
    if assignee is None or not assignee.strip():
        return None
    value = assignee.strip()
    rows = db.execute("SELECT username FROM users WHERE username=?", (value,))
    if not rows:
        raise HTTPException(400, f"unknown assignee '{value}' (must be an existing user)")
    return value


@router.get("/")
def list_case_tasks(
    case_id: str = Query(..., min_length=1, max_length=64),
    user=Depends(require_permission("case:read")),
):
    """GET /api/v1/tasks?case_id=… — tasks for one case with status counts."""
    if not store.get(case_id):
        raise HTTPException(404, "Case not found")
    tasks = list_tasks(case_id)
    counts = {status: sum(1 for t in tasks if t.status == status) for status in VALID_STATUSES}
    return {
        "case_id": case_id,
        "tasks": [t.model_dump(mode="json") for t in tasks],
        "counts": counts,
        "total": len(tasks),
    }


@router.post("/", response_model=CaseTask)
def create_case_task(
    payload: TaskCreate,
    user=Depends(require_permission("case:write")),
):
    """POST /api/v1/tasks/ — create a task on a case (audited with case id)."""
    if not store.get(payload.case_id):
        raise HTTPException(404, "Case not found")
    assignee = _validate_assignee(payload.assignee)
    task = create_task(
        payload.case_id,
        title=payload.title.strip(),
        description=payload.description.strip(),
        assignee=assignee,
        priority=payload.priority,
        created_by=user["username"],
    )
    if task is None:
        raise HTTPException(404, "Case not found")
    record(
        "task.create", user["username"], payload.case_id,
        {"task_id": task.id, "title": task.title, "assignee": assignee,
         "priority": task.priority},
    )
    return task


@router.patch("/{task_id}", response_model=CaseTask)
def patch_case_task(
    task_id: str,
    payload: TaskPatch,
    user=Depends(require_permission("case:write")),
):
    """PATCH /api/v1/tasks/{task_id} — bounded field updates (audited)."""
    current = get_task(task_id)
    if current is None:
        raise HTTPException(404, "Task not found")
    changes = payload.model_dump(exclude_unset=True)
    if "assignee" in changes:
        changes["assignee"] = _validate_assignee(changes["assignee"])
    updated = update_task(task_id, changes)
    if updated is None:
        raise HTTPException(404, "Task not found")
    record(
        "task.update", user["username"], current.case_id,
        {"task_id": task_id, "changes": {k: v for k, v in changes.items() if k != "assignee"},
         "assignee": updated.assignee, "status": updated.status},
    )
    if updated.status == "done" and current.status != "done":
        webhooks.schedule("task.done", {"case_id": current.case_id,
                                        "task_id": task_id, "title": updated.title})
    return updated


@router.delete("/{task_id}")
def remove_case_task(task_id: str, user=Depends(require_permission("case:write"))):
    """DELETE /api/v1/tasks/{task_id} (audited with the owning case id)."""
    current = get_task(task_id)
    if current is None:
        raise HTTPException(404, "Task not found")
    delete_task(task_id)
    record(
        "task.delete", user["username"], current.case_id,
        {"task_id": task_id, "title": current.title},
    )
    return {"deleted": True, "task_id": task_id, "case_id": current.case_id}
