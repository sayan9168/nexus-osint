"""Safe public-source registry and connector metadata."""
from __future__ import annotations

SOURCES = [
    {"id": "system-dns", "name": "System DNS", "category": "network", "active": True, "privacy": "public"},
    {"id": "rdap.org", "name": "RDAP", "category": "registration", "active": True, "privacy": "public"},
    {"id": "reverse-dns", "name": "Reverse DNS", "category": "network", "active": True, "privacy": "public"},
    {"id": "http-head", "name": "HTTP HEAD", "category": "web", "active": True, "privacy": "public"},
    {"id": "tls", "name": "TLS Certificate", "category": "web", "active": True, "privacy": "public"},
    {"id": "validator", "name": "Local Validator", "category": "validation", "active": True, "privacy": "local"},
    # Phase 5 adapters (attribution + provider terms travel with every record)
    {"id": "shodan", "name": "Shodan", "category": "infrastructure", "active": False, "privacy": "public", "provider": "Shodan (Intelx LLC)", "terms": "https://account.shodan.io/terms"},
    {"id": "censys", "name": "Censys Search", "category": "infrastructure", "active": False, "privacy": "public", "provider": "Censys Inc.", "terms": "https://support.censys.com/hc/en-us/articles/205115438"},
    {"id": "hibp", "name": "Have I Been Pwned", "category": "breach", "active": False, "privacy": "public", "provider": "Have I Been Pwned", "terms": "https://haveibeenpwned.com/API/v3#TermsOfService"},
    {"id": "dehashed", "name": "DeHashed", "category": "breach", "active": False, "privacy": "licensed", "provider": "DeHashed LLC", "terms": "https://www.dehashed.com/terms"},
    {"id": "socmint-public-apis", "name": "Public Profile APIs (GitHub/GitLab/HN)", "category": "social", "active": False, "privacy": "public", "provider": "GitHub / GitLab / Hacker News", "terms": "https://docs.github.com/site-policy/github-terms/github-terms-of-service"},
    {"id": "typosquat-mutations", "name": "Typosquat Mutation Engine", "category": "brand", "active": False, "privacy": "local", "provider": "NEXUS-OSINT", "terms": ""},
    {"id": "exif", "name": "EXIF Extractor", "category": "media", "active": True, "privacy": "public", "provider": "NEXUS-OSINT (Pillow)", "terms": ""},
    {"id": "nmap", "name": "Nmap (consented)", "category": "network", "active": True, "privacy": "public", "provider": "Nmap Project", "terms": "https://nmap.org/book/man.html"},
]


def catalog() -> list[dict]:
    return [dict(item) for item in SOURCES]
