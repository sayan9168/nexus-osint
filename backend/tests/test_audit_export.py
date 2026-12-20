"""Phase 1.8 — audit log export (JSON/CSV) unit coverage."""
from __future__ import annotations

import csv
import io
import json

import pytest
from fastapi import HTTPException

from api.routes.platform_ext import render_audit_export
from osint_core.audit import EXPORT_COLUMNS, export_events, record


def test_export_events_is_chronological_and_clamped():
    first = record("export.test", "pytest", "audit", {"n": 1})
    events = export_events(10_000)
    assert events, "audit log should not be empty"
    # oldest-first ordering
    stamps = [e["created_at"] for e in events]
    assert stamps == sorted(stamps)
    # the freshly recorded event is last
    assert events[-1]["id"] == first["id"]
    # bounds are clamped instead of raising
    assert len(export_events(1)) == 1
    assert export_events(0) == export_events(1)
    assert len(export_events(10**9)) <= 100_000


def test_render_json_export():
    resp = render_audit_export("json", 100, "pytest")
    payload = json.loads(resp.body)
    assert payload["count"] == len(payload["events"])
    assert "nexus-audit-export.json" in resp.headers["content-disposition"]
    assert resp.media_type == "application/json"


def test_render_csv_export_columns():
    resp = render_audit_export("CSV", 100, "pytest")
    assert resp.media_type == "text/csv"
    rows = list(csv.reader(io.StringIO(resp.body.decode())))
    assert tuple(rows[0]) == EXPORT_COLUMNS
    assert len(rows) >= 2  # header + events
    assert "nexus-audit-export.csv" in resp.headers["content-disposition"]


def test_render_rejects_unknown_format():
    with pytest.raises(HTTPException) as exc:
        render_audit_export("xml", 100, "pytest")
    assert exc.value.status_code == 400


def test_export_action_is_audited():
    before = {e["id"] for e in export_events(10_000)}
    render_audit_export("json", 100, "pytest")
    after = export_events(10_000)
    new_events = [e for e in after if e["id"] not in before]
    assert any(json.loads(e["metadata"]).get("format") == "json" for e in new_events)
    assert all(e["action"] == "audit.export" for e in new_events)
