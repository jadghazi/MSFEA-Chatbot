"""Worker recovery and shared candidate ownership checks on an isolated DB."""

from __future__ import annotations

from collections.abc import Iterator
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from msfea_bot.config import settings
from msfea_bot.curation.coordination import reconcile
from msfea_bot.curation.migrations import migrate
from msfea_bot.curation.revisions import DraftPayload, EvidenceReference, create_draft, list_revisions
from msfea_bot.curation.validation import process_next_validation, start_validation
from msfea_bot.ingestion.chunking import Chunk
from msfea_bot.retrieval.store import index_chunks, indexed_generation


def _db_available() -> bool:
    try:
        psycopg.connect(settings.database_url, connect_timeout=2).close()
        return True
    except Exception:
        return False


@pytest.fixture
def coordination_db(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    name = f"guard_coord_{uuid4().hex}"
    base = conninfo_to_dict(settings.database_url)
    admin_dsn = make_conninfo(**{**base, "dbname": "postgres"})
    dsn = make_conninfo(**{**base, "dbname": name})
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        monkeypatch.setattr(settings, "database_url", dsn)
        monkeypatch.setattr(settings, "validation_database_url", "unused-by-schema-check")
        migrate()
        index_chunks([Chunk("base", "Existing official policy.", "base.md", "Base")])
        yield dsn
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def _draft() -> int:
    _, revision_id = create_draft(
        DraftPayload(
            question="What is the ECE Final Report minimum?",
            answer="For ECE, the Final Report is at least five pages and 1,500 words.",
            department="ece",
            programs=("internship",),
            evidence_refs=(EvidenceReference(
                "email-clarifications.md", "Final Report requirements (ECE)",
                "at least five pages and 1,500 words",
            ),),
            representative_question="How long is the ECE report?",
            paraphrase_question="What is the ECE report length?",
            expected_evidence="at least five pages and 1,500 words",
            change_reason="Reviewed clarification.",
        )
    )
    return revision_id


@pytest.mark.skipif(not _db_available(), reason="PostgreSQL not reachable")
def test_private_candidate_is_not_overwritten_while_answer_previews_own_it(coordination_db):
    first = start_validation(_draft())
    second = start_validation(_draft())
    with psycopg.connect(coordination_db) as conn:
        revision_id = conn.execute("SELECT revision_id FROM curation_validation_runs WHERE id=%s", (first,)).fetchone()[0]
        conn.execute("UPDATE curation_validation_runs SET status='passed' WHERE id=%s", (first,))
        conn.execute(
            "INSERT INTO curation_workspace_jobs (id,revision_id,run_id,kind)"
            " VALUES (%s,%s,%s,'preview')",
            (uuid4().hex, revision_id, first),
        )
    assert not process_next_validation()
    with psycopg.connect(coordination_db) as conn:
        conn.execute("UPDATE curation_workspace_jobs SET status='completed'")
    assert process_next_validation()
    with psycopg.connect(coordination_db) as conn:
        steps = conn.execute(
            "SELECT step FROM curation_validation_results WHERE run_id=%s", (second,)
        ).fetchall()
        assert steps == [("schema_source",)]


@pytest.mark.skipif(not _db_available(), reason="PostgreSQL not reachable")
def test_restart_reclaims_interrupted_step_and_resumes_in_order(coordination_db: str) -> None:
    generation = indexed_generation()
    first = start_validation(_draft())
    second = start_validation(_draft())
    assert process_next_validation()
    with psycopg.connect(coordination_db) as conn:
        conn.execute(
            "UPDATE curation_jobs SET status='leased', attempts=1,"
            " lease_expires_at=now() + interval '15 minutes'"
            " WHERE validation_run_id=%s AND step='candidate_index'",
            (first,),
        )
    assert not process_next_validation()
    assert reconcile(interrupted=True)["retry_jobs"] == 1
    with psycopg.connect(coordination_db) as conn:
        assert conn.execute(
            "SELECT status, attempts FROM curation_jobs"
            " WHERE validation_run_id=%s AND step='candidate_index'",
            (first,),
        ).fetchone() == ("pending", 1)
        assert conn.execute(
            "SELECT status FROM curation_validation_runs WHERE id=%s", (second,)
        ).fetchone() == ("pending",)
    assert indexed_generation() == generation


@pytest.mark.skipif(not _db_available(), reason="PostgreSQL not reachable")
def test_expired_worker_lease_requeues_then_exhausts(
    coordination_db: str,
) -> None:
    run_id = start_validation(_draft())
    with psycopg.connect(coordination_db, autocommit=True) as conn:
        conn.execute(
            "UPDATE curation_jobs SET status = 'leased', attempts = 2,"
            " lease_expires_at = now() - interval '1 minute'"
            " WHERE validation_run_id = %s AND step = 'schema_source'",
            (run_id,),
        )
    assert reconcile()["retry_jobs"] == 1
    with psycopg.connect(coordination_db, autocommit=True) as conn:
        conn.execute(
            "UPDATE curation_jobs SET status = 'leased', attempts = 3,"
            " lease_expires_at = now() - interval '1 minute'"
            " WHERE validation_run_id = %s AND step = 'schema_source'",
            (run_id,),
        )
    assert reconcile()["timed_out_jobs"] == 1
    assert list_revisions()[0].state == "blocked"
