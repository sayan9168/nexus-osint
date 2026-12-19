"""AI-assisted analysis layer (Phase 7) — summarization + natural-language query.

Design principles (see docs/SECURITY_BOUNDARIES.md):

* **No mandatory LLM.** Every capability has a deterministic implementation
  that always works; the LLM is an optional *interpreter* on top, gated by
  ``LLM_ENABLED`` (default false) and degraded gracefully on any failure.
* **The LLM never executes anything.** For NL queries it may only emit a
  JSON ``{intent, params}`` mapping that is validated against a whitelist
  before a fixed, read-only executor runs it. Summaries are validated
  field-by-field and length-bounded.
* **Answers come from case data only** — the prompt receives a bounded,
  counts-style digest (never raw evidence payloads beyond a small recent
  sample), and every response carries an explicit label:
  ``ai_assisted`` + ``mode`` (``deterministic`` | ``llm``) + disclaimer.
* **The LLM endpoint is operator configuration** (like a database DSN):
  scheme-validated, redirects never followed, timeouts and byte caps
  applied; the URL is never taken from request input.
"""
from __future__ import annotations

import json
import re
from typing import Any

import httpx

from config import get_settings

MAX_LLM_CONTENT = 8_000
ALLOWED_INTENTS = ("counts", "entities", "evidence", "tasks", "activity",
                   "targets", "confidence", "overview")
ALLOWED_PARAMS = ("type", "term", "status", "min_confidence")
_ENTITY_TYPES = ("domain", "ip", "url", "email", "username")
_TASK_STATUSES = ("open", "in_progress", "done")

SYSTEM_SUMMARY = (
    "You are the NEXUS-OSINT case summarization assistant. You receive a "
    "bounded digest of ONE investigation case (counts and metadata only). "
    "Reply with ONLY a JSON object: {\"headline\": str, \"findings\": [str], "
    "\"risks\": [str], \"next_steps\": [str]} — at most 6 short items each. "
    "Use ONLY facts present in the digest; never invent evidence, hosts, "
    "people or events. Start findings with the label 'AI-assisted:'. "
    "If the digest is thin, say what is missing instead of speculating."
)

SYSTEM_INTERPRET = (
    "You map an analyst's natural-language question to ONE query intent. "
    "Reply with ONLY a JSON object {\"intent\": str, \"params\": object}. "
    f"Allowed intents: {', '.join(ALLOWED_INTENTS)}. "
    f"Allowed param keys: {', '.join(ALLOWED_PARAMS)} "
    "(type: one of domain/ip/url/email/username; status: one of "
    f"{', '.join(_TASK_STATUSES)}; min_confidence: number 0..1; term: short "
    "search string). No other keys or intents are ever valid."
)


class LLMError(Exception):
    """LLM endpoint unreachable, misconfigured or returned unusable output."""


class CaseNotFound(LookupError):
    """Raised only for a genuinely missing case (never for internal bugs)."""


# ── LLM transport (operator-configured endpoint, never request input) ────────

def llm_configured() -> bool:
    settings = get_settings()
    return bool(settings.LLM_ENABLED and settings.LLM_BASE_URL)


async def llm_chat(system: str, user: str, *, max_tokens: int = 700,
                   temperature: float = 0.2) -> str:
    """POST to the configured OpenAI-compatible endpoint. Raises LLMError."""
    settings = get_settings()
    base = (settings.LLM_BASE_URL or "").rstrip("/")
    if not base:
        raise LLMError("LLM_BASE_URL is not configured")
    if not base.lower().startswith(("http://", "https://")):
        raise LLMError("LLM_BASE_URL must be an http(s) URL")
    url = f"{base}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if settings.LLM_API_KEY:
        headers["Authorization"] = f"Bearer {settings.LLM_API_KEY}"
    payload = {
        "model": settings.LLM_MODEL,
        "messages": [
            {"role": "system", "content": system[:4000]},
            {"role": "user", "content": user[:12_000]},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(45.0, connect=5.0),
            follow_redirects=False,  # a provider redirect must never bounce us
        ) as client:
            response = await client.post(url, json=payload, headers=headers)
    except httpx.HTTPError as exc:
        raise LLMError(f"LLM request failed ({type(exc).__name__})") from exc
    if response.status_code >= 400:
        raise LLMError(f"LLM endpoint returned HTTP {response.status_code}")
    try:
        data = response.json()
        content = data["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMError("LLM response missing choices[0].message.content") from exc
    if not isinstance(content, str) or not content.strip():
        raise LLMError("LLM returned empty content")
    return content[:MAX_LLM_CONTENT]


def _extract_json(raw: str) -> dict[str, Any] | None:
    """Pull the first JSON object out of a model reply (fences tolerated)."""
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text).strip()
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except ValueError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            obj = json.loads(text[start:end + 1])
            return obj if isinstance(obj, dict) else None
        except ValueError:
            return None
    return None


# ── Case digest (the only thing prompts ever see) ────────────────────────────

def case_digest(case_id: str) -> dict[str, Any] | None:
    from .cases import store
    from .persistence import db
    from .tasks import list_tasks

    case = store.get(case_id)
    if case is None:
        return None
    ev_rows = db.execute(
        "SELECT source,target,confidence,observed_at FROM evidence WHERE case_id=? "
        "ORDER BY observed_at DESC", (case_id,))
    sources: dict[str, int] = {}
    confidences: list[float] = []
    for row in ev_rows:
        sources[row["source"]] = sources.get(row["source"], 0) + 1
        confidences.append(float(row["confidence"] or 0))
    ent_rows = db.execute(
        "SELECT entity_type,canonical FROM entities WHERE case_id=? "
        "ORDER BY last_seen DESC LIMIT 40", (case_id,))
    tasks = list_tasks(case_id)
    audit_n = db.execute(
        "SELECT COUNT(*) AS n FROM audit_events WHERE resource=?", (case_id,))
    note_n = db.execute("SELECT COUNT(*) AS n FROM notes WHERE case_id=?", (case_id,))
    top_sources = sorted(sources.items(), key=lambda kv: -kv[1])[:8]
    return {
        "case": {"id": case.id, "name": case.name, "status": case.status,
                 "created_at": case.created_at.isoformat()},
        "targets": case.targets[:20],
        "counts": {
            "evidence": len(ev_rows),
            "entities": len(ent_rows),
            "relationships": int(db.execute(
                "SELECT COUNT(*) AS n FROM relationships WHERE case_id=?",
                (case_id,))[0]["n"] or 0),
            "tasks_open": sum(1 for t in tasks if t.status == "open"),
            "tasks_in_progress": sum(1 for t in tasks if t.status == "in_progress"),
            "tasks_done": sum(1 for t in tasks if t.status == "done"),
            "notes": int(note_n[0]["n"]) if note_n else 0,
            "audit_events": int(audit_n[0]["n"]) if audit_n else 0,
        },
        "avg_confidence": round(sum(confidences) / len(confidences), 4) if confidences else 0.0,
        "low_confidence_count": sum(1 for c in confidences if c < 0.5),
        "evidence_by_source": [[src, n] for src, n in top_sources],
        "top_entities": [
            {"type": r["entity_type"], "value": r["canonical"]} for r in ent_rows[:15]
        ],
        "recent_evidence": [
            {"source": r["source"], "target": r["target"],
             "confidence": float(r["confidence"] or 0)}
            for r in ev_rows[:5]
        ],
        "open_tasks": [
            {"title": t.title, "status": t.status, "priority": t.priority,
             "assignee": t.assignee} for t in tasks if t.status != "done"
        ][:10],
    }


# ── Deterministic summary (always available) ─────────────────────────────────

def deterministic_summary(digest: dict[str, Any], focus: str | None = None) -> dict[str, Any]:
    counts = digest["counts"]
    name = digest["case"]["name"]
    findings = [
        f"Case holds {counts['evidence']} evidence items across "
        f"{len(digest['targets'])} target(s) and {counts['entities']} entities "
        f"(average confidence {digest['avg_confidence']:.0%}).",
    ]
    if digest["evidence_by_source"]:
        top_source, top_n = digest["evidence_by_source"][0]
        share = top_n / max(1, counts["evidence"])
        findings.append(f"Top collection source: {top_source} ({top_n} items, {share:.0%} of evidence).")
    if digest["top_entities"]:
        mix = ", ".join(sorted({e["type"] for e in digest["top_entities"]}))
        findings.append(f"Entity mix present: {mix}.")
    findings.append(
        f"Task workflow: {counts['tasks_open']} open, "
        f"{counts['tasks_in_progress']} in progress, {counts['tasks_done']} done."
        if (counts["tasks_open"] or counts["tasks_in_progress"] or counts["tasks_done"])
        else "No tasks tracked yet for this case."
    )
    if focus:
        findings.append(f"Requested focus: {focus.strip()[:160]}.")

    risks: list[str] = []
    if digest["low_confidence_count"]:
        risks.append(
            f"{digest['low_confidence_count']} evidence item(s) below 0.5 confidence — "
            "verify before relying on them (HITL confirm/reject applies).")
    if counts["evidence"] and digest["evidence_by_source"]:
        top_source, top_n = digest["evidence_by_source"][0]
        if top_n / counts["evidence"] > 0.7:
            risks.append(f"Single-source concentration: {top_n}/{counts['evidence']} "
                         f"items come from {top_source} — corroboration is weak.")
    if not counts["evidence"]:
        risks.append("No evidence recorded — conclusions cannot be grounded yet.")
    if not risks:
        risks.append("No structural risks detected in the current digest "
                     "(coverage and confidence look balanced).")

    next_steps: list[str] = []
    if digest["low_confidence_count"]:
        next_steps.append("Run HITL verification on low-confidence evidence.")
    if not counts["tasks_open"] and not counts["tasks_in_progress"]:
        next_steps.append("Create tasks to track outstanding collection/verification work.")
    if counts["evidence"] < 5:
        next_steps.append("Run additional adapters against targets to widen coverage.")
    next_steps.append("Review the case activity feed for gaps in the timeline.")
    next_steps = next_steps[:6]

    return {
        "headline": f"{name} — {counts['evidence']} evidence, "
                    f"{counts['entities']} entities, status {digest['case']['status']}.",
        "findings": findings[:6],
        "risks": risks[:6],
        "next_steps": next_steps,
        "digest_counts": counts,
    }


async def summarize(case_id: str, focus: str | None = None) -> dict[str, Any]:
    """Case summary — deterministic by default, LLM-assisted when configured."""
    digest = case_digest(case_id)
    if digest is None:
        raise CaseNotFound("Case not found")
    base = deterministic_summary(digest, focus)
    settings = get_settings()
    if not llm_configured():
        return {
            **base, "ai_assisted": False, "mode": "deterministic", "model": None,
            "degraded_reason": "LLM not configured (set LLM_ENABLED=true and LLM_BASE_URL)",
            "disclaimer": "Deterministic rule-based summary — not generated by an LLM.",
        }
    prompt = f"Case digest (JSON):\n{json.dumps(digest, default=str)[:9000]}"
    if focus:
        prompt += f"\nAnalyst focus: {focus.strip()[:200]}"
    try:
        raw = await llm_chat(SYSTEM_SUMMARY, prompt, max_tokens=900)
        parsed = _extract_json(raw)
        if parsed is None:
            raise LLMError("summary reply was not a JSON object")
        headline = str(parsed.get("headline", ""))[:300]
        findings = _bounded_str_list(parsed.get("findings"), 6, 300)
        risks = _bounded_str_list(parsed.get("risks"), 6, 300)
        next_steps = _bounded_str_list(parsed.get("next_steps"), 6, 300)
        if not headline or not findings:
            raise LLMError("summary reply missing headline/findings")
        return {
            "headline": headline, "findings": findings, "risks": risks,
            "next_steps": next_steps, "digest_counts": counts_of(digest),
            "ai_assisted": True, "mode": "llm", "model": settings.LLM_MODEL,
            "degraded_reason": None,
            "disclaimer": "AI-assisted summary — verify against the evidence before relying on it.",
        }
    except (LLMError, httpx.HTTPError) as exc:
        return {
            **base, "ai_assisted": False, "mode": "deterministic", "model": None,
            "degraded_reason": f"LLM unavailable ({exc}) — fell back to the deterministic summary",
            "disclaimer": "Deterministic rule-based summary — not generated by an LLM.",
        }


def counts_of(digest: dict[str, Any]) -> dict[str, Any]:
    return digest.get("counts", {})


def _bounded_str_list(value: Any, limit: int, max_len: int) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(v)[:max_len] for v in value[:limit] if str(v).strip()]


# ── Natural-language query ───────────────────────────────────────────────────

def interpret(question: str) -> dict[str, Any]:
    """Deterministic keyword → intent mapping (always available)."""
    q = question.strip().lower()
    params: dict[str, Any] = {}
    quoted = re.search(r'"([^"]{2,60})"|\'([^\']{2,60})\'', question)
    term = (quoted.group(1) or quoted.group(2)) if quoted else None
    if any(w in q for w in ("how many", "count", "totals", "how much")):
        intent = "counts"
    elif "confidence" in q:
        intent = "confidence"
    elif "task" in q:
        intent = "tasks"
        for status in _TASK_STATUSES:
            if status.replace("_", " ") in q or status in q:
                params["status"] = status
                break
    elif any(w in q for w in ("activity", "audit", "recent", "latest", "history", "timeline")):
        intent = "activity"
    elif "target" in q or "note" in q:
        intent = "targets"
    elif any(w in q for w in ("entit", "domain", " ip ", "email", "username", "host")):
        intent = "entities"
        for etype in _ENTITY_TYPES:
            if etype in q or (etype == "ip" and " ip" in q):
                params["type"] = etype
                break
    elif any(w in q for w in ("evidence", "source", "finding", "record")):
        intent = "evidence"
    else:
        intent = "overview"
    if term:
        params["term"] = term
    if "min_confidence" not in params and "confidence" in q and intent == "evidence":
        params["min_confidence"] = 0.5
    return {"intent": intent, "params": params}


def _validate_interpretation(obj: dict[str, Any]) -> dict[str, Any] | None:
    intent = obj.get("intent")
    if intent not in ALLOWED_INTENTS:
        return None
    raw_params = obj.get("params")
    params: dict[str, Any] = {}
    if isinstance(raw_params, dict):
        for key in ALLOWED_PARAMS:
            if key not in raw_params:
                continue
            value = raw_params[key]
            if key == "type" and value in _ENTITY_TYPES:
                params[key] = value
            elif key == "status" and value in _TASK_STATUSES:
                params[key] = value
            elif key == "term" and isinstance(value, str) and 1 <= len(value) <= 60:
                params[key] = value.strip().lower()
            elif key == "min_confidence":
                try:
                    params[key] = min(1.0, max(0.0, float(value)))
                except (TypeError, ValueError):
                    pass
    return {"intent": intent, "params": params}


async def llm_interpret(question: str) -> dict[str, Any] | None:
    try:
        raw = await llm_chat(SYSTEM_INTERPRET, question, max_tokens=200, temperature=0.0)
    except LLMError:
        return None
    parsed = _extract_json(raw)
    if parsed is None:
        return None
    return _validate_interpretation(parsed)


def execute_query(interpretation: dict[str, Any],
                  case_id: str | None) -> tuple[str, dict[str, Any]]:
    """Fixed read-only executor — the LLM can only pick from this menu."""
    from .cases import store
    from .persistence import db
    from .tasks import list_tasks

    intent = interpretation["intent"]
    params = interpretation.get("params", {})
    if intent == "counts" and case_id is None:
        total_cases = db.execute("SELECT COUNT(*) AS n FROM cases")[0]["n"]
        total_evidence = db.execute("SELECT COUNT(*) AS n FROM evidence")[0]["n"]
        answer = f"Platform totals: {total_cases} case(s), {total_evidence} evidence item(s)."
        return answer, {"cases": int(total_cases), "evidence": int(total_evidence)}
    if case_id is None:
        return ("Select a case for this question — case-scoped answers need a case_id.",
                {"needs_case": True})
    case = store.get(case_id)
    if case is None:
        raise CaseNotFound("Case not found")

    if intent == "counts":
        digest = case_digest(case_id) or {"counts": {}}
        counts = digest["counts"]
        answer = (f"{case.name}: {counts.get('evidence', 0)} evidence, "
                  f"{counts.get('entities', 0)} entities, "
                  f"{counts.get('relationships', 0)} relationships, "
                  f"{counts.get('tasks_open', 0)} open tasks, "
                  f"{counts.get('notes', 0)} notes.")
        return answer, counts

    if intent == "entities":
        sql = ("SELECT entity_type,canonical FROM entities WHERE case_id=?")
        args: list[Any] = [case_id]
        if params.get("type"):
            sql += " AND entity_type=?"
            args.append(params["type"])
        sql += " ORDER BY last_seen DESC LIMIT 20"
        rows = db.execute(sql, tuple(args))
        items = [{"type": r["entity_type"], "value": r["canonical"]} for r in rows]
        suffix = f" of type {params['type']}" if params.get("type") else ""
        answer = (f"{len(items)} entit{'' if len(items) == 1 else 'ies'}{suffix} "
                  f"listed for {case.name}." if items else
                  f"No entities{suffix} recorded for {case.name}.")
        return answer, {"entities": items}

    if intent == "evidence":
        rows = db.execute(
            "SELECT source,target,confidence FROM evidence WHERE case_id=? "
            "ORDER BY observed_at DESC LIMIT 200", (case_id,))
        term = params.get("term")
        min_conf = params.get("min_confidence")
        items = []
        for row in rows:
            conf = float(row["confidence"] or 0)
            if min_conf is not None and conf < min_conf:
                continue
            if term:
                blob = f"{row['source']} {row['target']}".lower()
                if term not in blob:
                    continue
            items.append({"source": row["source"], "target": row["target"],
                          "confidence": conf})
            if len(items) >= 20:
                break
        answer = (f"{len(items)} matching evidence item(s)" +
                  (f" for term '{term}'" if term else "") +
                  (f" ≥ {min_conf}" if min_conf is not None else "") +
                  f" in {case.name}.")
        return answer, {"evidence": items}

    if intent == "tasks":
        tasks = list_tasks(case_id)
        status = params.get("status")
        items = [t.model_dump(mode="json") for t in tasks
                 if status is None or t.status == status]
        answer = f"{len(items)} task(s)" + (f" with status {status}" if status else "") + \
                 f" in {case.name}."
        return answer, {"tasks": items[:20]}

    if intent == "activity":
        rows = db.execute(
            "SELECT created_at,actor,action FROM audit_events WHERE resource=? "
            "ORDER BY created_at DESC,id DESC LIMIT 10", (case_id,))
        items = [{"created_at": r["created_at"], "actor": r["actor"],
                  "action": r["action"]} for r in rows]
        answer = f"{len(items)} most recent activity event(s) for {case.name}."
        return answer, {"activity": items}

    if intent == "targets":
        digest = case_digest(case_id) or {"counts": {}}
        answer = (f"{case.name} targets: {', '.join(case.targets) or 'none'} "
                  f"({digest['counts'].get('notes', 0)} note(s)).")
        return answer, {"targets": case.targets,
                        "notes": digest["counts"].get("notes", 0)}

    if intent == "confidence":
        rows = db.execute("SELECT confidence FROM evidence WHERE case_id=?", (case_id,))
        buckets = {"high": 0, "medium": 0, "low": 0, "minimal": 0}
        for row in rows:
            c = float(row["confidence"] or 0)
            buckets["high" if c >= 0.8 else "medium" if c >= 0.5
                    else "low" if c >= 0.25 else "minimal"] += 1
        answer = (f"Confidence distribution for {case.name}: " +
                  ", ".join(f"{k}={v}" for k, v in buckets.items()) + ".")
        return answer, {"buckets": buckets, "total": len(rows)}

    # overview (default)
    digest = case_digest(case_id)
    if digest is None:
        raise CaseNotFound("Case not found")
    summary = deterministic_summary(digest, None)
    return summary["headline"], {"findings": summary["findings"],
                                 "counts": summary["digest_counts"]}


async def ask_query(question: str, case_id: str | None = None) -> dict[str, Any]:
    """Natural-language question → whitelisted intent → deterministic answer."""
    settings = get_settings()
    interpretation: dict[str, Any] | None = None
    if llm_configured():
        interpretation = await llm_interpret(question)
    mode = "llm" if interpretation is not None else "deterministic"
    if interpretation is None:
        interpretation = interpret(question)
    answer, data = execute_query(interpretation, case_id)
    ai_assisted = mode == "llm"
    return {
        "question": question,
        "interpretation": interpretation,
        "answer": answer,
        "data": data,
        "ai_assisted": ai_assisted,
        "mode": mode,
        "model": settings.LLM_MODEL if ai_assisted else None,
        "disclaimer": (
            "AI-assisted interpretation (LLM mapped the question to a whitelisted "
            "query) — the answer itself is computed deterministically from case data."
            if ai_assisted else
            "Deterministic keyword interpretation — computed from case data only."
        ),
    }
