"""Shared test environment — set before any application module is imported."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

# Isolated SQLite database per test process (never the developer's data/).
os.environ["NEXUS_DB_PATH"] = str(
    Path(tempfile.gettempdir()) / f"nexus_test_{os.getpid()}.db"
)
# Development semantics: never fail the JWT guard, never require Redis.
os.environ["APP_ENV"] = "development"
os.environ.setdefault("NEXUS_USE_CELERY", "false")
# The integration suite issues many authenticated requests in one window;
# keep the production default (120/min) out of the test run.
os.environ["NEXUS_RATE_LIMIT_PER_MINUTE"] = "1000000"
