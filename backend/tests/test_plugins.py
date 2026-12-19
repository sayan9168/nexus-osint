"""Phase 8 tests — plugin loader (validation, isolation, adapter flow)."""
from __future__ import annotations

import textwrap

import pytest

PLUGIN_OK = textwrap.dedent('''
    PLUGIN_API_VERSION = 1

    async def _run(target, params):
        return {"status": "ok", "data": {"target": target}}

    ADAPTERS = [
        {
            "name": "example_hint",
            "title": "Example Hint",
            "description": "Demo plugin adapter",
            "category": "passive",
            "source_id": "plugin:example",
            "entity_types": ["domain"],
            "run": _run,
        }
    ]
''')


def _write(tmp_path, name, content):
    path = tmp_path / name
    path.write_text(textwrap.dedent(content))
    return path


# ── validation ───────────────────────────────────────────────────────────────

def test_validate_spec_accepts_good_declaration():
    from osint_core.plugin_loader import validate_spec

    async def run(target, params):
        return {}

    out = validate_spec({
        "name": "my_plugin", "title": "T", "description": "d",
        "source_id": "plugin:me", "entity_types": ["ip", "domain"],
        "run": run,
    })
    assert out["name"] == "my_plugin"
    assert out["category"] == "passive"
    assert out["entity_types"] == frozenset({"ip", "domain"})
    assert out["provider"] == "plugin:my_plugin"


@pytest.mark.parametrize("mutation,match", [
    ({"name": "Bad Name"}, "name"),
    ({"name": "ab"}, "name"),
    ({"source_id": "builtin:x"}, "source_id"),
    ({"title": ""}, "title"),
    ({"category": "evil"}, "category"),
    ({"entity_types": ["cookie"]}, "entity_types"),
    ({"entity_types": []}, "entity_types"),
    ({"run": "not-callable"}, "run"),
    ({"env_required": ["lower"]}, "env_required"),
])
def test_validate_spec_rejects(mutation, match):
    from osint_core.plugin_loader import PluginError, validate_spec

    async def run(target, params):
        return {}

    base = {"name": "ok_plugin", "title": "T", "source_id": "plugin:me",
            "entity_types": ["domain"], "run": run}
    base.update(mutation)
    with pytest.raises(PluginError, match=match):
        validate_spec(base)


def test_register_adapter_rejects_duplicate():
    from osint_core.adapters.base import AdapterSpec
    from osint_core.plugin_loader import PluginError, register_adapter

    async def run(target, params):
        return {}

    registry: dict[str, AdapterSpec] = {}
    spec = register_adapter({"name": "dup_check", "title": "T",
                             "source_id": "plugin:x",
                             "entity_types": ["domain"], "run": run}, registry)
    assert registry["dup_check"] is spec
    with pytest.raises(PluginError, match="already registered"):
        register_adapter({"name": "dup_check", "title": "T",
                          "source_id": "plugin:x",
                          "entity_types": ["domain"], "run": run}, registry)


# ── file loading + isolation ─────────────────────────────────────────────────

def test_load_plugins_registers_valid_file(tmp_path):
    from osint_core.adapters.base import AdapterSpec
    from osint_core.plugin_loader import load_plugins

    _write(tmp_path, "good_plugin.py", PLUGIN_OK)
    registry: dict[str, AdapterSpec] = {}
    results = load_plugins(tmp_path, registry=registry)
    assert results == {"good_plugin.py": "example_hint"}
    spec = registry["example_hint"]
    assert spec.source_id == "plugin:example"
    assert spec.category == "passive"


def test_load_plugins_isolates_broken_files(tmp_path):
    from osint_core.adapters.base import AdapterSpec
    from osint_core.plugin_loader import load_plugins

    _write(tmp_path, "good_plugin.py", PLUGIN_OK)
    _write(tmp_path, "syntax_broken.py", "def (((")
    _write(tmp_path, "no_version.py", "ADAPTERS = [{'name': 'x_y_z'}]")
    _write(tmp_path, "no_adapters.py", "PLUGIN_API_VERSION = 1")
    _write(tmp_path, "_ignored.py", "raise RuntimeError('must not run')")
    registry: dict[str, AdapterSpec] = {}
    results = load_plugins(tmp_path, registry=registry)

    assert results["good_plugin.py"] == "example_hint"
    assert results["syntax_broken.py"].startswith("skipped:")
    assert "PLUGIN_API_VERSION" in results["no_version.py"]
    assert "ADAPTERS" in results["no_adapters.py"]
    assert "_ignored.py" not in results  # underscore files are never executed
    assert set(registry) == {"example_hint"}


def test_load_plugins_handles_missing_dir(monkeypatch, tmp_path):
    from osint_core import plugin_loader

    monkeypatch.setattr(plugin_loader, "get_settings",
                        lambda: type("S", (), {"NEXUS_PLUGIN_DIR": ""})())
    assert plugin_loader.load_plugins() == {}

    monkeypatch.setattr(plugin_loader, "get_settings",
                        lambda: type("S", (), {"NEXUS_PLUGIN_DIR": str(tmp_path / "nope")})())
    results = plugin_loader.load_plugins()
    assert results["*"].startswith("skipped:")


def test_loaded_plugin_flows_through_adapter_availability(tmp_path, monkeypatch):
    """env_required plugins are gated exactly like built-ins."""
    from osint_core.adapters import availability
    from osint_core.adapters.base import AdapterSpec
    from osint_core.plugin_loader import load_plugins

    plugin = PLUGIN_OK.replace('"entity_types": ["domain"]',
                               '"entity_types": ["domain"],\n            "env_required": ["GATED_PLUGIN_KEY"]')
    _write(tmp_path, "gated_plugin.py", plugin)
    registry: dict[str, AdapterSpec] = {}
    load_plugins(tmp_path, registry=registry)

    state = availability(registry["example_hint"])
    assert state["status"] == "unavailable"
    assert "GATED_PLUGIN_KEY" in state["missing_env"]

    monkeypatch.setenv("GATED_PLUGIN_KEY", "1")
    state = availability(registry["example_hint"])
    assert state["status"] == "available"


def test_plugin_appears_in_adapters_catalog():
    """Registering into the global SPECS surfaces in the availability catalog."""
    from osint_core.adapters import SPECS, availability, catalog_list, get_spec

    async def run(target, params):
        return {"status": "ok", "data": {}}

    from osint_core.plugin_loader import register_adapter

    spec = register_adapter({"name": "catalog_probe", "title": "Probe",
                             "source_id": "plugin:probe",
                             "entity_types": ["domain"], "run": run})
    try:
        assert get_spec("catalog_probe") is spec
        assert availability(spec)["status"] == "available"
        names = [entry["name"] for entry in catalog_list()]
        assert "catalog_probe" in names
    finally:
        SPECS.pop("catalog_probe", None)
