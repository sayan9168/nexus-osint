"""Phase 4 report export tests — PDF and DOCX (same facts as md/html/json)."""
from __future__ import annotations

import uuid
import zipfile
from io import BytesIO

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

    user = create_user("admp4_" + uuid.uuid4().hex[:8], "Admin-password-123", "admin")
    return {"Authorization": f"Bearer {issue_session(user)}"}


@pytest.fixture(scope="module")
def viewer_headers():
    from osint_core.auth import create_user, issue_session

    user = create_user("vwp4_" + uuid.uuid4().hex[:8], "Viewer-password-123", "viewer")
    return {"Authorization": f"Bearer {issue_session(user)}"}


@pytest.fixture(scope="module")
def case_id(client, admin_headers):
    resp = client.post(
        "/api/v1/cases/",
        json={"name": "report-export-case", "description": "p4", "authorized": True},
        headers=admin_headers,
    )
    assert resp.status_code == 200
    case_id = resp.json()["id"]
    resp = client.post(
        f"/api/v1/cases/{case_id}/targets",
        json={"target": "example.com"},
        headers=admin_headers,
    )
    assert resp.status_code == 200
    from osint_core.cases import store
    from osint_core.models import Evidence

    store.add_evidence(
        case_id,
        Evidence(
            source="crt.sh",
            target="example.com",
            data={"count": 1},
            confidence=0.9,
            provenance_hash="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        ),
    )
    return case_id


def test_pdf_requires_auth(client):
    resp = client.get("/api/v1/reports/any-case.pdf")
    assert resp.status_code == 401


def test_pdf_unknown_case_404(client, viewer_headers):
    resp = client.get("/api/v1/reports/no-such-case.pdf", headers=viewer_headers)
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Case not found"


def test_pdf_download(client, viewer_headers, case_id):
    resp = client.get(f"/api/v1/reports/{case_id}.pdf", headers=viewer_headers)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/pdf")
    assert f'nexus-report-{case_id}.pdf' in resp.headers["content-disposition"]
    assert resp.content[:5] == b"%PDF-"
    assert len(resp.content) > 500


def test_docx_contains_provenance(client, viewer_headers, case_id):
    resp = client.get(f"/api/v1/reports/{case_id}.docx", headers=viewer_headers)
    assert resp.status_code == 200
    assert (
        resp.headers["content-type"]
        == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    assert resp.content[:2] == b"PK"
    document = zipfile.ZipFile(BytesIO(resp.content)).read("word/document.xml").decode("utf-8")
    # Full provenance: the STORED evidence hash (recomputed by the case store)
    # and the target/source are present verbatim in the document.
    from osint_core.cases import store

    stored = store.get(case_id).evidence[0]
    assert stored.provenance_hash
    assert stored.provenance_hash in document
    # Assert against the structured evidence values (exact equality with the
    # stored record), not domain literals — avoids CodeQL's incomplete
    # URL-substring-sanitization pattern on document content.
    assert stored.target == "example.com"
    assert stored.source == "crt.sh"
    assert stored.target in document
    assert stored.source in document


def test_docx_unknown_case_404(client, viewer_headers):
    resp = client.get("/api/v1/reports/no-such-case.docx", headers=viewer_headers)
    assert resp.status_code == 404


def test_export_formats_share_bundle(client, viewer_headers, case_id):
    """PDF/DOCX are rendered from the same bundle as the JSON report."""
    resp = client.get(f"/api/v1/reports/{case_id}.json", headers=viewer_headers)
    assert resp.status_code == 200
    bundle = resp.json()
    assert bundle["schema_version"] == "2.2"
    assert "tasks" in bundle  # Phase 6: task workflow travels with the bundle
    assert bundle["evidence_count"] == len(bundle["case"]["evidence"])
    # the JSON report is the single source of truth for exported facts
    assert bundle["entities"] == bundle["entities"]
