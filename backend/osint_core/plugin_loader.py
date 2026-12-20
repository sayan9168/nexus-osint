"""Plugin loader (Phase 8) — discovers operator-installed adapter plugins.

Complements the in-process SDK v2 registry in :mod:`osint_core.plugins`:

* ``osint_core.plugins`` (SDK v2) — programmatic, in-process collector
  plugins registered with ``register(Plugin(...))``.
* This module — **file-based discovery**: every ``*.py`` file in
  ``NEXUS_PLUGIN_DIR`` may declare ``ADAPTERS: list[dict]``; each dict is
  validated and registered as a Phase-5 :class:`AdapterSpec`, so plugin
  adapters get the exact same availability/env-gating, SSRF preflight,
  attribution, audit and evidence-persistence layers as built-ins.

Trust model (docs/PLUGIN_SDK.md, docs/SECURITY_BOUNDARIES.md): plugin
files are operator-installed code (same trust level as site-packages) —
the loader never fetches code from the network, validates every
declaration before registration, and is failure-isolated: a broken plugin
is logged and skipped, never crashing startup or the adapters API.
"""
from __future__ import annotations

import importlib.util
import logging
import re
import sys
import uuid
from pathlib import Path
from typing import Any

from config import get_settings
from osint_core.adapters.base import AdapterSpec, guess_target_type  # noqa: F401 (SDK re-exports)

logger = logging.getLogger("nexus.plugins")

PLUGIN_API_VERSION = 1
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,40}$")
KNOWN_ENTITY_TYPES = frozenset({"domain", "ip", "url", "email", "username"})
MAX_DESCRIPTION = 400


class PluginError(ValueError):
    """A plugin failed validation (never raised to HTTP clients)."""


def validate_spec(data: dict[str, Any]) -> dict[str, Any]:
    """Validate one plugin adapter declaration (the loader contract)."""
    if not isinstance(data, dict):
        raise PluginError("adapter declaration must be a dict")
    name = data.get("name")
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise PluginError(
            "name must match ^[a-z][a-z0-9_]{2,40}$ (lowercase)")
    source_id = data.get("source_id")
    if not isinstance(source_id, str) or not source_id.startswith("plugin:"):
        raise PluginError("source_id must start with 'plugin:' "
                          "(attribution: plugins never masquerade as built-ins)")
    title = data.get("title")
    if not isinstance(title, str) or not (1 <= len(title) <= 80):
        raise PluginError("title must be a 1-80 char string")
    description = data.get("description", "")
    if not isinstance(description, str) or len(description) > MAX_DESCRIPTION:
        raise PluginError(f"description must be <={MAX_DESCRIPTION} chars")
    category = data.get("category", "passive")
    if category not in {"passive", "active"}:
        raise PluginError("category must be 'passive' or 'active'")
    entity_types = data.get("entity_types")
    if (not isinstance(entity_types, (list, tuple, set)) or not entity_types
            or not set(entity_types) <= KNOWN_ENTITY_TYPES):
        raise PluginError(
            f"entity_types must be a non-empty subset of {sorted(KNOWN_ENTITY_TYPES)}")
    run = data.get("run")
    if not callable(run):
        raise PluginError("run must be an async callable (target, params) -> envelope")
    env_required = data.get("env_required", ())
    if not isinstance(env_required, (list, tuple)) or not all(
            isinstance(e, str) and e.isupper() for e in env_required):
        raise PluginError("env_required must be a list of UPPERCASE env var names")
    return {
        "name": name, "title": title, "description": description,
        "category": category, "source_id": source_id,
        "provider": data.get("provider", f"plugin:{name}"),
        "terms": data.get("terms", "Public data sources only"),
        "entity_types": frozenset(entity_types),
        "env_required": tuple(env_required),
        "run": run,
    }


def register_adapter(data: dict[str, Any],
                     registry: dict[str, AdapterSpec] | None = None) -> AdapterSpec:
    """Validate + insert a plugin adapter into a spec registry."""
    from osint_core.adapters import SPECS as _default

    target = registry if registry is not None else _default
    validated = validate_spec(data)
    if validated["name"] in target:
        raise PluginError(f"adapter name '{validated['name']}' already registered")
    spec = AdapterSpec(**validated)
    target[validated["name"]] = spec
    return spec


def _load_module(path: Path) -> Any:
    module_name = f"nexus_plugin_{path.stem}_{uuid.uuid4().hex[:8]}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise PluginError(f"cannot load {path.name}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:  # noqa: BLE001 — isolate broken plugins
        sys.modules.pop(module_name, None)
        raise PluginError(f"import failed: {type(exc).__name__}: {exc}") from exc
    return module


def load_plugin_file(path: Path,
                     registry: dict[str, AdapterSpec] | None = None) -> list[str]:
    """Load one plugin file. Returns names registered; raises PluginError."""
    module = _load_module(path)
    version = getattr(module, "PLUGIN_API_VERSION", None)
    if version != PLUGIN_API_VERSION:
        raise PluginError(
            f"PLUGIN_API_VERSION must be {PLUGIN_API_VERSION} (got {version!r})")
    declarations = getattr(module, "ADAPTERS", None)
    if not isinstance(declarations, list) or not declarations:
        raise PluginError("module must expose a non-empty ADAPTERS list")
    names = []
    for declaration in declarations:
        spec = register_adapter(declaration, registry)
        names.append(spec.name)
    return names


def load_plugins(directory: str | Path | None = None,
                 registry: dict[str, AdapterSpec] | None = None) -> dict[str, str]:
    """Load every ``*.py`` plugin in ``directory`` (failure-isolated).

    Returns ``{plugin_file: result}`` where result is a comma-joined list of
    registered adapter names or ``"skipped: <reason>"``. Never raises.
    """
    raw = directory if directory is not None else get_settings().NEXUS_PLUGIN_DIR
    if not raw:
        return {}
    root = Path(raw)
    if not root.is_dir():
        logger.warning("plugin.dir_missing", extra={"dir": str(root)})
        return {"*": "skipped: NEXUS_PLUGIN_DIR is not a directory"}
    results: dict[str, str] = {}
    for path in sorted(root.glob("*.py")):
        if path.name.startswith("_"):
            continue
        try:
            names = load_plugin_file(path, registry)
            results[path.name] = ",".join(names)
            logger.info("plugin.loaded", extra={"file": path.name, "adapters": names})
        except PluginError as exc:
            results[path.name] = f"skipped: {exc}"
            logger.warning("plugin.rejected", extra={"file": path.name, "reason": str(exc)})
        except Exception as exc:  # noqa: BLE001 — belt and braces
            results[path.name] = f"skipped: {type(exc).__name__}"
            logger.warning("plugin.error", extra={"file": path.name, "error": str(exc)})
    return results
