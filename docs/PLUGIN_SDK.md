# NEXUS-OSINT Plugin SDK

Phase 8 adds **file-based adapter plugins**: operator-installed Python
files that extend the source-registry with new collection adapters. They
complement the existing in-process SDK v2 registry
(`backend/osint_core/plugins.py`).

## Trust model

Plugins are **code you install** — the same trust level as a Python
package in `site-packages`. The loader:

- never downloads code (it only reads `NEXUS_PLUGIN_DIR`);
- validates every declaration before registration;
- is failure-isolated: a broken plugin is logged and skipped, it can
  never crash startup or the `/adapters` API;
- registers adapters as ordinary Phase-5 `AdapterSpec`s, so plugins get
  **the same** SSRF preflight, env gating, attribution (`source_id`),
  audit and evidence-persistence layers as built-ins.

Plugins run in-process with the privileges of the NEXUS process. Only
install code you trust (see `docs/SECURITY_BOUNDARIES.md`).

## Writing a plugin

Create `NEXUS_PLUGIN_DIR/my_source.py`:

```python
PLUGIN_API_VERSION = 1

async def run(target, params):
    # Must return an envelope: {"status": "ok"|"degraded"|"error", ...}
    # Never touch the database — the API layer persists evidence.
    return {"status": "ok", "data": {"note": f"hint for {target}"},
            "confidence": 0.4}

ADAPTERS = [
    {
        "name": "my_source",              # ^[a-z][a-z0-9_]{2,40}$
        "title": "My Source",
        "description": "Collects public hints for a target.",
        "category": "passive",            # "passive" | "active"
        "source_id": "plugin:my_source",  # MUST start with "plugin:"
        "entity_types": ["domain"],       # subset of domain/ip/url/email/username
        "run": run,
        "env_required": ["MY_SOURCE_API_KEY"],   # optional, UPPERCASE vars
        "terms": "Public data only",      # optional attribution note
    },
]
```

Rules enforced by `validate_spec`:

| Field | Rule |
|-------|------|
| `name` | `^[a-z][a-z0-9_]{2,40}$`, must not collide with an existing adapter |
| `source_id` | must start with `plugin:` (plugins never masquerade as built-ins) |
| `title` | 1–80 chars |
| `description` | ≤ 400 chars |
| `category` | `passive` or `active` |
| `entity_types` | non-empty subset of `domain, ip, url, email, username` |
| `run` | callable `(target, params) -> envelope` |
| `env_required` | list of UPPERCASE env var names |

Files starting with `_` are ignored. Declare
`PLUGIN_API_VERSION = 1` (the loader rejects other versions).

## Loading

- Set `NEXUS_PLUGIN_DIR=/path/to/plugins` in `.env`.
- Plugins are loaded at application startup (failure-isolated, logged as
  `plugin.loaded` / `plugin.rejected`).
- Loaded adapters appear in `GET /api/v1/adapters` with normal
  availability semantics: an `env_required` adapter reports
  `unavailable` until the env var is set.

## Programmatic API

```python
from osint_core.plugin_loader import load_plugins, register_adapter, validate_spec

results = load_plugins("/path/to/plugins")   # {file: names | "skipped: ..."}
```
