"""Recover interrupted curation jobs and coordinate with the serving cache."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable
from urllib.request import Request, urlopen

import psycopg
from psycopg.types.json import Json

from msfea_bot.config import settings

UrlOpen = Callable[..., Any]


def _connect() -> Any:
    return psycopg.connect(settings.database_url, autocommit=False, connect_timeout=5)


def reconcile(*, interrupted: bool = False) -> dict[str, int]:
    """Recover expired work. On startup the exclusive worker also reclaims old leases."""
    with _connect() as conn:
        if interrupted:
            conn.execute(
                "UPDATE curation_workspace_jobs SET lease_expires_at = now()"
                " WHERE status = 'running'"
            )
        retry_jobs = conn.execute(
            "UPDATE curation_jobs SET status = 'pending', lease_expires_at = NULL,"
            " available_at = now(), last_error = 'expired_worker_lease', updated_at = now()"
            " WHERE status = 'leased' AND (lease_expires_at <= now() OR %s) AND attempts < 3",
            (interrupted,),
        ).rowcount
        timed_jobs = conn.execute(
            "UPDATE curation_jobs SET status = 'timed_out', lease_expires_at = NULL,"
            " last_error = 'retry_budget_exhausted', updated_at = now()"
            " WHERE status = 'leased' AND (lease_expires_at <= now() OR %s) AND attempts >= 3"
            " RETURNING validation_run_id, step",
            (interrupted,),
        ).fetchall()
        for run_id, step in timed_jobs:
            conn.execute(
                "INSERT INTO curation_validation_results"
                " (run_id, step, status, details, started_at, completed_at)"
                " VALUES (%s, %s, 'timed_out', %s, now(), now())"
                " ON CONFLICT (run_id, step) DO NOTHING",
                (run_id, step, Json({"error": "worker retry budget exhausted"})),
            )
            revision = conn.execute(
                "UPDATE curation_validation_runs SET status = 'timed_out',"
                " error_code = 'worker_retry_exhausted', completed_at = now()"
                " WHERE id = %s RETURNING revision_id",
                (run_id,),
            ).fetchone()
            if revision:
                conn.execute(
                    "UPDATE curation_revision_state SET state = 'blocked',"
                    " reason = 'Validation worker retry budget exhausted',"
                    " state_version = state_version + 1, updated_at = now()"
                    " WHERE revision_id = %s",
                    (revision[0],),
                )
                conn.execute(
                    "UPDATE curation_jobs SET status = 'cancelled', updated_at = now()"
                    " WHERE validation_run_id = %s AND status = 'pending'",
                    (run_id,),
                )
        cutoff = datetime.now(timezone.utc).timestamp() - (
            settings.curation_validation_timeout_minutes * 60
        )
        abandoned = conn.execute(
            "SELECT id, revision_id FROM curation_validation_runs"
            " WHERE status IN ('pending', 'running') AND extract(epoch FROM created_at) < %s"
            " FOR UPDATE",
            (cutoff,),
        ).fetchall()
        for run_id, revision_id in abandoned:
            conn.execute(
                "UPDATE curation_validation_runs SET status = 'timed_out',"
                " error_code = 'validation_timeout', completed_at = now() WHERE id = %s",
                (run_id,),
            )
            conn.execute(
                "UPDATE curation_jobs SET status = 'timed_out', updated_at = now()"
                " WHERE validation_run_id = %s AND status IN ('pending', 'leased')",
                (run_id,),
            )
            conn.execute(
                "UPDATE curation_revision_state SET state = 'blocked',"
                " reason = 'Validation workflow timed out',"
                " state_version = state_version + 1, updated_at = now()"
                " WHERE revision_id = %s",
                (revision_id,),
            )
        expired_intents = conn.execute(
            "UPDATE curation_publication_attempts SET status = 'failed_precommit',"
            " error_code = 'publication_timeout',"
            " error_detail = 'Publication workflow did not complete before deadline',"
            " completed_at = now()"
            " WHERE status = 'intent' AND created_at < now() -"
            " (%s * interval '1 minute') RETURNING id, revision_id, validation_run_id",
            (settings.curation_publication_timeout_minutes,),
        ).fetchall()
        for attempt_id, revision_id, run_id in expired_intents:
            conn.execute(
                "UPDATE curation_revision_state SET state = 'blocked',"
                " reason = 'Publication workflow timed out before activation',"
                " state_version = state_version + 1, updated_at = now()"
                " WHERE revision_id = %s AND state = 'publishing'",
                (revision_id,),
            )
            conn.execute(
                "INSERT INTO curation_events (entry_id, revision_id, validation_run_id,"
                " event_type, actor_type, reason, payload)"
                " SELECT entry_id, %s, %s, 'publication_timed_out', 'worker',"
                " 'No student-serving activation occurred', %s"
                " FROM curated_revisions WHERE id = %s",
                (revision_id, run_id, Json({"attempt_id": attempt_id}), revision_id),
            )
    return {
        "retry_jobs": int(retry_jobs),
        "timed_out_jobs": len(timed_jobs),
        "abandoned_runs": len(abandoned),
        "expired_publication_intents": len(expired_intents),
    }


def invalidate_app_cache(opener: UrlOpen = urlopen) -> None:
    """Notify the serving process after worker-side publication or compensation."""
    if not settings.curation_worker_token:
        raise RuntimeError("CURATION_WORKER_TOKEN is required")
    request = Request(
        settings.app_internal_url.rstrip("/") + "/internal/cache/invalidate",
        data=b"{}",
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Curation-Worker-Token": settings.curation_worker_token,
        },
    )
    with opener(request, timeout=10) as response:
        if not 200 <= int(response.status) < 300:
            raise RuntimeError(f"cache invalidation callback returned HTTP {response.status}")
