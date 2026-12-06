# ADR-0033 — Run Knowledge Studio jobs in Python

Status: Accepted. This supersedes the workflow transport decision in ADR-0026.

The validation steps, publication guard and recovery logic already run in Python.
PostgreSQL records the exact draft, results, approval and publication attempt.
The previous workflow service added a webhook round trip and a separate database
to sequence those same operations.

Run one private Python worker from the application image. It reads the existing
validation jobs and authorized publication intents directly from PostgreSQL.
A PostgreSQL advisory lock limits processing to one worker because validation
and answer previews share a candidate index. Job state and publication recovery
remain durable. The staff API still records the reviewer and exact reviewed run.
The worker calls the existing publication guard, cache invalidation and serving
smoke checks.

Production and development share the service definitions. Operators deploy
through the same launcher and back up the application database as before.
Existing applied migrations remain checksum-compatible. Older unfinished runs
still have their underlying jobs, and release fingerprints require fresh checks
before publication. Obsolete service volumes remain available during rollback.
