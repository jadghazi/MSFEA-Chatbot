# MSFEA Student Assistant

A source-grounded RAG assistant for the American University of Beirut's Maroun
Semaan Faculty of Engineering and Architecture Career Development Center.
It answers documented internship/Approved Experience, CO-OP, IAESTE, career
support and mentorship questions with sources and an AI-guidance disclaimer.
Unsupported questions are escalated rather than guessed.

The standalone pilot and protected staff dashboard are deployed on Oracle.
The same vanilla-JavaScript widget can embed on an AUB page. Deployment does not
establish wider pilot outcomes or independently calibrated answer accuracy.

## Start here

- Coding agents: read [AGENTS.md](AGENTS.md), then [current architecture](docs/architecture.md).
- All task guides: [documentation index](docs/README.md).
- AUB IT can follow the [university deployment guide](docs/deployment.md#first-installation).
  After setting the Gemini key in `.env`, `bash deploy/up.sh` starts the full
  stack on port 9000 behind the department's existing Caddy.
- Knowledge sources and normalization: [KB guide](kb/README.md).
- Evaluation sets, commands and evidence: [evaluation guide](eval/README.md).

## Run locally

Copy `.env.example` to `.env` and set `LLM_API_KEY`. For local staff dashboard
access, also set a strong `ADMIN_TOKEN`. Never commit secrets.

```bash
docker compose -f docker-compose.dev.yml up -d --build
```

Open the [assistant](http://localhost:9000/), [dashboard](http://localhost:9000/dashboard/)
or [readiness endpoint](http://localhost:9000/ready). The initial index is built
automatically. Set `DEV_HOST_PORT` for an alternate local port. The widget script is
`/widget/widget.js`; `data-layout="standalone"` selects its page layout.

The development file starts the app and database by default. Full Studio AI
review, private checks and publication use the worker and n8n services in the
[production deployment](docs/deployment.md). For Python development use Python
3.12+, `pip install -e ".[dev,gemini]"` and the
[isolated development workflow](docs/development.md).

## Repository map

| Path | Responsibility |
| --- | --- |
| `kb/`, `src/msfea_bot/ingestion/` | Reviewed source material, chunking and local embeddings |
| `src/msfea_bot/retrieval/` | Department-aware hybrid search and vector storage |
| `src/msfea_bot/generation/`, `src/msfea_bot/llm/` | Conversation routing, grounded answers, provider adapter |
| `src/msfea_bot/api/`, `widget/`, `frontend/`, `dashboard/` | API, dashboard, widget and standalone page |
| `src/msfea_bot/curation/`, `n8n/` | Immutable revisions, private assistance, checks and publication |
| `src/msfea_bot/observability/`, `src/msfea_bot/experience/` | Anonymized interaction review, usage and experience feedback |
| `eval/`, `tests/` | Evaluation datasets, result evidence and regression tests |
| `deploy/`, `docker-compose*.yml` | Reverse proxy templates, deployment, backups and isolated development |
| `docs/` | Current task guides; historical evidence is separated in `docs/archive/` |

Start with [.env.example](.env.example) for the Gemini profile and key. See
[configuration](docs/deployment.md#configuration-and-topology) for overrides and
production credentials.
Read [current architecture](docs/architecture.md) before modifying retrieval,
generation, curation or deployment. The vector index is derived; approved admin
revisions are source records in PostgreSQL and must be backed up.
