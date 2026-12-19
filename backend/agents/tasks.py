"""Celery entry point for long-running agent playbooks (Phase 2.1)."""
from __future__ import annotations

import asyncio

import structlog
from celery import shared_task

logger = structlog.get_logger(__name__)


@shared_task(bind=True, max_retries=0)
def run_agent_playbook(self, run_id: str) -> dict:
    """Execute an agent run inside the Celery worker (broker = Redis)."""
    from .orchestrator import execute_run

    logger.info("agents.celery_task_started", task_id=self.request.id, run_id=run_id)
    return asyncio.run(execute_run(run_id))
