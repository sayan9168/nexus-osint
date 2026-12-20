"""Entity canonicalization & resolution tests (Phase 3.2)."""
from __future__ import annotations

from osint_core.resolution import canonicalize, resolve_entities

# ── canonicalize ─────────────────────────────────────────────────────────────


def test_canonicalize_domain():
    assert canonicalize("domain", "WWW.Example.COM.") == "www.example.com"
    assert canonicalize("domain", "*.cdn.example.com") == "cdn.example.com"
    assert canonicalize("domain", "münchen.de") == "xn--mnchen-3ya.de"
    assert canonicalize("domain", "not a domain") is None
    assert canonicalize("domain", "") is None
    assert canonicalize("domain", "single-label") is None


def test_canonicalize_ip():
    assert canonicalize("ip", "10.0.0.1") == "10.0.0.1"
    assert canonicalize("ip", "2001:DB8:0:0::1") == "2001:db8::1"
    assert canonicalize("ip", "999.1.1.1") is None


def test_canonicalize_url_normalizes_only_server_side_parts():
    assert canonicalize("url", "HTTPS://Example.com:443/a/#frag") == "https://example.com/a"
    assert canonicalize("url", "http://example.com:80/") == "http://example.com/"
    assert canonicalize("url", "https://example.com:8443/x") == "https://example.com:8443/x"
    # path case is significant and must be preserved
    assert canonicalize("url", "https://example.com/Case/敏感") == "https://example.com/Case/敏感"
    # trailing slash on non-root paths is dropped
    assert canonicalize("url", "https://example.com/shop/") == "https://example.com/shop"
    assert canonicalize("url", "https://example.com") == "https://example.com/"
    # query strings are preserved verbatim
    assert canonicalize("url", "https://example.com/s?b=2&a=1") == "https://example.com/s?b=2&a=1"
    assert canonicalize("url", "ftp://example.com/x") is None
    assert canonicalize("url", "javascript:alert(1)") is None


def test_canonicalize_email_and_username():
    assert canonicalize("email", "Foo+Tag@Example.COM") == "foo+tag@example.com"
    assert canonicalize("email", "nope") is None
    assert canonicalize("username", "@Alice_01") == "alice_01"
    assert canonicalize("username", "bad name!") is None


def test_canonicalize_rejects_unknown_types_and_non_strings():
    assert canonicalize("blockchain", "x") is None
    assert canonicalize("domain", None) is None  # type: ignore[arg-type]
    assert canonicalize("domain", "a" * 3000) is None


# ── resolve_entities ─────────────────────────────────────────────────────────


def test_resolve_merges_aliases_and_reports_invalid():
    result = resolve_entities([
        {"type": "domain", "value": "Example.com", "extra": "ignored"},
        {"type": "domain", "value": "example.com."},
        {"type": "domain", "value": "EXAMPLE.COM"},
        {"type": "ip", "value": "not-an-ip"},
        "not-a-dict",
    ])
    assert result["counts"] == {"input": 5, "clusters": 1, "invalid": 2, "collapsed": 2}
    cluster = result["clusters"][0]
    assert cluster["canonical"] == "example.com"
    assert cluster["aliases"] == ["EXAMPLE.COM", "Example.com", "example.com."]
    assert cluster["observations"] == 3
    assert result["invalid"][0]["type"] == "ip"
    assert result["invalid"][1]["reason"] == "not an object"


def test_resolve_never_merges_across_types():
    result = resolve_entities([
        {"type": "domain", "value": "example.com"},
        {"type": "email", "value": "user@example.com"},
        {"type": "url", "value": "https://example.com/"},
    ])
    assert result["counts"]["clusters"] == 3
    assert {c["type"] for c in result["clusters"]} == {"domain", "email", "url"}


def test_resolve_empty_input():
    result = resolve_entities([])
    assert result["clusters"] == []
    assert result["counts"]["input"] == 0
