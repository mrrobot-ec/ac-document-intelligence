"""Idempotently apply the Procrastinate queue schema.

Procrastinate's ``schema --apply`` CLI is NOT idempotent — a second run errors on the
already-existing objects, which would crash-loop the container on restart and break
``make migrate``. This guards on the presence of ``procrastinate_jobs`` and only applies
the schema when it's absent, so it's safe to call on every boot.

Run as ``python -m app.core.queue_schema``.
"""
from __future__ import annotations

import asyncio

import asyncpg
import structlog

from app.core.settings import get_settings

log = structlog.get_logger()


async def ensure_queue_schema() -> bool:
    """Apply the Procrastinate schema if not already present. Returns True if it applied."""
    settings = get_settings()
    # settings.queue_database_url is a plain psycopg/libpq URL (no +asyncpg), which asyncpg
    # accepts directly.
    conn = await asyncpg.connect(settings.queue_database_url)
    try:
        already = await conn.fetchval("SELECT to_regclass('procrastinate_jobs') IS NOT NULL")
    finally:
        await conn.close()
    if already:
        log.info("queue_schema.present")
        return False
    from app.features.pipeline.tasks import task_app

    async with task_app.open_async():
        await task_app.schema_manager.apply_schema_async()
    log.info("queue_schema.applied")
    return True


def main() -> None:  # pragma: no cover - thin CLI entrypoint
    asyncio.run(ensure_queue_schema())


if __name__ == "__main__":  # pragma: no cover
    main()
