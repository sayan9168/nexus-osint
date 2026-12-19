"""Phase 8 tests — OpenAPI/Swagger surface polish."""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client():
    import main

    with TestClient(main.app, raise_server_exceptions=False) as c:
        yield c


@pytest.fixture(scope="module")
def schema(client):
    resp = client.get("/openapi.json")
    assert resp.status_code == 200
    return resp.json()


def test_docs_and_redoc_serve(client):
    assert client.get("/docs").status_code == 200
    assert client.get("/redoc").status_code == 200


def test_tags_metadata_present_and_documented(schema):
    tags = schema.get("tags", [])
    assert len(tags) >= 40, "expected full tag catalogue"
    names = [t["name"] for t in tags]
    assert len(names) == len(set(names)), "tag names must be unique"
    for tag in tags:
        assert tag.get("description"), f"tag {tag['name']} lacks a description"
    # Phase 8 groups are documented
    for expected in ("Webhooks", "Integrations", "AI-Assisted Analysis",
                     "Source Adapters", "Authentication"):
        assert expected in names


def test_info_description_sets_expectations(schema):
    description = schema["info"]["description"]
    assert "Bearer" in description          # auth contract stated
    assert "ai_assisted" in description     # AI labelling stated
    assert "provenance" in description      # evidence integrity stated
    assert "SSRF" in description or "preflight" in description
    assert schema["info"]["version"]


def test_phase8_paths_in_schema(schema):
    paths = schema["paths"]
    assert "/api/v1/webhooks" in paths
    assert "/api/v1/webhooks/{hook_id}" in paths
    assert "/api/v1/integrations/status" in paths
    assert "/api/v1/integrations/{kind}/export" in paths
    # POST-only export parameterised by kind
    export_op = paths["/api/v1/integrations/{kind}/export"]["post"]
    kinds = {p["name"] for p in export_op.get("parameters", [])}
    assert "kind" in kinds


def test_openapi_is_json_and_bounded(client):
    resp = client.get("/openapi.json")
    assert resp.headers["content-type"].startswith("application/json")
    # schema must stay a reasonable size (no data leakage into the doc)
    assert len(resp.text) < 400_000
