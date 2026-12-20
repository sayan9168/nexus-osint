"""Publisher/subscriber follow-up pipeline (Phase 2.2).

When a source returns entities (e.g. domain → hostname → IP), matching
adapters are queued automatically from the playbook's ``followups`` map:

    followups:
      domain: [dns_rdap, crt_subdomains]
      ip:     [reverse_dns]

Design constraints:

* **Bounded** — depth-limited by ``playbook.max_depth`` and budget-limited by
  ``playbook.max_followups`` so expansion never turns into a scrape storm.
* **Observable** — every queued item is persisted to ``pipeline_queue`` with a
  status (queued → running → done/failed), so runs survive inspection and the
  audit story stays complete.
* **Parallel** — items at the same depth run concurrently under a semaphore.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from uuid import uuid4

from osint_core.models import Evidence
from osint_core.persistence import db

from .adapters import run_adapter
from .agents import RunContext
from .extraction import extract_entities


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class FollowUpPipeline:
    """Publishes discovered entities and drains follow-up adapter queries."""

    def __init__(self, ctx: RunContext, concurrency: int = 4):
        self.ctx = ctx
        self.concurrency = max(1, concurrency)
        self._semaphore = asyncio.Semaphore(self.concurrency)
        # entities whose follow-ups were already queued (root entities start
        # un-published so depth 1 can expand them)
        self._seen: set[tuple[str, str]] = set()
        self._subscribers: dict[str, list[str]] = {
            entity_type: list(adapters)
            for entity_type, adapters in ctx.playbook.followups.items()
        }

    # ── publisher ──────────────────────────────────────────────────────────
    def publish(self, entities: list[tuple[str, str]], depth: int) -> list[str]:
        """Queue follow-up adapter queries for newly discovered entities."""
        queued: list[str] = []
        budget = self.ctx.playbook.max_followups - self.ctx.followups_queued
        for entity_type, value in entities:
            if (entity_type, value) in self._seen:
                continue
            self._seen.add((entity_type, value))
            for adapter in self._subscribers.get(entity_type, []):
                if len(queued) >= budget:
                    self.ctx.emit("pipeline", f"follow-up budget ({budget}) exhausted at depth {depth}")
                    return queued
                queue_id = str(uuid4())
                db.insert(
                    "INSERT INTO pipeline_queue(id,run_id,entity_type,target,adapter,depth,status,created_at,attempts)"
                    " VALUES(?,?,?,?,?,?,?,?,0)",
                    (queue_id, self.ctx.run_id, entity_type, value, adapter, depth, "queued", _now()),
                )
                queued.append(queue_id)
                self.ctx.followups_queued += 1
        return queued

    # ── subscriber side ────────────────────────────────────────────────────
    async def _process(self, queue_id: str, entity_type: str, value: str, adapter: str, depth: int) -> list[Evidence]:
        db.insert("UPDATE pipeline_queue SET status='running' WHERE id=?", (queue_id,))
        try:
            async with self._semaphore:
                evidence = await run_adapter(adapter, value, entity_type)
        except Exception as exc:  # noqa: BLE001 - keep queue state truthful
            db.insert(
                "UPDATE pipeline_queue SET status='failed',attempts=1,error=? WHERE id=?",
                (f"{type(exc).__name__}: {exc}"[:500], queue_id),
            )
            self.ctx.emit("pipeline", f"depth {depth}: '{adapter}' on {entity_type}:{value} failed: {type(exc).__name__}")
            return []
        db.insert("UPDATE pipeline_queue SET status='done',attempts=1 WHERE id=?", (queue_id,))
        self.ctx.followups_done += 1
        self.ctx.emit(
            "pipeline",
            f"depth {depth}: '{adapter}' on {entity_type}:{value} → {len(evidence)} observation(s)",
        )
        return evidence

    async def drain(self) -> None:
        """Process queued follow-ups breadth-first until depth/budget is spent."""
        playbook = self.ctx.playbook
        if playbook.max_depth <= 0 or not playbook.followups:
            return
        frontier: list[tuple[str, str]] = list(self.ctx.entities)
        for depth in range(1, max(1, playbook.max_depth) + 1):
            if self.ctx.cancelled or not frontier:
                break
            batch: list[tuple[str, str, str, str]] = []  # (queue_id, etype, value, adapter)
            for queue_id in self.publish(frontier, depth):
                row = db.execute("SELECT entity_type,target,adapter FROM pipeline_queue WHERE id=?", (queue_id,))
                if row:
                    batch.append((queue_id, row[0]["entity_type"], row[0]["target"], row[0]["adapter"]))
            if not batch:
                break
            results = await asyncio.gather(
                *(self._process(qid, etype, value, adapter, depth)
                  for qid, etype, value, adapter in batch)
            )
            discovered: list[tuple[str, str]] = []
            for evidence in results:
                self.ctx.evidence.extend(evidence)
                discovered.extend(extract_entities(evidence))
            frontier = discovered
            self.ctx.emit("pipeline", f"depth {depth}: {len(discovered)} new entit(y/ies) discovered")
        if self.ctx.cancelled:
            db.insert(
                "UPDATE pipeline_queue SET status='failed',error='run cancelled'"
                " WHERE run_id=? AND status IN ('queued','running')",
                (self.ctx.run_id,),
            )


async def run_followups(ctx: RunContext) -> None:
    """Convenience entry: build the pipeline for a run and drain it."""
    if not ctx.playbook.followups or ctx.playbook.max_depth <= 0:
        ctx.emit("pipeline", "follow-ups disabled for this playbook")
        return
    pipeline = FollowUpPipeline(ctx)
    await pipeline.drain()
