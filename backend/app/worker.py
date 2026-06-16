"""Worker entrypoint: the only long-running consumer process.

Runs three coroutines concurrently until SIGTERM/SIGINT:
  (a) the procrastinate worker (pipeline + universe jobs, LISTEN/NOTIFY pickup);
  (b) the Drive poller (Option A) — every ``settings.drive_poll_seconds`` it calls
      ``IngestionService.sync_once()`` to ingest PDFs/emails/CSVs from the documents folder;
  (c) the universe poller (Option B) — same cadence, calls
      ``UniverseService.sync_universe_once()`` to auto-ingest fund-universe CSVs from a
      SEPARATE Drive folder on the SAME shared Google connection.
ALL exceptions in either poller are caught and logged so the loops never die (a transient
Drive/DB error must not kill sync forever).

Graceful shutdown is driven by an ``asyncio.Event`` set from signal handlers; all
coroutines observe it and unwind cleanly.
"""
from __future__ import annotations

import asyncio
import logging
import signal
from typing import TYPE_CHECKING

import structlog

from app.core.container import WIRE_MODULES, Container

if TYPE_CHECKING:
    from app.features.ingestion.service import IngestionService
    from app.features.universe.service import UniverseService

logger = structlog.get_logger(__name__)


def _configure_logging() -> None:
    """JSON-ish structured logging to stdout; bridges stdlib logging into structlog."""
    logging.basicConfig(format="%(message)s", level=logging.INFO)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


async def _poll_drive(ingestion: IngestionService, interval: float, stop: asyncio.Event) -> None:
    """Call ``sync_once`` every ``interval`` seconds until ``stop`` is set.

    Exceptions from a single sync are logged and swallowed — the loop is the system's
    heartbeat and must outlive any individual failure.
    """
    while not stop.is_set():
        try:
            await ingestion.sync_once()
        except Exception:  # noqa: BLE001 — poller must never die on a single failure
            logger.exception("drive_sync_failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except TimeoutError:
            continue  # interval elapsed without shutdown — poll again


async def _poll_universe(
    universe: UniverseService, interval: float, stop: asyncio.Event
) -> None:
    """Call ``sync_universe_once`` every ``interval`` seconds until ``stop`` is set.

    Mirrors ``_poll_drive`` for Option B's separate CSV folder: every exception is logged and
    swallowed so the loop outlives any single Drive/DB failure.
    """
    while not stop.is_set():
        try:
            await universe.sync_universe_once()
        except Exception:  # noqa: BLE001 — poller must never die on a single failure
            logger.exception("universe_sync_failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except TimeoutError:
            continue  # interval elapsed without shutdown — poll again


async def main() -> None:
    _configure_logging()

    container = Container()
    container.wire(modules=WIRE_MODULES)
    settings = container.settings()

    # Imported here (not at module top) so the worker module stays importable while the
    # pipeline/ingestion features are being written concurrently.
    #
    # The side-effecting ``import app.features.memory.tasks`` registers the ``extract_memories``
    # task (the Ask path defers it) on the SAME ``task_app`` ``app.features.pipeline.tasks``
    # defines — memory.tasks imports pipeline.tasks internally, so that App is initialised on
    # this import regardless of line order. Without it the live worker would not know the task
    # and would drop every deferred extraction job. (The binding itself is unused here.)
    import app.features.benchmarks.tasks  # noqa: F401 — registers refresh_benchmarks on task_app
    import app.features.memory.tasks  # noqa: F401 — registers extract_memories on task_app
    import app.features.metrics.tasks  # noqa: F401 — registers compute_metrics on task_app
    import app.features.universe.tasks  # noqa: F401 — registers process_universe_csv on task_app
    from app.features.ingestion.service import IngestionService
    from app.features.pipeline.tasks import enqueue_document, task_app
    from app.features.universe.service import UniverseService

    ingestion = IngestionService(
        session_factory=container.session_factory(),
        drive=container.drive(),
        blobs=container.blobs(),
        clock=container.clock(),
        settings=settings,
        enqueue=enqueue_document,
    )
    universe = UniverseService(
        session_factory=container.session_factory(),
        llm=container.llm(),
        blobs=container.blobs(),
        clock=container.clock(),
        drive=container.drive(),
        settings=settings,
    )

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)

    logger.info("worker_starting", drive_poll_seconds=settings.drive_poll_seconds)

    async with task_app.open_async():
        worker = asyncio.create_task(
            # install_signal_handlers=False: this module owns shutdown via ``stop``.
            task_app.run_worker_async(
                concurrency=4,
                listen_notify=True,
                install_signal_handlers=False,
            ),
            name="procrastinate-worker",
        )
        poller = asyncio.create_task(
            _poll_drive(ingestion, settings.drive_poll_seconds, stop),
            name="drive-poller",
        )
        universe_poller = asyncio.create_task(
            _poll_universe(universe, settings.drive_poll_seconds, stop),
            name="universe-poller",
        )

        await stop.wait()
        logger.info("worker_stopping")

        worker.cancel()
        poller.cancel()
        universe_poller.cancel()
        await asyncio.gather(worker, poller, universe_poller, return_exceptions=True)

    logger.info("worker_stopped")


if __name__ == "__main__":
    asyncio.run(main())
