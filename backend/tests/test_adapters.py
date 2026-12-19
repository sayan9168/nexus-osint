"""Phase 5 adapter tests — catalog, RBAC, consent, degradation, SSRF, redaction."""
from __future__ import annotations

import io
import uuid
from urllib.parse import parse_qs, urlparse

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

    user = create_user("admp5_" + uuid.uuid4().hex[:8], "Admin-password-123", "admin")
    return {"Authorization": f"Bearer {issue_session(user)}"}


@pytest.fixture(scope="module")
def viewer_headers():
    from osint_core.auth import create_user, issue_session

    user = create_user("vwp5_" + uuid.uuid4().hex[:8], "Viewer-password-123", "viewer")
    return {"Authorization": f"Bearer {issue_session(user)}"}


@pytest.fixture()
def case_id(client, admin_headers):
    resp = client.post(
        "/api/v1/cases/",
        json={"name": "adapter-case", "description": "p5", "authorized": True},
        headers=admin_headers,
    )
    assert resp.status_code == 200
    return resp.json()["id"]


# ── catalog ──────────────────────────────────────────────────────────────────

def test_catalog_shape_and_availability(client, admin_headers):
    resp = client.get("/api/v1/adapters/catalog", headers=admin_headers)
    assert resp.status_code == 200
    body = resp.json()
    adapters = {a["name"]: a for a in body["adapters"]}
    assert set(adapters) == {
        "shodan", "censys", "hibp", "dehashed",
        "socmint", "typosquat", "exif", "nmap",
    }
    # no paid keys configured in the test environment → graceful unavailability
    for name, env in (("shodan", "SHODAN_API_KEY"), ("censys", "CENSYS_API_ID"),
                      ("hibp", "HIBP_API_KEY"), ("dehashed", "DEHASHED_EMAIL")):
        assert adapters[name]["status"] == "unavailable"
        assert env in adapters[name]["missing_env"]
    # local adapters are available without any key
    for name in ("socmint", "typosquat", "exif"):
        assert adapters[name]["status"] == "available"
        assert adapters[name]["missing_env"] == []
    # active scan is gated by its env switch
    assert adapters["nmap"]["category"] == "active"
    assert adapters["nmap"]["status"] == "unavailable"
    assert "NEXUS_NMAP_ENABLED" in adapters["nmap"]["missing_env"]
    # attribution travels with every entry
    assert adapters["shodan"]["provider"]
    assert adapters["dehashed"]["terms"].startswith("https://")


def test_catalog_rbac(client, admin_headers, viewer_headers):
    assert client.get("/api/v1/adapters/catalog", headers=viewer_headers).status_code == 200
    assert client.get("/api/v1/adapters/catalog").status_code == 401


# ── run: RBAC + validation ───────────────────────────────────────────────────

def test_run_requires_auth_and_analyst_role(client, viewer_headers):
    resp = client.post("/api/v1/adapters/typosquat/run", json={"target": "example.com"})
    assert resp.status_code == 401
    resp = client.post(
        "/api/v1/adapters/typosquat/run",
        json={"target": "example.com"},
        headers=viewer_headers,
    )
    assert resp.status_code == 403  # scan:run is analyst+


def test_unknown_adapter_404(client, admin_headers):
    resp = client.post(
        "/api/v1/adapters/nope/run",
        json={"target": "example.com"},
        headers=admin_headers,
    )
    assert resp.status_code == 404
    assert "shodan" in resp.json()["detail"]  # lists the real adapters


def test_target_type_mismatch_400(client, admin_headers):
    resp = client.post(
        "/api/v1/adapters/hibp/run",
        json={"target": "example.com"},
        headers=admin_headers,
    )
    assert resp.status_code == 400
    assert "email" in resp.json()["detail"]


def test_unknown_case_404(client, admin_headers):
    resp = client.post(
        "/api/v1/adapters/typosquat/run",
        json={"target": "example.com", "case_id": "no-such-case"},
        headers=admin_headers,
    )
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Case not found"


def test_missing_target_422(client, admin_headers):
    resp = client.post(
        "/api/v1/adapters/typosquat/run", json={"target": ""}, headers=admin_headers
    )
    assert resp.status_code == 422


# ── degradation without keys (paid adapters) ────────────────────────────────

@pytest.mark.parametrize(
    "adapter,target,env",
    [
        ("shodan", "8.8.8.8", "SHODAN_API_KEY"),
        ("censys", "8.8.8.8", "CENSYS_API_ID"),
        ("hibp", "someone@example.com", "HIBP_API_KEY"),
        ("dehashed", "someone@example.com", "DEHASHED_EMAIL"),
    ],
)
def test_paid_adapters_degrade_without_keys(client, admin_headers, case_id,
                                            adapter, target, env):
    resp = client.post(
        f"/api/v1/adapters/{adapter}/run",
        json={"target": target, "case_id": case_id},
        headers=admin_headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "degraded"
    assert env in body["reason"]
    assert body["evidence_stored"] is False  # degraded runs store nothing


def test_degraded_run_stores_no_evidence(client, admin_headers, case_id):
    client.post(
        "/api/v1/adapters/shodan/run",
        json={"target": "8.8.8.8", "case_id": case_id},
        headers=admin_headers,
    )
    case = client.get(f"/api/v1/cases/{case_id}", headers=admin_headers).json()
    assert case["evidence"] == []


# ── provider paths with faked HTTP (no network) ─────────────────────────────

def _resp(status, payload=None, content=None):
    from osint_core.adapters.http import SafeResponse

    if content is None:
        import json as _json

        content = _json.dumps(payload or {}).encode()
    return SafeResponse(status_code=status, headers={}, content=content, url="https://example.test/")


def test_shodan_ok_with_faked_provider(client, admin_headers, case_id, monkeypatch):
    monkeypatch.setenv("SHODAN_API_KEY", "test-key")
    import osint_core.adapters.shodan as mod

    async def fake_get(url, **kwargs):
        parsed = urlparse(url)
        assert parsed.hostname == "api.shodan.io"  # structured, not substring
        assert parse_qs(parsed.query).get("key") == ["test-key"]
        return _resp(200, {
            "ip_str": "8.8.8.8", "org": "Google", "asn": "AS15169",
            "ports": [53, 443], "hostnames": ["dns.google"], "vulns": ["CVE-TEST"],
        })

    monkeypatch.setattr(mod, "safe_get", fake_get)
    resp = client.post(
        "/api/v1/adapters/shodan/run",
        json={"target": "8.8.8.8", "case_id": case_id},
        headers=admin_headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["data"]["org"] == "Google"
    assert body["confidence"] == 0.9
    assert body["attribution"]["source_id"] == "shodan"
    assert body["evidence_stored"] is True
    # evidence persisted with provenance through the regular case store
    case = client.get(f"/api/v1/cases/{case_id}", headers=admin_headers).json()
    stored = [e for e in case["evidence"] if e["source"] == "shodan"]
    assert len(stored) == 1
    assert stored[0]["provenance_hash"]
    # and an audit event exists
    from osint_core.audit import list_events

    actions = [e["action"] for e in list_events(50)]
    assert "adapter.run" in actions


def test_shodan_rate_limited_degrades(client, admin_headers, monkeypatch):
    monkeypatch.setenv("SHODAN_API_KEY", "test-key")
    import osint_core.adapters.shodan as mod

    async def fake_get(url, **kwargs):
        return _resp(429)

    monkeypatch.setattr(mod, "safe_get", fake_get)
    resp = client.post(
        "/api/v1/adapters/shodan/run", json={"target": "8.8.8.8"}, headers=admin_headers
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "degraded"
    assert "rate limit" in body["reason"]


def test_censys_ok_with_faked_provider(client, admin_headers, monkeypatch):
    monkeypatch.setenv("CENSYS_API_ID", "id")
    monkeypatch.setenv("CENSYS_SECRET", "secret")
    import osint_core.adapters.censys as mod

    async def fake_get(url, **kwargs):
        assert urlparse(url).hostname == "search.censys.io"  # structured
        return _resp(200, {"result": {"total": 1, "hits": [
            {"ip": "8.8.8.8", "autonomous_system": {"asn": 15169},
             "location": {"country_code": "US"}, "services": [{"port": 443}]},
        ]}})

    monkeypatch.setattr(mod, "safe_get", fake_get)
    resp = client.post(
        "/api/v1/adapters/censys/run", json={"target": "8.8.8.8"}, headers=admin_headers
    )
    body = resp.json()
    assert body["status"] == "ok"
    assert body["data"]["hits"][0]["asn"] == 15169


def test_dehashed_redacts_credentials(client, admin_headers, monkeypatch):
    monkeypatch.setenv("DEHASHED_EMAIL", "ops@example.com")
    monkeypatch.setenv("DEHASHED_API_KEY", "key")
    import osint_core.adapters.dehashed as mod

    async def fake_get(url, **kwargs):
        headers = kwargs.get("headers") or {}
        assert headers.get("DeHashed-Email") == "ops@example.com"
        return _resp(200, {"total": 2, "entries": [
            {"email": "a@example.com", "password": "hunter2",
             "hashed_password": "5f4d", "database_name": "breach-1"},
            {"email": "b@example.com", "password": "", "username": "bee"},
        ]})

    monkeypatch.setattr(mod, "safe_get", fake_get)
    resp = client.post(
        "/api/v1/adapters/dehashed/run",
        json={"target": "someone@example.com"},
        headers=admin_headers,
    )
    body = resp.json()
    assert body["status"] == "ok"
    entries = body["data"]["entries"]
    # credential values never reach the response
    assert "password" not in entries[0] and "hashed_password" not in entries[0]
    assert entries[0]["had_password_field"] is True
    assert entries[0]["database_name"] == "breach-1"
    assert "password" in body["data"]["redacted_fields"]


def test_hibp_wraps_existing_breach_module(client, admin_headers, monkeypatch):
    monkeypatch.setenv("HIBP_API_KEY", "test-key")
    import osint_core.adapters.hibp as mod

    async def fake_check(account):
        return {"status": "match", "account": account, "matches": [
            {"name": "ExampleBreach", "breach_date": "2024-01-01", "pwn_count": 10,
             "data_classes": ["Email addresses"]},
        ]}

    monkeypatch.setattr(mod, "check_account", fake_check)
    resp = client.post(
        "/api/v1/adapters/hibp/run",
        json={"target": "someone@example.com"},
        headers=admin_headers,
    )
    body = resp.json()
    assert body["status"] == "ok"
    assert body["data"]["breach_count"] == 1
    assert body["data"]["breaches"][0]["name"] == "ExampleBreach"
    assert "no leaked database" in body["data"]["note"]


# ── socmint ──────────────────────────────────────────────────────────────────

def test_socmint_partial_sweep(client, admin_headers, monkeypatch):
    import osint_core.adapters.socmint as mod

    async def fake_get(url, **kwargs):
        host = urlparse(url).hostname  # structured dispatch, not substring
        if host == "api.github.com":
            return _resp(200, {"login": "octocat", "name": "The Octocat",
                               "public_repos": 8, "followers": 4000})
        if host == "gitlab.com":
            return _resp(200, [])
        return _resp(404)

    monkeypatch.setattr(mod, "safe_get", fake_get)
    resp = client.post(
        "/api/v1/adapters/socmint/run", json={"target": "octocat"}, headers=admin_headers
    )
    body = resp.json()
    assert body["status"] == "ok"
    assert body["data"]["found"] is True
    assert body["data"]["platforms"]["github"]["status"] == "found"
    assert body["data"]["platforms"]["gitlab"]["status"] == "not_found"
    assert body["data"]["sources_ok"] == 3
    assert body["data"]["degraded_sources"] == []


def test_socmint_all_rate_limited_degrades(client, admin_headers, monkeypatch):
    import osint_core.adapters.socmint as mod

    async def fake_get(url, **kwargs):
        return _resp(429)

    monkeypatch.setattr(mod, "safe_get", fake_get)
    resp = client.post(
        "/api/v1/adapters/socmint/run", json={"target": "octocat"}, headers=admin_headers
    )
    body = resp.json()
    assert body["status"] == "degraded"
    assert "unavailable" in body["reason"]


def test_socmint_rejects_bad_handle(client, admin_headers):
    resp = client.post(
        "/api/v1/adapters/socmint/run",
        json={"target": "bad handle!"},
        headers=admin_headers,
    )
    # "bad handle!" classifies as username (target type ok) but handle regex fails → 400
    assert resp.status_code == 400
    assert "handle" in resp.json()["detail"]


# ── typosquat ────────────────────────────────────────────────────────────────

def test_typosquat_generation_is_deterministic_and_bounded():
    from osint_core.adapters.typosquat import generate_candidates

    first = generate_candidates("example.com")
    second = generate_candidates("example.com")
    assert first == second
    assert len(first) <= 40
    assert not any(c == "example.com" for c in first)
    assert any(c == "example.net" for c in first)  # TLD rotation
    assert any(c.startswith("www.") for c in first)


def test_typosquat_invalid_domain_rejected(client, admin_headers):
    resp = client.post(
        "/api/v1/adapters/typosquat/run",
        json={"target": "not_a_domain"},
        headers=admin_headers,
    )
    assert resp.status_code == 400  # classifies as username → type mismatch


def test_typosquat_resolution_flags(client, admin_headers, monkeypatch):
    import osint_core.adapters.typosquat as mod

    async def fake_resolve(host):
        return ["93.184.216.34"] if host == "example.net" else []

    monkeypatch.setattr(mod, "_resolve_one", fake_resolve)
    resp = client.post(
        "/api/v1/adapters/typosquat/run",
        json={"target": "example.com", "params": {"resolve": True}},
        headers=admin_headers,
    )
    body = resp.json()
    assert body["status"] == "ok"
    assert body["data"]["resolution_enabled"] is True
    assert body["data"]["resolved_count"] == 1
    resolved = [c for c in body["data"]["candidates"] if c["resolves"]]
    assert resolved and resolved[0]["candidate"] == "example.net"
    assert resolved[0]["addresses"] == ["93.184.216.34"]


# ── exif ─────────────────────────────────────────────────────────────────────

def _jpeg_with_exif() -> bytes:
    from PIL import Image
    from PIL.ExifTags import Base as ExifBase

    image = Image.new("RGB", (4, 4), color=(10, 20, 30))
    exif = image.getexif()
    exif[ExifBase.DateTime] = "2025:06:01 12:00:00"
    exif[ExifBase.Make] = "NEXUSCAM"
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", exif=exif)
    return buffer.getvalue()


def test_exif_pure_parse_extracts_metadata():
    from osint_core.adapters.exif import extract_exif

    parsed = extract_exif(_jpeg_with_exif())
    assert parsed["found"] is True
    assert parsed["format"] == "jpeg"
    assert parsed["exif"]["DateTime"] == "2025:06:01 12:00:00"
    assert parsed["exif"]["Make"] == "NEXUSCAM"


def test_exif_rejects_non_image_bytes():
    from osint_core.adapters.exif import extract_exif

    with pytest.raises(ValueError, match="not a recognized image"):
        extract_exif(b"<html>not an image</html>")


def test_exif_run_with_faked_fetch(client, admin_headers, monkeypatch):
    import osint_core.adapters.exif as mod

    async def fake_get(url, **kwargs):
        return _resp(200, content=_jpeg_with_exif())

    monkeypatch.setattr(mod, "safe_get", fake_get)
    resp = client.post(
        "/api/v1/adapters/exif/run",
        json={"target": "https://example.com/photo.jpg", "authorized": True},
        headers=admin_headers,
    )
    body = resp.json()
    assert body["status"] == "ok"
    assert body["data"]["exif"]["Make"] == "NEXUSCAM"
    assert "privacy_note" in body["data"]


def test_exif_requires_consent(client, admin_headers):
    resp = client.post(
        "/api/v1/adapters/exif/run",
        json={"target": "https://example.com/photo.jpg"},
        headers=admin_headers,
    )
    assert resp.status_code == 400
    assert "authorized=true" in resp.json()["detail"]


def test_exif_blocks_private_targets_via_ssrf(client, admin_headers):
    resp = client.post(
        "/api/v1/adapters/exif/run",
        json={"target": "http://127.0.0.1/secret.jpg", "authorized": True},
        headers=admin_headers,
    )
    assert resp.status_code == 400
    assert "SSRF preflight" in resp.json()["detail"]


# ── nmap (consented active scan) ─────────────────────────────────────────────

def test_nmap_disabled_by_default(client, admin_headers):
    resp = client.post(
        "/api/v1/adapters/nmap/run",
        json={"target": "93.184.216.34", "authorized": True},
        headers=admin_headers,
    )
    body = resp.json()
    assert resp.status_code == 200
    assert body["status"] == "degraded"
    assert "NEXUS_NMAP_ENABLED" in body["reason"]


def test_nmap_requires_consent_even_when_enabled(client, admin_headers, monkeypatch):
    monkeypatch.setenv("NEXUS_NMAP_ENABLED", "true")
    resp = client.post(
        "/api/v1/adapters/nmap/run",
        json={"target": "93.184.216.34"},
        headers=admin_headers,
    )
    assert resp.status_code == 400
    assert "authorized=true" in resp.json()["detail"]


def test_nmap_missing_binary_degrades(client, admin_headers, monkeypatch):
    monkeypatch.setenv("NEXUS_NMAP_ENABLED", "true")
    import osint_core.adapters.nmapscan as mod

    monkeypatch.setattr(mod.shutil, "which", lambda name: None)
    resp = client.post(
        "/api/v1/adapters/nmap/run",
        json={"target": "93.184.216.34", "authorized": True},
        headers=admin_headers,
    )
    body = resp.json()
    assert body["status"] == "degraded"
    assert "nmap binary" in body["reason"]
    # consent-gated run is still audited as an active scan
    from osint_core.audit import list_events

    actions = [e["action"] for e in list_events(50)]
    assert "active_scan" in actions


def test_nmap_refuses_private_targets_before_scanning(client, admin_headers, monkeypatch):
    monkeypatch.setenv("NEXUS_NMAP_ENABLED", "true")
    import osint_core.adapters.nmapscan as mod

    monkeypatch.setattr(mod.shutil, "which", lambda name: "/usr/bin/nmap")

    def bomb(*args, **kwargs):  # pragma: no cover — must never run
        raise AssertionError("subprocess must not be invoked for private targets")

    monkeypatch.setattr(mod.subprocess, "run", bomb)
    resp = client.post(
        "/api/v1/adapters/nmap/run",
        json={"target": "127.0.0.1", "authorized": True},
        headers=admin_headers,
    )
    assert resp.status_code == 400
    assert "non-public" in resp.json()["detail"]


def test_nmap_parses_xml_output():
    from osint_core.adapters.nmapscan import parse_nmap_xml

    xml = (
        '<?xml version="1.0"?>'
        '<nmaprun command="nmap -Pn -sT --top-ports 100 -oX - 93.184.216.34">'
        '<host><status state="up"/><address addr="93.184.216.34"/>'
        '<ports>'
        '<port protocol="tcp" portid="443"><state state="open"/><service name="http"/></port>'
        '<port protocol="tcp" portid="22"><state state="closed"/></port>'
        "</ports></host></nmaprun>"
    )
    parsed = parse_nmap_xml(xml)
    assert parsed["open_port_count"] == 1
    assert parsed["open_ports"][0]["port"] == 443
    assert parsed["open_ports"][0]["service"] == "http"
    assert parsed["hosts"][0]["state"] == "up"
