"""Phase 1.1 — production JWT-secret hardening."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from osint_core.auth import (
    DEFAULT_JWT_SECRET,
    MIN_SECRET_LENGTH,
    ensure_secure_jwt_secret,
)


def test_production_rejects_default_secret():
    with pytest.raises(RuntimeError, match="NEXUS_JWT_SECRET"):
        ensure_secure_jwt_secret(app_env="production", secret=DEFAULT_JWT_SECRET)


def test_production_rejects_missing_and_short_secrets():
    with pytest.raises(RuntimeError):
        ensure_secure_jwt_secret(app_env="production", secret="")
    with pytest.raises(RuntimeError):
        ensure_secure_jwt_secret(app_env="production", secret="too-short")


def test_production_accepts_strong_secret():
    ensure_secure_jwt_secret(app_env="production", secret="x" * MIN_SECRET_LENGTH)
    ensure_secure_jwt_secret(app_env="prod", secret="a-long-and-unique-secret-value-0123456789")


def test_development_keeps_default_secret():
    ensure_secure_jwt_secret(app_env="development", secret=DEFAULT_JWT_SECRET)
    ensure_secure_jwt_secret(app_env="", secret=DEFAULT_JWT_SECRET)


def test_env_lookup_when_no_explicit_app_env(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("NEXUS_JWT_SECRET", DEFAULT_JWT_SECRET)
    with pytest.raises(RuntimeError):
        ensure_secure_jwt_secret()


def test_module_import_aborts_under_production_with_default_secret():
    """The import-time guard must kill the process before the app can serve."""
    env = {
        **os.environ,
        "APP_ENV": "production",
        "NEXUS_JWT_SECRET": DEFAULT_JWT_SECRET,
        "PYTHONPATH": os.pathsep.join(filter(None, [os.getcwd(), os.environ.get("PYTHONPATH", "")])),
    }
    env.pop("NEXUS_DB_PATH", None)
    proc = subprocess.run(
        [sys.executable, "-c", "import osint_core.auth"],
        capture_output=True,
        text=True,
        env=env,
        cwd=os.getcwd(),
        timeout=60,
    )
    assert proc.returncode != 0, "import must fail under production defaults"
    assert "NEXUS_JWT_SECRET" in (proc.stderr + proc.stdout)


def test_module_import_succeeds_under_production_with_strong_secret():
    env = {
        **os.environ,
        "APP_ENV": "production",
        "NEXUS_JWT_SECRET": "y" * 48,
        "PYTHONPATH": os.pathsep.join(filter(None, [os.getcwd(), os.environ.get("PYTHONPATH", "")])),
    }
    proc = subprocess.run(
        [sys.executable, "-c", "import osint_core.auth; print('ok')"],
        capture_output=True,
        text=True,
        env=env,
        cwd=os.getcwd(),
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert "ok" in proc.stdout
