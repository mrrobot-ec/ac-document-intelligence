"""ObservabilityService — the read-side of the telemetry tables.

One method per dashboard endpoint. Aggregates are written as explicit SQL via
``sqlalchemy.text()`` where window/percentile syntax reads more clearly than the ORM; the
SSE generator polls ``pipeline_events`` and is fully ctor-injectable for tests (no real sleep
when ``poll_interval=0`` and a finite ``max_iterations``).
"""
from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


class ObservabilityService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        poll_interval: float = 1.0,
        max_iterations: int | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._poll_interval = poll_interval
        self._max_iterations = max_iterations

    # ── Pipeline tab ──────────────────────────────────────────────────────────
    async def pipeline(self) -> dict[str, Any]:
        async with self._session_factory() as session:
            status_rows = (
                await session.execute(
                    text("SELECT status, count(*) AS n FROM documents GROUP BY status")
                )
            ).all()
            documents = {row.status: row.n for row in status_rows}

            # Auto-verified headline over LIVE rows only (superseded_by IS NULL) so it reflects the
            # current data the user sees — matching the Ask schema prompt's live-row count and
            # ReviewService.stats. Retired rows (an estimate replaced by a final, or a re-extraction
            # that fixed a flagged value) are excluded; otherwise a since-corrected flag would drag
            # the headline down even though the live data is clean.
            verified = (
                await session.execute(
                    text(
                        "SELECT "
                        "count(*) FILTER (WHERE status = 'verified') AS verified, "
                        "count(*) AS total "
                        "FROM monthly_returns WHERE superseded_by IS NULL"
                    )
                )
            ).one()
            auto_verified_pct = (
                round(100.0 * verified.verified / verified.total, 2) if verified.total else 0.0
            )

            cost_rows = (
                await session.execute(
                    text(
                        """
                        SELECT t.ref_id AS document_id, d.name AS name,
                               coalesce(sum(lc.cost_usd), 0) AS cost_usd,
                               coalesce(sum(s.duration_ms), 0) AS duration_ms
                        FROM traces t
                        JOIN documents d ON d.id = t.ref_id
                        LEFT JOIN spans s ON s.trace_id = t.id
                        LEFT JOIN llm_calls lc ON lc.span_id = s.id
                        WHERE t.kind = 'pipeline'
                        GROUP BY t.ref_id, d.name
                        ORDER BY cost_usd DESC
                        """
                    )
                )
            ).all()
            cost_per_doc = [
                {
                    "document_id": str(row.document_id),
                    "name": row.name,
                    "cost_usd": float(row.cost_usd),
                    "duration_ms": int(row.duration_ms),
                }
                for row in cost_rows
            ]

            p95_rows = (
                await session.execute(
                    text(
                        """
                        SELECT s.name AS stage,
                               percentile_cont(0.95) WITHIN GROUP (ORDER BY s.duration_ms) AS p95
                        FROM spans s
                        JOIN traces t ON t.id = s.trace_id
                        WHERE t.kind = 'pipeline' AND s.duration_ms IS NOT NULL
                        GROUP BY s.name
                        ORDER BY p95 DESC
                        """
                    )
                )
            ).all()
            stage_p95_ms = [
                {"stage": row.stage, "p95": float(row.p95) if row.p95 is not None else 0.0}
                for row in p95_rows
            ]

        return {
            "documents": documents,
            "auto_verified_pct": auto_verified_pct,
            "cost_per_doc": cost_per_doc,
            "stage_p95_ms": stage_p95_ms,
        }

    # ── LLM tab ───────────────────────────────────────────────────────────────
    async def llm(self) -> dict[str, Any]:
        async with self._session_factory() as session:
            per_day = (
                await session.execute(
                    text(
                        """
                        SELECT date_trunc('day', at) AS day, model,
                               sum(cost_usd) AS cost_usd,
                               sum(input_tokens) AS input_tokens,
                               sum(output_tokens) AS output_tokens
                        FROM llm_calls
                        GROUP BY date_trunc('day', at), model
                        ORDER BY day, model
                        """
                    )
                )
            ).all()
            cost_per_day = [
                {
                    "day": row.day.date().isoformat(),
                    "model": row.model,
                    "cost_usd": float(row.cost_usd),
                    "input_tokens": int(row.input_tokens),
                    "output_tokens": int(row.output_tokens),
                }
                for row in per_day
            ]

            totals_row = (
                await session.execute(
                    text(
                        "SELECT coalesce(sum(cost_usd), 0) AS cost_usd, "
                        "coalesce(sum(input_tokens), 0) AS input_tokens, "
                        "coalesce(sum(output_tokens), 0) AS output_tokens, "
                        "count(*) AS calls FROM llm_calls"
                    )
                )
            ).one()
            totals = {
                "cost_usd": float(totals_row.cost_usd),
                "input_tokens": int(totals_row.input_tokens),
                "output_tokens": int(totals_row.output_tokens),
                "calls": int(totals_row.calls),
            }

        return {"cost_per_day": cost_per_day, "totals": totals}

    # ── Evals tab ─────────────────────────────────────────────────────────────
    async def evals(self) -> dict[str, Any]:
        async with self._session_factory() as session:
            run_rows = (
                await session.execute(
                    text(
                        """
                        SELECT id, suite, model, scores, started_at
                        FROM eval_runs
                        ORDER BY started_at DESC, id
                        """
                    )
                )
            ).all()
            summary_rows = (
                await session.execute(
                    text(
                        """
                        SELECT run_id,
                               count(*) AS total,
                               count(*) FILTER (WHERE passed) AS passed,
                               count(*) FILTER (WHERE NOT passed) AS failed
                        FROM eval_results
                        GROUP BY run_id
                        """
                    )
                )
            ).all()

        summary_by_run = {
            row.run_id: {"total": int(row.total), "passed": int(row.passed), "failed": int(row.failed)}
            for row in summary_rows
        }
        eval_runs = [
            {
                "id": str(row.id),
                "suite": row.suite,
                "model": row.model,
                "scores": row.scores,
                "started_at": row.started_at.isoformat() if row.started_at else None,
                "results": summary_by_run.get(
                    row.id, {"total": 0, "passed": 0, "failed": 0}
                ),
            }
            for row in run_rows
        ]
        return {"eval_runs": eval_runs}

    # ── SSE event stream ──────────────────────────────────────────────────────
    async def stream_events(
        self, *, document_id: uuid.UUID | None, after_id: int
    ) -> AsyncIterator[dict[str, Any]]:
        """Poll pipeline_events and yield new rows as SSE-shaped dicts.

        Yields ``{"event": "pipeline", "data": <json>}`` per new row; when a poll finds nothing
        it yields a heartbeat comment. Bounded by ``max_iterations`` (None = run forever, used in
        production). A cancelled await (client disconnect) is swallowed cleanly.
        """
        last_id = after_id
        iteration = 0
        try:
            while self._max_iterations is None or iteration < self._max_iterations:
                iteration += 1
                rows = await self._poll(document_id=document_id, after_id=last_id)
                if rows:
                    for row in rows:
                        last_id = row["id"]
                        yield {"event": "pipeline", "data": json.dumps(row)}
                else:
                    yield {"comment": "heartbeat"}
                if self._max_iterations is None or iteration < self._max_iterations:
                    await asyncio.sleep(self._poll_interval)
        except asyncio.CancelledError:  # pragma: no cover - exercised via generator.aclose()
            return

    async def _poll(self, *, document_id: uuid.UUID | None, after_id: int) -> list[dict[str, Any]]:
        clause = "WHERE id > :after_id"
        params: dict[str, Any] = {"after_id": after_id}
        if document_id is not None:
            clause += " AND document_id = :document_id"
            params["document_id"] = document_id
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    text(
                        f"SELECT id, document_id, stage, status, detail, at "
                        f"FROM pipeline_events {clause} ORDER BY id ASC"
                    ),
                    params,
                )
            ).all()
        return [
            {
                "id": int(row.id),
                "document_id": str(row.document_id),
                "stage": row.stage,
                "status": row.status,
                "detail": row.detail,
                "at": row.at.isoformat() if row.at else None,
            }
            for row in rows
        ]
