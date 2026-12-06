"""Run private Knowledge Studio jobs recorded in PostgreSQL."""

from __future__ import annotations

import logging
import signal
from pathlib import Path
from threading import Event
from time import monotonic

import psycopg

from msfea_bot.config import settings
from msfea_bot.curation.assistance import process_next
from msfea_bot.curation.coordination import invalidate_app_cache, reconcile
from msfea_bot.curation.migrations import migrate
from msfea_bot.curation.publication import (
    CacheInvalidator,
    PublicationError,
    execute_publication_intent,
    recover_committed_publications,
)
from msfea_bot.curation.validation import process_next_validation
from msfea_bot.curation.workspace import process_next_workspace_job

_LOG = logging.getLogger(__name__)
_READY = Path("/tmp/msfea-curation-ready")
_WORKER_LOCK = 820261005


def process_next_publication(*, invalidate_cache: CacheInvalidator = invalidate_app_cache) -> bool:
    """Execute an existing authenticated intent through the publication guard."""
    with psycopg.connect(settings.database_url, connect_timeout=5) as conn:
        attempt = conn.execute(
            "SELECT id FROM curation_publication_attempts WHERE status = 'intent'"
            " ORDER BY created_at, id LIMIT 1"
        ).fetchone()
    if attempt is None:
        return False
    try:
        execute_publication_intent(str(attempt[0]), invalidate_cache=invalidate_cache)
    except PublicationError:
        # The publication guard records the failed gate or compensates the write.
        _LOG.warning("curation_publication_failed attempt_id=%s", attempt[0])
        recover_committed_publications(invalidate_cache=invalidate_cache)
    return True


def run(stop: Event) -> None:
    """Own the single candidate index until this process exits."""
    if not settings.curation_worker_token:
        raise RuntimeError("CURATION_WORKER_TOKEN is required")
    if not settings.validation_database_url or settings.validation_database_url == settings.database_url:
        raise RuntimeError("A separate VALIDATION_DATABASE_URL is required")
    migrate()
    with psycopg.connect(settings.database_url, autocommit=True, connect_timeout=5) as owner:
        claimed = owner.execute("SELECT pg_try_advisory_lock(%s)", (_WORKER_LOCK,)).fetchone()
        if claimed != (True,):
            raise RuntimeError("Another curation worker is already running")
        with psycopg.connect(settings.validation_database_url, connect_timeout=5):
            pass
        reconcile(interrupted=True)
        recover_committed_publications(invalidate_cache=invalidate_app_cache)
        _READY.touch()
        _LOG.info("curation_worker_ready")
        next_reconcile = monotonic() + 30
        while not stop.is_set():
            # A lost database session releases the lock. Exit and let Compose restart us.
            owner.execute("SELECT 1")
            try:
                if monotonic() >= next_reconcile:
                    reconcile()
                    recover_committed_publications(invalidate_cache=invalidate_app_cache)
                    next_reconcile = monotonic() + 30
                publication = process_next_publication()
                workspace = not stop.is_set() and process_next_workspace_job()
                validation = not stop.is_set() and process_next_validation()
                assistance = not stop.is_set() and process_next()
                if not any((workspace, validation, assistance, publication)):
                    stop.wait(2)
            except Exception as exc:
                _LOG.error("curation_worker_job_error type=%s", type(exc).__name__)
                stop.wait(5)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    stop = Event()

    def request_stop(_signum: int, _frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    _READY.unlink(missing_ok=True)
    try:
        run(stop)
    finally:
        _READY.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
